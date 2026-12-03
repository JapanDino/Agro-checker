"""Fit and verify the retrospective wet-hour pilot against INRAE wetness sensors."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agro_checker.leaf_wetness import FEATURES, MODEL, classify, features


# First eight hourly files in station-ID order in AgroClim v4.0. Final two held out.
# ID, Dataverse file ID, coordinates from INRAE CARTO.
SITES = (
    (11170004, 764580, 43.14322, 3.13551),
    (12232002, 764636, 43.91937, 3.09523),
    (13103002, 764610, 43.64252, 4.99355),
    (17353002, 764658, 45.98846, -1.02732),
    (20303002, 764604, 42.27944, 9.52737),
    (21106002, 764672, 47.23917, 5.10232),
    (24340001, 764665, 44.847, 0.42),
    (26313003, 764625, 44.98009, 4.93112),
)
HOLDOUT = {24340001, 26313003}
VARS = {'temperature_2m': '°C', 'relative_humidity_2m': '%', 'precipitation': 'mm'}


def cached(path, url):
    if not path.exists():
        with urlopen(url, timeout=110) as response:
            data = response.read()
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temp.write(data)
        Path(temp.name).replace(path)
    return path.read_bytes()


def station_data(cache, site):
    station, file_id, lat, lon = site
    start, end = (2022, 2025) if station in HOLDOUT else (2015, 2021)
    source = f'https://entrepot.recherche.data.gouv.fr/api/access/datafile/{file_id}'
    tab = cache / f'{file_id}.tab'
    digest = sha256(cached(tab, source)).hexdigest()
    sensor = pd.read_csv(tab, sep='\t', usecols=['station_id', 'date_j', 'heure', 'h'])
    if set(sensor.station_id) != {station} or not sensor.heure.between(1, 24).all():
        raise ValueError(f'Unexpected columns or station in {tab}')
    sensor = sensor[sensor.date_j.between(f'{start}-01-01', f'{end}-12-31')].copy()
    sensor.index = pd.to_datetime(sensor.date_j) + pd.to_timedelta(sensor.heure, unit='h')
    if not sensor.index.is_unique:
        raise ValueError(f'Duplicate station hour in {tab}')
    url = 'https://archive-api.open-meteo.com/v1/archive?' + urlencode({
        'latitude': lat, 'longitude': lon, 'start_date': f'{start - 1}-12-31',
        'end_date': f'{end + 1}-01-01', 'models': 'era5', 'hourly': ','.join(VARS),
        'timezone': 'UTC', 'elevation': 'nan'})
    raw = json.loads(cached(cache / f'era5-{station}.json', url))
    if (raw['utc_offset_seconds'] != 0 or any(raw['hourly_units'][k] != v for k, v in VARS.items())
            or abs(raw['latitude'] - lat) > .13 or abs(raw['longitude'] - lon) > .13):
        raise ValueError(f'Unexpected ERA5 units, cell or time zone for {station}')
    weather = pd.DataFrame(raw['hourly'])
    weather.index = pd.to_datetime(weather.pop('time'))
    if not (np.diff(weather.index.to_numpy()) == np.timedelta64(1, 'h')).all():
        raise ValueError(f'Incomplete or duplicate ERA5 timestamps at {station}')
    weather.columns = ['temp', 'rh', 'rain']
    weather = weather.where(weather.temp.between(-70, 60) & weather.rh.between(0, 100)
                            & weather.rain.between(0, 500), np.nan)
    data = sensor[sensor.h.between(0, 1)].join(weather).join(weather.shift(1).add_prefix('prior_')).dropna()
    x = features(data.temp, data.rh, data.rain, data.prior_temp, data.prior_rh,
                 data.prior_rain, data.index.hour, raw['longitude'])
    rows = data[['station_id', 'date_j']].assign(wet=data.h >= .5, baseline=(data.rh >= 90) | (data.rain >= .2))
    manifest = {'station': station, 'period': [start, end], 'sensor_url': source, 'sensor_sha256': digest,
                'era5_url': url, 'era5_cell': [raw['latitude'], raw['longitude']],
                'hourly_sha256': sha256(json.dumps(raw['hourly'], separators=(',', ':')).encode()).hexdigest(),
                'hours_used': len(rows), 'expected_hours': len(pd.date_range(f'{start}-01-01', f'{end+1}-01-01', inclusive='left')) * 24}
    return x, rows, manifest


def score(rows):
    result = {'hours': len(rows), 'wet_hours': int(rows.wet.sum())}
    grouped = rows.groupby(['station_id', 'date_j'])
    days = grouped[['wet', 'model', 'baseline']].sum()[grouped.size() == 24]
    result['complete_days'] = len(days)
    for name in ('model', 'baseline'):
        pred, truth = rows[name], rows.wet
        tp, fp, fn = int((pred & truth).sum()), int((pred & ~truth).sum()), int((~pred & truth).sum())
        def ratio(a, b):
            return round(a / b, 5) if b else None
        result[name] = {'tp': tp, 'fp': fp, 'fn': fn, 'tn': len(rows) - tp - fp - fn,
                        'precision': ratio(tp, tp + fp), 'recall': ratio(tp, tp + fn),
                        'f1': ratio(2 * tp, 2 * tp + fp + fn),
                        'daily_mae_hours': round(float((days[name] - days.wet).abs().mean()), 5) if len(days) else None}
    return result


def train(cache):
    cache.mkdir(parents=True, exist_ok=True)
    datasets = {site[0]: station_data(cache, site) for site in SITES}
    training = [v for k, v in datasets.items() if k not in HOLDOUT]
    estimator = LogisticRegression(C=1, max_iter=500)
    estimator.fit(np.concatenate([v[0] for v in training]), pd.concat([v[1].wet for v in training]))
    result = {'version': 1, 'dataset': 'https://doi.org/10.57745/BQ0BWB', 'dataset_version': '4.0',
              'features': list(FEATURES), 'intercept': estimator.intercept_[0],
              'coefficients': estimator.coef_[0].tolist(), 'train_hours': sum(len(v[1]) for v in training),
              'sources': [v[2] for v in datasets.values()]}
    test = pd.concat([rows.assign(model=classify(x, result))
                      for station, (x, rows, _) in datasets.items() if station in HOLDOUT])
    result['test'] = score(test)
    result['by_station'] = {str(site): score(rows) for site, rows in test.groupby('station_id')}
    result['march_june'] = score(test[test.date_j.str[5:7].between('03', '06')])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=Path('tmp/leaf-wetness-inrae'))
    parser.add_argument('--output', type=Path, default=MODEL)
    args = parser.parse_args()
    fitted = train(args.cache)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(fitted, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    print(json.dumps({k: fitted[k] for k in ('train_hours', 'test', 'by_station', 'march_june')}, indent=2))
