"""Select and freeze a forecast correction before evaluating on later farm dates."""
import argparse
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import sys

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agro_checker import field_outlook as forecast, next_day_minimum

CHOICE = ROOT/'models/field-outlook-selection.json'
FARM = ROOT/'data/agromon-private/gmail-2026-11-12/weather-daily.json'


def examples(weather, stage):
    rows = next_day_minimum.daily_rows(weather)
    rows.pop(weather['last_date'], None)
    sets = {1: defaultdict(list), 2: defaultdict(list)}
    for issued, run in forecast.archive().items():
        if (issued >= '2026-01-01') != (stage == 'test'):
            continue
        yesterday = (date.fromisoformat(issued)-timedelta(days=1)).isoformat()
        for lead in sets:
            profile = forecast.daily_profile(run, lead)
            if profile is None:
                continue
            target = profile['target']
            actual = rows.get(target)
            prior = rows.get(yesterday)
            if not actual or actual[0] is None or not prior or prior[0] is None:
                continue
            if target <= '2024-12-31':
                split = 'fit'
            elif '2025-01-01' <= issued and target <= '2025-06-30':
                split = 'select'
            elif '2025-07-01' <= issued and target <= '2025-12-31':
                split = 'interval'
            elif '2026-01-01' <= issued and target <= '2026-11-11':
                split = 'test'
            else:
                continue
            sets[lead][split].append((profile, actual[0], prior[0]))
    return sets


def fit(rows, method):
    weights = np.zeros(len(forecast.FEATURE_NAMES))
    residual = np.array([y-p['raw_c'] for p, y, _ in rows])
    offset = 0.
    if method == 'bias':
        offset = float(np.median(residual))
    elif method == 'ridge':
        x = np.array([p['features'] for p, _, _ in rows])
        scaler = StandardScaler().fit(x)
        ridge = Ridge(alpha=20).fit(scaler.transform(x), residual)
        weights = ridge.coef_ / scaler.scale_
        offset = float(ridge.intercept_ - weights @ scaler.mean_)
    return {'method': method, 'weights': weights.tolist(), 'offset': offset}


def errors(rows, model):
    return np.array([forecast.estimate(p, model)-y for p, y, _ in rows])


def calibrate(rows, model):
    absolute = np.sort(np.abs(errors(rows, model)))
    return {**model, 'radius_c': float(absolute[min(len(absolute), ceil(.8*(len(absolute)+1)))-1])}


def select(data):
    quality = {method: float(np.abs(errors(data['select'], fit(data['fit'], method))).mean())
               for method in ('raw', 'bias', 'ridge')}
    choice = min(quality, key=quality.get)
    if quality['raw']-quality[choice] < .05:
        choice = 'raw'
    train = data['fit'] + data['select']
    return {'candidate': calibrate(data['interval'], fit(train, choice)),
            'raw': calibrate(data['interval'], fit(train, 'raw')),
            'selection_mae_c': quality, 'counts': {k:len(v) for k,v in data.items()}}


def metrics(y, pred):
    cold, warn = y < 0, pred < 0
    return {'mae_c': float(np.mean(abs(pred-y))), 'bias_c': float(np.mean(pred-y)),
            'below_zero': int(cold.sum()), 'hits': int((cold & warn).sum()),
            'misses': int((cold & ~warn).sum()), 'false_alerts': int((~cold & warn).sum())}


def interval_for_gain(rows, gains):
    buckets = defaultdict(list)
    for (p, _, _), gain in zip(rows, gains):
        key = date.fromisoformat(p['target']).isocalendar()[:2]
        buckets[key].append(gain)
    total = np.array([sum(v) for v in buckets.values()])
    n = np.array([len(v) for v in buckets.values()])
    idx = np.random.default_rng(2026).integers(len(n), size=(2000,len(n)))
    return np.quantile(total[idx].sum(axis=1)/n[idx].sum(axis=1), [.025,.975]).tolist()


def evaluate(rows, choice):
    y = np.array([val for _,val,_ in rows])
    raw = np.array([p['raw_c'] for p,_,_ in rows])
    corrected = np.array([forecast.estimate(p,choice['candidate']) for p,_,_ in rows])
    raw_stats, corrected_stats = metrics(y,raw), metrics(y,corrected)
    serve = 'candidate' if corrected_stats['mae_c'] < raw_stats['mae_c'] else 'raw'
    selected = choice[serve]
    pred = corrected if serve == 'candidate' else raw
    gain = abs(raw-y) - abs(pred-y)
    spring = np.array([3 <= date.fromisoformat(p['target']).month <= 5 for p,_,_ in rows])
    return {'fit': selected, 'candidate_method': choice['candidate']['method'],
            'days': len(rows), 'first': rows[0][0]['target'], 'last': rows[-1][0]['target'],
            'served': metrics(y,pred), 'raw': raw_stats, 'candidate': corrected_stats,
            'persistence': metrics(y,np.array([v for _,_,v in rows])),
            'spring': {'days': int(spring.sum()), **metrics(y[spring],pred[spring])},
            'gain_c': float(np.mean(gain)), 'gain_interval_c': interval_for_gain(rows,gain),
            'interval_coverage': float(np.mean(abs(pred-y) <= selected['radius_c']))}


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+'\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('select','test'))
    args = parser.parse_args()
    hashes = {p.name: sha256(p.read_bytes()).hexdigest() for p in (forecast.ARCHIVE, FARM)}
    samples = examples(json.loads(FARM.read_bytes()), args.stage)
    if args.stage == 'select':
        write(CHOICE, {'sources': hashes, 'horizons': {k: select(v) for k,v in samples.items()}})
    else:
        frozen = json.loads(CHOICE.read_bytes())
        if frozen['sources'] != hashes:
            raise ValueError('Input sources changed after model selection')
        results = {k: evaluate(v['test'], frozen['horizons'][str(k)]) for k,v in samples.items()}
        write(forecast.MODEL, {'features': forecast.FEATURE_NAMES, 'first_issue': '2026-01-01',
                               'selection_sha256': sha256(CHOICE.read_bytes()).hexdigest(), 'horizons': results})
