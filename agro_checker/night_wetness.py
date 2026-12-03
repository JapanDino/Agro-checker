"""Duration of leaf wetness during the completed 19:00–07:00 local night."""
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
import json
from hashlib import sha256
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np

from . import wetness_model as wm

UTC = timezone.utc
CALIBRATION = wm.MODEL_DIR / 'night-duration.json'


def local_zone(name):
    try:
        return ZoneInfo(name)
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        raise ValueError('Укажите часовой пояс станции, например Europe/Moscow.') from None


def bounds(morning, zone):
    start = datetime.combine(morning - timedelta(days=1), time(19), zone)
    end = datetime.combine(morning, time(7), zone)
    return start.astimezone(UTC), end.astimezone(UTC)


@lru_cache(maxsize=1)
def calibration():
    settings = json.loads(CALIBRATION.read_bytes())
    for mode, values in settings.items():
        digest = sha256((wm.MODEL_DIR/f'{mode}.json').read_bytes()).hexdigest()
        if digest != values['model_sha256']:
            raise ValueError('Для новой версии модели требуется обновить калибровку ночной длительности.')
    return settings


def contributions(scores, settings):
    scores = np.asarray(scores, dtype=float)
    if settings['method'] == 'count':
        return (scores >= settings['threshold']).astype(float)
    if settings['method'] == 'sum':
        return scores
    if settings['method'] == 'calibrated':
        return np.interp(scores, settings['score_knots'], settings['fraction_knots'])
    raise ValueError('Неизвестный метод оценки длительности.')


def summarize(rows, timezone_name, *, as_of=None):
    zone = local_zone(timezone_name)
    observed_through = as_of if as_of is not None else datetime.now(UTC)
    grouped = defaultdict(list)
    for row in rows:
        end = datetime.fromisoformat(row['end_utc']).astimezone(zone)
        if end.hour <= 7:
            morning = end.date()
        elif end.hour > 19:
            morning = end.date() + timedelta(days=1)
        else:
            continue
        group = grouped[morning]
        if end.astimezone(UTC) <= observed_through:
            group.append(row)
    output = []
    for morning, group in sorted(grouped.items()):
        start, stop = bounds(morning, zone)
        span = (stop - start).total_seconds() / 3600
        # The training and station import use UTC hour boundaries. A half-hour-offset
        # timezone cannot exactly represent a 19:00–07:00 window on that grid.
        aligned = start.minute == stop.minute == 0
        valid = [r for r in group if r['score'] is not None]
        readings = [r['leaf_wet_minutes'] for r in group if r.get('leaf_wet_minutes') is not None]
        modes = sorted({r['mode'] for r in valid})
        estimate = interval = measured = None
        if aligned and len(readings) == span:
            measured = sum(readings) / 60
        if aligned and len(valid) == span:
            settings = calibration()
            estimate = sum(float(contributions([r['score'] for r in valid if r['mode'] == mode],
                                               settings[mode]).sum()) for mode in modes)
            if len(modes) == 1 and span == 12:
                radius = settings[modes[0]]['radius_hours']
                interval = [round(max(0., estimate-radius), 2), round(min(span, estimate+radius), 2)]
        output.append({'morning': morning.isoformat(), 'timezone': timezone_name, 'expected_hours': span,
                       'available_hours': len(valid), 'sources': modes, 'aligned_hours': aligned,
                       'estimated_hours': round(estimate, 2) if estimate is not None else None,
                       'range_hours': interval, 'sensor_hours': round(measured, 2) if measured is not None else None,
                       'sensor_coverage': len(readings)})
    return output


def sector_morning(morning, archive, *, detail=False):
    start, cutoff = bounds(morning, local_zone('Europe/Moscow'))
    observed_through = datetime.now(UTC)
    first = start - timedelta(hours=168) + timedelta(hours=1)
    size = (cutoff - first) // timedelta(hours=1) + 1
    times = np.datetime64(first.replace(tzinfo=None), 's') + np.arange(size)*np.timedelta64(1, 'h')
    series = np.full((3, size), np.nan)
    zone = local_zone('Europe/Moscow')
    for i in range(size):
        stamp = first + timedelta(hours=i)
        if stamp > observed_through:
            break
        local = stamp.astimezone(zone)
        for hour, temp, rh, rain in archive.get(local.date(), ()):
            if hour == local.hour:
                series[:, i] = (temp, rh, rain)
                break
    known = np.isfinite(series[:, -12:]).all(axis=0)
    scores = (wm.predict(wm.load_model('grid'), times, *series, 45.05, 37.96)[-12:]
              if known.any() else [np.nan]*12)
    nightly = [{'end_utc': (start + timedelta(hours=h)).isoformat(),
                'score': float(s) if np.isfinite(s) else None, 'mode': 'grid'}
               for h, s in enumerate(scores, 1)]
    report = summarize(nightly, 'Europe/Moscow', as_of=observed_through)[0]
    if detail:
        report['hours'] = [
            {'end_local': (start+timedelta(hours=i+1)).astimezone(zone).isoformat(),
             'temperature': float(t) if np.isfinite(t) else None,
             'humidity': float(rh) if np.isfinite(rh) else None,
             'rain': float(rain) if np.isfinite(rain) else None,
             'estimated_minutes': round(float(60*contributions([score], calibration()['grid'])[0]))
                 if np.isfinite(score) else None}
            for i, (score, (t, rh, rain)) in enumerate(zip(scores, series[:, -12:].T, strict=True))]
    return report
