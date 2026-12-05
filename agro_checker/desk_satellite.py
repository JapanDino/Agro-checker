"""Refresh control and immutable per-request views of local Sentinel archives."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic

from . import farm_scouting as scout, sector_refresh
from .pipeline import ROOT

API = '/api/workstation/desk/satellite'
STATES = {'idle', 'updating', 'ready', 'error'}
FAILURE_DELAY = 60
EXTERNAL_UPDATE_LIMIT = timedelta(hours=2)


def _time(value):
    try:
        return sector_refresh.instant(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _latest(data):
    available = (row['acquired_at_utc'] for row in data[3].values() if row['status'] == 'ready')
    return max(available, key=sector_refresh.instant, default=None)


def _fingerprint(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, info.st_size


def _published_archive(root, pointer):
    relative = pointer['directory']
    version = pointer['summary_sha256']
    if (pointer['schema_version'] != 1 or not re.fullmatch(r'versions/[a-zA-Z0-9_-]+', relative)
            or not re.fullmatch(r'[a-f0-9]{64}', version) or _time(pointer['published_at_utc']) is None):
        raise ValueError('Invalid observation pointer')
    directory = (root / relative).resolve()
    if directory.parent != root / 'versions':
        raise ValueError('Observation version escapes the local archive')

    # Reuse the frozen reader's checks for the base, summary and published
    # manifest. Check the ready rasters once before exposing this generation.
    data = scout.load_archive(root)
    if data[1].get('_observation_version') != version:
        raise ValueError('Observation pointer changed while reading')
    manifest = sector_refresh.read(directory / 'satellite.json')
    if manifest['counts']['extraction_error']:
        raise ValueError('Observations contain failed extractions')
    for scene in manifest['scenes']:
        scene_id = scene['id']
        if not re.fullmatch(r'S2[ABC]_T\d{2}[A-Z]{3}_\d{8}T\d{6}_L2A', scene_id):
            raise ValueError('Unexpected observation scene')
        if scene['status'] != 'ready':
            continue
        raster = directory / 'sentinel' / scene_id / 'indices.npz'
        if not raster.resolve().is_relative_to(directory) or scout.sha(raster) != scene['crop_sha256']['indices.npz']:
            raise ValueError('Observation raster integrity failed')
    return data


class RefreshService:
    def __init__(self, root=None, interval=0):
        self.root = Path(root).resolve() if root is not None else None
        frozen_roots = (sector_refresh.DIRECTORY.resolve(), scout.D.resolve())
        if self.root is not None and any(self.root.is_relative_to(path) for path in frozen_roots):
            raise ValueError('Выберите отдельную папку для загружаемых снимков')
        if interval < 0 or (interval and self.root is None):
            raise ValueError('Для автообновления нужны отдельная папка и положительный интервал')
        self.interval = interval
        self._snapshot = None
        self._seen = None
        self._pointer_error = False
        self._snapshot_lock = Lock()
        self._worker_lock = Lock()
        self._child = None
        self._failed_at = None
        self._retry_at = 0
        self._stop = Event()
        self._timer = None

    def read_scope(self):
        return scout.archive_scope(self._read_snapshot())

    def _read_snapshot(self):
        if self.root is None:
            return None
        path = self.root / 'current.json'
        with self._snapshot_lock:
            try:
                fingerprint = _fingerprint(path)
            except FileNotFoundError:
                self._seen = None
                self._pointer_error = self._snapshot is not None
                return self._snapshot
            except OSError:
                self._pointer_error = True
                return self._snapshot
            if fingerprint == self._seen:
                return self._snapshot
            try:
                pointer = sector_refresh.read(path)
                data = _published_archive(self.root, pointer)
                baseline = self._snapshot.data if self._snapshot else scout.archive()
                latest, prior = _latest(data), _latest(baseline)
                if prior and (latest is None or sector_refresh.instant(latest) < sector_refresh.instant(prior)):
                    raise ValueError('Observation snapshot is older than the currently available archive')
                if fingerprint != _fingerprint(path):
                    return self._snapshot
            except (OSError, ValueError, KeyError, TypeError):
                self._pointer_error = True
            else:
                self._snapshot = scout.ArchiveSnapshot(data)
                self._pointer_error = False
            self._seen = fingerprint
            return self._snapshot

    def _read_status(self):
        if self.root is None:
            return {}
        try:
            status = sector_refresh.read(self.root / 'refresh-status.json')
            if isinstance(status, dict) and status.get('state') in STATES:
                return status
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def _notice_exit(self):
        if self._child is None:
            return
        code = self._child.poll()
        if code is None:
            return
        self._child = None
        if code:
            self._failed_at = datetime.now(timezone.utc)
            self._retry_at = monotonic() + FAILURE_DELAY

    def _status_locked(self):
        persisted = self._read_status()
        checked_at = _time(persisted.get('checkedAt'))
        started_at = _time(persisted.get('startedAt'))
        state = persisted.get('state', 'ready' if self._snapshot else 'idle')
        message = persisted.get('message')
        now = datetime.now(timezone.utc)
        external_update = (state == 'updating' and started_at is not None
                           and timedelta(0) <= now - started_at <= EXTERNAL_UPDATE_LIMIT)
        if (state == 'ready' and checked_at and self._failed_at is not None
                and checked_at >= self._failed_at):
            self._failed_at = None
            self._retry_at = 0
        if self._child is not None:
            state = 'updating'
            if persisted.get('state') != 'updating':
                message = 'Проверяем каталог Sentinel-2.'
        elif self._failed_at is not None and not external_update:
            state = 'error'
            if persisted.get('state') != 'error':
                message = 'Не удалось обновить снимки. Последний проверенный архив доступен.'
        elif state == 'updating' and not external_update:
            state = 'error'
            message = 'Обновление прервалось. Последний проверенный архив доступен.'
        if self._pointer_error and state != 'updating':
            state = 'error'
            message = 'Новый архив не прошёл проверку. Показываем последний проверенный архив.'
        data = scout.archive()
        published = _latest(data)
        catalogue = _time(persisted.get('latestSceneAt')) if checked_at else None
        latest_scene = max(filter(None, (_time(published), catalogue)), default=None)
        result = {'enabled': self.root is not None, 'state': state,
                  'checkedAt': checked_at.isoformat() if checked_at else None,
                  'latestSceneAt': latest_scene.isoformat() if latest_scene else None,
                  'version': data[1]['_scouting_version']}
        if isinstance(message, str) and message.strip():
            result['message'] = message[:240]
        return result

    def status(self):
        with self._worker_lock:
            self._notice_exit()
            return self._status_locked()

    def refresh(self, body):
        if not isinstance(body, dict) or body:
            raise ValueError('Обновление снимков не принимает параметры')
        if self.root is None:
            return {**self.status(), 'state': 'error',
                    'message': 'Для обновления настройте отдельную папку спутникового архива.'}
        with self._worker_lock:
            self._notice_exit()
            state = self._status_locked()
            checked_at = _time(state['checkedAt'])
            recently_failed = (state['state'] == 'error' and checked_at is not None
                               and timedelta(0) <= datetime.now(timezone.utc) - checked_at
                               < timedelta(seconds=FAILURE_DELAY))
            if state['state'] == 'updating' or recently_failed or monotonic() < self._retry_at:
                return state
            try:
                self._child = subprocess.Popen(
                    [sys.executable, '-X', 'utf8', '-m', 'agro_checker.desk_satellite_worker', '--root', str(self.root)],
                    cwd=ROOT, stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            except OSError:
                self._failed_at = datetime.now(timezone.utc)
                self._retry_at = monotonic() + FAILURE_DELAY
            else:
                self._failed_at = None
            return self._status_locked()

    def start_scheduler(self):
        if self.interval:
            self._timer = Thread(target=self._schedule, name='desk-satellite-refresh', daemon=True)
            self._timer.start()

    def _schedule(self):
        while not self._stop.wait(self.interval):
            with self.read_scope():
                self.refresh({})

    def close(self):
        self._stop.set()
        if self._timer is not None:
            self._timer.join(timeout=1)
