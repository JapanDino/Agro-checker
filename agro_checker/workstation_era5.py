"""Refresh the local ERA5 archive for the workstation without network calls on page loads."""
import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
from math import isfinite
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import urlopen

from .field_risk import MSK
from .pipeline import ROOT
from .scouting_field_context import DEFAULT_DIRECTORY


SNAPSHOT = 'era5-hourly.json'
PUBLIC_ARCHIVE = ROOT / 'data/farm-research/sector-era5'
API = 'https://archive-api.open-meteo.com/v1/archive'
VARIABLES = {'temperature_2m': '°C', 'relative_humidity_2m': '%', 'precipitation': 'mm'}
START = date(2026, 10, 16)  # Overlap the last day of the bundled October archive.


def complete_days(payload, *, include_partial=False):
    """Keep complete Moscow days from the same ERA5 cell as the bundled archive."""
    if (payload['latitude'], payload['longitude'], payload['utc_offset_seconds']) != (45, 38, 0):
        raise ValueError('Unexpected ERA5 grid cell or time zone')
    if any(payload['hourly_units'][key] != unit for key, unit in VARIABLES.items()):
        raise ValueError('Unexpected ERA5 units')
    hours = payload['hourly']
    groups = defaultdict(list)
    previous = None
    for stamp, temp, rh, rain in zip(hours['time'], *(hours[key] for key in VARIABLES), strict=True):
        utc = datetime.strptime(stamp, '%Y-%m-%dT%H:%M').replace(tzinfo=timezone.utc)
        if utc.minute or (previous is not None and utc - previous != timedelta(hours=1)):
            raise ValueError('ERA5 timestamps must be consecutive UTC hours')
        previous = utc
        if None in (temp, rh, rain):
            continue
        if not all(type(v) in (int, float) and isfinite(v) for v in (temp, rh, rain)) or not 0 <= rh <= 100 or rain < 0:
            raise ValueError('Invalid ERA5 weather values')
        local = utc.astimezone(MSK)
        groups[local.date()].append((local.hour, temp, rh, rain))
    return {day: rows for day, rows in groups.items() if include_partial or len(rows) == 24}


def _snapshot_days(path, *, include_partial=False):
    try:
        snapshot = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if snapshot['model'] != 'era5':
        raise ValueError('Expected an ERA5 snapshot')
    return complete_days(snapshot['response'], include_partial=include_partial)


def local_days(directory, *, include_partial=False):
    archive = (local_days(PUBLIC_ARCHIVE, include_partial=include_partial)
               if directory.resolve() == DEFAULT_DIRECTORY.resolve() else {})
    for path in sorted(directory.glob('era5-hourly-*.json')):
        match = re.fullmatch(r'era5-hourly-(\d{4})\.json', path.name)
        if match:
            year = int(match[1])
            year_days = {day: rows for day, rows in _snapshot_days(path, include_partial=include_partial).items() if day.year == year}
            if include_partial:
                archive = merge_hours(archive, year_days)
            else:
                archive.update(year_days)
    recent = _snapshot_days(directory/SNAPSHOT, include_partial=include_partial)
    return merge_hours(archive, recent) if include_partial else {**archive, **recent}


def merge_hours(archive, newer):
    merged = dict(archive)
    for day, rows in newer.items():
        hour_map = {r[0]: r for r in merged.get(day, ())}
        hour_map.update({r[0]: r for r in rows})
        merged[day] = [hour_map[h] for h in sorted(hour_map)]
    return merged


def _download(first, end):
    url = API+'?'+urlencode({'latitude': 45.05, 'longitude': 37.96, 'start_date': first.isoformat(),
                             'end_date': end.isoformat(), 'models': 'era5', 'hourly': ','.join(VARIABLES),
                             'timezone': 'UTC', 'elevation': 'nan'})
    with urlopen(url, timeout=35) as response:
        payload = json.load(response)
    return {'model': 'era5', 'url': url, 'retrieved_at_utc': datetime.now(timezone.utc).isoformat(), 'response': payload}


def _save_snapshot(target, snapshot):
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, mode='w', encoding='utf-8', delete=False) as temp:
        path = Path(temp.name)
        json.dump(snapshot, temp, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    try:
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)


def refresh(directory, end):
    snapshot = _download(START, end)
    days = complete_days(snapshot['response'])
    target = directory/SNAPSHOT
    if not days or _snapshot_days(target).keys() - days.keys():
        raise ValueError('ERA5 response would remove previously available days')
    _save_snapshot(target, snapshot)
    return days


def archive_year(directory, year):
    if not 1940 <= year < datetime.now(MSK).year:
        raise ValueError('Select a completed calendar year from 1940 onward')
    first, last = date(year, 1, 1), date(year, 12, 31)
    snapshot = _download(first - timedelta(days=1), last)
    days = {day: rows for day, rows in complete_days(snapshot['response']).items() if day.year == year}
    if len(days) != (last-first).days + 1:
        raise ValueError('ERA5 response does not cover the entire requested year')
    _save_snapshot(directory/f'era5-hourly-{year}.json', snapshot)
    return days


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument('--end', type=date.fromisoformat, default=datetime.now(MSK).date()-timedelta(days=1))
    parser.add_argument('--archive-year', type=int)
    args = parser.parse_args()
    days = archive_year(args.directory, args.archive_year) if args.archive_year else refresh(args.directory, args.end)
    print(f'ERA5: {len(days)} complete Moscow days, {min(days)} to {max(days)}')


if __name__ == '__main__':
    main()
