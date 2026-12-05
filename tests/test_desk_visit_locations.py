"""Verify canonical visit points and photo history in a disposable local journal."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from PIL import Image

from agro_checker import farm_scouting as scout, scouting_server

VISITS = '/api/scouting/visits'
FIELD = '/api/workstation/desk/field?fid='


class DeskVisitLocationsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        server = scouting_server.make_server(root / 'journal', 0, root / 'farm')
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.store = server.scouting_store
        self.base = f'http://127.0.0.1:{server.server_port}'
        self.token = self.json('/api/scouting/state')[1]['token']

    def json(self, path, body=None, token=None, *, method=None):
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

    def task(self, fid):
        return scout.save_task(self.store, {
            'request_id': uuid4().hex, 'fragment': fid, 'actor': 'TEST fixture',
            'planned_date': '', 'objective': 'TEST in disposable store', 'source': 'manual',
            'coordinates': None,
        }, field_scope=True)

    def visit(self, task, **extra):
        observed = datetime.now(timezone.utc) - timedelta(minutes=1)
        return {'request_id': uuid4().hex, 'task_id': task['id'], 'observed_at': observed.isoformat(),
                'actor': 'TEST fixture', 'outcome': 'observed_change', 'notes': 'TEST observation',
                'follow_up': '', 'photos': [], 'real_visit_confirmed': True, **extra}

    def test_concurrent_offline_retry_saves_one_visit_bound_to_task_with_photo(self):
        planned = self.task('R11')
        later = self.task('R18')
        other_status, other_visit = self.json(VISITS, self.visit(later), self.token)
        self.assertEqual(other_status, 200, other_visit)
        image = io.BytesIO()
        Image.new('RGB', (8, 8), 'green').save(image, format='PNG')
        binary = image.getvalue()
        photo = {'filename': 'TEST-pattern.png', 'data_base64': base64.b64encode(binary).decode()}
        outside = {'latitude': 42.125, 'longitude': 35.875, 'source': 'device', 'accuracy_m': 6.25}
        body = self.visit(planned, observed_location=outside, photos=[photo])
        self.assertEqual(self.json(VISITS, method='POST')[0], 403)
        with ThreadPoolExecutor(max_workers=3) as threads:
            responses = list(threads.map(lambda _: self.json(VISITS, body, self.token), range(3)))
        status, row = responses[0]
        self.assertEqual(status, 200, row)
        self.assertEqual(responses, [responses[0]] * 3)
        self.assertEqual(len(self.store.records(scout.VISIT, scout.STREAM)), 2)
        self.assertEqual(row['payload']['observed_location'], outside)
        self.assertEqual(row['payload']['place'], planned['payload']['place'])
        self.assertNotEqual(row['payload']['place']['latitude'], outside['latitude'])
        self.assertFalse(row['payload']['model_training_eligible'])
        self.assertEqual(self.json(VISITS, {**body, 'observed_location': {**outside, 'accuracy_m': 7}}, self.token)[0], 400)

        _, history = self.json(FIELD + 'R11')
        event, = history['events']
        self.assertEqual((event['kind'], event['outcome'], event['result']),
                         ('inspection', 'observed_change', 'Изменения замечены'))
        self.assertEqual(event['observedLocation'], {
            'latitude': 42.125, 'longitude': 35.875, 'source': 'device', 'accuracyM': 6.25,
        })
        self.assertEqual(event['detailUrl'],
                         f"/scouting/inspections?field=R11#history?area=R11&task={planned['id']}&visit={row['id']}")
        photo_entry, = event['photos']
        self.assertEqual(photo_entry['name'], 'TEST-pattern.png')
        photo_id = row['payload']['photos'][0]['id']
        self.assertEqual(photo_entry['url'], f"{VISITS}/{row['id']}/photos/{photo_id}")
        with urlopen(self.base + photo_entry['url'], timeout=20) as response:
            self.assertEqual(response.headers.get_content_type(), 'image/png')
            self.assertEqual(response.read(), binary)
        self.assertEqual(self.json(f"{VISITS}/{other_visit['id']}/photos/{photo_id}")[0], 400)
        _, other = self.json(FIELD + 'R18')
        only, = other['events']
        self.assertIsNone(only['observedLocation'])
        self.assertEqual(only['photos'], [])

    def test_observed_wgs84_is_strict_and_optional(self):
        task = self.task('R11')
        point = {'latitude': 44, 'longitude': 39, 'source': 'manual'}
        invalid = [
            None, [], {'longitude': 39, 'source': 'manual'},
            {**point, 'latitude': True}, {**point, 'latitude': float('nan')},
            {**point, 'latitude': -90.1}, {**point, 'longitude': 180.1},
            {**point, 'longitude': float('inf')}, {**point, 'source': 'satellite'},
            {**point, 'accuracy_m': -1}, {**point, 'accuracy_m': None},
            {**point, 'accuracy_m': float('inf')}, {**point, 'accuracy_m': True},
            {**point, 'field_id': 'R18'},
        ]
        for location in invalid:
            with self.subTest(location=location):
                self.assertEqual(self.json(VISITS, self.visit(task, observed_location=location), self.token)[0], 400)
        self.assertEqual(self.store.records(scout.VISIT, scout.STREAM), [])
        status, manual = self.json(VISITS, self.visit(task, observed_location=point), self.token)
        self.assertEqual(status, 200, manual)
        self.assertEqual(manual['payload']['observed_location'], point)
        _, field = self.json(FIELD + 'R11')
        self.assertEqual(field['events'][0]['observedLocation'], point)

    def test_offline_sync_history_uses_observation_time_on_the_same_day(self):
        task = self.task('R11')
        last = (datetime.now(timezone.utc) - timedelta(days=1)).replace(hour=12)
        earlier = last - timedelta(hours=2)
        for observed, note in ((earlier, 'Утреннее наблюдение'), (last, 'Наблюдение в полдень')):
            code, saved = self.json(VISITS, self.visit(task, observed_at=observed.isoformat(), notes=note),
                                    self.token)
            self.assertEqual(code, 200, saved)
        _, field = self.json(FIELD + 'R11')
        self.assertEqual([event['notes'] for event in field['events']],
                         ['Наблюдение в полдень', 'Утреннее наблюдение'])

    def test_training_cannot_store_observed_gps(self):
        task = self.task('R11')
        raw = self.visit(task, observed_location={'latitude': 44, 'longitude': 39, 'source': 'device'})
        raw.pop('real_visit_confirmed')
        raw['training_visit_confirmed'] = True
        with self.assertRaisesRegex(ValueError, 'учебного осмотра'):
            scout.save_visit(self.store, raw, training=True)
        self.assertFalse(self.store.records(scout.VISIT, scout.STREAM))
