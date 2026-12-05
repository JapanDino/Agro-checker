from io import BytesIO
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image

from agro_checker import desk_radar, desk_radar_worker, scouting_server
from agro_checker.field_store import FieldStore
from agro_checker.sector_refresh import dump


class RadarPilotTest(unittest.TestCase):
    def test_notice_uses_current_measurable_pair_only_and_acknowledges_exact_task(self):
        with TemporaryDirectory() as folder:
            saved = Path(folder) / 'radar'
            store = FieldStore(Path(folder) / 'journal')
            pilot = desk_radar.RadarPilot(saved)
            comparison = {'id': 'a' * 32, 'beforeDate': '2026-11-10', 'afterDate': '2026-11-22',
                          'points': [{'id': 'A', 'latitude': 45.074, 'longitude': 37.947},
                                     {'id': 'B', 'latitude': 45.074, 'longitude': 37.952}]}
            acquired = datetime(2026, 11, 22, 12, tzinfo=timezone.utc)
            now = acquired + timedelta(hours=1)
            signal = {'changeDb': 2.5, 'contrastDb': 1.4, 'afterAt': acquired.isoformat()}
            record = {'comparison': comparison, 'signal': signal}
            dump(saved / 'current.json', record)
            notice = pilot.notice(store, now)
            self.assertEqual(notice['comparisonId'], comparison['id'])
            self.assertEqual(notice['points'], comparison['points'])
            self.assertEqual(pilot.desk_notices(store, now)['radarVersion'], pilot.context('R11')['radarVersion'])
            self.assertFalse(notice['read'])
            self.assertIsNone(pilot.notice(store, acquired - timedelta(seconds=1)))
            self.assertIsNone(pilot.notice(store, acquired + timedelta(days=7)))

            dump(saved / 'current.json', {**record, 'checkedAt': now.isoformat()})
            self.assertEqual(pilot.notice(store, now), notice)
            task = pilot.open_task(store, {'comparisonId': comparison['id']})
            self.assertTrue(pilot.notice(store, now)['read'])
            replacement = {**comparison, 'id': 'b' * 32, 'afterDate': '2026-11-23'}
            new_signal = {**signal, 'afterAt': (acquired + timedelta(days=1)).isoformat()}
            dump(saved / 'current.json', {'comparison': replacement, 'signal': new_signal})
            newer = pilot.notice(store, now + timedelta(days=1))
            self.assertFalse(newer['read'])
            self.assertEqual(newer['comparisonId'], replacement['id'])
            self.assertEqual(pilot.open_task(store, {'comparisonId': comparison['id']}), task)
            dump(saved / 'current.json', {**record, 'signal': {**signal, 'changeDb': 1.9}})
            self.assertIsNone(pilot.notice(store, now))
            dump(saved / 'current.json', {**record, 'signal': {**signal, 'contrastDb': .9}})
            self.assertIsNone(pilot.notice(store, now))
            dump(saved / 'current.json', {**record, 'signal': {**signal, 'changeDb': 10**309}})
            self.assertEqual(pilot.desk_notices(store, now), {'radarVersion': comparison['id'], 'radarNotice': None})

    def test_points_sample_distinct_neighbourhoods(self):
        change = np.full((24, 24), .2)
        change[4:20, 3:11] = 3.1
        change[11, 19] = 25  # An isolated extreme cannot become the stronger area.
        inner = np.zeros(change.shape, dtype=bool)
        inner[3:-3, 3:-3] = True
        stronger, comparison = desk_radar_worker._select_points(change, inner)
        self.assertTrue(inner[stronger] and inner[comparison])
        self.assertLess(stronger[1], 11)
        self.assertGreaterEqual(comparison[1], 11)
        distance = np.linalg.norm(np.array(stronger) - comparison) * desk_radar_worker.CELL
        self.assertGreaterEqual(distance, desk_radar_worker.MIN_DISTANCE_M)
        self.assertIsNone(desk_radar_worker._select_points(np.full(change.shape, .2), inner))

    def test_comparable_scenes_use_same_platform_and_track(self):
        def item(id_, day, orbit, platform):
            return {'id': id_, 'assets': {'vv': {}}, 'properties': {
                'datetime': f'2026-11-{day:02d}T03:30:00Z', 'sat:relative_orbit': orbit,
                'sat:orbit_state': 'ascending', 'platform': platform, 'sar:instrument_mode': 'IW',
            }}

        matching = item('matching', 10, 21, 'sentinel-1c')
        latest = item('latest', 22, 21, 'sentinel-1c')
        scenes = [latest, item('other-orbit', 16, 23, 'sentinel-1c'), matching,
                  item('different-satellite', 16, 21, 'sentinel-1d')]
        self.assertEqual(list(desk_radar_worker._pairs(scenes)), [(matching, latest)])

    def test_radar_routes_use_saved_comparison_and_require_token_for_task(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            saved = root / 'radar'
            identifier = 'a' * 32
            comparison = {'id': identifier, 'beforeDate': '2026-11-10', 'afterDate': '2026-11-22',
                          'points': [{'id': 'A', 'latitude': 45.074, 'longitude': 37.947},
                                     {'id': 'B', 'latitude': 45.074, 'longitude': 37.952}]}
            dump(saved / 'current.json', {'comparison': comparison})
            (saved / 'maps').mkdir()
            buffer = BytesIO()
            Image.new('RGB', (2, 2)).save(buffer, format='PNG')
            (saved / 'maps' / (identifier + '.png')).write_bytes(buffer.getvalue())
            with scouting_server.make_server(root / 'journal', 0, radar_root=saved) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                api = f'http://127.0.0.1:{server.server_port}'

                def fetch(route, body=None, token=None, method=None):
                    headers = {'Content-Type': 'application/json'}
                    if token:
                        headers['X-Field-Token'] = token
                    request = Request(api + route, headers=headers, method=method,
                                      data=json.dumps(body).encode() if body is not None else None)
                    try:
                        response = urlopen(request, timeout=10)
                    except HTTPError as error:
                        response = error
                    with response:
                        data = response.read()
                        return response.status, json.loads(data) if response.headers.get_content_type() == 'application/json' else data

                try:
                    route = '/api/workstation/desk/radar'
                    code, result = fetch(route + '?fid=R11')
                    self.assertEqual(code, 200)
                    self.assertEqual(result['comparison']['points'], comparison['points'])
                    self.assertEqual(result['radarVersion'], identifier)
                    self.assertEqual(fetch(result['comparison']['imageUrl']), (200, buffer.getvalue()))
                    self.assertIsNone(fetch(route + '?fid=R12')[1]['comparison'])
                    self.assertEqual(fetch(route, method='POST')[0], 403)
                    _, desk = fetch('/api/workstation/desk?fid=R11')
                    self.assertEqual(fetch(route, {'comparisonId': 'b' * 32}, desk['token'])[0], 409)
                    result = fetch(route, {'comparisonId': identifier}, desk['token'])
                    self.assertEqual(result[0], 200)
                    self.assertIn('action=inspect', result[1]['inspectionUrl'])
                    self.assertEqual(fetch(route, {'comparisonId': identifier}, desk['token']), result)
                    dump(saved / 'current.json', {'comparison': {**comparison, 'id': 'b' * 32}})
                    self.assertEqual(fetch(route, {'comparisonId': identifier}, desk['token']), result)
                    too_early = {'task_id': result[1]['taskId'], 'request_id': 'c' * 32, 'actor': 'Проверка',
                                 'observed_at': '2026-11-21T23:59:00+03:00', 'notes': '', 'outcome': 'unclear',
                                 'follow_up': '', 'photos': [], 'real_visit_confirmed': True,
                                 'moisture_check': {'depth_cm': 10, 'point_a_pct': 25, 'point_b_pct': 18}}
                    code, error = fetch('/api/scouting/visits', too_early, desk['token'])
                    self.assertEqual(code, 400)
                    self.assertIn('не раньше последней съёмки', error['error'])
                    measured = {**too_early, 'observed_at': '2026-11-24T12:00:00+03:00'}
                    narrative = {key: value for key, value in measured.items() if key != 'moisture_check'}
                    narrative.update(request_id='d' * 32, observed_at='2026-11-25T12:00:00+03:00',
                                     notes='Нужно вернуться с датчиком.')
                    self.assertEqual(fetch('/api/scouting/visits', narrative, desk['token'])[0], 200)
                    self.assertEqual(fetch('/api/workstation/desk/summary')[1]['openTasks'], 1)
                    self.assertEqual(fetch('/api/scouting/visits', measured, desk['token'])[0], 200)
                    self.assertEqual(fetch('/api/workstation/desk/summary')[1]['openTasks'], 0)
                    _, field = fetch('/api/workstation/desk/field?fid=R11')
                    history = next(event for event in field['events'] if 'moistureCheck' in event)
                    self.assertEqual(history['radarCheck'], comparison)
                    self.assertEqual(history['moistureCheck'], {'depthCm': 10, 'pointAPct': 25, 'pointBPct': 18})
                finally:
                    server.shutdown()
                    thread.join()
