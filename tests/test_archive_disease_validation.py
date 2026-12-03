from datetime import date, timedelta
from tempfile import TemporaryDirectory
import unittest

from agro_checker import archive_disease_validation as archive
from agro_checker import field_risk as risk
from agro_checker.field_store import FieldStore


class ArchiveValidationTest(unittest.TestCase):
    def test_metrics_require_dated_same_disease_and_complete_inputs(self):
        store = FieldStore(self.enterContext(TemporaryDirectory()))
        start = date(2026, 5, 1)
        observed = start + timedelta(days=17)
        calendar = [start + timedelta(days=i) for i in range(26)]
        wet_day = observed - timedelta(days=7)
        hourly = {day: [(h, 18, 96 if day == wet_day else 60, 0) for h in range(24)] for day in calendar}
        field = lambda fid, phase: {'id':fid, 'crop':archive.CROP, 'sowing_date':'2025-10-10',
                                    'phases':[{'date':day.isoformat(), 'phase':phase} for day in calendar]}
        ids = ('R11', 'R12', 'R13', 'R14', 'R15')
        store.append(risk.RECORDS, risk.STREAM, {
            'fields': [field(fid, 'выход в трубку' if fid in ('R11','R13') else 'кущение') for fid in ids],
            'treatments': [{'id':fid, 'kind':risk.NO_FUNGICIDE, 'date':day.isoformat(), 'product':''}
                           for fid in ids for day in calendar], 'foci': []
        })
        def mark(fid, result, **overrides):
            return {'fid':fid, 'observed_on':observed.isoformat(), 'disease':'септориоз',
                    'real_visit_confirmed':True, 'result':result, **overrides}
        marks = [mark('R11','focus'), mark('R12','focus'), mark('R13','clean'), mark('R14','clean'),
                 mark('R15','focus'), mark('R15','clean'), mark('R16','clean'), mark('R17','clean', disease=''),
                 mark('R18','focus', real_visit_confirmed=False)]
        scored = archive.validate(store, marks, hourly, observed)
        self.assertEqual((scored['observations'], scored['scored'], scored['conflicting'], scored['unavailable']),
                         (6,4,1,1))
        self.assertEqual(scored['scores'], {'found':1,'missed':1,'false_signals':1,'clear':1})
        self.assertEqual(scored['median_lead_days'], 7)
        self.assertEqual(archive.validate(store, marks, hourly, observed-timedelta(days=1))['scored'], 0)
        del hourly[start + timedelta(days=1)]
        incomplete = archive.validate(store, marks, hourly, observed)
        self.assertEqual(incomplete['scored'], 0)
        self.assertIsNone(incomplete['median_lead_days'])

    def test_archived_rust_has_weather_replay_without_scoring_missing_field_inputs(self):
        store = FieldStore(self.enterContext(TemporaryDirectory()))
        observed = date(2024, 6, 10)
        wet = {observed - timedelta(days=10), observed}
        hourly = {
            day: [(hour, 18, 96 if day in wet else 60, 0) for hour in range(24)]
            for day in (observed - timedelta(days=offset) for offset in range(17))
        }
        visit = {
            'fid': 'A04-1562', 'field': '4', 'area_ha': 156.17, 'crop': 'Озимая пшеница',
            'observed_on': observed.isoformat(),
            'finding': {'disease': 'brown_rust', 'result': 'focus', 'description': 'Бурая ржавчина'},
        }
        rows = [visit, {**visit, 'fid': 'A04-748', 'finding': None},
                {**visit, 'fid': 'A35-1888', 'crop': 'Подсолнечник'}]
        result = archive.validate(store, [], hourly, observed, rows)
        self.assertEqual(result['observations'], 0)
        rust, = result['additional']
        self.assertEqual((rust['observations'], rust['scored'], rust['unavailable']), (1, 0, 1))
        case, = rust['cases']
        self.assertEqual(case['status'], 'no_data')
        self.assertEqual(case['weather']['covered_days'], 16)
        episode, = case['weather']['episodes']
        self.assertEqual((episode['date'], episode['inspect_by']), ('2024-05-31', '2024-06-10'))
        self.assertEqual(archive.validate(store, [], hourly, observed - timedelta(days=1), rows)['additional'], [])
