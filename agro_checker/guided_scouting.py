"""Small guided inspection API over the existing Sentinel archive and field journal."""
from datetime import datetime, timezone
import re
from urllib.parse import urlencode

from . import agronomist_desk as desk, farm_scouting as scout, farm_workspace as workspace, guided_advice
from .field_store import digest, stamp

API = '/api/workstation/guided'
INSPECTIONS = API + '/inspections'
ADVICE = API + '/advice'
PERIOD = 'recent2026'
DEFAULT_FIELD = 'R11'
NO_COMPARISON = 'Для последнего пригодного снимка пока нет подходящей пары для сравнения.'

OUTCOMES = {
    'observed_change': 'Изменение замечено.',
    'nothing_notable': 'Заметных изменений нет.',
    'unclear': 'Результат осмотра неясен.',
    'not_checked': 'Участок не удалось осмотреть.',
}
GROUND = {
    'dry': 'сухо',
    'normal': 'обычная влажность',
    'wet': 'сыро',
}
REQUEST_FIELDS = {
    'requestId', 'fieldId', 'evidenceVersion', 'actor', 'observedAt',
    'outcome', 'groundMoisture', 'notes', 'confirmed',
}


class StaleEvidence(ValueError):
    pass


def _field(fid):
    if not isinstance(fid, str) or fid not in scout.archive()[2]:
        raise ValueError('Выберите участок из списка')
    return {'id': fid, 'label': f'Участок {fid}'}


def _selected_pair(fid, as_of=None):
    archived = guided_advice.archived_input(fid, as_of)
    if archived is not None:
        pinned = tuple(archived['pair'][side]['id'] for side in ('before', 'after'))
        daily = desk._daily_rows(fid, pinned)
        if desk._after(desk._last_usable(daily), archived['pair']):
            period, pair = desk._latest_pair(fid, daily)
            if pair is not None:
                return period, pair, None, None
            return archived['period'], None, NO_COMPARISON, None
        return archived['period'], archived['pair'], None, archived
    dates = workspace.catalog(PERIOD)['default']
    if dates is None:
        return PERIOD, None, 'В архиве пока нет двух подходящих снимков для сравнения.', None
    detail = workspace.area_detail(fid, PERIOD, **dates)
    daily = desk._daily_rows(fid)
    if desk._after(desk._last_usable(daily), detail['pair']):
        period, pair = desk._latest_pair(fid, daily)
        if pair is not None:
            return period, pair, None, None
        return PERIOD, None, NO_COMPARISON, None
    return PERIOD, detail['pair'], detail.get('unavailable_reason'), None


def _version(fid, period, pair):
    if pair is None:
        return None
    return digest({'field': fid, 'archive': pair['version'], 'period': period,
                   'before': pair['before']['id'], 'after': pair['after']['id'],
                   'sources': pair['source_hashes']})


def context(fid, token):
    field = _field(fid)
    period, pair, unavailable, _ = _selected_pair(fid)
    satellite = None
    if pair:
        query = urlencode({'fid': fid, 'period': period, 'before': pair['before']['id'],
                           'after': pair['after']['id'], 'key': 'ndmi', 'side': 'delta'})
        satellite = {
            'beforeDate': pair['before']['at'][:10],
            'afterDate': pair['after']['at'][:10],
            'ndmiDelta': pair['metrics']['ndmi']['base'],
            'ndmiReliable': bool(pair['metrics']['ndmi']['robust']),
            'ndviDelta': pair['metrics']['ndvi']['base'],
            # Share of pixels in the approximate contour usable on both dates.
            'coveragePercent': pair['coverage'] * 100,
            'imageUrl': '/api/scouting/map?' + query,
            'version': _version(fid, period, pair),
        }
    fields = [{'id': key, 'label': f'Участок {key}'} for key in sorted(scout.archive()[2])]
    return {'token': token, 'fields': fields, 'field': field, 'satellite': satellite,
            'unavailableReason': unavailable}


def inspection_advice(fid, version, outcome=None, ground=None):
    _field(fid)
    if outcome is not None and outcome not in OUTCOMES:
        raise ValueError('Выберите результат осмотра')
    if ground is not None and (ground not in GROUND or outcome == 'not_checked'):
        raise ValueError('Укажите состояние почвы только после осмотра')
    period, pair, _, archived = _selected_pair(fid)
    if _version(fid, period, pair) != version:
        raise StaleEvidence('Снимки обновились. Загрузите участок заново, чтобы получить совет.')
    return desk._current_advice(fid, archived, pair, outcome, ground)


def _request(store, kind, request_id, connection):
    return next((row for row in store.records(kind, scout.STREAM, connection=connection)
                 if row['payload'].get('request_id') == request_id), None)


def save_inspection(store, value, now=None):
    if not isinstance(value, dict) or value.keys() != REQUEST_FIELDS:
        raise ValueError('Проверьте поля осмотра')
    now = now or datetime.now(timezone.utc)
    request_id = value['requestId']
    if not isinstance(request_id, str) or not re.fullmatch('[a-f0-9]{32}', request_id):
        raise ValueError('Откройте форму осмотра заново')
    fid = _field(value['fieldId'])['id']
    evidence = value['evidenceVersion']
    if evidence is not None and (not isinstance(evidence, str) or not re.fullmatch('[a-f0-9]{64}', evidence)):
        raise ValueError('Обновите снимки перед сохранением')
    if value['confirmed'] is not True:
        raise ValueError('Подтвердите, что сохраняете результат реального осмотра')
    actor = scout._text(value['actor'], 120, 'Укажите имя автора осмотра')
    notes = scout._text(value['notes'], 2000, 'Сократите заметку до 2000 символов', optional=True)
    observed_at = stamp(value['observedAt'])
    if observed_at > now or observed_at.year < 2000:
        raise ValueError('Укажите прошедшую дату осмотра, начиная с 2000 года')
    outcome, ground = value['outcome'], value['groundMoisture']
    if not isinstance(outcome, str) or outcome not in OUTCOMES:
        raise ValueError('Выберите результат осмотра')
    if ground is not None and (not isinstance(ground, str) or ground not in GROUND or outcome == 'not_checked'):
        raise ValueError('Укажите состояние почвы только после осмотра')

    lines = [OUTCOMES[outcome]]
    if ground is not None:
        lines.append(f'Почва при осмотре — {GROUND[ground]}.')
    if notes:
        lines.append(f'Заметка агронома\n{notes}')

    # Record the task and its outcome together. Fixed request IDs recover
    # the original result even if the response is lost after commit.
    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        task_request = digest('guided-task:' + request_id)[:32]
        task = _request(store, scout.TASK, task_request, connection)
        task_raw = {'request_id': task_request, 'fragment': fid, 'actor': actor, 'planned_date': '',
                    'objective': 'Осмотр участка из простого режима AgroPulse.'}
        if task:
            attached = task['payload']
            if (attached['place']['fragment'] != fid or attached['actor'] != actor or
                    _version(fid, attached['period'], attached['evidence']) != evidence):
                raise ValueError('Этот запрос уже сохранён с другим содержимым')
        else:
            period, pair, _, _ = _selected_pair(fid, now)
            if _version(fid, period, pair) != evidence:
                raise StaleEvidence('Снимки обновились. Загрузите участок заново перед сохранением.')
            if pair:
                task_raw.update(period=period, before=pair['before']['id'], after=pair['after']['id'],
                                version=pair['version'], relative=None, metric='ndmi')
            else:
                task_raw.update(source='manual', coordinates=None)
            task = scout.save_task(store, task_raw, now=now, connection=connection, field_scope=True)

        visit = scout.save_visit(store, {
            'request_id': request_id, 'task_id': task['id'], 'actor': actor,
            'observed_at': observed_at.isoformat(), 'notes': '\n'.join(lines),
            'outcome': outcome, 'follow_up': '', 'photos': [], 'real_visit_confirmed': True,
        }, now=now, connection=connection, ground_moisture=ground)
    return {'id': visit['id']}
