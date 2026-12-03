"""Local node deployments, measured microzones, and paired inspection outcomes."""

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from math import hypot

from shapely.geometry import Point, shape

from . import field_risk as risk
from . import farm_scouting as scout
from . import sensor_siting
from .field20_morning import _assess_zone
from .field_store import digest, stamp
from .workstation_era5 import local_days, merge_hours

TRIAL = 'microzone_inspection_plan'
OUTCOME = 'microzone_inspection_outcome'
ALERT = 'microzone_regional_alert'
ALERT_SCHEMA = 'agropulse-regional-alert-v1'
ALERT_FIELDS = {'schema', 'region', 'crop', 'disease', 'observed_on'}
VISIT_OUTCOMES = {'observed_change': 'focus', 'nothing_notable': 'clear',
                  'unclear': 'uncertain', 'not_checked': 'uncertain'}


def _items(store, kind):
    return [record['payload'] for record in store.records(kind, risk.STREAM)]


def _label(value, limit, name):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit or not value.isprintable():
        raise ValueError(f'{name}: от 1 до {limit} символов')
    return value.strip()


def _save(store, kind, identity, payload, now, *, request_fields=None):
    request = {'request_id': digest([kind, identity])[:32], **(payload if request_fields is None else request_fields)}
    return risk._append(store, kind, request, payload, now)['payload']


def _point(fid, directory, latitude=None, longitude=None):
    if not isinstance(fid, str):
        raise ValueError('Выберите поле на карте')
    feature = risk.mapped_field(fid, sensor_siting.imported_boundaries(directory))
    if feature is None:
        raise ValueError('Поле не найдено на подключённой карте')
    geometry = shape(feature['geometry'])
    if latitude is not None and not geometry.covers(Point(longitude, latitude)):
        raise ValueError('Точка находится за пределами контура поля')
    return geometry


def _series(payloads, geometry, schedules, first, last):
    nodes = defaultdict(dict)
    for payload in payloads:
        lat, lon = payload.get('latitude'), payload.get('longitude')
        if lat is None or lon is None or not geometry.covers(Point(lon, lat)):
            continue
        name = payload['node_name']
        moves = schedules.get(name, ())
        for sample in payload['rows']:
            observed = stamp(sample[0]).astimezone(risk.MSK).date()
            if not first <= observed <= last:
                continue
            if not risk.matches_node_location(risk.active_node_location(moves, observed), payload['fid'], lat, lon):
                continue
            nodes[name, lat, lon][sample[0]] = sample
    return nodes


def _farm_inputs(imports, fid, window):
    first, last = window[0], window[-1]
    rules = risk.rules()
    earliest = (first - timedelta(days=550)).isoformat()
    fields = [f for p in imports for f in p['fields']
              if f['id'] == fid and earliest <= f['sowing_date'] <= last.isoformat()]
    field = max(reversed(fields), key=lambda f: f['sowing_date'], default=None)
    missing = []
    if not field:
        missing.append('Загрузите учёт поля с культурой и датой сева для выбранного сезона.')
    else:
        same_season = [f for f in fields if (f['sowing_date'], f['crop']) == (field['sowing_date'], field['crop'])]
        phases = {p['date']: p for f in same_season for p in f['phases'] if p['date'] <= last.isoformat()}
        field = {**field, 'phases': [phases[day] for day in sorted(phases)]}
        if field['crop'] not in rules['crops']:
            missing.append(f'Для культуры «{field["crop"]}» правила оценки ещё не настроены.')
    phase_first = risk._phase_on(field, first) if field else None
    phase_last = risk._phase_on(field, last) if field else None
    if field and (not phase_first or not phase_last or phase_last['date'] < first.isoformat()):
        missing.append('Нужна датированная фаза к началу окна и актуальное наблюдение в течение окна.')
    protection_start = first - timedelta(days=rules['protection']['days'] - 1)
    rows = {(row['date'], row['product'].casefold() or row['kind']): row
            for batch in imports for row in batch['treatments'] if row['id'] == fid}
    rows = [rows[key] for key in sorted(rows)]
    treatments = [row for row in rows if row['id'] == fid
                  and protection_start.isoformat() <= row['date'] <= last.isoformat()
                  and row['kind'] in rules['protection']['kinds']]
    no_fungicide = any(row['id'] == fid and row['date'] == last.isoformat() and row['kind'] == risk.NO_FUNGICIDE
                       for row in rows)
    gap = None if treatments or no_fungicide else 'Нужен учёт фунгицидов или строка «без фунгицида» на конец окна.'
    return field, treatments, missing, gap, protection_start


def _sector_hours(directory, *, include_partial=False):
    try:
        archived, _ = risk.weather(include_partial=True) if include_partial else risk.weather()
    except (OSError, ValueError):
        archived = {}
    try:
        if include_partial:
            return merge_hours(archived, local_days(directory, include_partial=True))
        return {**archived, **local_days(directory)}
    except (OSError, ValueError, KeyError):
        return archived


def _assessed_nodes(fid, nodes, window, inputs, names):
    field, treatments, missing, gap, _ = inputs
    rules = risk.rules()
    zones = []
    for key, samples in nodes.items():
        zone = _assess_zone(key, samples, window, field, treatments, rules, missing, gap, fid=fid,
                            include_diseases=True)
        zones.append({**zone, 'zone_name': names.get(key, key[0]), 'source': 'node'})
    return sorted(zones, key=lambda zone: (risk.STATUS_ORDER.index(zone['status']),
                                            zone['inspect_by'] or '9999', zone['zone_name'], zone['id']))


def measured_signals(store, boundaries, window, crops):
    """Share the measured part of the pilot with Today, without inferring a whole-field status."""
    series = defaultdict(list)
    for payload in _items(store, risk.SERIES):
        if payload['fid'] in crops and payload.get('latitude') is not None:
            series[payload['fid']].append(payload)
    if not series:
        return {}
    imports = _items(store, risk.RECORDS)
    schedules = risk.node_schedules(store)
    day = window[-1]
    result = {}
    for fid, payloads in series.items():
        feature = risk.mapped_field(fid, boundaries)
        inputs = _farm_inputs(imports, fid, window)
        if not feature or not inputs[0] or inputs[0]['crop'] != crops[fid] or inputs[2]:
            continue
        nodes = _series(payloads, shape(feature['geometry']), schedules, inputs[-1], day)
        names = {}
        for node in nodes:
            active = risk.active_node_location(schedules.get(node[0], ()), day)
            if active and risk.matches_node_location(active, fid, *node[1:]):
                names[node] = active['zone_name']
        signals = [zone for zone in _assessed_nodes(fid, nodes, window, inputs, names)
                   if zone['status'] in ('risk', 'check') and (zone['inspect_by'] or '') >= day.isoformat()]
        if signals:
            result[fid] = signals
    return result


def _estimates(directory, store, fid, nodes, window, field, treatments, rules, missing, gap):
    anchors = {}
    for (_, lat, lon), samples in nodes.items():
        if samples and len(samples) > len(anchors.get((lat, lon), {})):
            anchors[lat, lon] = samples
    if len(anchors) < 2:
        return []
    # Use synchronous hours only. A missing measurement remains missing in the estimate.
    hourly = []
    for (lat, lon), samples in anchors.items():
        x, y = sensor_siting.TO_UTM.transform(lon, lat)
        hours = {(day, h): (temp, wet, rain) for day, rows in risk.sensor_hours(samples.values()).items()
                 for h, temp, wet, rain in rows}
        hourly.append((x, y, hours))
    points = sensor_siting.siting(store, fid, sensor_siting.imported_boundaries(directory))['sites']
    result = []
    for site in points:
        x, y = sensor_siting.TO_UTM.transform(site['longitude'], site['latitude'])
        sources = sorted(((hypot(x-ax, y-ay), hours) for ax, ay, hours in hourly), key=lambda item: item[0])
        (dist_a, a), (dist_b, b) = sources[:2]
        if dist_a < 1:  # A measurement is already shown at the same point.
            continue
        share_a = dist_b / (dist_a + dist_b)
        dry, wet = {}, {}
        for day, hour in a.keys() & b.keys():
            temp_a, wet_a, rain_a = a[day, hour]
            temp_b, wet_b, rain_b = b[day, hour]
            moment = datetime.combine(day, time(hour), risk.MSK).astimezone(timezone.utc).isoformat()
            temperature = share_a*temp_a + (1-share_a)*temp_b
            rain = share_a*rain_a + (1-share_a)*rain_b
            dry[moment] = (moment, int(wet_a and wet_b), temperature, 0, rain)
            wet[moment] = (moment, int(wet_a or wet_b), temperature, 0, rain)
        key = ('Расчётная оценка', site['latitude'], site['longitude'])
        low = _assess_zone(key, dry, window, field, treatments, rules, missing, gap, fid=fid)
        high = _assess_zone(key, wet, window, field, treatments, rules, missing, gap, fid=fid)
        zone = high if high['missing'] else low
        if not zone['missing'] and low['status'] != high['status']:
            zone.update(status='check', inspect_from=None, inspect_by=None,
                        reasons=['У двух узлов разные условия увлажнения листа. Для этой точки нужен контрольный замер.'])
        zone.update(id=site['id'], zone_name=site['name'], source='estimate',
                    nearby_m=[round(dist_a), round(dist_b)])
        result.append(zone)
    return result


def _trials(store, fid):
    outcomes = {item['trial_id']: item for item in _items(store, OUTCOME)}
    trials = {item['id']: {**item, 'result': outcomes.get(item['id'])}
              for item in _items(store, TRIAL) if item['fid'] == fid}
    if store is None:
        return list(trials.values())
    tasks = {row['id']: row['payload'].get('microzone_trial')
             for row in store.records(scout.TASK, scout.STREAM)
             if row['payload']['place']['fragment'] == fid and row['payload'].get('microzone_trial')}
    visits = defaultdict(list)
    if tasks:
        for row in store.records(scout.VISIT, scout.STREAM):
            visit = row['payload']
            if visit['task_id'] in tasks and visit.get('real_visit_confirmed') is True:
                visits[visit['task_id']].append({'outcome': VISIT_OUTCOMES[visit['outcome']],
                                                 'observed_at': visit['observed_at_utc']})
    for task_id, case in tasks.items():
        prior = trials.get(case['id'])
        outcomes = sorted(visits[task_id], key=lambda item: item['observed_at'])
        linked = {**case, 'task_id': task_id, 'result': None}
        if outcomes:
            linked['result'] = next((result for result in outcomes if _eligible({**linked, 'result': result})),
                                    outcomes[-1])
        if prior and _eligible(prior) and _eligible(linked) and prior['result']['outcome'] != linked['result']['outcome']:
            linked['result'] = {**linked['result'], 'outcome': 'uncertain', 'conflicting': True}
        if not prior or linked['result'] or not prior['result']:
            trials[case['id']] = linked
    return sorted(trials.values(), key=lambda item: item['planned_at'], reverse=True)


def regional_alerts(store):
    items = sorted(_items(store, ALERT), key=lambda item: item['observed_on'], reverse=True)
    return [{key: item[key] for key in ALERT_FIELDS} for item in items]


def _eligible(trial):
    result = trial['result']
    if not result or result['outcome'] == 'uncertain':
        return False
    if result['outcome'] == 'focus':
        return True
    observed = stamp(result['observed_at']).astimezone(risk.MSK).date().isoformat()
    earliest = max(trial.get('local_inspect_from') or '', trial.get('sector_inspect_from') or '')
    return observed >= earliest


def _metrics(trials):
    paired = [t for t in trials if _eligible(t)
              and t['local_status'] and t['sector_status']]
    metrics = {'paired': len(paired)}
    for source in ('local', 'sector'):
        counts = dict(found=0, missed=0, false_signals=0, clear=0)
        for trial in paired:
            signal = trial[source + '_status'] in ('risk', 'check')
            focus = trial['result']['outcome'] == 'focus'
            key = ('found' if signal else 'missed') if focus else ('false_signals' if signal else 'clear')
            counts[key] += 1
        metrics[source] = counts
    return metrics


def overview(directory, store, fid, day=None, now=None):
    today = (now or datetime.now(timezone.utc)).astimezone(risk.MSK).date()
    day = risk._date(day, 'Дата расчёта') if day else today - timedelta(days=1)
    if day >= today:
        raise ValueError('Выберите закончившиеся сутки по московскому времени')
    geometry = _point(fid, directory)
    rules = risk.rules()
    window = [day - timedelta(days=n) for n in range(rules['lookback_days'] - 1, -1, -1)]
    inputs = _farm_inputs(_items(store, risk.RECORDS), fid, window)
    field, treatments, missing, gap, first = inputs
    schedules = risk.node_schedules(store)
    series = [payload for payload in _items(store, risk.SERIES) if payload['fid'] == fid]
    nodes = _series(series, geometry, schedules, first, day)
    deployments, zone_names = [], {}
    for name, moves in schedules.items():
        active = risk.active_node_location(moves, day)
        for move in moves:
            if move['fid'] == fid:
                deployments.append({**move, 'state': 'active' if move == active else
                                    ('planned' if move['starts_on'] > day.isoformat() else 'past')})
        if active and active['fid'] == fid:
            key = (name, active['latitude'], active['longitude'])
            nodes[key]  # Show an installed node even while its first upload is pending.
            zone_names[key] = active['zone_name']
    zones = _assessed_nodes(fid, nodes, window, inputs, zone_names)
    hourly = {date: rows for date, rows in _sector_hours(directory).items() if date <= day}
    sector = _assess_zone(('Сектор ERA5', None, None), {}, window, field, treatments, rules, missing, gap,
                          fid=fid, hourly=hourly, include_diseases=True)
    sector['hourly_days'] = sum(date in hourly for date in window)
    estimates = _estimates(directory, store, fid, nodes, window, field, treatments, rules, missing, gap)
    trials = _trials(store, fid)
    return {'fid': fid, 'date': day.isoformat(), 'max_date': (today - timedelta(days=1)).isoformat(),
            'window_start': window[0].isoformat(), 'crop': field['crop'] if field else None,
            'rules_version': rules['version'], 'zones': zones, 'estimates': estimates, 'sector': sector, 'missing': missing,
            'deployments': sorted(deployments, key=lambda move: (move['starts_on'], move['node_name']), reverse=True),
            'diseases': [{k: item[k] for k in ('id', 'name')} for item in rules['diseases']],
            'trials': trials, 'metrics': _metrics(trials), 'regional_alerts': regional_alerts(store)}


def _move(directory, store, raw, now):
    starts_on = risk._date(raw['starts_on'], 'Дата установки').isoformat()
    node = _label(raw['node_name'], 60, 'Имя узла')
    name = _label(raw['zone_name'], 80, 'Микрозона')
    lat = round(risk._float(raw['latitude'], -90, 90, 'широта'), 7)
    lon = round(risk._float(raw['longitude'], -180, 180, 'долгота'), 7)
    _point(raw['fid'], directory, lat, lon)
    payload = {'fid': raw['fid'], 'node_name': node, 'zone_name': name, 'latitude': lat,
               'longitude': lon, 'starts_on': starts_on}
    return _save(store, risk.NODE_MOVE, [node, starts_on], payload, now)


def _trial_id(raw):
    return digest([raw[key] for key in ('fid', 'date', 'zone_id', 'disease')])[:24]


def _case(directory, store, raw, now, *, coordinates=None):
    data = overview(directory, store, raw['fid'], raw['date'], now)
    zone = next((item for item in data['zones'] if item['id'] == raw['zone_id']), None)
    target = raw.get('disease')
    if coordinates is not None:
        if not zone or coordinates != [zone['longitude'], zone['latitude']]:
            raise ValueError('Точка сигнала изменилась. Откройте микрозону снова.')
        flagged = [item['id'] for item in zone.get('diseases', []) if item['status'] in ('risk', 'check')]
        target = 'septoria' if 'septoria' in flagged else next(iter(flagged), None)
    disease = next((item for item in data['diseases'] if item['id'] == target), None)
    if not zone or not disease or not data['crop']:
        raise ValueError('Для осмотра выберите измеряемую микрозону, загрузите учёт поля и укажите болезнь')

    def signal(item):
        return next((value for value in item.get('diseases', []) if value['id'] == disease['id']), {})

    local, sector = signal(zone), signal(data['sector'])
    case = {**raw, 'disease': disease['id']}
    return {**case, 'id': _trial_id(case), 'planned_at': now.isoformat(), 'zone_name': zone['zone_name'],
              'crop': data['crop'], 'disease_name': disease['name'], 'inspect_by': local.get('inspect_by'),
              'local_inspect_from': local.get('inspect_from'), 'sector_inspect_from': sector.get('inspect_from'),
              'local_status': local.get('status'), 'sector_status': sector.get('status'), 'local_evidence': zone['evidence'],
              'rules_version': data['rules_version']}


def inspection_case(directory, store, fid, selection, coordinates, now):
    if (not isinstance(selection, dict) or set(selection) != {'date', 'zone_id'} or
        not all(isinstance(value, str) and value for value in selection.values()) or coordinates is None):
        raise ValueError('Откройте задачу из карточки измеренной микрозоны')
    return _case(directory, store, {**selection, 'fid': fid}, now, coordinates=coordinates)


def _plan(directory, store, raw, now):
    trial_id = _trial_id(raw)
    previous = next((item for item in _items(store, TRIAL) if item['id'] == trial_id), None)
    if previous:
        return previous
    result = _case(directory, store, raw, now)
    return _save(store, TRIAL, trial_id, result, now, request_fields=raw)


def _outcome(store, raw, now):
    trial = next((item for item in _items(store, TRIAL) if item['id'] == raw['trial_id']), None)
    if not trial or raw['outcome'] not in ('focus', 'clear', 'uncertain') or raw['confirm'] is not True:
        raise ValueError('Подтвердите фактический осмотр и выберите его результат')
    moment = stamp(raw['observed_at'])
    if not stamp(trial['planned_at']).replace(microsecond=0) <= moment <= now:
        raise ValueError('Дата осмотра должна быть после фиксации расчёта и не позже текущего времени')
    payload = {'trial_id': trial['id'], 'outcome': raw['outcome'], 'observed_at': moment.isoformat()}
    return _save(store, OUTCOME, trial['id'], payload, now)


def _alert(store, raw, now):
    if set(raw) != ALERT_FIELDS or raw['schema'] != ALERT_SCHEMA:
        raise ValueError('Загрузите карточку регионального сообщения AgroPulse')
    observed = risk._date(raw['observed_on'], 'Дата обнаружения')
    if observed > now.astimezone(risk.MSK).date():
        raise ValueError('Дата обнаружения не может быть в будущем')
    payload = {**raw, **{key: _label(raw[key], 80, label) for key, label in
                        [('region', 'Район'), ('crop', 'Культура'), ('disease', 'Болезнь')]}}
    return _save(store, ALERT, payload, payload, now)


def save(directory, store, raw, now=None):
    now = now or datetime.now(timezone.utc)
    if not isinstance(raw, dict) or set(raw) != {'action', 'payload'} or not isinstance(raw['payload'], dict):
        raise ValueError('Некорректная запись пилота')
    action, payload = raw['action'], raw['payload']
    keys = set(payload)
    if action == 'move' and keys == {'fid', 'node_name', 'zone_name', 'latitude', 'longitude', 'starts_on'}:
        return _move(directory, store, payload, now)
    if action == 'plan' and keys == {'fid', 'date', 'zone_id', 'disease'}:
        return _plan(directory, store, payload, now)
    if action == 'outcome' and keys == {'trial_id', 'outcome', 'observed_at', 'confirm'}:
        return _outcome(store, payload, now)
    if action == 'import-alert' and keys == ALERT_FIELDS:
        return _alert(store, payload, now)
    raise ValueError('Неизвестное действие пилота')
