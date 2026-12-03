"""Pin field 20's morning evidence in the working journal and link actual visits to it."""

from datetime import date, datetime, timezone
import math
import re

from shapely.geometry import Point, shape

from . import farm_scouting as scout
from . import sensor_siting
from .field_risk import MSK, field20_boundary
from .field_store import digest, stamp


FIELD = '20'
SEASON = 2027
BOUNDARY = 'A20-862'
ISSUE = 'field20_morning_issue'
OUTCOMES = {'found': 'observed_change', 'clear': 'nothing_notable', 'uncertain': 'unclear'}
DISPLAY_OUTCOMES = {v: k for k, v in OUTCOMES.items()}


def card_version(card):
    """Keep the evidence version stable across refreshes and presentation changes."""
    evidence = {k: v for k, v in card.items() if k not in {'as_of', 'card_version', 'history', 'inspections'}}
    if 'zones' in evidence:
        # The underlying hourly inputs already have a digest on each zone.
        evidence['zones'] = [{k: v for k, v in zone.items() if k != 'leaf_wet_days'} for zone in evidence['zones']]
    return digest(evidence)


def _issue_response(record):
    issue = record['payload'][ISSUE]
    return {'issue_id': record['id'], 'issued_at': record['recorded_at_utc'],
            **{k: issue[k] for k in ('point_id', 'zone_name', 'inspection_kind', 'signal_date')}}


def prepare(directory, store, raw, now=None, *, training_context=None):
    """Explicitly start a visit. Only server-calculated, current evidence may be pinned."""
    from .field20_morning import morning

    now = now or datetime.now(timezone.utc)
    if not isinstance(raw, dict) or set(raw) != {'date', 'card_version', 'point_id'}:
        raise ValueError('Выберите дату карточки и точку осмотра')
    iso = raw['date']
    if not isinstance(iso, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', iso):
        raise ValueError('Укажите дату карточки в формате ГГГГ-ММ-ДД')
    day = date.fromisoformat(iso)
    if day > now.astimezone(MSK).date():
        raise ValueError('Начать осмотр по карточке будущего дня пока нельзя')
    card = morning(directory, store, day, now=now, training_context=training_context)
    version = card_version(card)
    if raw['card_version'] != version:
        raise ValueError('Данные карточки изменились. Обновите её и снова выберите точку.')
    if (str(card['field']) != FIELD or card['season'] != SEASON or card['field_id'] != BOUNDARY
            or card['date'] != iso):
        raise ValueError('Не подтверждена привязка поля №20 к карте для этого осмотра')
    zone = next((p for p in card['zones'] if p['id'] == raw['point_id']), None)
    point = zone
    if zone is None and card.get('manual_point') and card['manual_point']['id'] == raw['point_id']:
        point = card['manual_point']
    if point is None:
        raise ValueError('Выберите существующую точку на карте поля №20')
    coordinates = (point['longitude'], point['latitude'])
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in coordinates):
        raise ValueError('Координаты точки недоступны')
    boundary = (training_context[1] if training_context is not None
                else field20_boundary(sensor_siting.imported_boundaries(directory)))
    if not boundary:
        raise ValueError('Проверенный контур поля №20 недоступен')
    if not shape(boundary['geometry']).covers(Point(*coordinates)):
        raise ValueError('Выберите точку внутри контура поля №20')
    x, y = scout.TO_UTM.transform(*coordinates)
    # Neighbouring sensors can share a satellite grid cell but must keep separate visit histories.
    place_id = f'{BOUNDARY}-{digest([point["id"], *coordinates])[:24]}'
    place = {'id': place_id, 'fragment': BOUNDARY, 'longitude': coordinates[0], 'latitude': coordinates[1],
             'utm_x': x, 'utm_y': y, 'source': 'field20_morning_map_point'}
    status = zone['status'] if zone else ('no_data' if card['status'] == 'no_data' else None)
    kind = 'signal' if status in ('risk', 'check') else 'independent'
    issue = {'field': FIELD, 'season': SEASON, 'point_id': point['id'], 'zone_name': point['name'],
             'inspection_kind': kind, 'signal_date': iso, 'signal_status': status,
             'point': point, 'card_version': version,
             'card': {k: v for k, v in card.items() if k not in ('card_version', 'history', 'inspections')}}
    title = 'Проверить сигнал' if kind == 'signal' else 'Самостоятельный осмотр'
    payload = {'place': place, 'actor': 'Ответственный не указан', 'planned_date': day.isoformat(),
               'objective': f'{title} · поле №20 · {point["name"]}', 'evidence': None, 'period': None,
               'metric': None, 'place_evidence': None, 'confirmed_boundary': False,
               'purpose': 'field20_morning_visit', ISSUE: issue}
    # A double click, two tabs, or a retried response pins one issue for this exact version and place.
    request = {**raw, 'request_id': digest({'kind': ISSUE, **raw})[:32]}
    return _issue_response(scout._append(store, scout.TASK, request, payload, now))


def validate_visit(task, raw, observed_at):
    """Shared by the morning card and the existing scouting visit (including offline sync)."""
    issue = task['payload'].get(ISSUE)
    if not issue:
        return
    scout._text(raw['follow_up'], 2000, 'Запишите решение агронома после осмотра поля №20')
    observed_day = observed_at.astimezone(MSK).date().isoformat()
    if not issue['signal_date'] <= observed_day <= issue['card']['max_date']:
        raise ValueError('Укажите время реального осмотра от даты выбранной карточки до конца сезона')
    if issue['inspection_kind'] == 'signal' and observed_at < stamp(task['recorded_at_utc']):
        raise ValueError('Осмотр по сигналу должен быть после его получения. Для более раннего визита выберите самостоятельный осмотр.')


def _inspection(visit, task):
    p = visit['payload']
    issue = task['payload'][ISSUE]
    return {**_issue_response(task), **({'training': True} if p.get('training_visit_confirmed') else {}),
            'id': visit['id'], 'field': FIELD, 'season': SEASON,
            'signal_status': issue['signal_status'], 'field_status': issue['card']['status'],
            'card_version': issue['card_version'],
            'point': {'longitude': p['place']['longitude'], 'latitude': p['place']['latitude']},
            'observed_at': p['observed_at_utc'], 'recorded_at': visit['recorded_at_utc'],
            'actor': p['actor'], 'outcome': DISPLAY_OUTCOMES.get(p['outcome'], p['outcome']),
            'notes': p['notes'], 'decision': p['follow_up'],
            'reasons': issue['point'].get('reasons', []),
            'missing': list(dict.fromkeys([*issue['card'].get('missing', []),
                                          *issue['point'].get('missing', [])]))}


def save_visit(store, raw, now=None, *, training=False):
    confirmation = 'training_visit_confirmed' if training else 'real_visit_confirmed'
    expected = {'request_id', 'issue_id', 'point_id', 'observed_at', 'actor', 'outcome',
                'notes', 'decision', confirmation}
    if not isinstance(raw, dict) or set(raw) != expected:
        raise ValueError('Заполните результат осмотра и решение агронома')
    task = next((t for t in store.records(scout.TASK, scout.STREAM)
                 if t['id'] == raw['issue_id'] and ISSUE in t['payload']), None)
    if not task or raw['point_id'] != task['payload'][ISSUE]['point_id']:
        raise ValueError('Осмотр должен относиться к выбранному месту и сохранённой карточке поля №20')
    if not isinstance(raw['outcome'], str) or raw['outcome'] not in OUTCOMES:
        raise ValueError('Выберите результат осмотра поля')
    visit = scout.save_visit(store, {
        'request_id': raw['request_id'], 'task_id': task['id'], 'observed_at': raw['observed_at'],
        'actor': raw['actor'], 'outcome': OUTCOMES[raw['outcome']], 'notes': raw['notes'],
        'follow_up': raw['decision'], confirmation: raw[confirmation], 'photos': []
    }, now, training=training)
    return _inspection(visit, task)


def history(store):
    tasks = {t['id']: t for t in store.records(scout.TASK, scout.STREAM) if ISSUE in t['payload']}
    rows = [_inspection(v, tasks[v['payload']['task_id']]) for v in store.records(scout.VISIT, scout.STREAM)
            if v['payload']['task_id'] in tasks]
    # Entries from the exercise can have the exact same scenario clock. Prefer the last appended visit.
    return sorted(reversed(rows), key=lambda row: (row['observed_at'], row['recorded_at']), reverse=True)
