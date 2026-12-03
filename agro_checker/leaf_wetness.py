"""Estimate a sensor-defined wet hour from concurrent and preceding ERA5 weather."""
from datetime import timedelta
import json

import numpy as np

from . import field_risk
from .pipeline import ROOT


MODEL = ROOT / 'models/leaf-wetness-inrae.json'
FEATURES = ('rh', 'temperature', 'rain', 'prior_rain', 'rh_change',
            'temperature_change', 'solar_cos', 'solar_sin')


def features(temp, rh, rain, prev_temp, prev_rh, prev_rain, utc_hour, longitude):
    # Local mean solar time, independent of the station's civil time zone.
    angle = (utc_hour + longitude / 15) * np.pi / 12
    return np.column_stack(((rh - 80) / 10, temp / 10, np.log1p(10 * rain),
                            np.log1p(10 * prev_rain), (rh - prev_rh) / 10,
                            temp - prev_temp, np.cos(angle), np.sin(angle)))


def classify(matrix, model):
    if tuple(model['features']) != FEATURES:
        raise ValueError('Несовместимая версия признаков влажности листа')
    return matrix @ model['coefficients'] + model['intercept'] >= 0


def daily_estimates(archive, through, days=10):
    model = json.loads(MODEL.read_bytes())
    rules = field_risk.rules()
    rust = next(d for d in rules['diseases'] if d['id'] == 'brown_rust')
    result = []
    for offset in reversed(range(days)):
        day = through - timedelta(days=offset)
        rows = archive.get(day, [])
        prior = archive.get(day - timedelta(days=1), [])
        record = {'date': day.isoformat(), 'model_hours': None, 'baseline_hours': None, 'window': None}
        if len(rows) == 24:
            weather, _ = field_risk._day_hours(None, day, {}, {day: rows})
            record['baseline_hours'] = sum(bool(row[2]) for row in weather)
            episode = field_risk.weather_episode(weather, rust, rules['partial_fraction'])
            if episode and episode[1]:
                record['window'] = [(day + timedelta(days=n)).isoformat() for n in
                                    (rules['inspect_window']['latent_days'], rust['inspect_after_days'])]
        if len(rows) == 24 and len(prior) == 24:
            hour, temp, rh, rain = np.array(rows).T
            past = np.array([prior[-1], *rows[:-1]]).T
            matrix = features(temp, rh, rain, past[1], past[2], past[3], (hour - 3) % 24, 38.0)
            record['model_hours'] = int(classify(matrix, model).sum())
        result.append(record)
    return result
