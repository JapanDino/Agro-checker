"""Compare one forecast-selected three-hour trip per day with a fixed 08–11 trip."""
from datetime import date, timedelta
import gzip
import json
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agro_checker import field_outlook as outlook

HISTORY = outlook.ARCHIVE.with_name('era5-visit-rain.json.gz')
START, END = date(2026, 1, 2), date(2026, 11, 11)
URL = 'https://archive-api.open-meteo.com/v1/archive?' + urlencode({
    'latitude': 45.05, 'longitude': 37.96, 'models': 'era5', 'hourly': 'precipitation',
    'start_date': str(START), 'end_date': str(END), 'timezone': 'Europe/Moscow', 'elevation': 'nan'})


def hourly_hours():
    if HISTORY.exists():
        return json.loads(gzip.decompress(HISTORY.read_bytes()))
    with urlopen(Request(URL, headers={'User-Agent': 'AgroPulse-research/1.0'}), timeout=90) as response:
        data = json.load(response)
    if data['hourly_units']['precipitation'] != 'mm' or data['utc_offset_seconds'] != 10800:
        raise ValueError('Unexpected ERA5 time zone or precipitation unit')
    if not abs(data['latitude']-45.05) <= .3 or not abs(data['longitude']-37.96) <= .3:
        raise ValueError('Unexpected ERA5 grid cell')
    stamps = [f'{START+timedelta(days=i)}T{hour:02}:00' for i in range((END-START).days+1) for hour in range(24)]
    if stamps != data['hourly']['time']:
        raise ValueError('Incomplete ERA5 time axis')
    rain = data['hourly']['precipitation']
    if len(rain) != len(stamps) or any(v is not None and not 0 <= v <= 500 for v in rain):
        raise ValueError('Invalid ERA5 values')
    # Only the ten hourly accumulations ending at 09–18 MSK are used.
    rows = {s[:10]: rain[i+9:i+19] for i,s in enumerate(stamps) if s.endswith('T00:00')}
    tmp = HISTORY.with_suffix('.part')
    tmp.write_bytes(gzip.compress(json.dumps(rows, separators=(',', ':')).encode(), mtime=0))
    tmp.replace(HISTORY)
    return rows


def evaluate(runs, observed, lead):
    policy, fixed = [], []
    for day, run in runs.items():
        if day < '2026-01-01':
            continue
        profile = outlook.daily_profile(run, lead)
        if not profile:
            continue
        rain = observed.get(profile['target'])
        if rain is None or len(rain) != 10 or None in rain:
            continue
        offset = profile['visit']['start_hour'] - 8
        policy.append(round(sum(rain[offset:offset+3]), 2))
        fixed.append(round(sum(rain[:3]), 2))
    def stats(values):
        return {'total_mm': round(sum(values), 2), 'at_least_1mm': sum(v>=1 for v in values)}
    return {'days':len(policy), 'scheduled':stats(policy), 'fixed_08':stats(fixed),
            'drier':sum(p<f for p,f in zip(policy,fixed)), 'wetter':sum(p>f for p,f in zip(policy,fixed))}


if __name__ == '__main__':
    observed = hourly_hours()
    horizons = {h:evaluate(outlook.archive(), observed, h) for h in (1,2)}
    outlook.VISIT_CHECK.write_text(json.dumps({'source':URL,'horizons':horizons},indent=2)+'\n', encoding='utf-8', newline='\n')
    print(horizons)
