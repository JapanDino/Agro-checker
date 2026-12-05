"""Atomic desk outings in the same journal as individually assigned inspections."""
from datetime import date, datetime, timezone
import re

from . import agronomist_desk as desk, farm_scouting as scout, farm_workspace as workspace, sensor_siting
from .desk_field_views import FARM_TIME
from .field_store import digest

API = desk.API + '/outings'
DEFAULT_ACTION = 'Сравните почву и растения в двух местах участка. Запишите, что заметили.'


class OutingConflict(ValueError):
    pass


def save_outing(store, directory, body, now=None):
    if not isinstance(body, dict) or body.keys() != {'requestId', 'fieldIds', 'noticeIds', 'date', 'actor'}:
        raise ValueError('Укажите дату выезда, ответственного и участки')
    request_id = body['requestId']
    if not isinstance(request_id, str) or not re.fullmatch('[a-f0-9]{32}', request_id):
        raise ValueError('Откройте форму выезда заново')
    fids = body['fieldIds']
    if (not isinstance(fids, list) or not 1 <= len(fids) <= 3
            or any(not isinstance(fid, str) or not re.fullmatch(r'R[0-9]{2}', fid) for fid in fids)
            or len(set(fids)) != len(fids)):
        raise ValueError('Выберите от одного до трёх разных участков')
    notice_ids = body['noticeIds']
    if (not isinstance(notice_ids, list) or len(notice_ids) != len(fids)
            or any(value is not None and (not isinstance(value, str)
                   or not desk.NOTICE_ID.fullmatch(value) or not value.startswith(fid + '-'))
                   for fid, value in zip(fids, notice_ids))):
        raise ValueError('Проверьте подсказки для выбранных участков')
    day = body['date']
    if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('Укажите дату выезда')
    try:
        planned = date.fromisoformat(day)
    except ValueError:
        raise ValueError('Укажите существующую дату выезда') from None
    actor = scout._text(body['actor'], 120, 'Укажите имя ответственного, до 120 символов')
    now = now or datetime.now(timezone.utc)
    plan_id = digest('desk-outing-plan:' + request_id)[:32]
    request_hash = digest({'fields': fids, 'notices': notice_ids, 'date': day, 'actor': actor})

    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        previous = next((row for row in workspace.plans(store, connection=connection)
                         if row['payload']['request_id'] == plan_id), None)
        if previous is not None:
            if previous['payload'].get('desk_request_sha256') != request_hash:
                raise OutingConflict('Этот запрос уже сохранён с другим содержимым. Откройте форму выезда заново.')
            return {'id': previous['id']}

        if planned < now.astimezone(FARM_TIME).date():
            raise ValueError('Выберите сегодняшнюю дату выезда или более позднюю')
        if any(fid not in scout.archive()[2] for fid in fids):
            raise ValueError('Выберите участки из списка')

        items, active = desk._items(now)
        boundaries = sensor_siting.imported_boundaries(directory)
        feedback = {row['payload']['notice_id']: row['payload']['feedback']
                    for row in store.records(desk.FEEDBACK_KIND, connection=connection)}
        tasks = []
        for fid, notice_id in zip(fids, notice_ids):
            action = DEFAULT_ACTION
            evidence = {'source': 'manual', 'coordinates': None}
            if notice_id is not None:
                notice = items[fid][1] if fid in active else None
                if (not notice or notice['id'] != notice_id or feedback.get(notice_id) not in (None, 'checking')
                        or date.fromisoformat(notice['date']) > planned):
                    raise OutingConflict('Подсказки изменились. Проверьте выезд и сохраните план ещё раз.')
                action = f"{notice['action']} Снимок Sentinel‑2 от {date.fromisoformat(notice['date']):%d.%m.%Y}."
                evidence = notice['_taskEvidence']
            raw = {'request_id': digest('desk-outing-task:' + request_id + ':' + fid)[:32],
                   'fragment': fid, 'planned_date': day, 'actor': actor, 'objective': action,
                   **evidence}
            task = scout.save_task(store, raw, now=now, boundaries=boundaries, directory=directory,
                                   connection=connection, field_scope=True)
            tasks.append(task['id'])

        plan = workspace.save_plan(store, {
            'request_id': plan_id, 'task_ids': tasks, 'purpose': 'inspection',
            'title': f'Выезд на осмотр · {planned.strftime("%d.%m.%Y")}',
        }, now=now, connection=connection, desk_request_sha256=request_hash)
    return {'id': plan['id']}
