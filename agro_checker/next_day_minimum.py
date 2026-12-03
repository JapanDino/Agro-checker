"""End-of-day forecast of the next calendar day's minimum air temperature."""
from datetime import date, timedelta
from functools import lru_cache
import json
from math import isfinite

import numpy as np

from .pipeline import ROOT


MODEL = ROOT / 'models/next-day-minimum.json'
CHANNELS = ('Мин. температура, °C', 'Макс. температура, °C', 'Осадки, мм',
            'Ср. относительная влажность воздуха, %', 'Макс. скорость ветра, м/с')


def daily_rows(weather, *, only_dates=None):
    """Map ISO dates to weather values, keeping missing channels unknown."""
    titles = [' '.join(c.split()) for c in weather.get('columns', ())]
    if 'День' not in titles or weather.get('scope') != 'farm_context':
        return {}
    day_index = titles.index('День')
    indexes = [titles.index(channel) if channel in titles else None for channel in CHANNELS]
    rows = {}
    for row in weather.get('rows', ()):
        if day_index >= len(row):
            continue
        key = row[day_index]
        if only_dates is not None and key not in only_dates:
            continue
        if key in rows:  # An ambiguous day cannot be used as an observation.
            rows[key] = (None,) * len(CHANNELS)
            continue
        values = []
        for index in indexes:
            try:
                value = float(row[index]) if index is not None else None
            except (ValueError, TypeError, IndexError):
                value = None
            values.append(value if value is not None and isfinite(value) else None)
        rows[key] = tuple(values)
    return rows


def features(rows, issue_day):
    window = [rows.get((issue_day - timedelta(days=lag)).isoformat()) for lag in range(6, -1, -1)]
    if any(row is None or None in row for row in window):
        return None
    past = np.asarray(window, dtype=float)
    target = issue_day + timedelta(days=1)
    phase = 2 * np.pi * (target.timetuple().tm_yday - 1) / 365.25
    return np.r_[past[-1], past[-3:].mean(axis=0), past.mean(axis=0), np.sin(phase), np.cos(phase)]


@lru_cache(maxsize=1)
def load_model():
    return json.loads(MODEL.read_bytes())


def predict(model, x):
    return float(np.dot(model['weights'], x) + model['intercept'])


def report(weather, issue_day, *, completed_through):
    model = load_model()
    issue = issue_day.isoformat()
    target_day = issue_day + timedelta(days=1)
    target = target_day.isoformat()
    demo = model['demo']
    predicted = observed = None
    source = 'farm' if weather else 'demo'
    status = 'missing_weather'
    if weather:
        needed = {(target_day - timedelta(days=i)).isoformat() for i in range(8)}
        rows = daily_rows(weather, only_dates=needed)
        # The last day of the download may still have been in progress.
        rows.pop(weather.get('last_date'), None)
        fact = rows.get(target)
        if target_day <= completed_through and fact is not None:
            observed = fact[0]
    if issue_day > completed_through:
        status = 'incomplete_day'
    elif issue < model['train_through']:
        status = 'before_training_cutoff'
    elif weather:
        x = features(rows, issue_day)
        if x is not None:
            predicted = predict(model, x)
            status = 'ok'
    elif issue in demo:
        predicted = demo[issue]['predicted_c']
        if target_day <= completed_through:
            observed = demo[issue]['observed_c']
        status = 'ok'
    else:
        status = 'outside_demo'
    return {
        'issue_date': issue, 'target_date': target, 'source': source, 'status': status,
        'predicted_c': None if predicted is None else round(predicted, 2), 'observed_c': observed,
        'absolute_error_c': round(abs(predicted-observed), 2) if predicted is not None and observed is not None else None,
        'demo_first': min(demo), 'demo_last': max(demo),
        'test_first': model['test_first'], 'test_last': model['test_last'], 'quality': model['test']['all'],
    }
