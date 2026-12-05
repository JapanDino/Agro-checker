"""Test pinned comparison tasks and paired moisture in a disposable journal."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from agro_checker import farm_scouting as scout, radar_task, scouting_server

TASKS = '/api/scouting/tasks'
VISITS = '/api/scouting/visits'
FIELD = '/api/workstation/desk/field?fid='


def comparison():
    return {
        'id': 'a' * 32, 'beforeDate': '2026-11-20', 'afterDate': '2026-11-29',
        'points': [{'id': 'A', 'latitude': 45.0740676, 'longitude': 37.9545655},
                   {'id': 'B', 'latitude': 45.0756364, 'longitude': 37.9489468}],
    }


class RadarVisitTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        server = scouting_server.make_server(root / 'journal', 0, root / 'context')
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.store = server.scouting_store
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.token = self.call('/api/scouting/state')[1]['token']

    def call(self, path, body=None):
        headers = {} if body is None else {'Content-Type': 'application/json', 'X-Field-Token': self.token}
        request = Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                          headers=headers)
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def task_body(self):
        return {'request_id': uuid4().hex, 'fragment': 'R11', 'actor': 'TEST fixture',
                'planned_date': '', 'objective': 'TEST task', 'source': 'manual', 'coordinates': None}

    def visit(self, task_id, **extra):
        observed = datetime.now(timezone.utc) - timedelta(minutes=1)
        return {'request_id': uuid4().hex, 'task_id': task_id, 'observed_at': observed.isoformat(),
                'actor': 'TEST fixture', 'outcome': 'observed_change', 'notes': 'TEST measurement',
                'follow_up': '', 'photos': [], 'real_visit_confirmed': True, **extra}

    def test_pair_is_pinned_once_and_cannot_be_supplied_in_task_post(self):
        body = comparison()
        expected = comparison()
        with ThreadPoolExecutor(max_workers=3) as threads:
            responses = list(threads.map(lambda _: radar_task.open_task(self.store, body), range(3)))
        first = responses[0]
        self.assertEqual(responses, [first] * 3)
        event, = self.store.records(scout.TASK, scout.STREAM)
        self.assertEqual(first, {'taskId': event['id'],
                                 'inspectionUrl': ('/scouting/inspections?field=R11#history?area=R11'
                                                   f"&task={event['id']}&action=inspect")})
        self.assertEqual(event['payload']['radar_check'], expected)
        self.assertEqual(event['payload']['place']['scope'], 'field')
        self.assertEqual(event['payload']['place']['fragment'], 'R11')
        self.assertEqual(event['payload']['planned_date'], '')
        self.assertEqual(event['payload']['actor'], 'Агроном')
        self.assertEqual(self.store.records(scout.VISIT, scout.STREAM), [])
        body['points'].reverse()
        body['experimentLabel'] = 'Presentation only'
        body['points'][0]['label'] = 'Point B'
        self.assertEqual(radar_task.open_task(self.store, body), first)
        body['points'][0]['latitude'] -= .001
        with self.assertRaises(ValueError):
            radar_task.open_task(self.store, body)
        body['id'] = 'c' * 32
        body['points'][0]['latitude'] += .05
        with self.assertRaisesRegex(ValueError, 'внутри обводки R11'):
            radar_task.open_task(self.store, body)
        self.assertEqual(self.call(TASKS, {**self.task_body(), 'radar_check': expected})[0], 400)
        self.assertEqual(self.store.records(scout.TASK, scout.STREAM), [event])

    def test_paired_visit_retries_preserve_percentages_and_point(self):
        task_id = radar_task.open_task(self.store, comparison())['taskId']
        observed_point = {'latitude': 45.11, 'longitude': 38.55, 'source': 'manual'}
        raw = self.visit(task_id, observed_location=observed_point, notes='',
                         moisture_check={'depth_cm': 12.5, 'point_a_pct': 0, 'point_b_pct': 31.2})
        with ThreadPoolExecutor(max_workers=3) as threads:
            responses = list(threads.map(lambda _: self.call(VISITS, raw), range(3)))
        status, saved = responses[0]
        self.assertEqual(status, 200, saved)
        self.assertEqual(responses, [responses[0]] * 3)
        self.assertEqual(saved['payload']['moisture_check'], raw['moisture_check'])
        self.assertEqual(saved['payload']['notes'], '')
        self.assertEqual(saved['payload']['observed_location'], observed_point)
        self.assertFalse(saved['payload']['model_training_eligible'])
        self.assertEqual(self.store.records(scout.VISIT, scout.STREAM), [saved])
        changed = {**raw, 'moisture_check': {**raw['moisture_check'], 'point_b_pct': 31.3}}
        self.assertEqual(self.call(VISITS, changed)[0], 400)
        _, field = self.call(FIELD + 'R11')
        only, = field['events']
        self.assertEqual(only['moistureCheck'], {'depthCm': 12.5, 'pointAPct': 0, 'pointBPct': 31.2})
        self.assertEqual(only['observedLocation'], observed_point)
        self.assertEqual(self.call(FIELD + 'R18')[1]['events'], [])

    def test_only_trusted_tasks_allow_exact_nonnegative_finite_measurements(self):
        regular = scout.save_task(self.store, self.task_body(), field_scope=True)
        radar = radar_task.open_task(self.store, comparison())['taskId']
        valid = {'depth_cm': 10, 'point_a_pct': 100, 'point_b_pct': 0}
        invalid = [None, [], {'depth_cm': 10}, {**valid, 'volume': 'VWC'}, {**valid, 'depth_cm': 0},
                   {**valid, 'depth_cm': 100.1}, {**valid, 'depth_cm': True},
                   {**valid, 'point_a_pct': -0.1}, {**valid, 'point_b_pct': 100.1},
                   {**valid, 'point_a_pct': float('nan')}, {**valid, 'point_b_pct': float('inf')},
                   {**valid, 'point_a_pct': '17.5'}]
        for bad in invalid:
            with self.subTest(moisture=bad):
                self.assertEqual(self.call(VISITS, self.visit(radar, moisture_check=bad))[0], 400)
        self.assertEqual(self.call(VISITS, self.visit(regular['id'], moisture_check=valid))[0], 400)
        self.assertEqual(self.call(VISITS, self.visit(radar, outcome='not_checked', moisture_check=valid))[0], 400)
        self.assertEqual(self.call(VISITS, self.visit(regular['id'], notes=''))[0], 400)
        self.assertEqual(self.store.records(scout.VISIT, scout.STREAM), [])
        self.assertEqual(self.call(VISITS, self.visit(regular['id']))[0], 200)
        self.assertNotIn('moistureCheck', self.call(FIELD + 'R11')[1]['events'][0])
        self.assertEqual(self.call(VISITS, self.visit(radar, moisture_check=valid))[0], 200)
