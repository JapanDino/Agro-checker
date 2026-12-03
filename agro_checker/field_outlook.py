"""Two-day farm outlook from one identified 00 UTC ECMWF IFS forecast."""
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import gzip
from http.client import HTTPException
import json
from math import cos, exp, isfinite, pi, sin
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from threading import Lock

from .pipeline import ROOT


UTC = timezone.utc
MSK = timezone(timedelta(hours=3))
API = 'https://single-runs-api.open-meteo.com/v1/forecast'
PROVIDER = 'ecmwf_ifs'
CHANNELS = ('temperature_2m', 'precipitation', 'wind_speed_10m')
UNITS = dict(zip(CHANNELS, ('°C', 'mm', 'm/s')))
MODEL = ROOT/'models/field-outlook.json'
ARCHIVE = ROOT/'data/farm-research/field-outlook/ifs-00utc.json.gz'
VISIT_CHECK = ROOT/'models/field-visit-check.json'
RISK_MODEL = ROOT/'models/field-cold-probability.json'
FEATURE_NAMES = ('minimum', 'range', 'early_mean', 'late_mean', 'wind_mean', 'rain_total', 'annual_sin', 'annual_cos')
ISSUE_KIND = 'field_outlook_ifs_00'
REFRESH_LOCK = Lock()


def nominal_run(now):
    local = now.astimezone(MSK)
    return local.date() if local.hour >= 15 else local.date() - timedelta(days=1)


def source_url(run):
    return API + '?' + urlencode({'latitude': 45.05, 'longitude': 37.96, 'models': PROVIDER,
                                  'run': run.isoformat()+'T00:00', 'hourly': ','.join(CHANNELS),
                                  'forecast_days': 3, 'timezone': 'GMT', 'elevation': 'nan',
                                  'wind_speed_unit': 'ms'})


def download_run(run):
    req = Request(source_url(run), headers={'User-Agent': 'AgroPulse-research/1.0'})
    with urlopen(req, timeout=15) as response:
        raw = response.read(160001)
    if len(raw) > 160000:
        raise ValueError('Слишком большой ответ погодного архива.')
    data = json.loads(raw)
    hours = data['hourly']
    start = datetime.combine(run, time(), tzinfo=UTC)
    stamps = [(start+timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in range(72)]
    if (data['utc_offset_seconds'] != 0 or data['hourly_units'].get('time') != 'iso8601' or
            hours['time'] != stamps or not abs(data['latitude']-45.05) <= .15 or
            not abs(data['longitude']-37.96) <= .15):
        raise ValueError('Время или ячейка выпуска расходится с запросом.')
    result = {'run': run.isoformat()}
    for key, (low, high) in zip(CHANNELS, [(-85, 65), (0, 500), (0, 130)]):
        values = hours[key]
        if data['hourly_units'].get(key) != UNITS[key] or len(values) != 72:
            raise ValueError('Неизвестная единица или неполная шкала часов.')
        if any(v is not None and (type(v) not in (int, float) or not isfinite(v) or not low <= v <= high)
               for v in values):
            raise ValueError('Некорректные значения погоды.')
        result[key] = values
    return result


def daily_profile(run, lead):
    """Local 00–23 hours; all covariates come from the same run and target day."""
    target = date.fromisoformat(run['run']) + timedelta(days=lead)
    begin = 24*lead - 3
    t, rain, wind = (run[k][begin:begin+24] for k in CHANNELS)
    if any(len(c) != 24 or None in c for c in (t, rain, wind)):
        return None
    phase = 2*pi*(target.timetuple().tm_yday-1)/365.25
    features = (min(t), max(t)-min(t), sum(t[:8])/8, sum(t[16:])/8,
                sum(wind)/24, sum(rain), sin(phase), cos(phase))
    # Hourly precipitation is the previous hour's accumulation. For [08,11]
    # use values stamped 09,10,11; wind includes both ends of the window.
    options = [(round(sum(rain[h+1:h+4]), 3), max(wind[h:h+4]), h) for h in range(8, 16)]
    mm, peak, hour = min(options)
    return {'target': target.isoformat(), 'features': features, 'raw_c': min(t),
            'visit': {'start_hour': hour, 'end_hour': hour+3, 'rain_mm': mm, 'max_wind_ms': peak}}


@lru_cache(maxsize=1)
def archive():
    with gzip.open(ARCHIVE, 'rt', encoding='utf-8') as file:
        return {r['run']: r for r in map(json.loads, file)}


@lru_cache(maxsize=1)
def model():
    return json.loads(MODEL.read_bytes())


@lru_cache(maxsize=1)
def visit_check():
    return json.loads(VISIT_CHECK.read_bytes())


@lru_cache(maxsize=1)
def risk_model():
    return json.loads(RISK_MODEL.read_bytes())


def risk_features(profile, limit):
    f = profile['features']
    return (limit-profile['raw_c'], f[1], f[4], f[6], f[7])


def cold_probability(profile, limit, fit):
    if fit['method'] == 'logistic':
        z = fit['offset'] + sum(x*w for x,w in zip(risk_features(profile, limit), fit['weights'], strict=True))
        return 1 / (1 + exp(-max(-50, min(z, 50))))
    # Residual histogram in tenths of a degree. Strict comparison matches the label.
    margin = round((limit-profile['raw_c'])*10, 6)
    n = sum(count for error,count in fit['histogram'] if error < margin)
    return (n+.5)/(fit['n']+1)


def estimate(profile, fit):
    return profile['raw_c'] + fit['offset'] + sum(w*x for w, x in zip(fit['weights'], profile['features'], strict=True))


def calculate(run):
    release = model()
    days = []
    for lead in (1, 2):
        profile = daily_profile(run, lead)
        if not profile:
            raise ValueError('В выпуске отсутствуют часы, необходимые для двухдневного плана.')
        quality = release['horizons'][str(lead)]
        fit = quality['fit']
        value = estimate(profile, fit)
        risk = risk_model()['horizons'][str(lead)]['fit']
        days.append({'target': profile['target'], 'lead': lead, 'minimum_c': round(value, 2),
                     'raw_c': profile['raw_c'], 'method': fit['method'],
                     'low_c': round(value-fit['radius_c'], 2), 'high_c': round(value+fit['radius_c'], 2),
                     'risk_percent': {format(h/2, 'g'): round(100*cold_probability(profile,h/2,risk),1)
                                      for h in range(-30,31)}, 'visit': profile['visit']})
    return {'run': run['run'], 'days': days, 'model_version': release['selection_sha256'],
            'risk_version': risk_model()['selection_sha256'],
            'source_url': source_url(date.fromisoformat(run['run']))}


def _stored(store, run):
    records = store.records(ISSUE_KIND, run)
    if not records:
        return None
    return {k:v for k,v in records[0]['payload'].items() if k != 'source_hours'}


def _last_saved(store, upto):
    with store.connect() as db:
        row = db.execute('SELECT profile_id FROM events WHERE kind=? AND profile_id<=? '
                         'ORDER BY profile_id DESC LIMIT 1', (ISSUE_KIND, upto)).fetchone()
    return _stored(store, row[0]) if row else None


def saved_run(store, now):
    """Download only on explicit refresh; first successful snapshot for each run wins."""
    issued = nominal_run(now)
    key = issued.isoformat()
    with REFRESH_LOCK:
        existing = _stored(store, key)
        if existing:
            return existing
        try:
            hourly = download_run(issued)
            snapshot = calculate(hourly)
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            raise ConnectionError('Не удалось получить полный выпуск ECMWF. Попробуйте обновить позже.') from error
        received = datetime.now(UTC)
        snapshot['received_at'] = received.isoformat(timespec='seconds')
        snapshot['source_sha256'] = sha256(json.dumps(hourly,sort_keys=True,separators=(',', ':')).encode()).hexdigest()
        # A second server may have finished fetching the same run concurrently.
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            duplicate = db.execute('SELECT 1 FROM events WHERE kind=? AND profile_id=? LIMIT 1',
                                   (ISSUE_KIND, key)).fetchone()
            if not duplicate:
                store.append(ISSUE_KIND, key, {**snapshot,'source_hours':hourly}, now=received, connection=db)
                return snapshot
        return _stored(store, key)


def recorded_quality(store, facts, now):
    """Only snapshots physically received before the target local day can count."""
    groups = {h:{'evaluated':0,'pending':0,'late':0,'mae_c':None,'brier_zero':None} for h in (1,2)}
    sums = {1:[0.,0.], 2:[0.,0.]}
    today = now.astimezone(MSK).date().isoformat()
    for record in store.records(ISSUE_KIND):
        plan = record['payload']
        received = datetime.fromisoformat(record['recorded_at_utc']).astimezone(MSK).date().isoformat()
        for day in plan['days']:
            h, target = day['lead'], day['target']
            group = groups[h]
            if received >= target:
                group['late'] += 1
            elif target >= today or facts.get(target) is None:
                group['pending'] += 1
            else:
                group['evaluated'] += 1
                sums[h][0] += abs(day['minimum_c']-facts[target])
                sums[h][1] += (day['risk_percent']['0']/100 - float(facts[target]<0))**2
    for h, group in groups.items():
        if group['evaluated']:
            group['mae_c'], group['brier_zero'] = (v/group['evaluated'] for v in sums[h])
    return groups


def farm_minima(directory):
    from .next_day_minimum import daily_rows
    path = Path(directory)/'weather-daily.json'
    try:
        weather = json.loads(path.read_bytes())
    except FileNotFoundError:
        return {}
    rows = daily_rows(weather)
    rows.pop(weather.get('last_date'), None)
    return {target:row[0] for target,row in rows.items() if row[0] is not None}


def overview(store, directory, *, issue=None, refresh=False, now=None):
    now = now or datetime.now(UTC)
    expected = nominal_run(now).isoformat()
    runs = archive()
    first = model()['first_issue']
    available = [d for d in runs if first <= d <= expected]
    with store.connect() as db:
        saved = db.execute('SELECT MIN(profile_id), MAX(profile_id) FROM events '
                           'WHERE kind=? AND profile_id BETWEEN ? AND ?', (ISSUE_KIND, first, expected)).fetchone()
    available.extend(d for d in saved if d)
    warnings = []
    try:
        facts = farm_minima(directory)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        facts = {}
        warnings.append('Не удалось прочитать погодную выгрузку хозяйства для проверки фактов.')
    if issue is not None:
        plan = _stored(store, issue) if first <= issue <= expected else None
        if not plan and issue in runs and first <= issue <= expected:
            plan = calculate(runs[issue])
        if not plan:
            raise ValueError('За выбранную дату выпуска в архиве нет.')
        for d in plan['days']:
            if d['target'] in facts and d['target'] < now.astimezone(MSK).date().isoformat():
                d['observed_c'] = facts[d['target']]
        state = 'archive'
    else:
        plan = None
        if refresh:
            try:
                plan = saved_run(store, now)
            except ConnectionError as error:
                warnings.append(str(error))
        plan = plan or _last_saved(store, expected)
        state = ('current' if plan['run'] == expected else 'stale') if plan else 'empty'
    if plan and state == 'current':
        available.append(plan['run'])
    return {'mode': state, 'expected_run': expected, 'plan': plan, 'warning': ' '.join(warnings) or None,
            'recorded_quality': recorded_quality(store, facts, now),
            'archive_first': min(available, default=None), 'archive_last': max(available, default=None),
            'visit_check': visit_check()['horizons'],
            'risk_quality': {h:{key:row[key] for key in ('method','scores','average','days','decisions')}
                             for h,row in risk_model()['horizons'].items()},
            'quality': {h: {k:v for k,v in result.items() if k not in ('fit','candidate')}
                        for h,result in model()['horizons'].items()}}
