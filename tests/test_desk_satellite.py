"""Exercise manual refresh and coherent in-process satellite snapshot adoption."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from shutil import copytree
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agro_checker import farm_scouting as scout, farm_workspace as workspace, scouting_server, sector_refresh
from agro_checker.desk_satellite import RefreshService

API = '/api/workstation/desk/satellite'


class DeskSatelliteTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / 'satellite'
        self.root.mkdir()
        self.server = scouting_server.make_server(self.directory / 'journal', 0,
                                                    satellite_root=self.root)
        self.addCleanup(self.server.server_close)
        service_thread = Thread(target=self.server.serve_forever, daemon=True)
        service_thread.start()
        self.addCleanup(service_thread.join)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def call(self, path, body=None, token=None):
        headers = {'Content-Type': 'application/json'} if body is not None else {}
        if token:
            headers['X-Field-Token'] = token
        request = Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                          headers=headers)
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_passive_then_single_flight_and_reports_worker_failure(self):
        token = self.call('/api/scouting/state')[1]['token']
        child = Mock()
        child.poll.return_value = None
        with patch('agro_checker.desk_satellite.subprocess.Popen', return_value=child) as launch:
            code, status = self.call(API)
            self.assertEqual((code, status['enabled'], status['state']), (200, True, 'idle'))
            self.assertIsNotNone(status['latestSceneAt'])
            self.assertFalse((self.root / 'refresh-status.json').exists())
            self.assertEqual(launch.call_count, 0)
            self.assertEqual(self.call(API, {})[0], 403)
            self.assertEqual(self.call(API, {'root': 'other'}, token)[0], 400)
            code, started = self.call(API, {}, token)
            self.assertEqual((code, started['state']), (202, 'updating'))
            self.assertEqual(self.call(API, {}, token)[1]['state'], 'updating')
            self.assertEqual(self.call(API)[1]['version'], status['version'])
            self.assertEqual(launch.call_count, 1)
            command = launch.call_args.args[0]
            self.assertEqual(command[1:], ['-X', 'utf8', '-m', 'agro_checker.desk_satellite_worker',
                                           '--root', str(self.root)])
            child.poll.return_value = 1
            self.assertEqual(self.call(API)[1]['state'], 'error')
            self.assertEqual(self.call(API, {}, token)[1]['state'], 'error')
            self.assertEqual(launch.call_count, 1)

    def copy_archive(self, name):
        frozen = sector_refresh.read(sector_refresh.DIRECTORY / 'current.json')
        version = sector_refresh.DIRECTORY / frozen['directory']
        # Reuse the real checked-in pixels and provenance. This annotation
        # solely assigns a different summary content hash in the test root.
        target = self.root / 'versions' / name
        copytree(version, target, copy_function=_hardlink_or_copy)
        summary_path = target / 'summary.json'
        summary = sector_refresh.read(summary_path)
        summary_path.unlink()
        summary['test_variant'] = name
        sector_refresh.dump(summary_path, summary)
        return target

    def test_publication_is_hot_and_concurrent_request_keeps_original_version(self):
        old = self.call(API)[1]
        target = self.copy_archive('test-published')
        entered, release = Event(), Event()
        comparison = workspace.comparison
        path = '/api/scouting/workspace?period=recent2026'

        def hold_request(*args, **kwargs):
            entered.set()
            if not release.wait(10):
                raise AssertionError('Test never released the original snapshot')
            return comparison(*args, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as threads:
            with patch.object(workspace, 'comparison', side_effect=hold_request):
                result = threads.submit(self.call, path)
                try:
                    self.assertTrue(entered.wait(10))
                    sector_refresh.publish(target, self.root)
                    code, new = self.call(API)
                    self.assertEqual((code, new['state']), (200, 'ready'))
                    self.assertNotEqual(new['version'], old['version'])
                    self.assertEqual(new['latestSceneAt'], old['latestSceneAt'])
                finally:
                    release.set()
                old_code, original = result.result(timeout=10)
        self.assertEqual((old_code, original['version']), (200, old['version']))
        code, data = self.call(path)
        self.assertEqual((code, data['version']), (200, new['version']))

    def test_bad_raster_and_invalid_pointer_retain_last_good_publication(self):
        accepted = self.copy_archive('accepted')
        sector_refresh.publish(accepted, self.root)
        version = self.call(API)[1]['version']
        rejected = self.copy_archive('rejected')
        manifest = sector_refresh.read(rejected / 'satellite.json')
        scene = next(record for record in manifest['scenes'] if record['status'] == 'ready')
        bad_raster = rejected / 'sentinel' / scene['id'] / 'indices.npz'
        bad_raster.unlink()
        bad_raster.write_bytes(b'invalid raster after candidate was staged')
        sector_refresh.dump(self.root / 'current.json', {
            'schema_version': 1, 'directory': 'versions/rejected',
            'summary_sha256': scout.sha(rejected / 'summary.json'),
            'published_at_utc': datetime.now(timezone.utc).isoformat(),
        })
        code, retained = self.call(API)
        self.assertEqual((code, retained['state'], retained['version']), (200, 'error', version))
        sector_refresh.dump(self.root / 'current.json', {'directory': '../outside'})
        code, retained = self.call(API)
        self.assertEqual((code, retained['state'], retained['version']), (200, 'error', version))

    def test_catalogue_latest_and_external_worker_status_remain_distinct(self):
        token = self.call('/api/scouting/state')[1]['token']
        before = self.call(API)[1]
        now = datetime.now(timezone.utc)
        scene = datetime.fromisoformat(before['latestSceneAt']) + timedelta(hours=2)
        sector_refresh.dump(self.root / 'refresh-status.json', {
            'state': 'ready', 'checkedAt': now.isoformat(), 'latestSceneAt': scene.isoformat(),
        })
        ready = self.call(API)[1]
        self.assertEqual((ready['state'], ready['version']), ('ready', before['version']))
        self.assertEqual(ready['latestSceneAt'], scene.isoformat())
        self.assertEqual(ready['checkedAt'], now.isoformat())

        sector_refresh.dump(self.root / 'refresh-status.json', {
            'state': 'updating', 'startedAt': now.isoformat(), 'checkedAt': now.isoformat(),
            'latestSceneAt': scene.isoformat(),
        })
        with patch('agro_checker.desk_satellite.subprocess.Popen') as launch:
            self.assertEqual(self.call(API, {}, token)[1]['state'], 'updating')
            launch.assert_not_called()

    def test_optional_scheduler_only_starts_when_configured(self):
        default = RefreshService()
        default.start_scheduler()
        with default.read_scope():
            self.assertFalse(default.status()['enabled'])
            self.assertEqual(default.refresh({})['state'], 'error')
        default.close()
        with self.assertRaisesRegex(ValueError, 'отдельная папка'):
            RefreshService(interval=1)

        scheduler = RefreshService(self.root, interval=.01)
        started = Event()
        child = Mock()
        child.poll.return_value = None

        def launch(*args, **kwargs):
            started.set()
            return child

        with patch('agro_checker.desk_satellite.subprocess.Popen', side_effect=launch) as process:
            try:
                scheduler.start_scheduler()
                self.assertTrue(started.wait(5))
            finally:
                scheduler.close()
            process.assert_called_once()

    def test_per_scope_snapshot_caches_preserve_same_request(self):
        service = RefreshService(self.root)
        base = scout.archive()
        alternate = deepcopy(base)
        alternate[1]['_scouting_version'] = 'test-version'
        period = 'recent2026'
        changed_scene = next(row['id'] for row in workspace.catalog(period)['scenes'])
        alternate[3][changed_scene]['processing_baseline'] = 'test-new-baseline'
        prior = workspace.catalog(period)
        with scout.archive_scope(scout.ArchiveSnapshot(alternate)):
            current = workspace.catalog(period)
            self.assertNotEqual(prior, current)
            self.assertEqual(scout.archive()[1]['_scouting_version'], 'test-version')
        self.assertIs(workspace.catalog(period), prior)
        with service.read_scope():
            self.assertIs(scout.archive(), base)


def _hardlink_or_copy(source, target):
    from os import link
    from shutil import copy2
    try:
        link(source, target)
        return target
    except OSError:
        return copy2(source, target)
