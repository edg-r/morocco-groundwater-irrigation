# Build index.html from template.html: images as files in assets/, data inlined.
import re,pathlib
D=pathlib.Path(__file__).parent
h=(D/'template.html').read_text()
h=re.sub(r'__IMG_([a-z0-9_]+)__',lambda m:f'assets/{m.group(1)}.jpg',h)
h=h.replace('__DATA__',(D/'data.json').read_text())
(D/'index.html').write_text(h)
