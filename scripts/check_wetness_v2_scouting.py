"""Downstream check of the locked sector model on the two existing equal-budget archives."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from urllib.parse import parse_qsl, urlencode, urlsplit

import numpy as np

from evaluate_leaf_wetness_quality import ROOT, field_tests
from evaluate_rust_scouting import signals, VARS
from tune_leaf_wetness import download, save_json, WORK, WEATHER
from agro_checker import wetness_model as wm


def prep(source):
    args = dict(parse_qsl(urlsplit(source['url']).query))
    first = date.fromisoformat(args['start_date'])
    args.update(start_date=first-timedelta(days=7), end_date=first-timedelta(days=1))
    dest = WORK / ('warmup-' + source['file'])
    download(dest, WEATHER + '?' + urlencode(args))
    data = json.loads(dest.read_bytes())
    cells = data if isinstance(data, list) else [data]
    return {((first.isoformat()+'T00:00'), r['latitude'], r['longitude']):r['hourly'] for r in cells}


def run():
    arch = ROOT / 'outputs/grid-final'
    bav = json.loads((arch/'rust-bavaria/results.json').read_bytes())['weather']
    aus = json.loads((arch/'rust-scouting/results.json').read_bytes())['sources']
    sources = bav + [s for s in aus if s['file'].startswith('era5-')]
    prefix = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for values in pool.map(prep, sources):
            prefix.update(values)
    def estimate(model, raw, dates, tz):
        hourly = raw['hourly']
        start = prefix[hourly['time'][0], raw['latitude'], raw['longitude']]
        combined = {k: start[k]+hourly[k] for k in ('time', *VARS)}
        ts = np.asarray(combined['time'], dtype='datetime64[s]')
        p = wm.predict(model, ts, *(combined[k] for k in VARS), raw['latitude'], raw['longitude'])
        stamps = {stamp:bool(v >= model['threshold']) for stamp, v in zip(combined['time'], p, strict=True)
                  if np.isfinite(v)}
        return signals(raw, dates, tz, wet_by_stamp=stamps)
    totals = field_tests(wm.load_model('grid'), estimate=estimate)
    save_json(wm.MODEL_DIR/'scouting.json', totals)
    print(totals['austria']['ml'], totals['bavaria']['ml'])


if __name__ == '__main__':
    run()
