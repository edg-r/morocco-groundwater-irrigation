"""Build index.html from template.html and the checked-in data."""
import csv
import re
from html import escape
from pathlib import Path

D = Path(__file__).resolve().parent
RESULTS = D / 'data' / 'results'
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
    return f'{p:.2e}' if 0 < p < 0.0001 else f'{p:.4f}'


def row(label, cells, order, css=''):
    values = ''.join(f'<td>{value}</td>' for value in cells)
    return f'<tr class="{css}" data-anim style="--i:{min(order, 8)}"><th scope="row">{escape(label)}</th>{values}</tr>'


def table(caption, headers, rows):
    headings = ''.join(f'<th scope="col">{escape(label)}</th>' for label in headers)
    return (
        f'<div class="result-scroll" role="region" aria-label="{escape(caption)}" tabindex="0">'
        f'<table><caption>{escape(caption)}</caption><thead><tr>{headings}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
    )


def note(text):
    return f'<p class="result-note small">{text}</p>'


def model_key(record):
    return tuple(record[field] for field in ('sample', 'distance', 'cutoff_km', 'model'))


def national_table(fits, terms):
    rows = []
    for term, label in [('(Intercept)', 'Intercept'), ('arid', 'Arid'),
                        ('far', 'Far'), ('arid_x_far', 'Arid × Far')]:
        estimates = []
        for fit in fits:
            if term == 'arid_x_far' and fit['model'] == 'M1':
                estimates.append('—')
                continue
            record = terms[model_key(fit) + (term,)]
            p = float(record['p_cluster'])
            stars = '*' * sum(p < threshold for threshold in (0.05, 0.01, 0.001))
            estimates.append(
                f'{number(record["estimate"])}<sup>{stars}</sup>'
                f'<span class="result-se">({number(record["se_cluster"])})</span>'
            )
        rows.append(row(label, estimates, len(rows)))
    for i, (key, label, spec) in enumerate(FIT_STATS):
        rows.append(row(label, [number(fit[key], spec) for fit in fits],
                        len(rows), 'result-rule' if i == 0 else ''))
    columns = [f'{fit["model"]} · {fit["cutoff_km"]} km' for fit in fits]
    return table('National ordinary least squares', ['Term', *columns], rows) + note(
        'The outcome is mapped irrigated pixels as a percentage of all land pixels in the cell in 2023/24. '
        'A cell with no irrigation estimate has zero mapped irrigation in the model. '
        'Coefficients are in percentage points. '
        'Arid means an aridity index below 0.20. Far means beyond the stated cutoff. '
        'M2 adds the interaction. Clustered standard errors by province in parentheses (CR1 correction). '
        '* p &lt; 0.05, ** p &lt; 0.01, *** p &lt; 0.001.'
    )


def interaction_table(tests):
    rows = []
    for test in tests:
        distance = DISTANCES[test['distance']]
        continuous = test['term'] == 'ai_x_log'
        model = 'Continuous' if continuous else f'{test["cutoff_km"]} km'
        preferred = model_key(test) == ('all', 'river_or_canal', '5', 'M2')
        label = f'{distance} · {model}' + (' (preferred)' if preferred else '')
        interval = f'[{number(test["ci95_low"])}, {number(test["ci95_high"])}]'
        cells = [number(test['estimate'], '+.2f'), number(test['se_cluster']),
                 number(test['t_cluster']), p_value(test['p_cluster']), interval]
        rows.append(row(label, cells, len(rows), 'result-preferred' if preferred else ''))
    return table('Two-tailed tests of the interaction term',
                 ['Specification', 'Estimate', 'Clustered SE', 't', 'p', '95% CI'], rows) + note(
        'Cutoff models test Arid × Far. Continuous models test aridity index × natural log of distance in km. '
        'The preferred specification uses the full sample and the river-or-canal cutoff featured in The test.'
    )


def cutoff_table(comparisons):
    rows = []
    for fit in comparisons:
        preferred = fit['preferred_by_aic'] == '1'
        label = f'{DISTANCES[fit["distance"]]} · {fit["model"]}'
        cells = [f'{fit["cutoff_km"]} km'] + [
            number(fit[key], spec) for key, _, spec in FIT_STATS if key in ('r2', 'aic', 'bic')
        ] + ['Preferred' if preferred else '—']
        rows.append(row(label, cells, len(rows), 'result-preferred' if preferred else ''))
    preferred_cutoffs = {
        distance: sorted({fit['cutoff_km'] for fit in comparisons
                          if fit['distance'] == distance and fit['preferred_by_aic'] == '1'})
        for distance in DISTANCES
    }
    summary = ' '.join(
        f'For {DISTANCES[distance].lower()}, {cutoffs[0]} km fits better by AIC in both models.'
        for distance, cutoffs in preferred_cutoffs.items() if len(cutoffs) == 1
    )
    return table('Fit at each cutoff within the selected sample',
                 ['Specification', 'Cutoff', 'R²', 'AIC', 'BIC', 'By AIC'], rows) + note(
        summary + ' AIC is the Akaike information criterion. BIC is the Bayesian information criterion.'
    )


def land_cover_table(means, terms, fits):
    rows = []
    for mean in means:
        label = f'{mean["group"]} · {mean["cutoff_km"]} km'
        key = (mean['cutoff_km'], 'Case minus peer', mean['group'])
        clusters = f'{mean["case_clusters"]} / {mean["peer_clusters"]} / {fits[key]["province_clusters"]}'
        rows.append(row(label, [number(mean[key]) for key in ('mean_case_pct', 'mean_peer_pct', 'delta_pp')]
                        + [p_value(mean['p_cluster']), clusters], len(rows)))
    distance_fits = [fit for fit in fits.values() if fit['model'] == 'Far minus near']
    for i, fit in enumerate(distance_fits):
        cutoff = fit['cutoff_km']
        term = terms[(cutoff, 'Far minus near', 'all', 'far')]
        rows.append(row(f'Far minus near · {cutoff} km',
                        ['—', '—', number(term['estimate']), p_value(term['p_cluster']),
                         f'— / — / {fit["province_clusters"]}'],
                        len(rows), 'result-rule' if i == 0 else ''))
    case_range = sorted({int(mean['case_clusters']) for mean in means})
    cluster_counts = [int(fit['province_clusters']) for fit in fits.values()]
    return table('Land-cover proxy in hyper-arid cells',
                 ['Comparison', 'Case mean (%)', 'Peer mean (%)', 'Difference (pp)',
                  'Clustered p', 'Clusters (case / peer / total)'], rows) + note(
        'The proxy is the cell share classified as crops or trees in 2023. The case comparisons use cells '
        'beyond each river-or-canal cutoff. Far-minus-near rows compare all eligible far and near cells. '
        f'With only {min(case_range)}–{max(case_range)} case provinces and '
        f'{min(cluster_counts)}–{max(cluster_counts)} total province clusters across these tests, '
        'clustered inference is weak. Treat the p-values as descriptive.'
    )


def results_markup():
    fits = read('gmia_fit')
    terms = {model_key(term) + (term['term'],): term for term in read('gmia_terms')}
    tests = read('interaction_tests')
    comparisons = read('cutoff_fit_comparison')
    templates = []
    for sample in SAMPLES:
        for distance in DISTANCES:
            models = [fit for fit in fits if fit['sample'] == sample and fit['distance'] == distance
                      and fit['model'] in ('M1', 'M2')]
            models.sort(key=lambda fit: (int(fit['cutoff_km']), fit['model']))
            templates.append((f'regression-{sample}-{distance}', national_table(models, terms)))
        templates.append((f'interactions-{sample}', interaction_table(
            [test for test in tests if test['sample'] == sample]
        )))
        ordered = sorted(
            (fit for fit in comparisons if fit['sample'] == sample),
            key=lambda fit: (list(DISTANCES).index(fit['distance']), fit['model'], int(fit['cutoff_km'])),
        )
        templates.append((f'cutoffs-{sample}', cutoff_table(ordered)))

    proxy_keys = ('cutoff_km', 'model', 'group')
    proxy_terms = {tuple(term[key] for key in (*proxy_keys, 'term')): term
                   for term in read('lc_terms') if term['rule'] == 'hyper-arid'}
    proxy_fits = {tuple(fit[key] for key in proxy_keys): fit
                  for fit in read('lc_fit') if fit['rule'] == 'hyper-arid'}
    means = [mean for mean in read('case_means') if mean['rule'] == 'hyper-arid']
    templates.append(('land-cover', land_cover_table(means, proxy_terms, proxy_fits)))
    return '\n'.join(f'<template id="{name}">{markup}</template>' for name, markup in templates)


def options(values):
    return ''.join(f'<option value="{key}">{escape(label)}</option>' for key, label in values.items())


html = (D / 'template.html').read_text(encoding='utf-8')
html = re.sub(r'__IMG_([a-z0-9_]+)__', lambda match: f'assets/{match[1]}.jpg', html)
html = html.replace('__DATA__', (D / 'data.json').read_text(encoding='utf-8'))
html = html.replace('__RESULT_TABLES__', results_markup())
html = html.replace('__RESULT_SAMPLES__', options(SAMPLES))
html = html.replace('__RESULT_DISTANCES__', options(DISTANCES))
(D / 'index.html').write_text(html, encoding='utf-8')
