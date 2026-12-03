from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase

import numpy as np

from agro_checker import wetness_model as wm, wetness_pilot as pilot


class WetnessProductionTest(TestCase):
    def test_scores_use_no_future_weather_and_keep_gaps(self):
        times = np.datetime64('2024-05-01T00:00:00') + np.arange(230) * np.timedelta64(1, 'h')
        phase = np.arange(len(times)) / 13
        inputs = [14 + 5*np.cos(phase), 83 + 9*np.sin(phase), np.maximum(0, np.sin(phase)-.7)]
        model = wm.load_model('station')
        first = wm.predict(model, times[:200], *(a[:200] for a in inputs), 46.0, 3.0)
        whole = wm.predict(model, times, *inputs, 46.0, 3.0)
        np.testing.assert_array_equal(first, whole[:200])
        inputs[1][80] = np.nan
        gaps = wm.predict(model, times, *inputs, 46.0, 3.0)
        self.assertTrue(np.isnan(gaps[80]))
        np.testing.assert_array_equal(gaps[:80], whole[:80])

    def test_import_uses_local_model_and_falls_back_per_hour(self):
        header = 'time,temperature_2m,relative_humidity_2m,precipitation,shortwave_radiation,wind_speed_10m'
        first = datetime(2025, 6, 1, 1, tzinfo=timezone.utc)
        lines = [header]
        for h in range(24):
            if h != 2:
                optional = '10,2' if h != 0 else ','
                lines.append(f'{(first+timedelta(hours=h)).isoformat()},15,90,0,{optional}')
        args = {'csv': '\n'.join(lines), 'latitude': 47., 'longitude': 1.}
        r = pilot.weather_upload(args)
        self.assertEqual(r['sources'], {'station': 1, 'station_extended': 22})
        self.assertEqual([(d['date'], d['hours']) for d in r['days']], [('2025-06-01', 23)])
        self.assertIsNone(r['hours'][2]['wet'])
        self.assertIsNone(r['hours'][2]['score'])
        with self.assertRaises(ValueError):
            pilot.weather_upload({**args, 'csv': args['csv']+'\n'+lines[1]})
        with self.assertRaises(ValueError):
            pilot.weather_upload({**args, 'csv': args['csv'].replace('+00:00', '')})
        self.assertEqual(pilot.weather_upload({**args, 'source': 'grid'})['sources'], {'grid': 23})
        with self.assertRaises(ValueError):
            pilot.weather_upload({**args, 'source': 'seamless'})

    def test_published_models_use_separate_departments_and_reconcile_counts(self):
        stations = json.loads((wm.ROOT/'config/wetness_stations_v2.json').read_bytes())
        groups = {key: {str(s['id'])[:2] for s in stations if s['split'] == key}
                  for key in ('train', 'validation', 'test')}
        self.assertFalse(groups['test'] & (groups['validation'] | groups['train']))
        self.assertFalse(groups['validation'] & groups['train'])
        result = json.loads((wm.MODEL_DIR/'test.json').read_bytes())
        for mode, rep in result.items():
            counts = rep['model']
            self.assertEqual(sum(rep['test_counts'].values()), counts['hours'])
            for key in ('tp', 'fp', 'fn', 'tn'):
                self.assertEqual(sum(v['model'][key] for v in rep['by_site'].values()), counts[key])
            self.assertEqual(sum(counts[k] for k in ('tp','fp','fn','tn')), counts['hours'])
            self.assertEqual(mode, wm.load_model(mode)['source'])
