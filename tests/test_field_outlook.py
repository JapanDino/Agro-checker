from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from agro_checker import field_outlook as o
from agro_checker.field_store import FieldStore


def constant(day):
    return {'run':str(day), **{k:[v]*72 for k,v in zip(o.CHANNELS, (4,0,2))}}


class FieldOutlookTests(TestCase):
    def setUp(self):
        self.issue = date(2026, 3, 4)
        self.now = datetime(2026, 3, 4, 16, tzinfo=o.MSK)
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.store = FieldStore(self.path)

    def test_local_boundaries_and_visit_precipitation(self):
        run = constant(self.issue)
        run[o.CHANNELS[0]][20] = -10  # 23:00 on issue date, outside both targets
        run[o.CHANNELS[0]][44:46] = [-1, -2]  # 23:00 on D+1, midnight on D+2
        run[o.CHANNELS[1]][21+8] = 3  # Amount ending at 08:00 precedes the fixed window
        daily = o.daily_profile(run, 1)
        self.assertEqual((daily['target'], daily['raw_c']), ('2026-03-05', -1))
        self.assertEqual(daily['visit'], {'start_hour':8,'end_hour':11,'rain_mm':0,'max_wind_ms':2})
        run[o.CHANNELS[1]][21+9] = 3
        run[o.CHANNELS[2]][21+9] = 12
        self.assertEqual(o.daily_profile(run,1)['visit']['start_hour'],10)
        self.assertEqual(o.daily_profile(run,2)['raw_c'],-2)
        run[o.CHANNELS[0]][45] = None
        self.assertIsNone(o.daily_profile(run,2))
        with self.assertRaises(ValueError):
            o.calculate(run)

    def test_provider_run_identity_and_units(self):
        url = o.source_url(self.issue)
        self.assertIn('run=2026-03-04T00%3A00', url)
        self.assertIn('models=ecmwf_ifs', url)
        data = {'utc_offset_seconds':0,'latitude':45.05,'longitude':37.96,
                'hourly_units':{'time':'iso8601', **o.UNITS}, 'hourly':constant(self.issue)}
        start = datetime.combine(self.issue, datetime.min.time())
        data['hourly']['time'] = [(start+timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in range(72)]
        def read():
            with patch.object(o,'urlopen',return_value=BytesIO(json.dumps(data).encode())):
                return o.download_run(self.issue)
        self.assertEqual(read(),constant(self.issue))
        data['hourly_units']['wind_speed_10m']='km/h'
        with self.assertRaises(ValueError):
            read()
        data['hourly_units']['wind_speed_10m']='m/s'
        data['hourly']['time'][0]='2026-03-05T00:00'
        with self.assertRaises(ValueError):
            read()

    def test_clock_and_first_receipt_are_stable(self):
        self.assertEqual(o.nominal_run(self.now.replace(hour=14,minute=59)), self.issue-timedelta(days=1))
        self.assertEqual(o.nominal_run(self.now.replace(hour=15)), self.issue)
        with patch.object(o,'download_run',side_effect=constant) as download:
            with ThreadPoolExecutor(3) as workers:
                plans = list(workers.map(lambda _:o.saved_run(self.store,self.now),range(3)))
        self.assertEqual(download.call_count,1)
        self.assertEqual(plans, [plans[0]]*3)
        self.assertEqual(len(self.store.records(o.ISSUE_KIND)),1)
        self.assertEqual(self.store.records(o.ISSUE_KIND)[0]['payload']['source_hours'],constant(self.issue))
        self.assertNotIn('source_hours',plans[0])
        with patch.object(o,'download_run',side_effect=TimeoutError):
            state=o.overview(self.store,self.path,refresh=True,now=self.now+timedelta(days=1))
            self.assertEqual(state['mode'],'stale')
            self.assertEqual(state['plan'], plans[0])
            self.assertTrue(state['warning'])
        archived=o.overview(self.store,self.path,issue=str(self.issue),now=self.now+timedelta(days=5))
        self.assertEqual(archived['plan'],plans[0])

    def test_archive_is_offline_and_never_substitutes_facts(self):
        with patch.object(o,'download_run',side_effect=AssertionError):
            state=o.overview(self.store,self.path,issue=str(self.issue),now=self.now+timedelta(days=4))
            self.assertEqual(state['mode'],'archive')
            self.assertTrue(all('observed_c' not in d for d in state['plan']['days']))
            self.assertEqual(o.overview(self.store,self.path,now=self.now)['mode'],'empty')
            with self.assertRaises(ValueError):
                o.overview(self.store,self.path,issue='2026-02-30',now=self.now)
        with patch.object(o,'download_run',side_effect=TimeoutError):
            state=o.overview(self.store,self.path,refresh=True,now=self.now)
        self.assertIsNone(state['plan'])
        self.assertEqual(self.store.records(o.ISSUE_KIND),[])
        (self.path/'weather-daily.json').write_text('bad input')
        state=o.overview(self.store,self.path,issue=str(self.issue),now=self.now)
        self.assertEqual(state['mode'],'archive')
        self.assertIn('выгрузку',state['warning'])

    def test_conditional_probability_is_monotone_and_scores_match(self):
        plan=o.calculate(o.archive()[str(self.issue)])
        for d in plan['days']:
            probs=[d['risk_percent'][format(i/2,'g')] for i in range(-30,31)]
            self.assertEqual(sorted(probs),probs)
            self.assertTrue(0 <= min(probs) <= max(probs) <= 100)
            q=o.risk_model()['horizons'][str(d['lead'])]
            self.assertAlmostEqual(q['average'][q['method']],sum(q['scores'][t][q['method']] for t in ('0','3','5'))/3,places=5)
            self.assertGreater(q['days'],300)
            for audit in q['decisions'].values():
                self.assertGreaterEqual(audit['20'][0],audit['50'][0])
                self.assertGreaterEqual(audit['50'][1],audit['80'][1])
                for cutoff in ('20','50','80'):
                    hits,false = audit[cutoff]
                    self.assertLessEqual(hits,audit['events'])
                    self.assertLessEqual(false,q['days']-audit['events'])
        self.assertEqual([d['risk_percent']['0'] for d in plan['days']], [12.5, 75.4])

    def test_only_preissued_plans_score_against_completed_farm_days(self):
        plan=o.calculate(o.archive()[str(self.issue)])
        self.store.append(o.ISSUE_KIND,str(self.issue),plan,now=self.now+timedelta(days=1))
        first,second=[d['target'] for d in plan['days']]
        weather={'scope':'farm_context','columns':['День','Мин. температура, °C'],
                 'rows':[[first,1],[second,-1],['2026-03-07',0]],'last_date':'2026-03-07'}
        (self.path/'weather-daily.json').write_text(json.dumps(weather),encoding='utf-8')
        self.assertNotIn('2026-03-07',o.farm_minima(self.path))
        score=o.recorded_quality(self.store,o.farm_minima(self.path),self.now+timedelta(days=2))
        self.assertEqual((score[1]['late'],score[2]['pending']), (1,1))
        state=o.overview(self.store,self.path,issue=str(self.issue),now=self.now+timedelta(days=4))
        self.assertEqual([d['observed_c'] for d in state['plan']['days']],[1,-1])
        scored=state['recorded_quality'][2]
        self.assertEqual(scored['evaluated'],1)
        self.assertAlmostEqual(scored['mae_c'],.3)
        self.assertAlmostEqual(scored['brier_zero'],(.754-1)**2)
