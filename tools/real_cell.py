"""Extract the Data section example from the Final Paper GIS inputs.

Run with Python 3 and GDAL bindings (including NumPy and the netCDF and GEOS
drivers): python3 -I tools/real_cell.py "/path/to/Final Paper"
"""
import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

SITE = Path(__file__).resolve().parents[1]
EXAMPLE_CELL = '319776'
CLIMATE_YEARS = range(2000, 2025)
FIELDS = (
    'cell_id', 'province', 'region', 'lon', 'lat', 'land_km2', 'gmia_valid_pct',
    'irr_gmia_pct', 'aridity_index', 'aridity_class', 'dist_river_km',
    'dist_canal_km', 'dist_water_km', 'far5_water', 'far10_water',
)


def polygon(points):
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in points:
        ring.AddPoint_2D(x, y)
    ring.CloseRings()
    shape = ogr.Geometry(ogr.wkbPolygon)
    shape.AddGeometry(ring)
    return shape


def rectangle(left, bottom, right, top):
    return polygon([(left, top), (right, top), (right, bottom), (left, bottom)])


def coordinates(geometry):
    return [(x, y) for x, y, *_ in geometry.GetPoints()]


def require_close(actual, expected, tolerance, label):
    if not math.isclose(actual, float(expected), rel_tol=0, abs_tol=tolerance):
        raise ValueError(f'{label}: extracted {actual}, published {expected}')


def csv_rows(path):
    with path.open(encoding='utf-8', newline='') as file:
        yield from csv.DictReader(file)


def candidates(root):
    ranks = {row['province']: int(row['arid_far5_water_gmia_rank'] or 999)
             for row in csv_rows(root / 'morocco_irrigation_province_summary.csv')}
    found = []
    for row in csv_rows(root / 'morocco_irrigation_1km_clean.csv'):
        if row['arid'] != '1' or row['far5_water'] != '1':
            continue
        irrigated, valid, distance, land = (float(row[key]) for key in
            ('irr_gmia_pct', 'gmia_valid_pct', 'dist_water_km', 'land_km2'))
        unknown = 100 - valid
        if 30 < irrigated < 60 and 9 < unknown < 34 and valid - irrigated > 22 and 5.25 < distance < 8.5 and abs(land - 1) < .04:
            score = abs(irrigated - 46) + abs(unknown - 15) + 2 * abs(distance - 6.5)
            found.append((ranks[row['province']], score, row))
    return [row for _, _, row in sorted(found, key=lambda item: item[:2])]


def raster_mask(shape, srs, transform, width, height):
    driver = ogr.GetDriverByName('MEM') or ogr.GetDriverByName('Memory')
    vectors = driver.CreateDataSource('')
    layer = vectors.CreateLayer('mask', srs, shape.GetGeometryType())
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(shape)
    layer.CreateFeature(feature)
    raster = gdal.GetDriverByName('MEM').Create('', width, height, 1, gdal.GDT_Byte)
    raster.SetGeoTransform(transform)
    raster.SetSpatialRef(srs)
    gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
    return raster.ReadAsArray().astype(bool)


def irrigation(row, latitude, grid_wgs, wgs, source, boundaries):
    raster = gdal.Open(str(source))
    transform = raster.GetGeoTransform()
    inverse = gdal.InvGeoTransform(transform)
    left, right, bottom, top = grid_wgs.GetEnvelope()
    start_x, start_y = (math.floor(i) for i in gdal.ApplyGeoTransform(inverse, left, top))
    end_x, end_y = (math.ceil(i) for i in gdal.ApplyGeoTransform(inverse, right, bottom))
    width, height = end_x - start_x, end_y - start_y
    west, north = gdal.ApplyGeoTransform(transform, start_x, start_y)
    window = (west, transform[1], 0, north, 0, transform[5])

    admin = ogr.Open(f'/vsizip/{boundaries}/mar_admin0.shp')
    national_layer = admin.GetLayer()
    national_feature = national_layer.GetNextFeature()
    national = national_feature.GetGeometryRef().MakeValid()
    land = (raster_mask(grid_wgs, wgs, window, width, height)
            & raster_mask(national, wgs, window, width, height))
    band = raster.GetRasterBand(1)
    values = band.ReadAsArray(start_x, start_y, width, height)
    scored = (values != band.GetNoDataValue()) & (values >= 0) & (values <= 100)
    classes = np.where(land, np.where(scored, np.where(values >= 50, '2', '1'), '0'), '.')
    counts = {label: int(np.count_nonzero(classes == code)) for label, code in
              [('irrigated', '2'), ('non_irrigated', '1'), ('no_estimate', '0')]}
    counts['land'] = int(np.count_nonzero(land))

    # Same ellipsoidal area at the cell-centre latitude as the QGIS export.
    latitude = math.radians(latitude)
    e2 = 0.0066943799901413165
    area = (6378137**2 * (1 - e2) * math.cos(latitude)
            / (1 - e2 * math.sin(latitude)**2)**2
            * math.radians(0.000269494585236)**2 / 1e6)
    require_close(counts['land'] * area, row['land_km2'], 1e-8, 'Land area')
    require_close(100 * counts['irrigated'] / counts['land'], row['irr_gmia_pct'], 1e-8, 'Irrigated share')
    require_close(100 * (counts['irrigated'] + counts['non_irrigated']) / counts['land'],
                  row['gmia_valid_pct'], 1e-8, 'Scored share')
    outline = [gdal.ApplyGeoTransform(inverse, x, y) for x, y in coordinates(grid_wgs.GetGeometryRef(0))]
    return {
        'pixels': [''.join(line) for line in classes],
        'counts': counts,
        'bounds_in_source_pixels': [start_x, start_y, width, height],
        'outline': [[round(x - start_x, 5), round(y - start_y, 5)] for x, y in outline],
        'pixel_width_ratio': round(math.cos(latitude) * abs(transform[1] / transform[5]), 6),
        'land_pixel_area_km2': area,
    }


def climate(row, lon, lat, project, source_dir, aridity_path):
    raster = gdal.Open(str(aridity_path))
    transform = raster.GetGeoTransform()
    x, y = map(math.floor, gdal.ApplyGeoTransform(gdal.InvGeoTransform(transform), lon, lat))
    actual = float(raster.ReadAsArray(x, y, 1, 1)[0, 0])
    require_close(actual, row['aridity_index'], 1e-9, 'Native aridity raster')

    # Independently verify the ratio at the same pixel in the monthly archives.
    totals = {}
    for variable in ('ppt', 'pet'):
        annual = []
        for year in CLIMATE_YEARS:
            file = source_dir / f'TerraClimate_{variable}_{year}_Morocco_WS.nc'
            netcdf = gdal.Open(f'NETCDF:"{file}":{variable}')
            native = gdal.InvGeoTransform(netcdf.GetGeoTransform())
            col, row_index = map(math.floor, gdal.ApplyGeoTransform(native, lon, lat))
            values = netcdf.ReadAsArray(col, row_index, 1, 1).ravel().astype(float)
            band = netcdf.GetRasterBand(1)
            if len(values) != 12 or np.any(values == band.GetNoDataValue()):
                raise ValueError(f'Climate months missing in {file.name}')
            annual.append(sum(values * (band.GetScale() or 1) + (band.GetOffset() or 0)))
        totals[variable] = sum(annual) / len(annual)
    ratio = totals['ppt'] / totals['pet']
    require_close(ratio, actual, 1e-7, 'Climate index from monthly files')

    west, north = gdal.ApplyGeoTransform(transform, x, y)
    east, south = gdal.ApplyGeoTransform(transform, x + 1, y + 1)
    # Densify the native lat/lon perimeter before projecting it to the analysis grid.
    tile = rectangle(west, south, east, north)
    tile.Segmentize(.005)
    tile.Transform(project)
    return tile, {'native_col': x, 'native_row': y, 'bounds_wgs84': [west, south, east, north],
                  'mean_annual_ppt_mm': totals['ppt'], 'mean_annual_pet_mm': totals['pet'],
                  'ratio_from_netcdf': ratio}


def nearest_water(dataset, center, row, kind):
    layer = dataset.GetLayerByName({'river': 'rivers_all', 'canal': 'canals_all'}[kind])
    distance = row[f'dist_{kind}_km'] * 1000
    x, y = center
    radius = distance + 1  # The published distance bounds the search, with one metre for rounding.
    layer.SetSpatialFilterRect(x - radius, y - radius, x + radius, y + radius)

    point = ogr.CreateGeometryFromWkt(f'POINT ({x} {y})')
    feature = min(layer, key=lambda item: point.Distance(item.GetGeometryRef()))
    line = feature.GetGeometryRef().Clone()
    ends = coordinates(line)
    segments = []
    for (x1, y1), (x2, y2) in zip(ends, ends[1:]):
        dx, dy = x2 - x1, y2 - y1
        if dx or dy:
            frac = min(1, max(0, ((x - x1) * dx + (y - y1) * dy) / (dx*dx + dy*dy)))
            segments.append((x1 + frac * dx, y1 + frac * dy))
    end = min(segments, key=lambda end: math.dist(center, end))
    require_close(math.dist(center, end), distance, 1e-5, f'{kind.title()} distance in metres')
    name = feature.items().get('NAME')
    return line, end, {'kind': kind, 'name': name.strip() if name else None}


def local_geometry(geometry, center):
    return [[round(x - center[0], 3), round(y - center[1], 3)] for x, y in coordinates(geometry)]


def map_geometry(tile, cell, center, water, end):
    left, right, bottom, top = tile.GetEnvelope()
    # Keep the full tile and closest point, with space for the distance and scale labels.
    padding = 1200
    left, right = min(left, end[0]) - padding, max(right, end[0]) + padding
    bottom, top = min(bottom, end[1]) - padding, max(top, end[1]) + padding
    width, height = right - left, top - bottom
    aspect = 1.34
    x_pad = max(0, height * aspect - width) / 2
    y_pad = max(0, width / aspect - height) / 2
    left, right, bottom, top = left - x_pad, right + x_pad, bottom - y_pad, top + y_pad

    window = rectangle(left, bottom, right, top)
    clipped = water.Intersection(window)
    lines = [clipped] if clipped.GetGeometryName() == 'LINESTRING' else list(clipped)
    tile_grids = []
    for axis, low, high in [(0, left, right), (1, bottom, top)]:
        for offset in range(math.ceil(low / 1000) * 1000, math.floor(high / 1000) * 1000 + 1, 1000):
            grid = ogr.Geometry(ogr.wkbLineString)
            if axis == 0:
                grid.AddPoint_2D(offset, bottom)
                grid.AddPoint_2D(offset, top)
            else:
                grid.AddPoint_2D(left, offset)
                grid.AddPoint_2D(right, offset)
            segment = grid.Intersection(tile)
            if segment.GetPointCount() >= 2:
                tile_grids.append(local_geometry(segment, center))
    return {
        'bounds_m': [round(left-center[0], 3), round(bottom-center[1], 3),
                     round(right-center[0], 3), round(top-center[1], 3)],
        'tile': local_geometry(tile.GetGeometryRef(0), center),
        'cell': local_geometry(cell.GetGeometryRef(0), center),
        'grid': tile_grids,
        'water': [local_geometry(line, center) for line in lines if line.GetPointCount() >= 2],
        'nearest_point': [round(end[0]-center[0], 3), round(end[1]-center[1], 3)],
    }


def extract(root, source_row):
    row = {key: source_row[key] for key in FIELDS}
    for key in ('cell_id', 'far5_water', 'far10_water'):
        row[key] = int(row[key])
    for key in ('lon', 'lat', 'land_km2', 'gmia_valid_pct', 'irr_gmia_pct', 'aridity_index',
                'dist_river_km', 'dist_canal_km', 'dist_water_km'):
        row[key] = float(row[key])

    rebuild = root / 'Work/rebuild'
    source_dir = root / 'Data/Option 1 - Irrigation'
    database = ogr.Open(str(rebuild / 'data/morocco_irrigation_1km_clean.gpkg'))
    layer = database.GetLayerByName('grid_1km_clean')
    layer.SetAttributeFilter(f"cell_id = {row['cell_id']}")
    feature = layer.GetNextFeature()
    cell = feature.GetGeometryRef().Clone()
    center = feature['x_laea_m'], feature['y_laea_m']
    laea, wgs = layer.GetSpatialRef(), osr.SpatialReference()
    wgs.ImportFromEPSG(4326)
    for srs in (laea, wgs):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    to_wgs = osr.CoordinateTransformation(laea, wgs)
    to_laea = osr.CoordinateTransformation(wgs, laea)
    lon, lat, _ = to_wgs.TransformPoint(*center)
    cell_wgs = cell.Clone()
    cell_wgs.Transform(to_wgs)
    pixels = irrigation(row, lat, cell_wgs, wgs, source_dir / 'GMIA-NEXT_prob_Morocco_WS_2024_v0.tif',
                        root / 'Data/Boundaries/mar_admin_boundaries.shp.zip')
    tile, climate_data = climate(row, lon, lat, to_laea, source_dir,
                                rebuild / 'qgis/rasters/aridity_index_2000_2024.tif')
    sources = ogr.Open(str(rebuild / 'qgis/final_paper_layers.gpkg'))
    waterways = [nearest_water(sources, center, row, kind) for kind in ('river', 'canal')]
    water, end, water_data = min(waterways, key=lambda item: math.dist(center, item[1]))
    require_close(math.dist(center, end) / 1000, row['dist_water_km'], 1e-8, 'Combined waterway distance')
    return {'row': row, 'irrigation': pixels, 'climate': climate_data, 'waterway': water_data,
            'map': map_geometry(tile, cell, center, water, end)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path, help='Final Paper directory')
    parser.add_argument('--cell', default=EXAMPLE_CELL)
    parser.add_argument('--output', type=Path, default=SITE / 'data/real_cell.json')
    parser.add_argument('--candidates', type=Path, help='Write ranked candidate rows to this CSV')
    args = parser.parse_args()

    gdal.UseExceptions()
    ogr.UseExceptions()
    gdal.SetConfigOption('GDAL_PAM_ENABLED', 'NO')
    root = args.project / 'Work/rebuild/data'
    if args.candidates:
        with args.candidates.open('w', encoding='utf-8', newline='') as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(candidates(root))
    row = next(row for row in csv_rows(root / 'morocco_irrigation_1km_clean.csv')
               if row['cell_id'] == args.cell)
    result = extract(args.project, row)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('row', 'climate', 'waterway')}, indent=2))
    print(result['irrigation']['counts'])


if __name__ == '__main__':
    main()
