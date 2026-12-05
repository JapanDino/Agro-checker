"""Factual desk read views over the archived outline and canonical journal."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from math import isfinite
from urllib.parse import urlencode

from . import agronomist_desk as desk, farm_scouting as scout, farm_workspace as workspace, field_risk
from . import scouting_field_context as context, sensor_siting
from .field_store import stamp

FIELD = desk.API + '/field'
SUMMARY = desk.API + '/summary'
FARM_TIME = timezone(timedelta(hours=3))
OPERATION_TITLES = {
    'tillage': 'Обработка почвы', 'fertilization': 'Внесение удобрений', 'sowing': 'Сев',
    'crop_protection': 'Защита растений', 'harvest': 'Уборка',
}


def journal_url(fid, task_id=None, *, visit_id=None):
    route = {'area': fid}
    if task_id is not None:
        route['task'] = task_id
        if visit_id is None:
            route['action'] = 'inspect'
        else:
            route['visit'] = visit_id
    return '/scouting/inspections?' + urlencode({'field': fid}) + '#history?' + urlencode(route)


def _mapped_fields(directory):
    try:
        status, package, _, _ = context._mapped_package(directory)
        if status != 'ready':
            return {}
        fields = package['fields']
        counts = Counter(row['map_match']['fid'] for row in fields)
        return {row['map_match']['fid']: row for row in fields
                if counts[row['map_match']['fid']] == 1
                and row['map_match'].get('use_scouting_fid_as_field_context') is True}
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def _real_visits(store, connection=None):
    return [row for row in store.records(scout.VISIT, scout.STREAM, connection=connection)
            if row['payload'].get('real_visit_confirmed') is True
            and row['payload'].get('training_visit_confirmed') is not True]


def _inspection_event(fid, row, radar_checks):
    visit = row['payload']
    point = visit.get('observed_location')
    observed_location = None
    if point is not None:
        observed_location = {'latitude': point['latitude'], 'longitude': point['longitude'],
                             'source': point['source']}
        if 'accuracy_m' in point:
            observed_location['accuracyM'] = point['accuracy_m']
    photos = [{'url': f"/api/scouting/visits/{row['id']}/photos/{photo['id']}", 'name': photo['original_name']}
              for photo in visit['photos']]
    outcome = visit['outcome']
    event = {
        'date': stamp(visit['observed_at_utc']).astimezone(FARM_TIME).date().isoformat(),
        'kind': 'inspection',
        'title': scout.VISIT_OUTCOMES[outcome] if outcome == 'not_checked' else 'Осмотр участка',
        'notes': visit['notes'], 'outcome': outcome, 'result': scout.VISIT_OUTCOMES[outcome],
        'observedLocation': observed_location, 'photos': photos,
        'detailUrl': journal_url(fid, visit['task_id'], visit_id=row['id']),
    }
    if 'moisture_check' in visit:
        values = visit['moisture_check']
        event['moistureCheck'] = {
            'depthCm': values['depth_cm'], 'pointAPct': values['point_a_pct'],
            'pointBPct': values['point_b_pct'],
        }
        if radar_check := radar_checks.get(visit['task_id']):
            event['radarCheck'] = radar_check
    return event


def _area(value):
    return value if type(value) in (float, int) and isfinite(value) and value > 0 else None


def _operation(event):
    details = event.get('details') or {}
    notes = next((details[key] for key in ('method', 'product', 'products', 'cultivar_or_hybrid')
                  if isinstance(details.get(key), str) and details[key].strip()), '')
    return {'date': event['date'], 'kind': 'operation',
            'title': OPERATION_TITLES.get(event.get('type'), 'Работа по журналу хозяйства'),
            'notes': notes}


def _journal_imports(store, connection=None):
    full, scoped = None, {}
    for row in store.records(field_risk.RECORDS, field_risk.STREAM, connection=connection):
        payload = row['payload']
        if payload.get('source') != 'manual_upload_unverified':
            continue
        if payload.get('field_scope'):
            scoped[payload['field_scope']] = payload
        else:
            full = payload
            scoped.clear()
    if full is None:
        return list(scoped.values())
    remaining = {kind: [entry for entry in full[kind] if entry['id'] not in scoped]
                 for kind in ('fields', 'treatments', 'foci')}
    return [remaining, *scoped.values()]


def _uploaded_field(fid, imports):
    seasons, events = {}, {}
    for payload in imports:
        for row in payload['fields']:
            if row['id'] != fid:
                continue
            sowing = row['sowing_date']
            seasons[sowing] = row['crop']
            events['sow', sowing] = {'date': sowing, 'kind': 'operation', 'title': 'Сев по таблице хозяйства',
                                     'notes': row['crop']}
            for phase in row['phases']:
                events['phase', sowing, phase['date']] = {
                    'date': phase['date'], 'kind': 'observation', 'title': 'Фаза роста по таблице хозяйства',
                    'notes': phase['phase'],
                }
        for row in payload['treatments']:
            if row['id'] == fid:
                key = ('treatment', row['date'], row['product'].casefold() or row['kind'])
                recorded_none = row['kind'] == field_risk.NO_FUNGICIDE
                events[key] = {'date': row['date'], 'kind': 'observation' if recorded_none else 'operation',
                               'title': ('Без фунгицида по таблице хозяйства' if recorded_none
                                         else 'Обработка по таблице хозяйства'),
                               'notes': '' if recorded_none else row['product'] or row['kind']}
        for row in payload['foci']:
            if row['id'] == fid:
                events['focus', row['date'], row['disease'].casefold()] = {
                    'date': row['date'], 'kind': 'observation', 'title': 'Отметка об очаге из таблицы хозяйства',
                    'notes': row['disease'],
                }
    latest_sowing = max(seasons, default=None)
    return seasons.get(latest_sowing), latest_sowing, list(events.values())


def field(store, directory, fid):
    _, _, feature, _ = scout.fragment(fid)
    contour = feature['properties']
    farm = _mapped_fields(directory).get(fid, {})
    boundary = sensor_siting.imported_boundaries(directory).get(fid, {}).get('properties', {})
    farm_area = _area(farm.get('reported_area_ha')) or _area(boundary.get('area_ha'))
    approximate_area = _area(contour.get('traced_area_ha'))
    journal_crop = farm.get('crop_2025')
    map_crop = boundary.get('crop_2025')
    uploaded_crop, sowing_date, uploaded_events = _uploaded_field(fid, _journal_imports(store))
    crop_source = (f'Таблица хозяйства · сев {datetime.fromisoformat(sowing_date):%d.%m.%Y}' if uploaded_crop
                   else 'Журнал хозяйства · сезон 2025' if journal_crop
                   else 'Карта хозяйства · сезон 2025' if map_crop else None)
    events = [_operation(row) for row in farm.get('operations', [])]
    events.extend(uploaded_events)
    visits = [row for row in _real_visits(store) if row['payload']['place']['fragment'] == fid]
    visits.sort(key=lambda row: (stamp(row['payload']['observed_at_utc']), stamp(row['recorded_at_utc'])), reverse=True)
    measured_tasks = {row['payload']['task_id'] for row in visits if 'moisture_check' in row['payload']}
    radar_checks = ({row['id']: row['payload'].get('radar_check') for row in store.records(scout.TASK, scout.STREAM)
                     if row['id'] in measured_tasks} if measured_tasks else {})
    events.extend(_inspection_event(fid, row, radar_checks) for row in visits)
    events.sort(key=lambda event: event['date'], reverse=True)
    return {
        'fieldId': fid, 'areaHa': farm_area or approximate_area,
        'areaSource': 'farm' if farm_area else 'approximate' if approximate_area else None,
        'crop': uploaded_crop or journal_crop or map_crop or None, 'cropSource': crop_source,
        'boundaryConfirmed': boundary.get('boundary_confirmed') is True or contour.get('confirmed_boundary') is True,
        'hasFarmContext': bool(farm or boundary or uploaded_events), 'events': events, 'journalUrl': journal_url(fid),
        'mapUrl': '/scouting#map?' + urlencode({'area': fid}),
    }


def _plan(row, tasks, completed, farm_names):
    payload = row['payload']
    assigned = [tasks[task_id] for task_id in payload['task_ids']]
    dates = {task['planned_date'] for task in assigned}
    planned = next(iter(dates)) if len(dates) == 1 else None
    fields = []
    for task_id, task in zip(payload['task_ids'], assigned):
        fid = task['place']['fragment']
        fields.append({
            'id': fid, 'label': farm_names.get(fid, f'Участок {fid}'), 'action': task['objective'],
            'taskId': task_id, 'done': task_id in completed, 'inspectionUrl': journal_url(fid, task_id),
        })
    return {'id': row['id'], 'title': payload['title'],
            'date': planned or None,
            'fields': fields, 'exportUrl': '/api/scouting/plans/export?' + urlencode({'id': row['id']})}


def _training_task(row):
    return row['payload'].get('field20_morning_issue', {}).get('card', {}).get('training') is True


def summary(store, directory):
    with store.connect() as connection:
        connection.execute('BEGIN')
        tasks = {row['id']: row['payload'] for row in store.records(scout.TASK, scout.STREAM, connection=connection)
                 if not _training_task(row)}
        visits = [row for row in _real_visits(store, connection) if row['payload']['task_id'] in tasks]
        plans = workspace.plans(store, connection=connection)
        imports = _journal_imports(store, connection)

    latest = {}
    for row in sorted(visits, key=lambda row: (stamp(row['payload']['observed_at_utc']),
                                               datetime.fromisoformat(row['recorded_at_utc']))):
        latest[row['payload']['task_id']] = row['payload']
    completed = {task_id for task_id, visit in latest.items()
                 if not tasks[task_id].get('radar_check') and visit['outcome'] != 'not_checked'}
    completed.update(row['payload']['task_id'] for row in visits if 'moisture_check' in row['payload'])
    known = scout.archive()[2].keys()
    boundaries = sensor_siting.imported_boundaries(directory)
    farm_fields = _mapped_fields(directory).keys() | boundaries.keys()
    farm_fields.update(row['id'] for payload in imports for kind in ('fields', 'treatments', 'foci') for row in payload[kind])
    farm_names = {fid: f"Поле № {feature['properties']['field']}" for fid, feature in boundaries.items()}
    return {
        'openTasks': len(tasks) - len(completed),
        'inspections': sum(row['payload']['outcome'] != 'not_checked' for row in visits),
        'plans': [_plan(row, tasks, completed, farm_names) for row in reversed(plans)
                  if all(task_id in tasks for task_id in row['payload']['task_ids'])],
        'farmContextAvailable': bool(known & farm_fields),
    }
