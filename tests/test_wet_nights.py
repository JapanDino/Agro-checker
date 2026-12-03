from datetime import date, datetime, timedelta, timezone
from unittest import TestCase

from agro_checker import night_wetness as night, wetness_pilot as pilot


class NightReportTest(TestCase):
    def test_moscow_hour_ending_convention_and_sensor_never_changes_estimate(self):
        day = date(2024, 6, 3)
        start, stop = night.bounds(day, night.local_zone('Europe/Moscow'))
        lines = ['time,temperature_2m,relative_humidity_2m,precipitation,leaf_wet_minutes']
        for i in range(14):
            lines.append(f'{(start+timedelta(hours=i)).isoformat()},17,82,0,{60 if i in (0,13) else 15}')
        data = {'latitude': 45., 'longitude':38., 'timezone':'Europe/Moscow', 'csv':'\n'.join(lines)}
        report = pilot.weather_upload(data)
        row, = report['nights']
        self.assertEqual((stop-start, row['available_hours'], row['sensor_hours']), (timedelta(hours=12),12,3))
        self.assertEqual(report['sensor_check']['nights'], 1)
        revised = '\n'.join([lines[0], *[s.rsplit(',', 1)[0]+',0' for s in lines[1:]]])
        second = pilot.weather_upload({**data,'csv':revised})
        self.assertEqual(second['nights'][0]['estimated_hours'], row['estimated_hours'])
        self.assertEqual(second['nights'][0]['sensor_hours'], 0)
        self.assertEqual([r['score'] for r in second['hours']], [r['score'] for r in report['hours']])

    def test_missing_weather_is_not_dry_and_missing_sensor_is_not_zero(self):
        rows = pilot.SAMPLE.read_text(encoding='utf-8').splitlines()
        selected = [r for r in rows[1:] if '2020-05-27' in r or '2020-05-28' in r]
        # Input UTC hours converted to Paris local time.
        edited = []
        for row in selected:
            pieces = row.split(',')
            if '2020-05-27T23:00' in pieces[0]:
                pieces[1] = ''
            if '2020-05-28T00:00' in pieces[0]:
                pieces[-1] = ''
            edited.append(','.join(pieces))
        out = pilot.weather_upload({'csv':'\n'.join([rows[0],*edited]),'latitude':43.,'longitude':3.,
                                    'timezone':'Europe/Paris'})
        row = next(r for r in out['nights'] if r['morning']=='2020-05-28')
        self.assertEqual((row['available_hours'],row['sensor_coverage']),(11,11))
        self.assertIsNone(row['estimated_hours'])
        self.assertIsNone(row['sensor_hours'])
        self.assertIsNone(row['range_hours'])

    def test_clock_changes_and_gaps(self):
        zone = night.local_zone('Europe/Paris')
        for morning, n in [(date(2024,3,31),11), (date(2024,10,27),13)]:
            start, _ = night.bounds(morning, zone)
            rows = [{'end_utc':(start+timedelta(hours=i+1)).isoformat(),'score':.9,
                     'mode':'station','leaf_wet_minutes':60} for i in range(n)]
            r, = night.summarize(rows, 'Europe/Paris')
            self.assertEqual((r['expected_hours'],r['sensor_hours']),(n,n))
            self.assertIsNone(r['range_hours'])
            partial, = night.summarize(rows[:-1], 'Europe/Paris')
            self.assertIsNone(partial['estimated_hours'])

    def test_sparse_archive_cutoff_and_hourly_detail(self):
        day = date(2024,6,3)
        start = day - timedelta(days=8)
        archive = {start+timedelta(days=i):[(h,14,92,.2) for h in range(24)] for i in range(9)}
        before = night.sector_morning(day, archive, detail=True)
        archive[day] = [r for r in archive[day] if r[0] <= 7]
        self.assertEqual(before, night.sector_morning(day, archive, detail=True))
        self.assertEqual(len(before['hours']),12)
        self.assertEqual(before['hours'][-1]['end_local'][11:16],'07:00')
        archive[day] = [r for r in archive[day] if r[0] != 2]
        partial = night.sector_morning(day,archive)
        self.assertEqual(partial['available_hours'],11)
        self.assertIsNone(partial['estimated_hours'])

    def test_mixed_station_models_have_no_unverified_interval(self):
        start = datetime(2024,6,1,19,tzinfo=timezone.utc)
        rows = [{'end_utc':(start+timedelta(hours=i)).isoformat(),'score':.8,
                 'mode':'station' if i<6 else 'station_extended'} for i in range(1,13)]
        report, = night.summarize(rows,'UTC')
        self.assertIsNotNone(report['estimated_hours'])
        self.assertIsNone(report['range_hours'])
        self.assertIsNone(report['sensor_hours'])

    def test_night_finishes_only_when_last_hour_has_ended(self):
        start = datetime(2024, 6, 1, 19, tzinfo=timezone.utc)
        rows = [{'end_utc': (start + timedelta(hours=i)).isoformat(), 'score': .8,
                 'mode': 'station', 'leaf_wet_minutes': 15} for i in range(1, 13)]
        partial, = night.summarize(rows, 'UTC', as_of=start + timedelta(hours=11, minutes=59))
        self.assertEqual((partial['available_hours'], partial['sensor_coverage']), (11, 11))
        self.assertIsNone(partial['estimated_hours'])
        self.assertIsNone(partial['sensor_hours'])
        complete, = night.summarize(rows, 'UTC', as_of=start + timedelta(hours=12))
        self.assertEqual((complete['available_hours'], complete['sensor_hours']), (12, 3))
