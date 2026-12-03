"""A fixed field exercise must reopen independently of the real farm, users' clocks and private files."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from agro_checker import farm_scouting, field20_journal, field20_training as training, field_risk
from agro_checker.field_store import FieldStore, stamp


class TrainingTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.farm = FieldStore(self.directory)
        self.farm.append('existing_farm_record', 'farm', {'note': 'Исходная запись хозяйства'})
        self.original = self.farm.records()

    def tearDown(self):
        self.assertEqual(self.farm.records(), self.original)

    def issue_request(self, card, point_index=0):
        point = (card['zones'] + [card['manual_point']])[point_index]
        return {'date': card['date'], 'card_version': card['card_version'], 'point_id': point['id']}

    def visit_request(self, issue):
        return {'request_id': uuid4().hex, 'issue_id': issue['issue_id'], 'point_id': issue['point_id'],
                'observed_at': '2027-05-17T10:25:00+03:00', 'actor': 'Учебный агроном',
                'outcome': 'clear', 'notes': 'Осмотрены 30 растений.', 'decision': 'Вернуться 20 мая.',
                'training_visit_confirmed': True}

    def test_full_workflow_card_map_persistence_and_separate_storage(self):
        card = training.morning(self.farm)
        self.assertEqual((card['date'], card['training'], card['status'], card['history']),
                         ('2027-05-17', True, 'risk', []))
        self.assertEqual(card['suggested_observed_at'], '2027-05-17T10:25:00+03:00')
        zone, = card['zones']
        self.assertEqual((zone['latitude'], zone['longitude'], zone['inspect_from'], zone['inspect_by']),
                         (45.082, 37.95, '2027-05-16', '2027-05-19'))
        self.assertIn('8 ч при +19 °C', ' '.join(zone['reasons']))
        days = zone['leaf_wet_days']
        self.assertEqual([d['date'] for d in days], [f'2027-05-{day:02}' for day in range(7, 17)])
        self.assertEqual(days[2], {'date': '2027-05-09', 'observed_hours': 24,
                                   'wet_hours': 8, 'wet_temperature_c': 19})
        self.assertTrue(all(d['observed_hours'] == 24 for d in days))
        self.assertTrue(all(d['wet_hours'] == 0 and d['wet_temperature_c'] is None
                            for d in days if d['date'] != '2027-05-09'))
        self.assertNotEqual(card['manual_point']['id'], zone['id'])
        args = self.issue_request(card)
        issue = training.prepare(self.farm, args)
        self.assertEqual(issue['inspection_kind'], 'signal')
        raw = self.visit_request(issue)
        saved = training.save_visit(self.farm, raw)
        self.assertTrue(saved['training'])
        self.assertEqual(saved['decision'], raw['decision'])
        reopened = FieldStore(self.directory)
        self.assertEqual(training.morning(reopened)['history'], [saved])
        self.assertEqual(training.save_visit(reopened, raw)['id'], saved['id'])
        training_store = FieldStore(self.directory / training.JOURNAL)
        visit, = training_store.records(farm_scouting.VISIT)
        self.assertIs(visit['payload']['real_visit_confirmed'], False)
        self.assertIs(visit['payload']['training_visit_confirmed'], True)
        self.assertEqual(visit['payload']['observation_source'], 'training_scenario')
        self.assertEqual(field20_journal.history(reopened), [])
        real_request = dict(raw)
        real_request['real_visit_confirmed'] = real_request.pop('training_visit_confirmed')
        with self.assertRaisesRegex(ValueError, 'выбранному месту'):
            field20_journal.save_visit(reopened, real_request, training.VISIT)

    def test_repeat_visits_at_the_same_scenario_time_show_latest_decision_first(self):
        card = training.morning(self.farm)
        issue = training.prepare(self.farm, self.issue_request(card))
        first_request = self.visit_request(issue)
        first = training.save_visit(self.farm, first_request)
        latest_request = {**first_request, 'request_id': uuid4().hex, 'decision': 'Повторить 21 мая.'}
        latest = training.save_visit(self.farm, latest_request)
        self.assertEqual((first['observed_at'], first['recorded_at']), (latest['observed_at'], latest['recorded_at']))
        self.assertEqual(training.morning(self.farm)['history'], [latest, first])

    def test_mismatched_date_point_confirmation_or_store_rejected_without_visit(self):
        card = training.morning(self.farm)
        request = self.issue_request(card)
        for change in [{'date': '2027-05-18'}, {'date': None}, {'card_version': 'mismatch'},
                       {'point_id': 'another-field'}, {'training': False}]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                training.prepare(self.farm, {**request, **change})
        with self.assertRaises(ValueError):
            training.morning(self.farm, '2027-05-18')
        independent = training.prepare(self.farm, self.issue_request(card, -1))
        self.assertEqual(independent['inspection_kind'], 'independent')
        issue = training.prepare(self.farm, request)
        raw = self.visit_request(issue)
        mistaken = dict(raw)
        mistaken['real_visit_confirmed'] = mistaken.pop('training_visit_confirmed')
        for body in [mistaken, {**raw, 'point_id': independent['point_id']}, {**raw, 'actor': ' '},
                     {**raw, 'issue_id': self.original[0]['id']}, {**raw, 'decision': ' '},
                     {**raw, 'training_visit_confirmed': False}, {**raw, 'observed_at': '2027-05-17T09:00+03:00'},
                     {**raw, 'observed_at': '2027-05-18T00:01+03:00'}, {**raw, 'observed_at': '2027-05-17'}]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                training.save_visit(self.farm, body)
        self.assertEqual(training.morning(self.farm)['history'], [])
        later = training.save_visit(self.farm, {**raw, 'observed_at': '2027-05-17T22:30:00+03:00'})
        self.assertGreaterEqual(stamp(later['recorded_at']), stamp(later['observed_at']))
        # A real-visit endpoint cannot accept the exercise's issue even if a caller points it at the exercise DB.
        with self.assertRaisesRegex(ValueError, 'другому журналу'):
            field20_journal.save_visit(FieldStore(self.directory / training.JOURNAL), mistaken, training.OPEN)

    def test_concurrent_initialization_and_retries(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            cards = list(pool.map(lambda _: training.morning(self.farm), range(4)))
            self.assertTrue(all(card == cards[0] for card in cards))
            request = self.issue_request(cards[0])
            issues = list(pool.map(lambda _: training.prepare(self.farm, request), range(4)))
            self.assertTrue(all(issue == issues[0] for issue in issues))
            raw = self.visit_request(issues[0])
            saved = list(pool.map(lambda _: training.save_visit(self.farm, raw), range(4)))
            self.assertTrue(all(row == saved[0] for row in saved))
        store = FieldStore(self.directory / training.JOURNAL)
        self.assertCountEqual([r['kind'] for r in store.records()],
                              [field_risk.SERIES, field_risk.RECORDS, farm_scouting.TASK, farm_scouting.VISIT])
