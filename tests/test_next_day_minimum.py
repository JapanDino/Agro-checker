from datetime import date, timedelta
from unittest import TestCase

from agro_checker import next_day_minimum as model


class NextDayMinimumTest(TestCase):
    def setUp(self):
        self.issue = date(2025, 4, 1)
        self.cutoff = self.issue + timedelta(days=3)
        self.data = {'scope': 'farm_context', 'columns': ['День', *model.CHANNELS],
                     'last_date': self.cutoff.isoformat(), 'rows': [
                         [(self.issue + timedelta(days=i)).isoformat(), 5, 15, .5, 60, 3]
                         for i in range(-6, 4)]}

    def report(self):
        return model.report(self.data, self.issue, completed_through=self.cutoff)

    def test_only_past_seven_days_affect_prediction(self):
        first = self.report()
        self.assertEqual((first['target_date'], first['observed_c']), ('2025-04-02', 5))
        self.assertIsNotNone(first['predicted_c'])
        self.data['rows'][7][1] = -10
        self.data['rows'][8][3] = 150
        revised = self.report()
        self.assertEqual(revised['predicted_c'], first['predicted_c'])
        self.assertEqual(revised['observed_c'], -10)
        self.assertAlmostEqual(revised['absolute_error_c'], abs(revised['predicted_c'] + 10), places=2)
        self.data['rows'][6][1] = 0
        self.assertNotEqual(self.report()['predicted_c'], first['predicted_c'])

    def test_incomplete_weather_does_not_borrow_from_demo_or_next_day(self):
        for invalid in (None, 'NaN', 'bad data'):
            with self.subTest(value=invalid):
                self.data['rows'][0][2] = invalid
                result = self.report()
                self.assertEqual((result['status'], result['predicted_c'], result['observed_c']),
                                 ('missing_weather', None, 5))
                self.assertIsNone(result['absolute_error_c'])

    def test_unfinished_target_can_have_a_forecast_but_no_fact(self):
        self.data['last_date'] = '2025-04-02'
        for cutoff in (self.issue, self.cutoff):
            result = model.report(self.data, self.issue, completed_through=cutoff)
            self.assertEqual(result['status'], 'ok')
            self.assertIsNone(result['observed_c'])
        result = model.report(self.data, self.issue + timedelta(days=1), completed_through=self.cutoff)
        self.assertIsNone(result['predicted_c'])

    def test_portable_demo_cutoffs_and_quality(self):
        result = model.report(None, self.issue, completed_through=self.cutoff)
        self.assertEqual((result['source'], result['predicted_c'], result['observed_c']), ('demo', 8.78, 10))
        self.assertEqual(result['quality']['ridge']['days'], 680)
        self.assertAlmostEqual(result['quality']['ridge']['mae_c'], 1.54, places=2)
        self.assertIsNone(model.report(None, self.issue, completed_through=self.issue)['observed_c'])
        self.assertEqual(model.report(None, date(2025, 4, 8), completed_through=date(2025, 4, 10))['status'], 'outside_demo')
        self.assertEqual(model.report(self.data, date(2024, 7, 1), completed_through=self.cutoff)['status'], 'before_training_cutoff')

    def test_demo_history_uses_target_dates_and_previous_observation(self):
        days = model.history(None, completed_through=date(2025, 4, 8))['days']
        self.assertEqual([d['date'] for d in days],
                         [(self.issue + timedelta(days=n)).isoformat() for n in range(1, 8)])
        for previous, current in zip(days, days[1:]):
            self.assertEqual(current['previous_day_c'], previous['observed_c'])
        self.assertAlmostEqual(sum(abs(d['predicted_c']-d['observed_c']) for d in days)/7, 1.563597, places=5)
        self.assertAlmostEqual(sum(abs(d['previous_day_c']-d['observed_c']) for d in days)/7, 10/7)
        self.assertEqual(model.history(None, completed_through=self.issue)['days'], [])

    def test_history_keeps_gaps_without_substituting_older_weather(self):
        self.data['rows'] = [r for r in self.data['rows'] if r[0] != '2025-04-02']
        self.data['last_date'] = '2025-04-05'
        days = {d['date']: d for d in model.history(self.data, completed_through=self.cutoff)['days']}
        missing_target = days['2025-04-02']
        self.assertEqual(missing_target['previous_day_c'], 5)
        self.assertIsNotNone(missing_target['predicted_c'])
        self.assertIsNone(missing_target['observed_c'])
        self.assertEqual(days['2025-04-03'], {'date':'2025-04-03', 'predicted_c':None,
                                             'observed_c':5, 'previous_day_c':None})
        self.assertNotIn('2025-04-05', days)
