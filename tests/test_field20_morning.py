"""Disposable harvest-2027 field records and uploads. No pilot inputs are modified."""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from agro_checker import field_risk as risk
from agro_checker import field20_morning as pilot
from agro_checker.field_store import FieldStore
from agro_checker.sector_refresh import sha

FID = pilot.FID
NOW = datetime(2027, 5, 12, 6, 30, tzinfo=risk.MSK)
FIRST_DAY = date(2027, 5, 2)
HEADER = 'тип;обводка;культура;дата_сева;фаза;дата_фазы;дата;препарат;вид\n'


class MorningTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.store = FieldStore(self.directory/'store')
        feature = {'type': 'Feature', 'properties': {'id': FID, 'field': '20', 'area_ha': 86.2},
                   'geometry': {'type': 'Polygon', 'coordinates': [[[37, 45], [38, 45], [37, 46], [37, 45]]]}}
        self.boundaries = {FID: feature}
        bundle = self.directory/'scouting-import.json'
        bundle.write_text('{}', encoding='utf8')
        (self.directory/'sensor-boundaries.geojson').write_text(json.dumps(
            {'schema_version': 1, 'scouting_import_sha256': sha(bundle), 'features': [feature]}), encoding='utf8')
        (self.directory/'crop-rotation.json').write_text(json.dumps({'2027': [
            {'field': '20', 'area_ha': 86.2, 'crop': 'Озимая пшеница', 'variety': 'Сорт'}]}), encoding='utf8')

    def records(self, *lines, now=NOW):
        raw = {'request_id': uuid4().hex, 'filename': 'farm.csv', 'confirm_farm_data': True,
               'csv': HEADER + '\n'.join(lines)}
        return risk.save_records(self.store, raw, now=now, boundaries=self.boundaries)

    def phase(self, phase='выход в трубку', when='2027-05-02', now=NOW):
        return self.records(f'поле;{FID};озимая пшеница;2026-10-14;{phase};{when};;;', now=now)

    def series(self, name='Низина', lon=37.1, hours=range(24), start=0, stop=10, wet=True, now=NOW, fid=FID):
        rows = ['время;лист_влажный;температура;влажность;осадки']
        for offset in range(start, stop):
            d = FIRST_DAY + timedelta(days=offset)
            rows.extend(f'{d.isoformat()}T{hour:02}:00:00+03:00;{int(wet and offset==2 and hour<8)};19;75;0'
                        for hour in hours)
        raw = {'request_id': uuid4().hex, 'node_name': name, 'fid': fid, 'csv': '\n'.join(rows)}
        if fid == FID:
            raw.update(latitude=45.1, longitude=lon)
        return risk.save_sensor_series(self.store, raw, now=now, boundaries=self.boundaries)

    def card(self, now=NOW, day=None):
        return pilot.morning(self.directory, self.store, day=day, now=now)

    def test_mapped_real_node_signal_and_other_node_normal(self):
        self.phase()
        self.records(f'обработка;{FID};;;;;2027-05-11;;без фунгицида')
        self.series(hours=range(12))
        self.series(hours=range(12))  # overlapping upload, do not count hours twice
        self.series(hours=range(12, 24))
        self.series(name='Верх', lon=37.3, wet=False)
        card = self.card()
        self.assertEqual((card['field_id'], card['status'], card['window_start'], card['window_end']),
                         (FID, 'risk', '2027-05-02', '2027-05-11'))
        wet, dry = card['zones']
        self.assertEqual((wet['name'], wet['status'], dry['name'], dry['status']), ('Низина', 'risk', 'Верх', 'normal'))
        self.assertIn('8 ч', wet['reasons'][0])
        self.assertEqual((wet['inspect_from'], wet['inspect_by']), ('2027-05-11', '2027-05-14'))
        self.assertFalse(wet['missing'])

    def test_partial_nodes_never_combine_including_relocated_node(self):
        self.phase()
        self.series(hours=range(12))
        self.series(lon=37.3, hours=range(12, 24))
        card = self.card()
        self.assertEqual(card['status'], 'no_data')
        self.assertEqual(len({z['id'] for z in card['zones']}), 2)
        for zone in card['zones']:
            self.assertEqual((zone['status'], zone['hourly_days']), ('no_data', 0))
            self.assertIn('02.05 (12 ч)', ' '.join(zone['missing']))

    def test_chart_distinguishes_partial_dry_wet_and_missing_journal_days(self):
        self.series(hours=range(3), start=0, stop=1)
        self.series(hours=range(5), start=2, stop=3)
        # Two samples at 08:xx count as one hour. The dry hour does not enter the temperature mean.
        csv = ('время;лист_влажный;температура;влажность;осадки\n'
               '2027-05-05T08:00:00+03:00;1;16;96;0\n'
               '2027-05-05T08:30:00+03:00;1;20;96;0\n'
               '2027-05-05T09:00:00+03:00;1;22;96;0\n'
               '2027-05-05T10:00:00+03:00;0;5;60;0')
        risk.save_sensor_series(self.store, {'request_id': uuid4().hex, 'node_name': 'Низина', 'fid': FID,
                                'latitude': 45.1, 'longitude': 37.1, 'csv': csv}, now=NOW, boundaries=self.boundaries)
        zone, = self.card()['zones']
        days = zone['leaf_wet_days']
        self.assertEqual(len(days), 10)
        self.assertEqual(days[:4], [
            {'date': '2027-05-02', 'observed_hours': 3, 'wet_hours': 0, 'wet_temperature_c': None},
            {'date': '2027-05-03', 'observed_hours': 0, 'wet_hours': None, 'wet_temperature_c': None},
            {'date': '2027-05-04', 'observed_hours': 5, 'wet_hours': 5, 'wet_temperature_c': 19},
            {'date': '2027-05-05', 'observed_hours': 3, 'wet_hours': 2, 'wet_temperature_c': 20},
        ])

    def test_exact_gaps_and_no_evidence_before_archive_cutoff(self):
        self.series(now=NOW+timedelta(hours=2))
        self.phase(now=NOW+timedelta(hours=2))
        self.records(f'обработка;{FID};;;;;2027-05-11;;без фунгицида', now=NOW+timedelta(hours=2))
        card = self.card(now=NOW+timedelta(days=1), day='2027-05-12')
        self.assertEqual((card['status'], card['zones']), ('no_data', []))
        gaps = ' '.join(card['missing'])
        for need in ('дата сева', 'фаз', 'координаты', 'влажность листа', 'без фунгицида', '02.05.2027'):
            self.assertIn(need, gaps)
        self.assertEqual(self.card(now=NOW+timedelta(hours=3))['status'], 'risk')
        self.assertEqual(self.card(day='2027-05-13')['status'], 'no_data')

    def test_treatment_without_all_washoff_hours_then_protection(self):
        self.phase()
        self.series(hours=range(20))
        self.records(f'обработка;{FID};;;;;2027-05-03;Ф;фунгицид')
        card = self.card()
        self.assertEqual(card['status'], 'no_data')
        self.assertIn('Осадки узла за 24 часа после обработки 03.05.2027', ' '.join(card['missing']))
        self.series(hours=range(20, 24))
        self.assertEqual(self.card()['status'], 'normal')

    def test_pilot_and_legacy_import_scopes_and_phase_corrections(self):
        self.records('поле;R08;озимая пшеница;2026-10-14;флаговый лист;2027-05-02;;;')
        self.series(fid='R08')
        self.assertFalse(self.card()['zones'])
        self.phase()
        self.phase(phase='кущение')
        self.series()
        card = self.card()
        self.assertEqual(card['status'], 'normal')  # exact dated phase correction, no open susceptible episode
        records, _ = risk._active_records(self.store, 'journal')
        self.assertEqual([f['id'] for f in records['fields']], ['R08'])
        self.phase(phase='флаговый лист', when='2027-05-13')  # future observations cannot change this morning
        self.assertEqual(self.card()['status'], 'normal')

    def test_boundary_hash_polygon_and_request_shape(self):
        self.assertEqual(self.card()['manual_point']['id'], 'field-reference')
        raw = {'filename': 'pilot.csv', 'csv': HEADER+f'поле;{FID};озимая пшеница;2026-10-14;;;;;'}
        self.assertFalse(risk.records_preview(self.store, raw, self.boundaries)['errors'])
        self.assertTrue(risk.records_preview(self.store, raw, {})['errors'])
        with self.assertRaisesRegex(ValueError, 'за пределами'):
            self.series(lon=37.95)  # inside bbox, outside triangle
        (self.directory/'scouting-import.json').write_text('{"changed":true}', encoding='utf8')
        card = self.card()
        self.assertIsNone(card['manual_point'])
        self.assertIsNone(card['boundary'])
        self.assertIsNone(card['field_id'])
        with self.assertRaisesRegex(ValueError, 'вне сезона'):
            self.card(day='2027-09-01')
