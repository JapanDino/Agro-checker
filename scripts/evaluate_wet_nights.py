"""Select a nightly duration estimator on development data and check it against sensor minutes."""
import argparse
from datetime import date
from hashlib import sha256
import json
from math import ceil

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from tune_leaf_wetness import ROSTER, dataset, save_json
from agro_checker import wetness_model as wm
from agro_checker import night_wetness as night

MODES = ('grid', 'station', 'station_extended', 'seamless')


def observations(sites, mode, split):
    names, x, obs, _ = dataset(sites, split, mode)
    model = wm.load_model(mode)
    p = wm.probabilities(model, names, x)
    local = obs.index.tz_localize('UTC').tz_convert('Europe/Paris').tz_localize(None)
    use = (local.hour > 19) | (local.hour <= 7)
    morning = (local.to_numpy(dtype='datetime64[s]') + np.timedelta64(4, 'h')).astype('datetime64[D]').astype(object)
    rows = pd.DataFrame({'site': obs.station.to_numpy(), 'morning': morning,
                         'p': p, 'truth': obs.wet_fraction.to_numpy(),
                         'rule': ((obs.rh >= 90) | (obs.rain >= .2)).to_numpy()}).loc[use].copy()
    zone = night.local_zone('Europe/Paris')
    dates = {}
    for day in rows.morning.unique():
        start, end = night.bounds(day, zone)
        dates[day] = (end-start).total_seconds()/3600
    complete = rows.groupby(['site', 'morning']).p.transform('size') == 12
    return rows[complete & rows.morning.map(dates).eq(12)].copy()


def nightly(rows, settings):
    cols = {method: night.contributions(rows.p, {**settings, 'method':method})
            for method in ('count', 'sum', 'calibrated')}
    return rows.assign(**cols).groupby(['site', 'morning'])[['truth', 'rule', *cols]].sum()


def select(rows, mode):
    fit = rows[rows.morning < date(2022, 1, 1)]
    tune = rows[(rows.morning >= date(2022, 1, 1)) & (rows.morning < date(2022, 7, 1))]
    hold = rows[rows.morning >= date(2022, 7, 1)]
    # Calibrate the fraction of each completed hour measured wet, on 2021 nights only.
    bins = np.minimum((fit.p.to_numpy()*40).astype(int), 39)
    groups = fit.groupby(bins).agg(p=('p','mean'), truth=('truth','mean'), n=('p','size'))
    iso = IsotonicRegression(out_of_bounds='clip').fit(groups.p, groups.truth, sample_weight=groups.n)
    settings = {'threshold': wm.load_model(mode)['threshold'], 'score_knots': iso.X_thresholds_.tolist(),
                'fraction_knots': iso.y_thresholds_.tolist(),
                'model_sha256':sha256((wm.MODEL_DIR/f'{mode}.json').read_bytes()).hexdigest()}
    totals = nightly(tune, settings)
    errors = {method: float((totals[method]-totals.truth).abs().mean())
              for method in ('count', 'sum', 'calibrated')}
    method = min(errors, key=errors.get)
    calibration = nightly(hold, settings)
    resid = np.sort((calibration[method]-calibration.truth).abs().to_numpy())
    rank = min(len(resid), ceil((len(resid)+1)*.90))
    settings.update(method=method, radius_hours=float(resid[rank-1]), selection_mae=errors,
                    fit_hours=len(fit), selection_nights=len(totals), interval_nights=len(resid))
    return settings


def score(rows, settings, mode):
    if settings['model_sha256'] != sha256((wm.MODEL_DIR/f'{mode}.json').read_bytes()).hexdigest():
        raise ValueError('Model changed since duration calibration.')
    totals = nightly(rows, settings)
    def metrics(frame):
        err = frame[settings['method']] - frame.truth
        return {'nights': len(frame), 'mae_h': float(err.abs().mean()), 'bias_h': float(err.mean()),
                'median_abs_h': float(err.abs().median()), 'within_2h': float((err.abs() <= 2).mean()),
                'range_coverage': float((err.abs() <= settings['radius_hours']+1e-12).mean()),
                'count_mae_h': float((frame['count']-frame.truth).abs().mean()),
                'rule_mae_h': float((frame['rule']-frame.truth).abs().mean())}
    by_site = {str(s): metrics(part) for s, part in totals.groupby(level='site')}
    stations = list(by_site.values())
    counts = np.array([s['nights'] for s in stations])
    gains = np.array([s['count_mae_h'] - s['mae_h'] for s in stations])
    # Resample whole stations, preserving all paired nights at a sampled station.
    draws = np.random.default_rng(2026).integers(len(stations), size=(10000, len(stations)))
    boot_gain = (gains * counts)[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return {**metrics(totals), 'by_site': by_site, 'gain_vs_count': {
        'stations_improved': int((gains > 0).sum()), 'stations_tied': int((gains == 0).sum()),
        'stations_worse': int((gains < 0).sum()),
        'paired_station_bootstrap_95_h': np.quantile(boot_gain, [.025, .975]).tolist()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('select', 'test'))
    args = parser.parse_args()
    sites = json.loads(ROSTER.read_bytes())
    selected = args.stage == 'select'
    settings = {} if selected else json.loads(night.CALIBRATION.read_bytes())
    metrics = {}
    for mode in MODES:
        rows = observations(sites, mode, 'validation' if selected else 'test')
        if selected:
            settings[mode] = select(rows, mode)
        else:
            metrics[mode] = score(rows, settings[mode], mode)
    if selected:
        save_json(night.CALIBRATION, settings)
    else:
        save_json(wm.MODEL_DIR/'night-test.json', metrics)
