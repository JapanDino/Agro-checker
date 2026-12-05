"""Read-only archived field trends and separate feedback on review suggestions."""
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from math import isfinite
import re
from urllib.parse import urlencode

from . import farm_scouting as scout, farm_workspace as workspace, guided_advice, scouting_review
from .field_store import digest, stamp

API = '/api/workstation/desk'
FEEDBACK = API + '/feedback'
DEFAULT_FIELD = 'R11'
FEEDBACK_KIND = 'desk_notice_feedback'
STATES = frozenset({'checking', 'confirmed', 'false_alarm', 'later'})
NOTICE_ID = re.compile(r'(R[0-9]{2})-[a-f0-9]{32}')
FEEDBACK_VERSION = re.compile(r'[a-f0-9]{32}')
FRESH_FOR = timedelta(days=7)


class StaleNotice(ValueError):
    pass


def _field(fid):
    if not isinstance(fid, str) or fid not in scout.archive()[2]:
        raise ValueError('Выберите участок из списка')
    return {'id': fid, 'label': f'Участок {fid}'}


def _value(row, key):
    value = (row.get(key) or {}).get('base')
    return value if type(value) in (int, float) and isfinite(value) else None


def _daily_rows(fid, preferred=()):
    """Only one comparable processing baseline. Preserve cloudy scene dates."""
    _, archive, _, _ = scout.archive()
    ready = [row for row in archive['features'][fid]['history']
             if row['source_status'] == 'ready' and row.get('processing_baseline')]

    def valid_count(row):
        return sum(_value(row, key) is not None for key in ('ndvi', 'ndmi'))

    latest = max([row for row in ready if valid_count(row)] or ready,
                 key=lambda row: row['acquired_at_utc'], default=None)
    if latest is None:
        return []

    dates = {}
    for row in ready:
        if row['processing_baseline'] != latest['processing_baseline']:
            continue
        day = row['acquired_at_utc'][:10]
        rank = (valid_count(row), row['id'] in preferred, row['coverage'], row['acquired_at_utc'], row['id'])
        if day not in dates or rank > dates[day][0]:
            dates[day] = rank, row
    return [row for _, row in sorted(dates.values(), key=lambda value: value[1]['acquired_at_utc'])]


def _latest_pair(fid, daily):
    usable = [row for row in daily
              if _value(row, 'ndvi') is not None and _value(row, 'ndmi') is not None]
    if len(usable) < 2:
        return None, None
    after = usable[-1]
    end = date.fromisoformat(after['acquired_at_utc'][:10])
    for before in reversed(usable[:-1]):
        gap = (end - date.fromisoformat(before['acquired_at_utc'][:10])).days
        if gap > 21:
            break
        if before['period'] != after['period'] or gap < 2:
            continue
        detail = workspace.area_detail(fid, after['period'], before['id'], after['id'])
        if detail['pair'] is not None:
            return after['period'], detail['pair']
    return None, None


def _last_usable(daily):
    return next((row['acquired_at_utc'] for row in reversed(daily)
                 if _value(row, 'ndvi') is not None and _value(row, 'ndmi') is not None), None)


def _after(acquired, comparison):
    return acquired is not None and (comparison is None or stamp(acquired) > stamp(comparison['after']['at']))


def _fresh(notice, now):
    return notice['_measuredChange'] and timedelta(0) <= now - stamp(notice['_acquiredAt']) < FRESH_FOR


def _notice_view(notice, feedback, now):
    fresh = _fresh(notice, now)
    return {**{key: value for key, value in notice.items() if not key.startswith('_')},
            'fresh': fresh,
            'expiresAt': (stamp(notice['_acquiredAt']) + FRESH_FOR).isoformat() if fresh else None,
            **_feedback(feedback.get(notice['id']))}


def _notice(fid, row_pair, historical_model, horizon):
    coverage = row_pair['coverage']
    if coverage < .70:
        return None, 0
    notable = []
    for key, name in [('ndmi', 'показатель влаги растений'),
                      ('ndvi', 'показатель зелёности растений')]:
        metric = row_pair['metrics'][key]
        delta = metric['base']
        if metric['robust'] and abs(delta) >= metric['tolerance']:
            notable.append((delta, name, key))
    if not notable and historical_model is not True:
        return None, 0

    before, after = (row_pair[key]['at'][:10] for key in ('before', 'after'))
    from_day, to_day = (date.fromisoformat(day).strftime('%d.%m.%Y') for day in (before, after))
    magnitude = 0
    metric_key = 'ndvi'
    if notable:
        delta, name, key = max(notable, key=lambda item: abs(item[0]))
        metric_key = key
        magnitude = abs(delta)
        direction = 'вырос' if delta > 0 else 'снизился'
        size = f'{magnitude:.2f}'.replace('.', ',')
        reason = (f'На снимках от {from_day} и {to_day} {name} {direction} на {size}. '
                  f'Сопоставимо {coverage:.0%} контура.')
        if key == 'ndmi':
            title = 'Изменение влаги растений на снимках'
            action = ('При плановом объезде сравните влажность почвы в двух зонах участка.' if delta > 0
                      else 'Сравните влажность почвы на одинаковой глубине в двух зонах участка.')
        else:
            title = 'Изменение зелёности растений на снимках'
            action = 'Сравните растения в двух зонах участка и отметьте фазу роста.'
    else:
        title = 'Архивная подсказка по участку'
        reason = f'Для расчёта использованы снимки от {from_day} и {to_day}.'
        action = 'На плановом объезде сравните растения на участке и рядом с ним.'

    if historical_model is not None:
        start, end = horizon
        relative = ('У этого участка сигнал был одним из самых сильных.' if historical_model
                    else 'У других участков сигнал был сильнее.')
        reason += (f' Архивная модель оценивала возможное снижение зелёности или влаги растений '
                   f'на снимках через {start}–{end} дней. {relative}')

    contour = scout.archive()[2][fid]
    identity = {
        'rule': 'archived-sentinel-review-v1', 'fid': fid,
        'contour': contour['geometry'], 'working_band_m': contour['properties']['working_band_m'],
        'scenes': [row_pair[key]['id'] for key in ('before', 'after')],
        'source_hashes': [row_pair['source_hashes'][f'{key}_indices'] for key in ('before', 'after')],
    }
    if historical_model is not None:
        identity['model'] = {'ranked': historical_model, 'horizon': horizon}
    version = digest(identity)
    return ({'id': f'{fid}-{version[:32]}', 'fieldId': fid, 'fieldLabel': f'Участок {fid}',
             'title': title, 'reason': reason, 'date': after, 'action': action, '_metric': metric_key}, magnitude)


def _release_identity(now):
    try:
        saved = scouting_review.latest_release(now, scouting_review.STUDY)
        if saved is not None:
            return saved[0]['sha256'], scouting_review.instant(saved[0]['payload']['issued_at_utc'])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None, None


@lru_cache(maxsize=4)
def _snapshot(archive_version, release_version, as_of):
    items = {}
    ranks = {}
    for fid in scout.archive()[2]:
        archived = guided_advice.archived_input(fid, as_of) if as_of is not None else None
        pinned = tuple(archived['pair'][side]['id'] for side in ('before', 'after')) if archived else ()
        daily = _daily_rows(fid, pinned)
        pair = archived['pair'] if archived else None
        # If the local archive already has a later usable observation, compare
        # current archive entries and omit the old model rather than mixing inputs.
        if pair is not None and _after(_last_usable(daily), pair):
            pair = archived = None
        verdict = guided_advice._read_model(archived)
        if archived:
            period = archived['period']
        else:
            period, pair = _latest_pair(fid, daily)
        notice = None
        if pair:
            horizon = archived['horizon'] if archived else None
            notice, magnitude = _notice(fid, pair, verdict, horizon)
            if notice:
                evidence = notice['_taskEvidence'] = {
                    'period': period, 'before': pair['before']['id'], 'after': pair['after']['id'],
                    'version': pair['version'], 'relative': None, 'metric': notice.pop('_metric'),
                }
                query = {'area': fid, **{key: evidence[key] for key in ('period', 'metric', 'before', 'after')}}
                notice['comparisonUrl'] = '/scouting#changes?' + urlencode(query)
                notice['_acquiredAt'] = pair['after']['at']
                notice['_measuredChange'] = magnitude > 0
                ranks[fid] = (verdict is True, notice['date'], magnitude)
        points = [{'date': row['acquired_at_utc'][:10], 'ndvi': _value(row, 'ndvi'),
                   'ndmi': _value(row, 'ndmi')} for row in daily]
        items[fid] = points, notice

    return items, ranks


def _items(now):
    version = scout.archive()[1]['_scouting_version']
    release, as_of = _release_identity(now)
    items, ranks = _snapshot(version, release, as_of)
    ranked = sorted(ranks, key=ranks.get, reverse=True)
    current = sorted((fid for fid in ranks if _fresh(items[fid][1], now)),
                     key=lambda fid: ranks[fid][1:], reverse=True)
    if current:
        return items, current

    # When no checks are due, show a short set of archive examples.
    examples = [fid for fid in ranked if fid != DEFAULT_FIELD]
    if DEFAULT_FIELD in ranks:
        return items, examples[:3] + [DEFAULT_FIELD]
    return items, examples[:4]


def _feedback(event):
    return {'feedback': event['payload']['feedback'] if event else None,
            'feedbackVersion': event['id'] if event else None}


def _current_advice(fid, archived, pair, outcome, ground):
    notice, _ = _notice(fid, pair, None, None) if pair is not None and archived is None else (None, 0)
    return guided_advice.advice(archived, outcome, ground, observation=(pair, notice) if notice else None)


def _next_from_inspection(store, fid, daily, now):
    visits = (row['payload'] for row in reversed(store.records(scout.VISIT, scout.STREAM))
              if row['payload']['place']['fragment'] == fid and row['payload'].get('real_visit_confirmed') is True
              and row['payload'].get('training_visit_confirmed') is not True)
    latest = max(visits, key=lambda visit: stamp(visit['observed_at_utc']), default=None)
    if latest is None:
        return None
    day = stamp(latest['observed_at_utc']).astimezone(scouting_review.MOSCOW).date()
    last = _last_usable(daily)
    if last and day < stamp(last).astimezone(scouting_review.MOSCOW).date():
        return None
    archived = guided_advice.archived_input(fid, now)
    pair = archived['pair'] if archived else None
    if _after(last, pair):
        archived = None
        _, pair = _latest_pair(fid, daily)
    recommendation = _current_advice(fid, archived, pair, latest['outcome'], latest.get('ground_moisture'))
    return {'date': day.isoformat(), 'action': recommendation['action'], 'reason': recommendation['explanation']}


def context(store, fid, token, now=None):
    field = _field(fid)
    now = now or datetime.now(timezone.utc)
    items, notice_fields = _items(now)
    feedback = {row['payload']['notice_id']: row
                for row in store.records(FEEDBACK_KIND)}
    notices = [items[notice_field][1] for notice_field in notice_fields]
    notices.sort(key=lambda notice: notice['fieldId'] != fid)
    daily = _daily_rows(fid)
    return {'token': token, 'fields': [_field(key) for key in sorted(items)], 'field': field,
            'series': items[fid][0], 'nextFromInspection': _next_from_inspection(store, fid, daily, now),
            'archiveVersion': scout.archive()[1]['_scouting_version'],
            'latestUsableAt': _last_usable(daily),
            'notices': [_notice_view(notice, feedback, now) for notice in notices]}


def save_feedback(store, body, now=None):
    if not isinstance(body, dict) or body.keys() != {'id', 'feedback', 'expected'}:
        raise ValueError('Выберите подсказку и отметку')
    key, state, expected = body['id'], body['feedback'], body['expected']
    match = NOTICE_ID.fullmatch(key) if isinstance(key, str) else None
    if match is None or not isinstance(state, str) or state not in STATES:
        raise ValueError('Выберите подсказку и отметку из списка')
    if expected is not None and (not isinstance(expected, str) or not FEEDBACK_VERSION.fullmatch(expected)):
        raise ValueError('Обновите отметку перед сохранением')
    fid = _field(match[1])['id']
    now = now or datetime.now(timezone.utc)
    items, notice_fields = _items(now)
    _, notice = items[fid]
    if fid not in notice_fields or notice['id'] != key:
        raise StaleNotice('Подсказка изменилась. Обновите рабочий стол.')
    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        events = store.records(FEEDBACK_KIND, fid, connection=connection)
        prior = next((event for event in reversed(events)
                      if event['payload']['notice_id'] == key), None)
        prior_feedback = _feedback(prior)
        if prior_feedback['feedback'] != state:
            if prior_feedback['feedbackVersion'] != expected:
                raise StaleNotice('Отметка уже изменилась. Обновите рабочий стол.')
            prior = store.append(FEEDBACK_KIND, fid, {'notice_id': key, 'feedback': state}, now, connection)
    return {'id': key, **_feedback(prior)}
