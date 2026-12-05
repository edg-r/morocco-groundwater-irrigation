"""Build index.html from template.html and the checked-in data."""
import csv
import json
import re
from html import escape
from pathlib import Path

D = Path(__file__).resolve().parent
RESULTS = D / 'data' / 'results'
GRID_CELLS = 408615
# Cells with no TerraClimate aridity value (coastal edge); see the project codebook.
UNMODELLED = 84
SAMPLES = {
    'all': 'Full sample',
    'coverage_ge_1pct': 'Provinces with ≥1% coverage',
}
DISTANCES = {
    'river_or_canal': 'Rivers and canals',
    'river': 'Rivers only',
}
FIT_STATS = [
    ('n', 'Cells (N)', ',.0f'),
    ('province_clusters', 'Province clusters', ',.0f'),
    ('r2', 'R²', '.3f'),
    ('adj_r2', 'Adjusted R²', '.3f'),
    ('aic', 'AIC', ',.2f'),
    ('bic', 'BIC', ',.2f'),
]


def read(name):
    with (RESULTS / f'r_{name}.csv').open(newline='', encoding='utf-8') as source:
        return list(csv.DictReader(source))


def number(value, spec='.2f'):
    return format(float(value), spec).replace('-', '−')


def p_value(value):
    p = float(value)
    # Very small values would need scientific notation; the CSV downloads keep full precision.
    return '&lt; 0.001' if p < 0.0001 else f'{p:.4f}'


WATERWAYS = {
    'river_or_canal': 'distance to nearest mapped river or canal',
    'river': 'distance to nearest mapped river',
}
SAMPLE_CAPTIONS = {
    'all': 'Full sample',
    'coverage_ge_1pct': 'Provinces with at least 1% coverage',
}


def head(label, phone=''):
    extra = f'<span class="phone-label"> · {escape(phone)}</span>' if phone else ''
    return f'<th scope="row" class="rowhead"><span class="rh">{escape(label)}{extra}</span></th>'


def row(label, cells, order, css='', phone=''):
    """With a phone suffix, phones fold the first value column into the row label."""
    values = ''.join(f'<td class="phone-drop">{value}</td>' if phone and i == 0 else f'<td>{value}</td>'
                     for i, value in enumerate(cells))
    return f'<tr class="{css}" data-anim style="--i:{min(order, 8)}">{head(label, phone)}{values}</tr>'


def column_headings(first, labels):
    return ('<tr>' + f'<th scope="col" class="rowhead"><span class="rh">{escape(first)}</span></th>'
            + ''.join(f'<th scope="col">{escape(label)}</th>' for label in labels) + '</tr>')


def group(label, width, rows):
    return (f'<tbody><tr class="result-group"><th scope="rowgroup" colspan="{width}">'
            f'<span>{escape(label)}</span></th></tr>{"".join(rows)}</tbody>')


def table(key, caption, headings, bodies, lead=''):
    lead = f'<p class="result-lead">{lead}</p>' if lead else ''
    return (
        f'<div class="result-table">{lead}<p class="result-caption" id="cap-{key}">{escape(caption)}</p>'
        '<p class="result-scroll-hint" hidden>Scroll sideways for more columns &rarr;</p>'
        f'<div class="result-scroll" role="region" aria-label="Table area: {escape(caption)}">'
        f'<table aria-labelledby="cap-{key}"><thead>{headings}</thead>{bodies}</table></div></div>'
    )


def note(text):
    return f'<p class="result-note small">{text}</p>'


def model_key(record):
    return tuple(record[field] for field in ('sample', 'distance', 'cutoff_km', 'model'))


def slot(value, mark=''):
    """Reserve one fixed-width slot after each number so decimal points line up."""
    return f'{value}<span class="slot">{mark}</span>'


def national_table(key, sample, distance, fits, terms, unmodelled):
    rows = []
    for term, label in [('(Intercept)', 'Intercept'), ('arid', 'Arid'),
                        ('far', 'Far'), ('arid_x_far', 'Arid × Far')]:
        estimates = []
        for fit in fits:
            if term == 'arid_x_far' and fit['model'] == 'M1':
                estimates.append(slot('–'))
                continue
            record = terms[model_key(fit) + (term,)]
            p = float(record['p_cluster'])
            stars = '*' * sum(p < threshold for threshold in (0.05, 0.01, 0.001))
            estimates.append(
                slot(number(record['estimate']), f'<sup>{stars}</sup>')
                + f'<span class="result-se">{slot("(" + number(record["se_cluster"]), ")")}</span>'
            )
        rows.append(row(label, estimates, len(rows), 'result-focal' if term == 'arid_x_far' else ''))
    for i, (stat, label, spec) in enumerate(FIT_STATS):
        rows.append(row(label, [slot(number(fit[stat], spec)) for fit in fits],
                        len(rows), 'result-rule' if i == 0 else ''))
    cutoffs = [fit['cutoff_km'] for fit in fits]
    assert cutoffs == ['5', '5', '10', '10'] and [fit['model'] for fit in fits] == ['M1', 'M2'] * 2
    headings = (
        '<tr><th scope="col" rowspan="2" class="rowhead"><span class="rh">Term</span></th>'
        '<th scope="colgroup" colspan="2" class="colgroup"><span>5 km cutoff</span></th>'
        '<th scope="colgroup" colspan="2" class="colgroup"><span>10 km cutoff</span></th></tr><tr>'
        + ''.join(f'<th scope="col">{slot("M1 additive" if fit["model"] == "M1" else "M2 interaction")}</th>'
                  for fit in fits) + '</tr>'
    )
    caption = f'Mapped irrigated share of land, 2023/24. {SAMPLE_CAPTIONS[sample]}, {WATERWAYS[distance]}.'
    extra = (
        f'{unmodelled} of the {GRID_CELLS:,} grid cells lack a TerraClimate aridity value and drop out of the regression. '
        if sample == 'all' else
        'Coverage is the area-weighted share of a province’s land with a GMIA-NEXT estimate. '
    )
    return table(key, caption, headings, f'<tbody>{"".join(rows)}</tbody>') + note(
        'Outcome: irrigated pixels as a percentage of all land pixels in the cell; cells with no irrigation '
        'estimate enter as zero. M1 has the Arid and Far indicators. M2 adds Arid × Far. Reference group: '
        'less arid cells (index ≥ 0.20) within the cutoff. Arid: index below 0.20, including hyper-arid. '
        'Far: beyond the cutoff. Coefficients in percentage points. In parentheses: standard errors clustered '
        'by province (CR1), allowing residual correlation within provinces; two-tailed t tests, clusters − 1 '
        f'degrees of freedom. {extra}'
        '* p &lt; 0.05, ** p &lt; 0.01, *** p &lt; 0.001.'
    )


def interaction_table(key, sample, tests):
    cutoff_rows, continuous_rows = [], []
    for test in tests:
        distance = DISTANCES[test['distance']]
        continuous = test['term'] == 'ai_x_log'
        featured = model_key(test) == ('all', 'river_or_canal', '5', 'M2')
        label = distance if continuous else f'{distance} · {test["cutoff_km"]} km'
        if featured:
            label += ' (main)'
        interval = f'[{number(test["ci95_low"])}, {number(test["ci95_high"])}]'
        cells = [number(test['estimate'], '+.2f'), number(test['se_cluster']),
                 number(test['t_cluster']), p_value(test['p_cluster']), interval]
        target = continuous_rows if continuous else cutoff_rows
        target.append(row(label, cells, len(cutoff_rows) + len(continuous_rows),
                          'result-focal' if featured else ''))
    headings = column_headings('Specification', ['Estimate', 'Clustered SE', 't', 'p', '95% CI'])
    bodies = (group('Cutoff indicator: Arid × Far, in percentage points', 6, cutoff_rows)
              + group('Continuous: aridity index × ln(distance in km), percentage points per unit of the product',
                      6, continuous_rows))
    caption = f'Interaction tests: mapped irrigated share of land, 2023/24. {SAMPLE_CAPTIONS[sample]}.'
    return table(key, caption, headings, bodies) + note(
        'Rivers and canals: distance to the nearest mapped river or canal. Rivers only: to the nearest mapped '
        'river. A positive cutoff estimate means a smaller near-to-far decline in arid cells (index below 0.20) '
        'than in less arid cells. A negative continuous estimate means the log-distance slope is lower in '
        'wetter cells. Its units differ from the cutoff rows. The main row is the default view on The test. '
        'Standard errors clustered by province; two-tailed.'
    )


def cutoff_table(key, sample, comparisons):
    rows = []
    for fit in comparisons:
        lowest = fit['preferred_by_aic'] == '1'
        label = f'{DISTANCES[fit["distance"]]} · {fit["model"]}'
        cells = [f'{fit["cutoff_km"]} km'] + [
            number(fit[stat], spec) for stat, _, spec in FIT_STATS if stat in ('r2', 'aic', 'bic')
        ] + ['Yes' if lowest else '–']
        rows.append(row(label, cells, len(rows), 'result-preferred' if lowest else '',
                        phone=f'{fit["cutoff_km"]} km'))
    best = {
        distance: sorted({fit['cutoff_km'] for fit in comparisons
                          if fit['distance'] == distance and fit['preferred_by_aic'] == '1'})
        for distance in DISTANCES
    }
    summary = ' '.join(
        f'For {DISTANCES[distance].lower()}, {cutoffs[0]} km fits better by AIC in both models.'
        for distance, cutoffs in best.items() if len(cutoffs) == 1
    )
    headings = column_headings('Specification', ['Cutoff', 'R²', 'AIC', 'BIC']).replace(
        '<th scope="col">Cutoff</th>', '<th scope="col" class="phone-drop">Cutoff</th>').replace(
        '</tr>', '<th scope="col" class="wrap">Lowest AIC within waterway and model pair</th></tr>')
    caption = f'Fit at 5 and 10 km: models of mapped irrigated share of land, 2023/24. {SAMPLE_CAPTIONS[sample]}.'
    return table(key, caption, headings, f'<tbody>{"".join(rows)}</tbody>') + note(
        summary + ' AIC is the Akaike information criterion. BIC is the Bayesian information criterion. '
        'A pair is one waterway definition and model fitted at 5 and 10 km to the same cells. '
        'M1 has the Arid and Far indicators; M2 adds Arid × Far. Far means beyond the cutoff from the nearest '
        'mapped river or canal, or river only. These are in-sample comparisons.'
    )


def land_cover_table(means, terms, fits, all_means):
    case_rows, distance_rows = [], []
    for mean in means:
        label = f'{mean["group"]} · {mean["cutoff_km"]} km'
        fit_key = (mean['cutoff_km'], 'Case minus peer', mean['group'])
        clusters = f'{mean["case_clusters"]} / {mean["peer_clusters"]} / {fits[fit_key]["province_clusters"]}'
        counts = f'{int(mean["n_case"]):,} / {int(mean["n_peer"]):,}'
        case_rows.append(row(label, [number(mean[stat]) for stat in ('mean_case_pct', 'mean_peer_pct', 'delta_pp')]
                             + [counts, clusters, f'<span class="soft">{p_value(mean["p_cluster"])}</span>'],
                             len(case_rows)))
    for fit in (fit for fit in fits.values() if fit['model'] == 'Far minus near'):
        cutoff = fit['cutoff_km']
        term = terms[(cutoff, 'Far minus near', 'all', 'far')]
        distance_rows.append(row(f'Far minus near · {cutoff} km',
                                 ['–', '–', number(term['estimate']), f'{int(float(fit["n"])):,} in all',
                                  f'– / – / {fit["province_clusters"]}',
                                  f'<span class="soft">{p_value(term["p_cluster"])}</span>'],
                                 len(case_rows) + len(distance_rows)))
    # The note below states these directions, so stop the build if the exports ever disagree.
    assert all(float(mean['delta_pp']) > 0 for mean in means)
    assert all(float(mean['delta_pp']) < 0 for mean in all_means if mean['rule'] == 'arid')
    headings = column_headings('Comparison', ['Case mean (%)', 'Peer mean (%)', 'Difference (pp)',
                                              'Cells (case / peer)', 'Clusters (case / peer / all)', 'Clustered p'])
    bodies = (group('Case provinces against peers, cells beyond the cutoff', 7, case_rows)
              + group('A different comparison: far minus near across all hyper-arid cells and provinces',
                      7, distance_rows))
    caption = ('Crop and tree cover, 2023, as a share of each cell. Hyper-arid cells (index < 0.05), '
               'distance to nearest mapped river or canal.')
    return table('land-cover', caption, headings, bodies,
                 'Descriptive comparisons of crop and tree cover. The case groups contain one or two provinces. '
                 'Province-clustered tests have limited inferential value here.') + note(
        'Peers: other provinces’ hyper-arid cells beyond the same cutoff. Means weight each cell equally. '
        'Differences use unrounded means. pp: percentage points. Under the broader arid rule (index below 0.20), '
        'each case mean is lower than its peer mean (Case means CSV). Do not read these p-values as strong '
        'evidence for or against a difference.'
    )


def results_markup():
    fits = read('gmia_fit')
    terms = {model_key(term) + (term['term'],): term for term in read('gmia_terms')}
    tests = read('interaction_tests')
    comparisons = read('cutoff_fit_comparison')
    modelled = {int(fit['n']) for fit in fits if fit['sample'] == 'all'}
    assert modelled == {GRID_CELLS - UNMODELLED}
    templates = []
    for sample in SAMPLES:
        for distance in DISTANCES:
            models = [fit for fit in fits if fit['sample'] == sample and fit['distance'] == distance
                      and fit['model'] in ('M1', 'M2')]
            models.sort(key=lambda fit: (int(fit['cutoff_km']), fit['model']))
            key = f'regression-{sample}-{distance}'
            templates.append((key, national_table(key, sample, distance, models, terms, UNMODELLED)))
        key = f'interactions-{sample}'
        templates.append((key, interaction_table(key, sample, [t for t in tests if t['sample'] == sample])))
        ordered = sorted(
            (fit for fit in comparisons if fit['sample'] == sample),
            key=lambda fit: (list(DISTANCES).index(fit['distance']), fit['model'], int(fit['cutoff_km'])),
        )
        key = f'cutoffs-{sample}'
        templates.append((key, cutoff_table(key, sample, ordered)))

    proxy_keys = ('cutoff_km', 'model', 'group')
    proxy_terms = {tuple(term[key] for key in (*proxy_keys, 'term')): term
                   for term in read('lc_terms') if term['rule'] == 'hyper-arid'}
    proxy_fits = {tuple(fit[key] for key in proxy_keys): fit
                  for fit in read('lc_fit') if fit['rule'] == 'hyper-arid'}
    all_means = read('case_means')
    means = [mean for mean in all_means if mean['rule'] == 'hyper-arid']
    templates.append(('land-cover', land_cover_table(means, proxy_terms, proxy_fits, all_means)))
    return '\n'.join(f'<template id="{name}">{markup}</template>' for name, markup in templates)


def coverage_sensitivity():
    """Restricted-sample interaction results shown beside the main chart."""
    result = {}
    for test in read('interaction_tests'):
        if test['sample'] != 'coverage_ge_1pct' or test['term'] != 'arid_x_far':
            continue
        key = ('canal' if test['distance'] == 'river_or_canal' else 'river') + test['cutoff_km']
        result[key] = {
            'est': number(test['estimate']),
            'ci': f'{number(test["ci95_low"])} to {number(test["ci95_high"])}',
            'p': p_value(test['p_cluster']),
        }
    assert len(result) == 4
    # The sentences under the main chart state these directions and significance calls.
    interactions = {(t['sample'], t['distance'], t['cutoff_km']): (float(t['estimate']), float(t['p_cluster']))
                    for t in read('interaction_tests') if t['term'] == 'arid_x_far'}
    for cutoff in ('5', '10'):
        full, kept = (interactions[(sample, 'river_or_canal', cutoff)] for sample in SAMPLES)
        assert kept[0] < full[0] and full[1] < 0.05 <= kept[1]
        full, kept = (interactions[(sample, 'river', cutoff)] for sample in SAMPLES)
        assert kept[0] > full[0] and (kept[1] < 0.05) == (cutoff == '5')
    return json.dumps(result, ensure_ascii=False)


def options(values):
    return ''.join(f'<option value="{key}">{escape(label)}</option>' for key, label in values.items())


html = (D / 'template.html').read_text(encoding='utf-8')
html = re.sub(r'__IMG_([a-z0-9_]+)__', lambda match: f'assets/{match[1]}.jpg', html)
html = html.replace('__DATA__', (D / 'data.json').read_text(encoding='utf-8'))
html = html.replace('__RESULT_TABLES__', results_markup())
html = html.replace('__COVERAGE__', coverage_sensitivity())
html = html.replace('__RESULT_SAMPLES__', options(SAMPLES))
html = html.replace('__RESULT_DISTANCES__', options(DISTANCES))
(D / 'index.html').write_text(html, encoding='utf-8')
