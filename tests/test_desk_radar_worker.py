from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from agro_checker import desk_radar_worker as worker
from agro_checker import sector_refresh as source


def scene(day, contrast=0, *, seconds=0, orbit=None, datatake='01481F'):
    start = datetime(2026, 11, day, 3, 30, seconds, tzinfo=timezone.utc)
    end = start + timedelta(seconds=25)
    absolute_orbit = day if orbit is None else orbit
    return {
        'id': f'S1C_IW_GRDH_1SDV_{start:%Y%m%dT%H%M%S}_{end:%Y%m%dT%H%M%S}_{absolute_orbit:06d}_{datatake}_rtc',
        'assets': {'vv': {}},
        'properties': {'datetime': (start + timedelta(seconds=12)).isoformat(),
                       'sat:relative_orbit': 21, 'sat:orbit_state': 'ascending',
                       'platform': 'sentinel-1c', 'sar:instrument_mode': 'IW'},
        '_contrast': contrast,
    }


def raster(item, token, bounds, dimensions, grid):
    pixels = np.ones(dimensions, dtype='float32')
    pixels[:, :dimensions[1] // 2] = 10 ** (item['_contrast'] / 10)
    return pixels


class RadarWorkerTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = datetime(2026, 12, 1, 11, tzinfo=timezone.utc)
        self.before = scene(10)
        self.after = scene(22, contrast=3)

    def status(self):
        return source.read(self.root / worker.STATUS)

    def check_scenes(self, items, time=None, sample=raster):
        with patch.object(worker, '_catalogue', return_value=items), \
             patch.object(worker, '_token', return_value='temporary-token') as token, \
             patch.object(worker, '_raster', side_effect=sample) as downloaded:
            output = worker.refresh(self.root, time or self.now)
        return output, token.call_count, downloaded.call_count

    def test_new_pair_publishes_signal_and_repeated_check_updates_only_status(self):
        def inspect_status(*args):
            self.assertEqual(self.status()['state'], 'updating')
            self.assertEqual(self.status()['startedAt'], self.now.isoformat())
            return raster(*args)

        first, tokens, downloaded = self.check_scenes([self.before, self.after], sample=inspect_status)
        self.assertEqual((tokens, downloaded), (1, 2))
        self.assertEqual(first['signal']['afterAt'], self.after['properties']['datetime'])
        self.assertAlmostEqual(first['signal']['changeDb'], 3, places=4)
        self.assertAlmostEqual(first['signal']['contrastDb'], 3, places=4)
        self.assertEqual(first['comparison']['afterDate'], '2026-11-22')
        current = (self.root / worker.CURRENT).read_bytes()
        tomorrow = self.now + timedelta(days=1)
        second, tokens, downloaded = self.check_scenes([self.after, self.before], tomorrow)
        self.assertEqual((tokens, downloaded), (0, 0))
        self.assertEqual(first['comparison']['id'], second['comparison']['id'])
        self.assertEqual(current, (self.root / worker.CURRENT).read_bytes())
        self.assertEqual(self.status()['checkedAt'], tomorrow.isoformat())
        self.assertEqual(self.status()['state'], 'ready')

    def test_old_schema_enriches_only_the_exact_pair_without_replacing_its_map(self):
        first, _, _ = self.check_scenes([self.before, self.after])
        legacy = source.read(self.root / worker.CURRENT)
        del legacy['afterAt']
        del legacy['signal']
        source.dump(self.root / worker.CURRENT, legacy)
        map_path = self.root / 'maps' / (legacy['comparison']['id'] + '.png')
        original_map = map_path.read_bytes()
        with patch.object(worker, '_image', side_effect=AssertionError('The old map must stay intact')):
            enriched, tokens, downloaded = self.check_scenes([self.before, scene(16), self.after])
        self.assertEqual((tokens, downloaded), (1, 2))
        self.assertEqual(enriched['comparison'], first['comparison'])
        self.assertEqual(enriched['signal'], first['signal'])
        self.assertEqual(map_path.read_bytes(), original_map)

    def test_replayed_older_catalogue_preserves_an_existing_acquisition(self):
        first, _, _ = self.check_scenes([self.before, self.after])
        earlier, tokens, downloaded = self.check_scenes([scene(8), scene(16), scene(28)], self.now - timedelta(days=11))
        self.assertEqual((tokens, downloaded), (0, 0))
        self.assertEqual(earlier['scenes'], first['scenes'])
        self.assertEqual(earlier['afterAt'], first['afterAt'])

    def test_adjacent_rtc_slice_of_saved_pass_does_not_create_new_comparison(self):
        first_slice = scene(22, contrast=3, orbit=59000, datatake='01ABCD')
        adjacent_slice = scene(22, contrast=4, seconds=24, orbit=59000, datatake='01ABCD')
        first, _, _ = self.check_scenes([self.before, first_slice])
        current = (self.root / worker.CURRENT).read_bytes()
        later, tokens, downloaded = self.check_scenes([self.before, adjacent_slice], self.now + timedelta(days=1))
        self.assertEqual((tokens, downloaded), (0, 0))
        self.assertEqual(later['scenes'], [self.before['id'], first_slice['id']])
        self.assertEqual(later['signal'], first['signal'])
        self.assertEqual(later['comparison']['id'], first['comparison']['id'])
        self.assertEqual((self.root / worker.CURRENT).read_bytes(), current)

    def test_unparsed_legacy_scene_can_reuse_its_exact_catalogue_time(self):
        before = {**self.before, 'id': 'original-test-before'}
        after = {**self.after, 'id': 'original-test-after'}
        first, _, _ = self.check_scenes([before, after])
        legacy = source.read(self.root / worker.CURRENT)
        del legacy['afterAt']
        source.dump(self.root / worker.CURRENT, legacy)
        later, tokens, downloaded = self.check_scenes([before, after], self.now + timedelta(days=1))
        self.assertEqual((tokens, downloaded), (0, 0))
        self.assertEqual(later['scenes'], first['scenes'])

    def test_fresh_valid_pair_without_contrast_is_saved_as_checked_without_signal(self):
        latest = scene(28, contrast=0)
        first, _, _ = self.check_scenes([self.before, self.after])
        weak, tokens, downloaded = self.check_scenes([latest, self.before])
        self.assertEqual((tokens, downloaded), (1, 2))
        self.assertEqual(weak['scenes'], [self.before['id'], latest['id']])
        self.assertIsNone(weak['comparison'])
        self.assertNotIn('signal', weak)
        self.assertTrue((self.root / 'maps' / (first['comparison']['id'] + '.png')).is_file())
        _, tokens, downloaded = self.check_scenes([latest, self.before])
        self.assertEqual((tokens, downloaded), (0, 0))

    def test_fetch_error_preserves_previous_and_retries_later(self):
        latest = scene(28, contrast=5)
        first, _, _ = self.check_scenes([self.before, self.after])
        current = (self.root / worker.CURRENT).read_bytes()
        with self.assertRaisesRegex(OSError, 'Network unavailable'):
            self.check_scenes([latest, self.after], sample=OSError('Network unavailable'))
        self.assertEqual(current, (self.root / worker.CURRENT).read_bytes())
        self.assertEqual(self.status()['state'], 'error')
        updated, tokens, downloaded = self.check_scenes([latest, self.after])
        self.assertEqual((tokens, downloaded), (1, 2))
        self.assertNotEqual(updated['comparison']['id'], first['comparison']['id'])
        self.assertEqual(self.status()['state'], 'ready')

    def test_insufficient_new_coverage_is_not_downloaded_again_from_identical_catalogue(self):
        latest = scene(28, contrast=4)
        first, _, _ = self.check_scenes([self.before, self.after])

        def incomplete(item, token, bounds, dimensions, grid):
            if item == latest:
                return np.full(dimensions, np.nan, dtype='float32')
            return raster(item, token, bounds, dimensions, grid)

        retained, tokens, downloaded = self.check_scenes([latest, self.after], sample=incomplete)
        self.assertEqual((tokens, downloaded), (1, 2))
        self.assertEqual(retained['scenes'], first['scenes'])
        self.assertEqual(self.status()['state'], 'ready')
        _, tokens, downloaded = self.check_scenes([self.after, latest], sample=incomplete)
        self.assertEqual((tokens, downloaded), (0, 0))
