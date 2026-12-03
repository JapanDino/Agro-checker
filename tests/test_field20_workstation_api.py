"""Exercise the same field-20 workflow through both product entry points."""
from contextlib import ExitStack
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agro_checker import field_server, scouting_server


class MorningClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2027, 5, 17, 8, tzinfo=timezone.utc).astimezone(tz)


class Field20WorkstationApiTest(unittest.TestCase):
    def exercise(self, factory):
        with ExitStack() as stack:
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            package = root / 'scouting-import.json'
            package.write_text('{}', encoding='utf-8')
            feature = {'type': 'Feature', 'properties': {'id': 'A20-862', 'field': '20', 'area_ha': 86.2},
                       'geometry': {'type': 'Polygon', 'coordinates': [
                           [[37.95, 45.08], [37.97, 45.08], [37.97, 45.09], [37.95, 45.09], [37.95, 45.08]]]}}
            (root / 'sensor-boundaries.geojson').write_text(json.dumps({
                'schema_version': 1, 'scouting_import_sha256': sha256(package.read_bytes()).hexdigest(),
                'features': [feature]}), encoding='utf-8')
            (root / 'crop-rotation.json').write_text(json.dumps({
                '2027': [{'field': '20', 'area_ha': 86.2, 'crop': 'Озимая пшеница'}]}), encoding='utf-8')
            stack.enter_context(patch.object(scouting_server, 'DEFAULT_DIRECTORY', root))
            for module in ['field20_journal', 'field20_morning', 'field_risk', 'farm_scouting']:
                stack.enter_context(patch('agro_checker.' + module + '.datetime', MorningClock))
            options = {'field_context_directory': root} if factory is scouting_server.make_server else {}
            server = stack.enter_context(factory(root / 'journal', 0, **options))
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            stack.callback(thread.join)
            stack.callback(server.shutdown)
            base = f'http://127.0.0.1:{server.server_port}'

            def call(path, body=None, token=''):
                data = None if body is None else json.dumps(body).encode()
                request = Request(base + path, data=data, headers={'Content-Type': 'application/json',
                                                                  'X-Field-Token': token})
                try:
                    with urlopen(request) as response:
                        return response.status, json.load(response)
                except HTTPError as error:
                    return error.code, json.load(error)

            prefix = '/api/workstation/field20'
            route = prefix + '/morning?date=2027-05-17'
            status, card = call(route)
            self.assertEqual((status, card['status'], card['history']), (200, 'no_data', []))
            self.assertTrue(card['missing'])
            self.assertEqual(call(route + '&date=2027-05-18')[0], 400)
            token = card['token']
            node = {'fid': 'A20-862', 'node_name': 'Узел проверки', 'request_id': 'c' * 32,
                    'latitude': 45.085, 'longitude': 37.96,
                    'csv': 'time;leaf_wet;temperature;humidity;rain\n2027-05-16T08:00;0;17;60;0'}
            self.assertEqual(call('/api/scouting/sensor-series', node, token)[0], 200)
            args = {'date': card['date'], 'point_id': card['manual_point']['id'], 'card_version': card['card_version']}
            self.assertEqual(call(prefix + '/issues', args)[0], 403)
            self.assertEqual(call(prefix + '/issues', args, token)[0], 400)  # newer measurements
            updated = call(route)[1]
            self.assertEqual(updated['zones'][0]['name'], node['node_name'])
            args['card_version'] = updated['card_version']
            status, issue = call(prefix + '/issues', args, token)
            self.assertEqual((status, issue['inspection_kind']), (200, 'independent'))
            self.assertEqual(call(prefix + '/issues', args, token)[1]['issue_id'], issue['issue_id'])
            visit = {'request_id': 'a' * 32, 'issue_id': issue['issue_id'], 'point_id': issue['point_id'],
                     'observed_at': '2027-05-17T10:45:00+03:00', 'actor': 'Агроном', 'outcome': 'clear',
                     'notes': 'Листья в точке осмотрены.', 'decision': 'Повторить обход в пятницу.',
                     'real_visit_confirmed': True}
            self.assertEqual(call(prefix + '/inspections', dict(visit, decision=' '), token)[0], 400)
            status, saved = call(prefix + '/inspections', visit, token)
            self.assertEqual(status, 200, saved)
            self.assertEqual(saved['decision'], visit['decision'])
            self.assertEqual(call(prefix + '/inspections', visit, token)[1]['id'], saved['id'])
            self.assertEqual([r['id'] for r in call(route)[1]['history']], [saved['id']])

            training = prefix + '/training'
            status, example = call(training + '/morning')
            self.assertEqual(status, 200, example)
            self.assertEqual((example['date'], example['status'], example['training'], example['history']),
                             ('2027-05-17', 'risk', True, []))
            self.assertEqual(call(training + '/morning?date=2027-05-18')[0], 400)
            start = {'date': example['date'], 'point_id': example['zones'][0]['id'],
                     'card_version': example['card_version']}
            self.assertEqual(call(training + '/issues', start)[0], 403)
            status, lesson = call(training + '/issues', start, example['token'])
            self.assertEqual(status, 200, lesson)
            self.assertEqual(lesson['inspection_kind'], 'signal')
            self.assertEqual(call(training + '/inspections', visit, token)[0], 400)
            example_visit = {**visit, 'issue_id': lesson['issue_id'], 'point_id': lesson['point_id'],
                             'observed_at': example['suggested_observed_at'], 'training_visit_confirmed': True}
            del example_visit['real_visit_confirmed']
            self.assertEqual(call(prefix + '/inspections', example_visit, token)[0], 400)
            status, practice = call(training + '/inspections', example_visit, example['token'])
            self.assertEqual(status, 200, practice)
            self.assertEqual([r['id'] for r in call(training + '/morning')[1]['history']], [practice['id']])
            self.assertEqual([r['id'] for r in call(route)[1]['history']], [saved['id']])

    def test_both_servers(self):
        for factory in [scouting_server.make_server, field_server.make_server]:
            with self.subTest(server=factory.__module__):
                self.exercise(factory)
