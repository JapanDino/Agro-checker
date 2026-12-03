"""Test the saved wet-hour classifier and replay its effect on archived scouting decisions."""
from hashlib import sha256
import json

import numpy as np
import pandas as pd
from scipy.special import expit
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

import evaluate_bavarian_rust as bavaria
import evaluate_rust_scouting as austria
from agro_checker.leaf_wetness import MODEL, classify, features
from train_leaf_wetness import HOLDOUT, SITES, score, station_data

ROOT = austria.ROOT


def paired_f1_interval(rows):
    # Resample the same consecutive dates at both stations for both methods.
    daily = {}
    for method in ('model', 'baseline'):
        pred, actual = rows[method], rows.wet
        counts = pd.DataFrame({'tp': pred & actual, 'fp': pred & ~actual, 'fn': ~pred & actual,
                               'day': pd.to_datetime(rows.date_j)})
        daily[method] = counts.groupby('day')[['tp', 'fp', 'fn']].sum().asfreq('D', fill_value=0).to_numpy()
    days, block = len(daily['model']), 28
    random = np.random.default_rng(20261203)
    shifts = np.arange(block)
    differences = []
    for _ in range(2000):
        starts = random.integers(days, size=(days + block - 1) // block)
        idx = ((starts[:, None] + shifts) % days).ravel()[:days]
        f1 = {}
        for method, array in daily.items():
            tp, fp, fn = array[idx].sum(axis=0)
            f1[method] = 2 * tp / (2 * tp + fp + fn)
        differences.append(f1['model'] - f1['baseline'])
    return np.quantile(differences, [.025, .975]).tolist()


def sensor_test(model):
    cache = ROOT / 'tmp/leaf-wetness-inrae'
    cache.mkdir(parents=True, exist_ok=True)
    frames = []
    for site in SITES:
        if site[0] not in HOLDOUT:
            continue
        matrix, truth, source = station_data(cache, site)
        assert source == next(s for s in model['sources'] if s['station'] == site[0])
        probabilities = expit(matrix @ model['coefficients'] + model['intercept'])
        frames.append(truth.assign(model=classify(matrix, model), probability=probabilities))
    rows = pd.concat(frames)
    results = score(rows)
    assert results == model['test']
    for name in ('model', 'baseline'):
        s = results[name]
        s['accuracy'] = (s['tp'] + s['tn']) / len(rows)
        s['specificity'] = s['tn'] / (s['tn'] + s['fp'])
    results.update(roc_auc=float(roc_auc_score(rows.wet, rows.probability)),
                   average_precision=float(average_precision_score(rows.wet, rows.probability)),
                   brier_score=float(brier_score_loss(rows.wet, rows.probability)),
                   paired_f1_difference_ci95=paired_f1_interval(rows),
                   by_station={str(k): score(v) for k, v in rows.groupby('station_id')},
                   march_june=score(rows[rows.date_j.str[5:7].between('03', '06')]))
    assert results['by_station'] == model['by_station'] and results['march_june'] == model['march_june']
    return results


def model_signals(model, raw, rounds, timezone_local=austria.VIENNA):
    hourly = raw['hourly']
    utc = pd.DatetimeIndex(pd.to_datetime(hourly['time'], utc=True))
    if len(utc) < 2 or not (np.diff(utc.to_numpy(dtype='datetime64[s]')) == np.timedelta64(1, 'h')).all():
        raise ValueError('Missing or unordered ERA5 hour')
    temp, rh, rain = (np.asarray(hourly[k], dtype=float) for k in austria.VARS)
    valid = (np.isfinite(temp) & np.isfinite(rh) & np.isfinite(rain) &
             (temp >= -70) & (temp <= 60) & (rh >= 0) & (rh <= 100) & (rain >= 0) & (rain <= 500))
    idx = np.flatnonzero(valid[1:] & valid[:-1]) + 1
    matrix = features(temp[idx], rh[idx], rain[idx], temp[idx - 1], rh[idx - 1], rain[idx - 1],
                      utc[idx].hour, raw['longitude'])
    wet = classify(matrix, model)
    stamps = {hourly['time'][i]: bool(flag) for i, flag in zip(idx, wet, strict=True)}
    return austria.signals(raw, rounds, timezone_local, wet_by_stamp=stamps)


def field_tests(model, *, estimate=model_signals):
    def ml(raw, rounds, timezone_local=austria.VIENNA):
        return estimate(model, raw, rounds, timezone_local)
    data = json.loads(bavaria.SURVEYS.read_bytes())
    out = ROOT / 'outputs/grid-final'
    prior_de = json.loads((out / 'rust-bavaria/results.json').read_bytes())
    prior_at = json.loads((out / 'rust-scouting/results.json').read_bytes())
    sources_de, sources_at = [], []
    cache_at, cache_de = ROOT / 'tmp/rust-monitoring', ROOT / 'tmp/rust-bavaria'
    cache_at.mkdir(parents=True, exist_ok=True)
    cache_de.mkdir(parents=True, exist_ok=True)
    at_rows = [r for year in range(2021, 2027) for r in austria.season(year, cache_at, sources_at, ml)]
    at = austria.evaluate(at_rows)
    assert at['missing_signal'] == prior_at['missing_signal'] == 0
    assert at['eligible_site_seasons_ever_positive'] == prior_at['eligible_site_seasons_ever_positive']
    for key in ('visits', 'calendar_found'):
        assert at['primary'][key] == prior_at['primary'][key]
    de_rows = bavaria.observations(data, cache_de, sources_de, ml)
    values = {(r['site'], r['week']): r for r in de_rows}
    reference = prior_de['consecutive_weeks']
    sites, weeks = reference['sites'], reference['weeks']
    de = bavaria.evaluate_panel('ml', weeks, sites, values)
    assert de['sites'] == sites and de['observations'] == reference['observations']
    for key in ('weekly_budget', 'calendar_found'):
        assert de['weekly'][key] == reference['weekly'][key]
    east = bavaria.neighbor_cell_check(data, cache_de, sources_de, weeks, sites, values, ml)
    assert sources_de == prior_de['weather'] and sources_at == prior_at['sources']
    assert prior_de['source_sha256'] == sha256(bavaria.SURVEYS.read_bytes()).hexdigest()
    assert prior_at['rules_sha256'] == prior_de['rule_sha256'] == sha256(austria.field_risk.RULES_PATH.read_bytes()).hexdigest()
    return {'austria': {'calendar_and_rule': prior_at['primary'], 'ml': at['primary'],
                        'by_year': at['by_season'], 'eligible_site_seasons_ever_positive': at['eligible_site_seasons_ever_positive'],
                        'ml_orders': at['calendar_sensitivity'], 'ml_with_revisits': at['with_revisits']},
            'bavaria': {'weeks': len(weeks), 'sites': len(sites), 'ever_positive': de['ever_positive_sites'],
                        'calendar_and_rule': reference['weekly'], 'ml': de['weekly'],
                        'eastern_cell_ml': east, 'eastern_cell_rule': prior_de['ettleben_eastern_cell_weekly_sensitivity']}}


if __name__ == '__main__':
    model = json.loads(MODEL.read_bytes())
    results = {'model_sha256': sha256(MODEL.read_bytes()).hexdigest(), 'train_hours': model['train_hours'],
               'sensor_test': sensor_test(model), 'scouting': field_tests(model)}
    path = ROOT / 'outputs/grid-final/leaf-wetness-quality.json'
    path.write_text(json.dumps(results, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
    print(path)
