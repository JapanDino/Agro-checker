"""Exercise independent radar refresh through the local combined API."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agro_checker import desk_radar, scouting_server, sector_refresh

API = '/api/workstation/desk/satellite'


class RadarRefreshTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.radar = self.root / 'radar'
        self.satellite = self.root / 'satellite'
        self.journal = self.root / 'journal'
        self.base = None

    def launch_server(self, **options):
        server = scouting_server.make_server(self.journal, 0, self.root / 'farm', **options)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.base = f'http://127.0.0.1:{server.server_port}'
        return server

    def call(self, path=API, body=None, token=None, *, method=None):
        headers = {} if body is None else {'Content-Type': 'application/json'}
        if token is not None:
            headers['X-Field-Token'] = token
        request = Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                          headers=headers, method=method)
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def publish(self, comparison=None, scenes=('before', 'after'), checked=None, **extra):
        timestamp = (checked or datetime.now(timezone.utc)).isoformat()
        sector_refresh.dump(self.radar / 'current.json', {
            'comparison': comparison, 'scenes': list(scenes), 'checkedAt': timestamp, **extra,
        })
        return timestamp

    def comparison(self):
        return {'id': 'a' * 32, 'beforeDate': '2026-11-18', 'afterDate': '2026-12-01',
                'points': [{'id': 'A', 'latitude': 45.074, 'longitude': 37.947},
                           {'id': 'B', 'latitude': 45.074, 'longitude': 37.952}]}

    def test_default_passive_and_desk_includes_notice_even_for_another_field(self):
        with patch('subprocess.Popen') as launch:
            self.launch_server()
            status, payload = self.call()
            self.assertEqual(status, 200)
            self.assertFalse(payload['enabled'])
            self.assertNotIn('radar', payload)
            self.assertIsNone(self.call('/api/workstation/desk?fid=R18')[1]['radarNotice'])
            notice = {'comparisonId': 'a' * 32}
            with patch.object(desk_radar.RadarPilot, 'desk_notices',
                              return_value={'radarNotice': notice, 'radarVersion': 'fixture-version'}):
                desk = self.call('/api/workstation/desk?fid=R18')[1]
                self.assertEqual((desk['radarNotice'], desk['radarVersion']), (notice, 'fixture-version'))
            self.assertEqual(self.call(method='POST')[0], 403)
            launch.assert_not_called()

    def test_both_refresh_independently_with_existing_radar_publication_after_failure(self):
        point = self.comparison()
        published_at = self.publish(comparison=point)
        self.launch_server(radar_root=self.radar, satellite_root=self.satellite)
        token = self.call('/api/scouting/state')[1]['token']
        radar_child, optical_child = Mock(), Mock()
        radar_child.poll.return_value = optical_child.poll.return_value = None
        with patch('subprocess.Popen', side_effect=[optical_child, radar_child]) as launch:
            before = self.call()[1]
            self.assertEqual(before['radar'], {'enabled': True, 'state': 'ready',
                                               'checkedAt': published_at, 'version': point['id']})
            self.assertEqual(self.call(body={'root': 'arbitrary'}, token=token)[0], 400)
            code, both = self.call(body={}, token=token)
            self.assertEqual((code, both['state'], both['radar']['state']), (202, 'updating', 'updating'))
            self.assertEqual(self.call(body={}, token=token)[0], 202)
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(launch.call_args_list[1].args[0][-4:],
                             ['-m', 'agro_checker.desk_radar_worker', '--root', str(self.radar)])
            radar_child.poll.return_value = 1
            after = self.call()[1]
            self.assertEqual((after['state'], after['radar']['state']), ('updating', 'error'))
            self.assertEqual(after['radar']['version'], point['id'])
            self.assertTrue((self.radar / 'current.json').is_file())
            self.assertEqual(self.call(body={}, token=token)[0], 202)
            self.assertEqual(launch.call_count, 2)

    def test_radar_only_manual_and_distinct_no_signal_publications(self):
        self.launch_server(radar_root=self.radar)
        token = self.call('/api/scouting/state')[1]['token']
        idle = self.call()[1]
        self.assertIsNone(idle['radar']['version'])
        self.assertEqual(idle['radar']['state'], 'idle')
        self.publish(scenes=('before', 'after'))
        first = self.call()[1]['radar']['version']
        self.publish(scenes=('later-before', 'later-after'))
        second = self.call()[1]['radar']['version']
        self.assertTrue(first.startswith('no-signal-'))
        self.assertTrue(second.startswith('no-signal-'))
        self.assertNotEqual(first, second)
        child = Mock()
        child.poll.return_value = None
        with patch('subprocess.Popen', return_value=child) as launch:
            code, state = self.call(body={}, token=token)
            self.assertEqual((code, state['enabled'], state['radar']['state']), (202, False, 'updating'))
            launch.assert_called_once()

    def test_scheduler_checks_immediately_on_radar_only_start_if_overdue(self):
        checked = datetime.now(timezone.utc) - timedelta(days=2)
        self.publish(checked=checked)
        launched = Event()
        child = Mock()
        child.poll.return_value = None

        def start(*args, **kwargs):
            launched.set()
            return child

        with patch('subprocess.Popen', side_effect=start) as launch:
            self.launch_server(radar_root=self.radar, satellite_refresh_seconds=3600)
            self.assertTrue(launched.wait(5))
            self.assertEqual(self.call()[1]['radar']['state'], 'updating')
            launch.assert_called_once()

    def test_scheduler_respects_fresh_persisted_status_and_passive_get(self):
        self.publish(checked=datetime.now(timezone.utc) - timedelta(days=2))
        checked = datetime.now(timezone.utc).isoformat()
        sector_refresh.dump(self.radar / 'refresh-status.json', {'state': 'ready', 'checkedAt': checked})
        with patch('subprocess.Popen') as launch:
            self.launch_server(radar_root=self.radar, satellite_refresh_seconds=3600)
            self.assertEqual(self.call()[1]['radar']['checkedAt'], checked)
            launch.assert_not_called()


    def test_signal_metadata_enrichment_changes_version_but_check_timestamp_does_not(self):
        comparison = self.comparison()
        acquired = datetime.now(timezone.utc) - timedelta(minutes=2)
        field_day = acquired.astimezone(timezone(timedelta(hours=3))).date()
        comparison['afterDate'] = field_day.isoformat()
        comparison['beforeDate'] = (field_day - timedelta(days=12)).isoformat()
        self.publish(comparison)
        self.launch_server(radar_root=self.radar)
        original = self.call()[1]['radar']['version']
        signal = {'afterAt': acquired.isoformat(), 'changeDb': 3.1, 'contrastDb': 2.2}
        self.publish(comparison, signal=signal)
        enriched = self.call()[1]['radar']['version']
        self.assertEqual(original, comparison['id'])
        self.assertNotEqual(enriched, original)
        checked = datetime.now(timezone.utc).isoformat()
        sector_refresh.dump(self.radar / 'refresh-status.json', {'state': 'ready', 'checkedAt': checked})
        radar = self.call()[1]['radar']
        self.assertEqual((radar['version'], radar['checkedAt']), (enriched, checked))
        desk = self.call('/api/workstation/desk?fid=R18')[1]
        self.assertEqual(desk['radarVersion'], enriched)
        self.assertEqual(desk['radarNotice']['comparisonId'], comparison['id'])

    def test_first_and_scheduled_repeat_runs_have_independent_processes(self):
        launched_twice = Event()
        calls = []
        child = Mock()
        child.poll.return_value = 0

        def start(command, **kwargs):
            calls.append(command)
            self.publish()
            if len(calls) == 2:
                launched_twice.set()
            return child

        with patch('subprocess.Popen', side_effect=start) as launch:
            server = self.launch_server(radar_root=self.radar, satellite_refresh_seconds=.1)
            try:
                self.assertTrue(launched_twice.wait(5))
            finally:
                server.shutdown()
                server.server_close()
            self.assertGreaterEqual(launch.call_count, 2)
            self.assertTrue(all('agro_checker.desk_radar_worker' in command for command in calls))


    def test_manual_worker_deadline_terminates_then_kills_and_keeps_last_good(self):
        comparison = self.comparison()
        self.publish(comparison)
        self.launch_server(radar_root=self.radar)
        token = self.call('/api/scouting/state')[1]['token']
        killed = Event()
        child = Mock()
        child.poll.side_effect = lambda: 1 if killed.is_set() else None
        child.wait.side_effect = [TimeoutExpired('radar worker', 5), 1]
        child.kill.side_effect = killed.set
        with (patch('agro_checker.desk_radar_refresh.WORKER_TIMEOUT', .08),
              patch('subprocess.Popen', return_value=child) as launch):
            self.assertEqual(self.call(body={}, token=token)[0], 202)
            self.assertTrue(killed.wait(5))
            child.terminate.assert_called_once()
            child.kill.assert_called_once()
            self.assertTrue(all(call.kwargs['timeout'] == 5 for call in child.wait.call_args_list))
            status = self.call()[1]['radar']
            self.assertEqual((status['state'], status['version']), ('error', comparison['id']))
            self.assertIn('слишком много времени', status['message'])
            self.assertEqual(self.call(body={}, token=token)[0], 503)
            launch.assert_called_once()
