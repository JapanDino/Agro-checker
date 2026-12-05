"""Single-flight control for the independent local Sentinel-1 check."""
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from threading import Event, Lock, Thread
from time import monotonic

from . import sector_refresh
from .desk_radar import publication_version as _version
from .desk_satellite import FAILURE_DELAY
from .pipeline import ROOT

UPDATING = 'Проверяем каталог Sentinel-1.'
FAILED = 'Проверить снимки Sentinel-1 не удалось.'
TOO_LONG = 'Проверка снимков Sentinel-1 заняла слишком много времени.'
WORKER_TIMEOUT = 15 * 60
STOP_GRACE = 5


def _record(path):
    try:
        value = sector_refresh.read(path)
        if isinstance(value, dict):
            return value
    except (OSError, ValueError):
        pass
    return {}


def _time(value):
    if isinstance(value, str):
        try:
            return sector_refresh.instant(value)
        except (ValueError, OverflowError):
            pass
    return None


class RefreshService:
    def __init__(self, root=None, interval=0):
        self.root = Path(root).resolve() if root is not None else None
        frozen_roots = (sector_refresh.BASE.parent.resolve(), sector_refresh.DIRECTORY.resolve())
        if self.root is not None and any(self.root.is_relative_to(path) for path in frozen_roots):
            raise ValueError('Выберите отдельную папку для снимков Sentinel-1')
        self.interval = interval
        self._lock = Lock()
        self._stop = Event()
        self._timer = None
        self._process = None
        self._scheduled_after = 0
        self._retry_at = 0
        self._failed_at = None
        self._failure_message = FAILED
        self._expired_at = None
        self._terminating = False
        self._watch_done = None

    def _failure(self, now, message=FAILED):
        self._failed_at = now
        self._failure_message = message
        self._retry_at = monotonic() + FAILURE_DELAY

    def _reap(self, now):
        if self._process is None:
            return
        code = self._process.poll()
        if code is None:
            return
        self._process = None
        self._watch_done.set()
        if code and not self._terminating:
            self._failure(now)
        self._terminating = False

    def _read(self, now):
        if self.root is None:
            return {'enabled': False, 'state': 'idle', 'checkedAt': None, 'version': None}
        self._reap(now)

        snapshot = _record(self.root / 'current.json')
        worker = _record(self.root / 'refresh-status.json')
        version = _version(snapshot)
        checked = _time(worker.get('checkedAt'))
        published = _time(snapshot.get('checkedAt'))
        latest = max(filter(None, (checked, published)), default=None)
        started = _time(worker.get('startedAt'))
        state = worker.get('state')
        message = worker.get('message')
        if state not in ('idle', 'updating', 'ready', 'error'):
            state = 'ready' if version is not None else 'idle'
            message = None
        if state == 'updating':
            elapsed = (now - started).total_seconds() if started else None
            expired = self._expired_at is not None and (started is None or started <= self._expired_at)
            if expired or elapsed is None or not 0 <= elapsed <= WORKER_TIMEOUT:
                state, message = 'error', 'Проверка снимков Sentinel-1 прервалась.'
            elif published and published > started:
                state, message = 'ready', None
        if self._process is not None and not self._terminating:
            if state != 'updating':
                message = UPDATING
            state = 'updating'
        elif state != 'updating' and self._failed_at is not None:
            if state == 'ready' and latest and latest >= self._failed_at:
                self._failed_at = None
                self._retry_at = 0
            elif state != 'error' or self._failure_message == TOO_LONG:
                state, message = 'error', self._failure_message

        result = {'enabled': True, 'state': state, 'checkedAt': latest.isoformat() if latest else None,
                  'version': version}
        if isinstance(message, str) and message.strip():
            result['message'] = message[:240]
        return result

    def status(self):
        with self._lock:
            return self._read(datetime.now(timezone.utc))

    def _backoff(self, state, now, tick):
        checked = _time(state['checkedAt'])
        delay = max(0, self._retry_at - tick)
        if state['state'] == 'error' and checked is not None:
            delay = max(delay, FAILURE_DELAY - max(0, (now - checked).total_seconds()))
        return delay

    def _launch(self, now):
        self._scheduled_after = monotonic() + self.interval
        try:
            self._process = subprocess.Popen(
                [sys.executable, '-X', 'utf8', '-m', 'agro_checker.desk_radar_worker', '--root', str(self.root)],
                cwd=ROOT, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError:
            self._failure(now)
        else:
            self._failed_at = None
            self._watch_done = Event()
            Thread(target=self._watch, name='desk-radar-watchdog', daemon=True,
                   args=(self._process, self._watch_done, monotonic() + WORKER_TIMEOUT)).start()

    def _watch(self, process, done, deadline):
        while not done.wait(max(0, min(5, deadline - monotonic()))):
            with self._lock:
                if self._process is not process:
                    return
                now = datetime.now(timezone.utc)
                self._reap(now)
                if self._process is None:
                    return
                if monotonic() < deadline:
                    continue
                self._terminating = True
                self._expired_at = now
                self._failure(now, TOO_LONG)
            # Waiting on process exit cannot hold up the status API or the
            # other source. Keep this handle until the process is reaped.
            _stop_worker(process)
            with self._lock:
                if self._process is process:
                    self._reap(datetime.now(timezone.utc))
            return

    def refresh(self):
        with self._lock:
            now = datetime.now(timezone.utc)
            state = self._read(now)
            if (not state['enabled'] or self._process is not None or state['state'] == 'updating'
                    or self._backoff(state, now, monotonic()) > 0):
                return state
            self._launch(now)
            return self._read(now)

    def start_scheduler(self):
        if self.root is not None and self.interval:
            self._timer = Thread(target=self._schedule, name='desk-radar-refresh', daemon=True)
            self._timer.start()

    def _next_check(self):
        with self._lock:
            now = datetime.now(timezone.utc)
            state = self._read(now)
            if self._process is not None or state['state'] == 'updating':
                return min(self.interval, 5)

            checked = _time(state['checkedAt'])
            age = max(0, (now - checked).total_seconds()) if checked is not None else self.interval
            tick = monotonic()
            delay = max(self.interval - age, self._scheduled_after - tick, self._backoff(state, now, tick))
            if delay > 0:
                return delay
            if not self._stop.is_set():
                self._launch(now)
            return min(self.interval, 5)

    def _schedule(self):
        while not self._stop.is_set():
            self._stop.wait(self._next_check())

    def close(self):
        self._stop.set()
        if self._timer is not None:
            self._timer.join(timeout=1)



def _stop_worker(process):
    for stop in (process.terminate, process.kill):
        try:
            stop()
            process.wait(timeout=STOP_GRACE)
            return
        except (OSError, subprocess.TimeoutExpired):
            continue
