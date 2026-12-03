from datetime import date, timedelta
import json
from unittest import TestCase

from agro_checker.leaf_wetness import MODEL, daily_estimates


class WetHourReplayTest(TestCase):
    def test_replay_uses_only_available_hours_and_keeps_missing_weather_unknown(self):
        day = date(2024, 5, 31)
        hours = [(h, 18, 97 if h < 8 else 55, 0) for h in range(24)]
        archive = {day: hours}
        row, = daily_estimates(archive, day, days=1)
        self.assertEqual(row['baseline_hours'], 8)
        self.assertIsNone(row['model_hours'])
        self.assertEqual(row['window'], ['2024-06-07', '2024-06-10'])
        archive[day - timedelta(days=1)] = hours
        before = daily_estimates(archive, day, days=1)
        self.assertIsInstance(before[0]['model_hours'], int)
        archive[day + timedelta(days=1)] = [(h, 30, 0, 0) for h in range(24)]
        self.assertEqual(before, daily_estimates(archive, day, days=1))
        unknown, = daily_estimates(archive, day + timedelta(days=2), days=1)
        self.assertIsNone(unknown['baseline_hours'])
        self.assertIsNone(unknown['model_hours'])

    def test_two_later_sites_and_paired_metrics_are_reconciled(self):
        artifact = json.loads(MODEL.read_bytes())
        held_out = {int(site) for site in artifact['by_station']}
        training = [s for s in artifact['sources'] if s['station'] not in held_out]
        check = [s for s in artifact['sources'] if s['station'] in held_out]
        self.assertEqual((len(training), len(check)), (6, 2))
        self.assertLess(max(s['period'][1] for s in training), min(s['period'][0] for s in check))
        self.assertEqual(sum(s['hours_used'] for s in training), artifact['train_hours'])
        test = artifact['test']
        self.assertEqual(sum(s['hours_used'] for s in check), test['hours'])
        for method in ('model', 'baseline'):
            scores = test[method]
            self.assertEqual(scores['tp'] + scores['fn'], test['wet_hours'])
            for key in ('tp', 'fn', 'fp', 'tn'):
                self.assertEqual(scores[key], sum(s[method][key] for s in artifact['by_station'].values()))
            self.assertEqual(sum(scores[k] for k in ('tp', 'fn', 'fp', 'tn')), test['hours'])
