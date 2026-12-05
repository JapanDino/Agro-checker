import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agro_checker import desk_satellite_worker as worker


def item(scene_id, acquired):
    return {'item': {'id': scene_id, 'properties': {'datetime': acquired}}}


class DeskSatelliteWorkerTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.first = '2026-12-03T08:37:38Z'
        self.next = '2026-12-05T08:27:45Z'
        self.old = item('old-scene', self.first)
        self.new = item('new-scene', self.next)
        self.previous = self.root / 'versions' / 'previous'
        raster = self.previous / 'sentinel' / 'old-scene' / 'indices.npz'
        raster.parent.mkdir(parents=True)
        raster.write_bytes(b'verified-index')
        worker.sector.dump(self.previous / 'satellite.json', {'scenes': [
            {'id': 'old-scene', 'status': 'ready', 'acquired_at_utc': self.first,
             'crop_sha256': {'indices.npz': worker.sector.sha(raster)}},
        ]})
        self.pointer = self.root / 'current.json'
        self.pointer.write_text('previous', encoding='utf-8')
        published = patch.object(worker, '_published', return_value=(self.previous, [self.old], self.first))
        published.start()
        self.addCleanup(published.stop)

    def status(self):
        return json.loads((self.root / worker.STATUS).read_text(encoding='utf-8'))

    def test_identical_catalogue_keeps_published_pointer_and_skips_extraction(self):
        with (patch.object(worker.sector, 'catalogue', return_value={'items': [self.old], 'pagination_completed': True}),
              patch.object(worker.sector, 'collect') as collect,
              patch.object(worker.sector, 'publish') as publish):
            status = worker.refresh(self.root)
        self.assertEqual(status, self.status())
        self.assertEqual((status['state'], status['latestSceneAt']), ('ready', self.first))
        self.assertEqual(self.pointer.read_text(encoding='utf-8'), 'previous')
        self.assertEqual(list((self.root / 'versions').iterdir()), [self.previous])
        collect.assert_not_called()
        publish.assert_not_called()

    def test_new_catalogue_checks_and_publishes_before_advancing_sector_date(self):
        outside = item('outside-scene', '2026-12-06T08:27:45Z')
        catalogue = {'items': [self.old, self.new, outside], 'pagination_completed': True}
        manifest = {'scenes': [
            {'id': 'new-scene', 'status': 'ready', 'acquired_at_utc': self.next},
            {'id': 'outside-scene', 'status': 'outside_full_grid', 'acquired_at_utc': '2026-12-06T08:27:45Z'},
        ]}
        with (patch.object(worker.sector, 'catalogue', return_value=catalogue),
              patch.object(worker.sector, 'collect', return_value=manifest) as collect,
              patch.object(worker.sector, 'analyse') as analyse,
              patch.object(worker.sector, 'publish') as publish):
            publish.side_effect = lambda folder, root: self.assertTrue(analyse.called)
            status = worker.refresh(self.root)
        folder = collect.call_args.args[1]
        self.assertEqual(folder.parent, self.root / 'versions')
        self.assertTrue((folder / 'protocol.json').is_file())
        self.assertEqual(collect.call_args.kwargs, {'prepared_catalogue': {**catalogue, 'items': [self.new, outside]}})
        self.assertEqual((folder / 'sentinel' / 'old-scene' / 'indices.npz').read_bytes(), b'verified-index')
        result = worker.sector.read(folder / 'satellite.json')
        self.assertEqual(result['counts'], {'ready': 2, 'outside_full_grid': 1, 'extraction_error': 0})
        publish.assert_called_once_with(folder, self.root)
        self.assertEqual((status['state'], status['latestSceneAt']), ('ready', self.next))

    def test_extraction_error_preserves_data_and_reports_failed_check(self):
        catalogue = {'items': [self.old, self.new], 'pagination_completed': True}
        with (patch.object(worker.sector, 'catalogue', return_value=catalogue),
              patch.object(worker.sector, 'collect', return_value={'scenes': [{'id': 'new-scene', 'status': 'extraction_error'}]}),
              patch.object(worker.sector, 'publish') as publish):
            with self.assertRaisesRegex(ValueError, 'extraction incomplete'):
                worker.refresh(self.root)
        self.assertEqual(self.status()['state'], 'error')
        self.assertEqual(self.status()['latestSceneAt'], self.first)
        self.assertEqual(self.pointer.read_text(encoding='utf-8'), 'previous')
        publish.assert_not_called()
