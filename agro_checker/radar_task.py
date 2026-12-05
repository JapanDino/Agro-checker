"""Open a field task pinned to a trusted Sentinel-1 comparison."""
from datetime import date
import re

from shapely.geometry import Point

from . import farm_scouting as scout
from .desk_field_views import journal_url
from .field_store import digest

FIELD = 'R11'


def _pinned_comparison(comparison):
    if not isinstance(comparison, dict):
        raise ValueError('Сравнение Sentinel-1 недоступно')
    identifier = comparison.get('id')
    if not isinstance(identifier, str) or not re.fullmatch('[a-f0-9]{32}', identifier):
        raise ValueError('Сравнение Sentinel-1 недоступно')
    before, after = comparison.get('beforeDate'), comparison.get('afterDate')
    if any(not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day)
           for day in (before, after)) or date.fromisoformat(before) >= date.fromisoformat(after):
        raise ValueError('Даты радарного сравнения не прошли проверку')

    points = comparison.get('points')
    if not isinstance(points, list) or len(points) != 2:
        raise ValueError('Для осмотра нужны две точки сравнения')
    outline = scout.fragment(FIELD)[3]
    pinned = {}
    for point in points:
        label = point.get('id') if isinstance(point, dict) else None
        if label not in ('A', 'B') or label in pinned:
            raise ValueError('Для осмотра нужны точки A и B')
        latitude, longitude = point.get('latitude'), point.get('longitude')
        if any(type(value) not in (int, float) or not -limit <= value <= limit
               for value, limit in ((latitude, 90), (longitude, 180))):
            raise ValueError('Координаты радарного сравнения не прошли проверку')
        if not outline.covers(Point(*scout.TO_UTM.transform(longitude, latitude))):
            raise ValueError('Точки радарного осмотра должны быть внутри обводки R11')
        pinned[label] = {'id': label, 'latitude': latitude, 'longitude': longitude}
    if (pinned['A']['latitude'], pinned['A']['longitude']) == (pinned['B']['latitude'], pinned['B']['longitude']):
        raise ValueError('Точки A и B должны быть в разных местах')
    return {'id': identifier, 'beforeDate': before, 'afterDate': after, 'points': [pinned['A'], pinned['B']]}


def open_task(store, comparison):
    """A repeated comparison opens the same task without fabricating a visit."""
    pinned = _pinned_comparison(comparison)
    task = scout.save_task(store, {
        'request_id': digest('r11-radar-task:' + pinned['id'])[:32],
        'fragment': FIELD, 'actor': 'Агроном', 'planned_date': '',
        'objective': 'Измерьте объёмную влажность почвы в точках A и B на одной глубине.',
        'source': 'manual', 'coordinates': None,
    }, field_scope=True, radar_check=pinned)
    return {'taskId': task['id'], 'inspectionUrl': journal_url(FIELD, task['id'])}


def previously_opened(store, identifier):
    """Recover the original task when a refresh overtakes a client retry."""
    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        task = next((row for row in store.records(scout.TASK, scout.STREAM, connection=connection)
                     if row['payload'].get('radar_check', {}).get('id') == identifier), None)
    if task is not None:
        return {'taskId': task['id'], 'inspectionUrl': journal_url(FIELD, task['id'])}
    return None
