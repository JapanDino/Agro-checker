from pathlib import Path
from datetime import date
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agro_checker import scouting_field_context as context
from agro_checker import workstation_today


class FieldContextTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        contours = self.directory/'approximate-areas.geojson'
        contours.write_text('{}', encoding='utf-8')
        self.contour_hash = context.sha(contours)
        self.enterContext(patch.object(context.scout, 'R', self.directory))
        self.enterContext(patch.object(context.scout, 'fragment', return_value=None))

    def write(self, name, data):
        path = self.directory/name
        path.write_text(json.dumps(data), encoding='utf-8')
        return path

    def test_field_index_checks_mapping_and_excludes_ambiguous_fragments(self):
        self.assertEqual(context.field_context_index(self.directory), [])
        geometry = {'path': 'farm/approximate-areas.geojson', 'sha256': self.contour_hash}
        fields = [{'source_field_number': n, 'map_match': {'fid': fid}, 'crop_2025': 'Пшеница'}
                  for n, fid in [('1', 'R27'), ('19', 'R08'), ('20', 'R08'), ('2', 'R99')]]
        package = {'schema_version': 1, 'kind': 'scouting_field_context_staging',
                   'alignment': {'repository_evidence': [geometry]}, 'fields': fields}
        self.write('scouting-import.json', package)
        self.assertEqual(context.field_context_index(self.directory),
                         [{'fid': 'R27', 'field_number': '1', 'crop': 'Пшеница', 'season': 2025}])
        geometry['sha256'] = 'old'
        self.write('scouting-import.json', package)
        self.assertEqual(context.field_context_index(self.directory), [])

    def test_broken_optional_archive_keeps_field_and_other_imagery_available(self):
        field = {'field_key': 'field-1', 'map_match': {'fid': 'R27', 'use_scouting_fid_as_field_context': True},
                 'operations': [{'event_key': 'sowing', 'date': '2025-03-30'}]}
        package = self.write('scouting-import.json', {
            'schema_version': 1, 'kind': 'scouting_field_context_staging', 'fields': [field],
            'sources': {'works': {'archive_member': 'works.xlsx'}},
            'alignment': {'repository_evidence': [{'path': 'farm/approximate-areas.geojson', 'sha256': self.contour_hash}]}})
        operation = {'start': '2025-03-16', 'end': '2025-04-13', 'rows': []}
        self.write('operation-sentinel.json', {'schema_version': 1, 'source': 'Sentinel-2',
                   'package_sha256': context.sha(package), 'contours_sha256': self.contour_hash,
                   'windows': {'sowing': operation}})
        (self.directory/'season-sentinel.json').write_bytes(b'{')
        card = context.field_context(self.directory, 'R27')
        self.assertEqual(card['field'], field)
        self.assertIsNone(card['season_satellite'])
        self.assertEqual(card['operation_reviews']['sowing'], operation)

    def test_pdf_outline_supports_journal_but_does_not_supply_risk_record_mapping(self):
        result = workstation_today.evaluate_parcel(
            {'field': '20', 'crop': 'Озимая пшеница'}, None, [date(2026, 11, 12)],
            {'fields': [], 'treatments': [], 'foci': []}, [], {}, {}, sensor_fid='farm-parcel-20')
        self.assertEqual(result['sensor_fid'], 'farm-parcel-20')
        self.assertEqual(result['status'], 'no_data')
        self.assertTrue(any('R01–R27' in gap for gap in result['missing']))
