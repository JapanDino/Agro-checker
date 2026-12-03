"""Fit and evaluate the farm Tmin model and export its portable April demo."""
import argparse
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agro_checker import next_day_minimum as forecast


TRAIN_THROUGH = date(2024, 12, 31)
DEMO_FIRST_ISSUE = date(2025, 4, 1)


def metrics(actual, predicted):
    cold = actual < 0
    alert = predicted < 0
    return {'days': len(actual), 'mae_c': float(np.abs(actual-predicted).mean()),
            'below_zero_days': int(cold.sum()), 'detected_below_zero': int((cold & alert).sum()),
            'missed_below_zero': int((cold & ~alert).sum()), 'false_alerts': int((~cold & alert).sum())}


def fit(source):
    raw = source.read_bytes()
    weather = json.loads(raw)
    rows = forecast.daily_rows(weather)
    dates = sorted(date.fromisoformat(d) for d in rows)
    if dates[-1].isoformat() != weather['last_date']:
        raise ValueError('Unexpected final day of weather export')
    # Work on target dates. The last date may only contain part of the day.
    x, truth, persistence, target_dates = [], [], [], []
    for target in dates[:-1]:
        issue = target - timedelta(days=1)
        vector = forecast.features(rows, issue)
        observed = rows[target.isoformat()][0]
        if vector is None or observed is None:
            continue
        x.append(vector)
        target_dates.append(target)
        truth.append(observed)
        persistence.append(rows[issue.isoformat()][0])
    x, truth = np.asarray(x), np.asarray(truth)
    train = np.array([d <= TRAIN_THROUGH for d in target_dates])
    pipeline = make_pipeline(StandardScaler(), Ridge(alpha=1))
    pipeline.fit(x[train], truth[train])
    scaler = pipeline.named_steps['standardscaler']
    regression = pipeline.named_steps['ridge']
    weights = regression.coef_ / scaler.scale_
    result = {'model': 'Ridge', 'alpha': 1, 'input_channels': forecast.CHANNELS,
              'weights': weights.tolist(), 'intercept': float(regression.intercept_ - weights @ scaler.mean_),
              'export_sha256': sha256(raw).hexdigest(), 'train_days': int(train.sum()),
              'train_through': TRAIN_THROUGH.isoformat(), 'last_export_date_excluded': weather['last_date']}
    test_dates = [d for d, is_train in zip(target_dates, train) if not is_train]
    result.update(test_first=test_dates[0].isoformat(), test_last=test_dates[-1].isoformat())
    y = truth[~train]
    p = np.array([forecast.predict(result, vector) for vector in x[~train]])
    np.testing.assert_allclose(p, pipeline.predict(x[~train]), rtol=0, atol=1e-10)
    months = np.array([d.month for d in target_dates])
    estimates = {'ridge': p, 'previous_day': np.asarray(persistence)[~train],
                 'training_month_mean': np.array([truth[train & (months == d.month)].mean() for d in test_dates])}
    groups = {'all': np.ones(len(y), dtype=bool), 'spring_march_to_may': np.isin(months[~train], [3, 4, 5])}
    for year in sorted({d.year for d in test_dates}):
        groups[str(year)] = np.array([d.year == year for d in test_dates])
    result['test'] = {name: {est: metrics(y[mask], values[mask]) for est, values in estimates.items()}
                      for name, mask in groups.items()}
    demo = {}
    for target, predicted, observed in zip(test_dates, p, y):
        issue = target - timedelta(days=1)
        if DEMO_FIRST_ISSUE <= issue < DEMO_FIRST_ISSUE + timedelta(days=7):
            demo[issue.isoformat()] = {'predicted_c': float(predicted), 'observed_c': float(observed),
                                       'previous_day_c': rows[issue.isoformat()][0]}
    if len(demo) != 7:
        raise ValueError('Public demo week is incomplete')
    result['demo'] = demo
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT/'data/agromon-private/gmail-2026-11-12/weather-daily.json')
    parser.add_argument('--output', type=Path, default=forecast.MODEL)
    args = parser.parse_args()
    artifact = fit(args.source)
    args.output.write_text(json.dumps(artifact, indent=2, ensure_ascii=False, allow_nan=False) + '\n',
                           encoding='utf-8', newline='\n')
