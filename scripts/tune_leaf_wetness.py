"""Build the GRID wet-hour models with geographic and temporal holdouts."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from agro_checker import wetness_model as wm
from agro_checker.leaf_wetness import MODEL as OLD_MODEL, classify, features
CACHE = ROOT / 'tmp/leaf-wetness-inrae'
WORK = ROOT / 'tmp/wetness-v2'
ROSTER = ROOT / 'config/wetness_stations_v2.json'
YEARS = {'train': (2015, 2020), 'validation': (2021, 2022), 'test': (2023, 2025), 'legacy': (2022, 2025)}
WEATHER = 'https://archive-api.open-meteo.com/v1/archive'
VARIABLES = ('temperature_2m', 'relative_humidity_2m', 'precipitation')
EXTRAS = ('shortwave_radiation', 'wind_speed_10m', 'soil_temperature_0_to_7cm', 'soil_moisture_0_to_7cm')


def download(path, url):
    if path.is_file():
        return
    for attempt in range(5):
        try:
            with urlopen(url, timeout=120) as response:
                payload = response.read()
            if path.suffix == '.json':
                json.loads(payload)
            elif not payload.startswith(b'station_id\t'):
                raise ValueError(f'Unexpected station file {path.name}')
            tmp = path.with_suffix('.part')
            tmp.write_bytes(payload)
            tmp.replace(path)
            return
        except (URLError, TimeoutError, OSError) as exc:
            if attempt == 4 or isinstance(exc, HTTPError) and exc.code in (400, 403, 404):
                raise
            sleep(min(45, 3 * 2**attempt))


def weather_path(site, mode='grid'):
    if mode == 'seamless':
        return WORK / f"seamless-{site['id']}-{site['split']}.json"
    if site['split'] in ('train', 'legacy'):
        existing = CACHE / f"era5-{site['id']}.json"
        if existing.exists():
            return existing
    return WORK / f"era5-{site['id']}-{site['split']}.json"


def fetch(sites, mode='grid'):
    CACHE.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    def station(site):
        download(CACHE / f"{site['file']}.tab",
                 f"https://entrepot.recherche.data.gouv.fr/api/access/datafile/{site['file']}")
    def weather(site):
        first, last = YEARS[site['split']]
        query = {'latitude': site['latitude'], 'longitude': site['longitude'],
                 'start_date': date(first, 1, 1) - timedelta(days=2),
                 'end_date': date(last + 1, 1, 1), 'models': 'era5', 'hourly': ','.join(VARIABLES),
                 'timezone': 'UTC', 'elevation': 'nan'}
        if mode == 'seamless':
            query.update(models='era5_seamless', hourly=','.join(VARIABLES + EXTRAS), wind_speed_unit='ms')
        download(weather_path(site, mode), WEATHER + '?' + urlencode(query))
    # Each outlet has its own bounded queue, and a cached station file is never requested twice.
    with ThreadPoolExecutor(max_workers=4) as stations, ThreadPoolExecutor(max_workers=2) as grids:
        jobs = [stations.submit(station, s) for s in sites] + [grids.submit(weather, s) for s in sites]
        for job in jobs:
            job.result()


def station_frame(site, mode):
    first, last = YEARS[site['split']]
    path = CACHE / f"{site['file']}.tab"
    frame = pd.read_csv(path, sep='\t', usecols=lambda c: c in {'station_id', 'date_j', 'heure', 'h', 't', 'u', 'rr', 'rg', 'vt'})
    if 'h' not in frame:
        return None
    if set(frame.station_id) != {site['id']} or not frame.heure.between(1, 24).all():
        raise ValueError(f"Unexpected source for {site['id']}")
    frame = frame[frame.date_j.between(f'{first}-01-01', f'{last}-12-31')].copy()
    if frame.empty:
        return None
    frame.index = pd.to_datetime(frame.date_j) + pd.to_timedelta(frame.heure, unit='h')
    if not frame.index.is_unique:
        raise ValueError('Duplicate station hour')
    hours = pd.date_range(f'{first}-01-01 01:00', f'{last + 1}-01-01 00:00', freq='h')
    truth = frame.h.reindex(hours)
    if mode in ('station', 'station_extended'):
        weather = frame.reindex(index=hours, columns=['t', 'u', 'rr'])
        if mode == 'station_extended':
            optional = frame.reindex(index=hours, columns=['rg', 'vt'])
            weather = weather.assign(radiation=optional.rg * (10000 / 3600), wind=optional.vt / 3.6)
    else:
        raw = json.loads(weather_path(site, mode).read_bytes())
        if raw['utc_offset_seconds'] or any(raw['hourly_units'][k] != v for k, v in zip(VARIABLES, ['°C', '%', 'mm'])):
            raise ValueError('ERA5 units or timezone changed')
        if abs(raw['latitude'] - site['latitude']) > .26 or abs(raw['longitude'] - site['longitude']) > .26:
            raise ValueError('Unexpected weather cell')
        weather = pd.DataFrame(raw['hourly'])
        weather.index = pd.to_datetime(weather.pop('time'))
        if not weather.index.is_unique or not hours.isin(weather.index).all():
            raise ValueError('Incomplete weather archive')
        if mode == 'grid':
            prior = weather[list(VARIABLES)].reindex(hours - np.timedelta64(1, 'h')).to_numpy(dtype=float).T
        weather = weather.loc[hours, list(VARIABLES + EXTRAS if mode == 'seamless' else VARIABLES)]
    t, rh, rain = weather.iloc[:, :3].to_numpy(dtype=float).T
    extra = weather.iloc[:, 3:].to_numpy(dtype=float).T if weather.shape[1] > 3 else None
    if mode == 'seamless' and [raw['hourly_units'][k] for k in EXTRAS] != ['W/m²', 'm/s', '°C', 'm³/m³']:
        raise ValueError('ERA5-Seamless units changed')
    names, x, usable = wm.weather_features(hours.to_numpy(), t, rh, rain, site['latitude'], site['longitude'], extra)
    keep = truth.between(0, 1).to_numpy() & usable
    if not keep.any():
        return None
    sample_day = (hours.to_numpy(dtype='datetime64[s]') - np.timedelta64(1, 'h')).astype('datetime64[D]')
    info = pd.DataFrame({'date_j': sample_day, 'station': site['id'],
                         'wet': (truth >= .5).to_numpy(), 'wet_fraction': truth.to_numpy(),
                         'rh': rh, 'rain': rain}, index=hours)
    if mode == 'grid':
        old_features = features(t, rh, rain, *prior, hours.hour, raw['longitude'])
        info['old'] = np.where(np.isfinite(old_features).all(axis=1),
                               classify(old_features, json.loads(OLD_MODEL.read_bytes())), np.nan)
    return names, x[keep], info.loc[keep]


def dataset(sites, split, mode):
    matrices, batches, counts = [], [], {}
    names = None
    for s in sites:
        if s['split'] != split:
            continue
        data = station_frame(s, mode)
        counts[str(s['id'])] = 0 if data is None else len(data[1])
        if data is not None:
            names, x, rows = data
            matrices.append(x)
            batches.append(rows)
    if not batches:
        raise ValueError(f'No eligible {mode} observations in {split}')
    return names, np.concatenate(matrices), pd.concat(batches), counts


def f1(y, pred):
    return 2 * np.count_nonzero(y & pred) / max(1, int(y.sum()) + int(pred.sum()))


def threshold_selection(y, p):
    thresholds = np.round(np.arange(.12, .82, .01), 2)
    return max(((f1(y, p >= t), float(t)) for t in thresholds), key=lambda pair: pair[0])


def compact_model(native, names, threshold, mode):
    path = WORK / f'{mode}-native.json'
    native.save_model(str(path), format='json')
    data = json.loads(path.read_bytes())
    scale, bias = data['scale_and_bias']
    trees = []
    for tree in data['oblivious_trees']:
        if any(s['split_type'] != 'FloatFeature' for s in tree['splits']):
            raise ValueError('Unexpected nonnumeric split')
        splits = [[s['float_feature_index'], s['border']] for s in tree['splits']]
        trees.append({'splits': splits, 'values': tree['leaf_values']})
    return {'version': 2, 'source': mode, 'features': names, 'threshold': threshold,
            'scale': scale, 'bias': bias[0], 'trees': trees}


def save_json(path, value, *, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.part')
    tmp.write_text(json.dumps(value, indent=None if compact else 2, ensure_ascii=False,
                              separators=(',', ':') if compact else None, allow_nan=False) + '\n', encoding='utf-8')
    tmp.replace(path)


def select(sites, mode):
    names, train, tr, tr_counts = dataset(sites, 'train', mode)
    valnames, valid, va, va_counts = dataset(sites, 'validation', mode)
    assert names == valnames
    truth = va.wet.to_numpy()
    best, picked, checks = -1, None, []
    for depth in (4, 6, 8):
        model = CatBoostClassifier(iterations=600, depth=depth, learning_rate=.065, thread_count=8,
                                   verbose=False, random_seed=20261203, allow_writing_files=False)
        model.fit(train, tr.wet)
        for trees in (180, 350, 600):
            p = model.predict_proba(valid, ntree_end=trees, thread_count=8)[:, 1]
            metric, threshold = threshold_selection(truth, p)
            trial = {'depth': depth, 'trees': trees, 'threshold': threshold, 'f1': metric}
            checks.append(trial)
            if metric > best:
                best, picked = metric, dict(trial)
                reduced = model.copy()
                reduced.shrink(trees)
                export = compact_model(reduced, names, threshold, mode)
                np.testing.assert_allclose(wm.probabilities(export, names, valid), p, atol=2e-7, rtol=1e-6)
        print(mode, 'depth', depth, 'validation best', picked, flush=True)
    rh = va.rh.to_numpy()
    rain = va.rain.to_numpy()
    rule_f1, rule_rh = max(((f1(truth, (rh >= c) | (rain >= .2)), c) for c in range(75, 100)),
                           key=lambda pair: pair[0])
    # export here is the latest improvement across the entire search.
    model_path = wm.MODEL_DIR / f'{mode}.json'
    save_json(model_path, export, compact=True)
    meta = {'model_sha256': sha256(model_path.read_bytes()).hexdigest(), 'selected': picked,
            'train_counts': tr_counts, 'validation_counts': va_counts, 'validation_grid': checks,
            'rule_rh_threshold': rule_rh, 'rule_validation_f1': rule_f1,
            'roster_sha256': sha256(ROSTER.read_bytes()).hexdigest()}
    save_json(wm.MODEL_DIR / f'{mode}-selection.json', meta)


def metrics(rows, pred):
    y = rows.wet.to_numpy()
    tp, fp, fn = (int(np.sum(a)) for a in (pred & y, pred & ~y, ~pred & y))
    daily = rows[['station', 'date_j', 'wet']].assign(pred=pred).groupby(['station', 'date_j'])
    sums = daily[['wet', 'pred']].sum()[daily.size() == 24]
    return {'hours': len(y), 'wet_hours': int(y.sum()), 'tp': tp, 'fp': fp, 'fn': fn,
            'tn': len(y)-tp-fp-fn, 'precision': tp / max(tp+fp, 1), 'recall': tp / max(tp+fn, 1),
            'f1': f1(y, pred), 'complete_days': len(sums),
            'daily_mae': float((sums.wet - sums.pred).abs().mean()) if len(sums) else None}


def final_test(sites):
    reports = {}
    for mode in ('grid', 'station', 'station_extended', 'seamless'):
        meta = json.loads((wm.MODEL_DIR / f'{mode}-selection.json').read_bytes())
        raw_model = (wm.MODEL_DIR / f'{mode}.json').read_bytes()
        assert sha256(raw_model).hexdigest() == meta['model_sha256']
        assert sha256(ROSTER.read_bytes()).hexdigest() == meta['roster_sha256']
        model = json.loads(raw_model)
        names, x, rows, counts = dataset(sites, 'test', mode)
        pred = wm.probabilities(model, names, x) >= model['threshold']
        simple = (rows.rh >= 90) | (rows.rain >= .2)
        calibrated = (rows.rh >= meta['rule_rh_threshold']) | (rows.rain >= .2)
        report = {'model_sha256': meta['model_sha256'], 'test_counts': counts, 'model': metrics(rows, pred),
                  'rule': metrics(rows, simple.to_numpy()), 'tuned_rule': metrics(rows, calibrated.to_numpy()),
                  'by_site': {}, 'by_year': {}}
        for by, key in [(rows.station, 'by_site'), (pd.DatetimeIndex(rows.date_j).year, 'by_year')]:
            for value in np.unique(by):
                mask = np.asarray(by == value)
                report[key][str(value)] = {'model': metrics(rows[mask], pred[mask]),
                                           'rule': metrics(rows[mask], simple.to_numpy()[mask])}
        if mode == 'grid':
            valid_old = rows.old.notna().to_numpy()
            report['old_logistic'] = metrics(rows[valid_old], rows.old[valid_old].to_numpy(dtype=bool))
            report['matched_new'] = metrics(rows[valid_old], pred[valid_old])
        if mode in ('station', 'grid'):
            basic = pd.Series(pred, index=pd.MultiIndex.from_arrays([rows.station, rows.index]))
            if mode == 'station':
                basic_station = basic
            else:
                basic_grid = basic
        else:
            basic = basic_station if mode == 'station_extended' else basic_grid
            paired = basic.reindex(pd.MultiIndex.from_arrays([rows.station, rows.index]))
            common = paired.notna().to_numpy()
            report['basic_same_hours'] = metrics(rows[common], paired[common].to_numpy(dtype=bool))
            report['extended_same_hours'] = metrics(rows[common], pred[common])
        reports[mode] = report
    save_json(wm.MODEL_DIR / 'test.json', reports)
    print({k: v['model'] for k, v in reports.items()})


def original_panel():
    from train_leaf_wetness import SITES, HOLDOUT
    sites = [{'id': s, 'file': f, 'latitude': lat, 'longitude': lon, 'split': 'legacy'}
             for s, f, lat, lon in SITES if s in HOLDOUT]
    fetch(sites)
    reports = {}
    for mode in ('grid', 'station', 'station_extended'):
        model = wm.load_model(mode)
        names, x, rows, _ = dataset(sites, 'legacy', mode)
        pred = wm.probabilities(model, names, x) >= model['threshold']
        reports[mode] = metrics(rows, pred)
        if mode == 'grid':
            assert rows.old.notna().all()
            reports['previous_grid_logistic'] = metrics(rows, rows.old.to_numpy(dtype=bool))
            reports['previous_grid_rule'] = metrics(rows, ((rows.rh >= 90) | (rows.rain >= .2)).to_numpy())
            previous = json.loads(OLD_MODEL.read_bytes())['test']
            for old, fresh in [('model', 'previous_grid_logistic'), ('baseline', 'previous_grid_rule')]:
                assert all(previous[old][k] == reports[fresh][k] for k in ('tp', 'fp', 'fn', 'tn'))
    save_json(wm.MODEL_DIR / 'original-panel.json', reports)


def sources(sites):
    result = {'inrae_dataset': 'https://doi.org/10.57745/BQ0BWB', 'inrae_version': '4.0',
              'inrae_license': 'Licence Ouverte Etalab 2.0',
              'era5_api': WEATHER, 'station_metadata': 'https://agroclim.inrae.fr/climatik/',
              'stations': []}
    for site in sites:
        entry = {**site, 'years': YEARS[site['split']], 'sensor_sha256': sha256(
            (CACHE/f"{site['file']}.tab").read_bytes()).hexdigest(),
            'sensor_url': f"https://entrepot.recherche.data.gouv.fr/api/access/datafile/{site['file']}"}
        for mode in ('grid', 'seamless'):
            w = json.loads(weather_path(site, mode).read_bytes())
            first, last = YEARS[site['split']]
            # Include only the used interval plus its first lag for the previous model.
            values = w['hourly']
            i = values['time'].index(f'{first}-01-01T00:00')
            j = values['time'].index(f'{last+1}-01-01T00:00') + 1
            digest = sha256(json.dumps({k: values[k][i:j] for k in sorted(values)},
                                        separators=(',', ':')).encode()).hexdigest()
            entry[mode] = {'cell': [w['latitude'], w['longitude']], 'hourly_sha256': digest}
        result['stations'].append(entry)
    save_json(wm.MODEL_DIR / 'sources.json', result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['fetch', 'select', 'test', 'sources'])
    parser.add_argument('--mode', choices=['station', 'station_extended', 'grid', 'seamless'])
    args = parser.parse_args()
    sites = json.loads(ROSTER.read_bytes())
    if args.stage == 'fetch':
        fetch(sites, args.mode or 'grid')
    elif args.stage == 'select':
        for mode in ([args.mode] if args.mode else ['station', 'station_extended', 'grid', 'seamless']):
            select(sites, mode)
    elif args.stage == 'test':
        final_test(sites)
        original_panel()
    else:
        sources(sites)
