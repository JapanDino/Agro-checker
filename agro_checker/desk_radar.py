"""Read the optional R11 radar pilot snapshot and open its journal task."""
from datetime import datetime, timedelta, timezone
from math import isfinite
import re
from pathlib import Path

from . import farm_scouting as scout, radar_task, sector_refresh
from .field_store import digest


API = '/api/workstation/desk/radar'
FIELD = 'R11'
IDENTIFIER = re.compile(r'[a-f0-9]{32}')
FRESH_FOR = timedelta(days=7)
MIN_NOTICE_CHANGE_DB = 2
MIN_NOTICE_CONTRAST_DB = 1
FIELD_TIME = timezone(timedelta(hours=3))


class ComparisonChanged(ValueError):
    pass


def _comparison(record):
    candidate = record.get('comparison')
    if candidate is None:
        return None
    try:
        return radar_task._pinned_comparison(candidate)
    except (ValueError, KeyError, TypeError):
        return None


def _signal(record, comparison):
    signal = record.get('signal')
    if comparison is None or not isinstance(signal, dict):
        return None
    change, contrast = signal.get('changeDb'), signal.get('contrastDb')
    try:
        if any(type(item) not in (int, float) or not isfinite(item) for item in (change, contrast)):
            return None
        acquired = sector_refresh.instant(signal['afterAt'])
        if acquired.astimezone(FIELD_TIME).date().isoformat() != comparison['afterDate']:
            return None
    except (OverflowError, AttributeError, KeyError, TypeError, ValueError):
        return None
    return acquired, change, contrast


def _version(record, comparison, signal):
    if comparison is not None:
        identifier = comparison['id']
        if signal is None:
            return identifier
        acquired, change, contrast = signal
        revision = digest({'acquired': acquired.isoformat(), 'change': change, 'contrast': contrast})
        return identifier + '-' + revision[:16]
    scenes = record.get('scenes')
    if ('comparison' in record and record['comparison'] is None and isinstance(scenes, list)
            and len(scenes) == 2 and scenes[0] != scenes[1]
            and all(isinstance(scene, str) and scene for scene in scenes)):
        return 'no-signal-' + digest(scenes)[:32]
    return None


def publication_version(record):
    comparison = _comparison(record)
    return _version(record, comparison, _signal(record, comparison))


class RadarPilot:
    def __init__(self, root=None):
        self.root = Path(root).resolve() if root is not None else None

    def _publication(self):
        if self.root is None:
            return {}
        try:
            record = sector_refresh.read(self.root / 'current.json')
        except (OSError, ValueError):
            return {}
        return record if isinstance(record, dict) else {}

    def context(self, fid):
        record = self._publication() if fid == FIELD else {}
        comparison = _comparison(record)
        version = _version(record, comparison, _signal(record, comparison))
        if comparison is not None:
            comparison = {**comparison, 'imageUrl': API + '/map?id=' + comparison['id']}
        return {'fieldId': fid, 'comparison': comparison, 'radarVersion': version}

    def notice(self, store, now=None):
        return self.desk_notices(store, now)['radarNotice']

    def desk_notices(self, store, now=None):
        record = self._publication()
        comparison = _comparison(record)
        signal = _signal(record, comparison)
        now = now or datetime.now(timezone.utc)
        return {'radarVersion': _version(record, comparison, signal),
                'radarNotice': self._notice(store, comparison, signal, now)}

    def _notice(self, store, comparison, signal, now):
        if signal is None:
            return None
        acquired, change, contrast = signal
        if change < MIN_NOTICE_CHANGE_DB or contrast < MIN_NOTICE_CONTRAST_DB:
            return None
        expires = acquired + FRESH_FOR
        if not acquired <= now < expires:
            return None
        identifier = comparison['id']
        # Opening the exact comparison acknowledges the card. Its task remains
        # linked to these points even after a subsequent radar release.
        opened = any((task['payload'].get('radar_check') or {}).get('id') == identifier
                     for task in store.records(scout.TASK, scout.STREAM))
        return {**comparison, 'id': 'radar-' + identifier, 'comparisonId': identifier,
                'expiresAt': expires.isoformat(), 'read': opened}

    def map_image(self, identifier):
        if self.root is None or not IDENTIFIER.fullmatch(identifier):
            return None
        try:
            return (self.root / 'maps' / (identifier + '.png')).read_bytes()
        except FileNotFoundError:
            return None

    def open_task(self, store, body):
        if (not isinstance(body, dict) or body.keys() != {'comparisonId'}
                or not isinstance(body['comparisonId'], str) or not IDENTIFIER.fullmatch(body['comparisonId'])):
            raise ValueError('Откройте сравнение снимков заново.')
        comparison = self.context(FIELD)['comparison']
        if comparison is None or comparison['id'] != body['comparisonId']:
            existing = radar_task.previously_opened(store, body['comparisonId'])
            if existing is not None:
                return existing
            raise ComparisonChanged('Сравнение обновилось. Откройте карточку R11 заново.')
        return radar_task.open_task(store, comparison)
