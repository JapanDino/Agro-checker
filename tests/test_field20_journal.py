"""Visits, maps and records below exist only in temporary stores."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from agro_checker import farm_scouting as scout
from agro_checker import field20_journal as journal
from agro_checker.field_store import FieldStore


NOW = datetime(2027, 4, 5, 6, tzinfo=timezone.utc)
LATER = NOW + timedelta(hours=2)


class Field20JournalTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.store = FieldStore(self.directory / 'journal')
        package = b'{}'
        feature = {'type': 'Feature', 'properties': {'id': 'A20-862', 'field': '20', 'area_ha': 86.2},
                   'geometry': {'type': 'Polygon', 'coordinates': [
                       [[37.9, 45.0], [38.3, 45.0], [38.3, 45.2], [37.9, 45.2], [37.9, 45.0]]]}}
        (self.directory / 'scouting-import.json').write_bytes(package)
        (self.directory / 'sensor-boundaries.geojson').write_text(json.dumps({
            'schema_version': 1, 'scouting_import_sha256': sha256(package).hexdigest(),
            'features': [feature]}), encoding='utf-8')
        self.zone = {'id': 'test-node', 'name': 'Тестовый узел', 'latitude': 45.1, 'longitude': 38.1,
                     'status': 'risk', 'reasons': ['Первоначальное основание'], 'missing': ['Точечный пробел']}
        self.reference = {'id': 'field-reference', 'name': 'Ориентир', 'latitude': 45.09, 'longitude': 38.11}
        self.card = {'field_id': 'A20-862', 'field': '20', 'season': 2027, 'date': '2027-04-05',
                     'min_date': '2026-09-01', 'max_date': '2027-08-31', 'as_of': NOW.isoformat(),
                     'zones': [self.zone], 'manual_point': self.reference, 'status': 'risk',
                     'missing': ['Общий пробел'], 'rules_version': 'test'}
        mock = patch('agro_checker.field20_morning.morning', side_effect=lambda *a, **kw: deepcopy(self.card))
        mock.start()
        self.addCleanup(mock.stop)

    def request(self, point=None):
        return {'date': self.card['date'], 'point_id': point or self.zone['id'],
                'card_version': journal.card_version(self.card)}

    def prepare(self, point=None):
        return journal.prepare(self.directory, self.store, self.request(point), NOW)

    def visit(self, issue, **changes):
        return {'request_id': uuid4().hex, 'issue_id': issue['issue_id'], 'point_id': issue['point_id'],
                'observed_at': (NOW + timedelta(minutes=20)).isoformat(),
                'actor': 'Тест', 'outcome': 'uncertain', 'notes': 'Наблюдение из теста',
                'decision': 'Проверить повторно', 'real_visit_confirmed': True, **changes}

    def test_derived_chart_preserves_existing_issue_until_hourly_evidence_changes(self):
        self.zone['evidence'] = 'original-hourly-data'
        before = self.prepare()
        version = journal.card_version(self.card)
        self.zone['leaf_wet_days'] = [{'date': '2027-04-04', 'observed_hours': 24,
                                      'wet_hours': 3, 'wet_temperature_c': 17.5}]
        self.assertEqual(journal.card_version(self.card), version)
        self.assertEqual(self.prepare()['issue_id'], before['issue_id'])
        self.zone['evidence'] = 'corrected-hourly-data'
        self.assertNotEqual(journal.card_version(self.card), version)
        self.assertNotEqual(self.prepare()['issue_id'], before['issue_id'])

    def test_concurrent_issue_and_visit_retries_share_one_pair_of_native_records(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            issued = list(pool.map(lambda _: self.prepare(), range(2)))
        self.assertEqual(issued[0], issued[1])
        self.assertEqual(journal.history(self.store), [])
        self.card['as_of'] = LATER.isoformat()
        self.assertEqual(self.prepare(), issued[0])
        raw = self.visit(issued[0])
        with ThreadPoolExecutor(max_workers=2) as pool:
            saved = list(pool.map(lambda _: journal.save_visit(self.store, raw, LATER), range(2)))
        self.assertEqual(saved[0], saved[1])
        with self.assertRaisesRegex(ValueError, 'другим содержимым'):
            journal.save_visit(self.store, {**raw, 'decision': 'Попытка изменить запись'}, LATER)
        self.zone['reasons'] = ['Изменившееся позже основание']
        row, = journal.history(self.store)
        self.assertEqual(row['reasons'], ['Первоначальное основание'])
        self.assertEqual(row['missing'], ['Общий пробел', 'Точечный пробел'])
        self.assertEqual(row['inspection_kind'], 'signal')
        self.assertEqual(row['point'], {'longitude': 38.1, 'latitude': 45.1})
        native = scout.listing(self.store)
        self.assertEqual(len(native['tasks']), 1)
        self.assertEqual(row['card_version'], native['tasks'][0]['payload'][journal.ISSUE]['card_version'])
        self.assertEqual(len(native['visits']), 1)
        self.assertEqual(native['visits'][0]['payload']['follow_up'], raw['decision'])
        self.assertEqual(row, saved[0])

    def test_field_point_card_version_and_date_are_checked_before_any_write(self):
        request = self.request()
        self.zone['reasons'] = ['Обновлённое основание']
        for invalid in [request, self.request('other'), {**self.request(), 'date': '2027-04-06'},
                        {**self.request(), 'latitude': 45.1}]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                journal.prepare(self.directory, self.store, invalid, NOW)
        self.zone['longitude'] = 43.0
        with self.assertRaises(ValueError):
            self.prepare()
        (self.directory / 'scouting-import.json').write_bytes(b'changed import')
        with self.assertRaises(ValueError):
            self.prepare('field-reference')
        self.assertEqual(self.store.records(), [])

    def test_adjacent_nodes_have_separate_histories_even_in_the_same_grid_cell(self):
        nearby = {**self.zone, 'id': 'second-node', 'longitude': self.zone['longitude']+0.000001}
        self.card['zones'].append(nearby)
        first = self.prepare()
        self.prepare(nearby['id'])
        places = [task['payload']['place']['id'] for task in scout.listing(self.store)['tasks']]
        self.assertEqual(len(set(places)), 2)
        self.card['as_of'] = LATER.isoformat()
        self.assertEqual(self.prepare(), first)

    def test_only_confirmed_real_observations_and_matching_points_can_complete_a_signal(self):
        issue = self.prepare()
        for changes in [{'real_visit_confirmed': False}, {'decision': ' '}, {'notes': ''}, {'actor': ''},
                        {'outcome': 'unrecognized'}, {'point_id': 'field-reference'}, {'issue_id': uuid4().hex},
                        {'observed_at': (NOW-timedelta(seconds=1)).isoformat()},
                        {'observed_at': (LATER+timedelta(seconds=1)).isoformat()}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                journal.save_visit(self.store, self.visit(issue, **changes), LATER)
        self.assertEqual(journal.history(self.store), [])

    def test_independent_visit_preserves_gaps_and_does_not_claim_another_points_signal(self):
        reference = self.prepare('field-reference')
        earlier = (NOW-timedelta(minutes=30)).isoformat()
        row = journal.save_visit(self.store, self.visit(reference, observed_at=earlier), LATER)
        self.assertEqual(row['inspection_kind'], 'independent')
        self.assertIsNone(row['signal_status'])
        self.assertEqual(row['field_status'], 'risk')
        self.assertEqual(row['missing'], self.card['missing'])
        self.card.update(status='no_data', zones=[])
        manual = self.prepare('field-reference')
        self.assertNotEqual(reference['issue_id'], manual['issue_id'])
        raw = self.visit(manual)
        self.assertEqual(journal.save_visit(self.store, raw, LATER)['signal_status'], 'no_data')
        with self.assertRaises(ValueError):
            journal.save_visit(self.store, self.visit(manual, observed_at='2027-04-04T10:00:00+03:00'), LATER)
        self.assertEqual([r['issue_id'] for r in journal.history(self.store)],
                         [manual['issue_id'], reference['issue_id']])

    def test_shared_scouting_form_requires_decision_and_shows_its_visit_in_field_history(self):
        issue = self.prepare('field-reference')
        raw = {'request_id': uuid4().hex, 'task_id': issue['issue_id'], 'actor': 'Тест',
               'observed_at': NOW.isoformat(), 'outcome': 'observed_change', 'notes': 'Наблюдение',
               'follow_up': '', 'photos': [], 'real_visit_confirmed': True}
        with self.assertRaises(ValueError):
            scout.save_visit(self.store, raw, LATER)
        raw['follow_up'] = 'Вернуться и сверить'
        visit = scout.save_visit(self.store, raw, LATER)
        self.assertEqual(scout.save_visit(self.store, raw, LATER), visit)
        row, = journal.history(self.store)
        self.assertEqual((row['id'], row['outcome'], row['decision']),
                         (visit['id'], 'found', raw['follow_up']))

    def test_unrelated_scouting_task_and_visit_do_not_join_field_history(self):
        manual = {'request_id': uuid4().hex, 'fragment': 'A20-862', 'actor': 'Тест',
                  'planned_date': '', 'objective': 'Отдельная задача', 'source': 'manual',
                  'coordinates': [38.1, 45.1]}
        boundary = {'A20-862': json.loads((self.directory / 'sensor-boundaries.geojson')
                                         .read_text(encoding='utf-8'))['features'][0]}
        task = scout.save_task(self.store, manual, NOW, boundaries=boundary)
        raw = {'request_id': uuid4().hex, 'task_id': task['id'], 'actor': 'Тест', 'observed_at': NOW.isoformat(),
               'outcome': 'nothing_notable', 'notes': 'Отдельный осмотр', 'follow_up': '', 'photos': [],
               'real_visit_confirmed': True}
        scout.save_visit(self.store, raw, LATER)
        self.assertEqual(journal.history(self.store), [])
        with self.assertRaises(ValueError):
            journal.save_visit(self.store, self.visit({'issue_id': task['id'], 'point_id': 'test-node'}), LATER)
