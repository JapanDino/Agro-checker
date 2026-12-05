"""Verify the guided workstation through the real archive and a disposable journal."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from agro_checker import agronomist_desk, farm_scouting, farm_workspace, guided_advice, scouting_server

GUIDED = '/api/workstation/guided'


class GuidedScoutingTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.server = scouting_server.make_server(self.root / 'journal', 0)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def call(self, path, data=None, token=None):
        headers = {}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        if token is not None:
            headers['X-Field-Token'] = token
        request = Request(self.base + path, data=None if data is None else json.dumps(data).encode(),
                          headers=headers)
        try:
            response = urlopen(request, timeout=20)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            if response.headers.get_content_type() == 'application/json':
                body = json.loads(body)
            return response.status, body, response.headers

    def payload(self, context):
        return {
            'requestId': uuid4().hex, 'fieldId': context['field']['id'],
            'evidenceVersion': context['satellite']['version'] if context['satellite'] else None,
            'actor': 'TEST fixture', 'outcome': 'observed_change', 'groundMoisture': 'dry',
            'observedAt': (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
            'notes': 'TEST fixture not a field observation', 'confirmed': True,
        }

    def test_exposes_real_common_archive_and_raster(self):
        status, data, _ = self.call(GUIDED)
        self.assertEqual(status, 200, data)
        self.assertEqual(data['field']['id'], 'R11')
        self.assertEqual(len(data['fields']), 27)
        self.assertIsNone(data['unavailableReason'])
        pinned = guided_advice.archived_input('R11')
        self.assertIsNotNone(pinned)
        pair = pinned['pair']
        evidence = data['satellite']
        self.assertEqual((evidence['beforeDate'], evidence['afterDate']),
                         (pair['before']['at'][:10], pair['after']['at'][:10]))
        self.assertEqual(evidence['ndmiDelta'], pair['metrics']['ndmi']['base'])
        self.assertEqual(evidence['ndmiReliable'], pair['metrics']['ndmi']['robust'])
        self.assertEqual(evidence['ndviDelta'], pair['metrics']['ndvi']['base'])
        self.assertEqual(evidence['coveragePercent'], pair['coverage'] * 100)
        status, raster, headers = self.call(evidence['imageUrl'])
        self.assertEqual((status, headers.get_content_type()), (200, 'image/png'))
        self.assertTrue(raster.startswith(b'\x89PNG'))
        self.assertEqual(self.call(GUIDED + '?fid=R99')[0], 400)
        self.assertEqual(self.call(GUIDED + '?fid=R11&fid=R04')[0], 400)
        self.assertEqual(self.server.scouting_store.records(), [])

    def test_validates_before_writing_and_reuses_the_saved_pair_on_retry(self):
        _, data, _ = self.call(GUIDED)
        payload, token = self.payload(data), data['token']
        route = GUIDED + '/inspections'
        self.assertEqual(self.call(route, payload)[0], 403)
        for invalid in (
            {'confirmed': False}, {'actor': ' '}, {'notes': 'x' * 2001},
            {'evidenceVersion': 'invalid'},
            {'observedAt': '2001-01-01'}, {'observedAt': '2099-01-01T12:00:00Z'},
            {'groundMoisture': 'arid'}, {'outcome': 'not_checked'},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.call(route, {**payload, **invalid}, token)[0], 400)
        for version in ('f' * 64, None):
            conflict, body, _ = self.call(route, {**payload, 'evidenceVersion': version}, token)
            self.assertEqual(conflict, 409, body)
        self.assertFalse(self.server.scouting_store.records())

        status, saved, _ = self.call(route, payload, token)
        self.assertEqual(status, 200, saved)
        rows = self.server.scouting_store.records(profile_id=farm_scouting.STREAM)
        self.assertEqual([row['kind'] for row in rows], [farm_scouting.TASK, farm_scouting.VISIT])
        self.assertIsNotNone(rows[0]['payload']['evidence'])
        self.assertIsNone(rows[0]['payload']['place_evidence'])
        self.assertEqual(rows[1]['payload']['place']['scope'], 'field')
        self.assertEqual(rows[1]['payload']['place']['id'], 'R11-field')
        self.assertIn('сухо', rows[1]['payload']['notes'])
        self.assertEqual(rows[1]['payload']['ground_moisture'], 'dry')
        self.assertIn(payload['notes'], rows[1]['payload']['notes'])
        self.assertEqual(rows[1]['payload']['observation_source'], 'manual_unverified_report')
        self.assertFalse(rows[1]['payload']['model_training_eligible'])
        status, desk, _ = self.call('/api/workstation/desk?fid=R11')
        self.assertEqual(status, 200, desk)
        self.assertIn('сухое место', desk['nextFromInspection']['action'])
        self.assertIn('сухую почву', desk['nextFromInspection']['reason'])
        self.assertIsNone(self.call('/api/workstation/desk?fid=R18')[1]['nextFromInspection'])
        with (patch.object(guided_advice, 'archived_input', return_value=None),
              patch.object(farm_workspace, 'catalog', return_value={'default': None})):
            self.assertEqual(self.call(route, payload, token)[1], saved)
            self.assertEqual(self.call(route, {**payload, 'notes': 'TEST different note'}, token)[0], 400)
        self.assertEqual(self.server.scouting_store.records(profile_id=farm_scouting.STREAM), rows)

    def test_failed_visit_rolls_back_task_and_same_request_can_retry(self):
        _, data, _ = self.call(GUIDED)
        payload, token = self.payload(data), data['token']
        route = GUIDED + '/inspections'
        with patch.object(farm_scouting, 'save_visit', side_effect=OSError('TEST disk failure')):
            self.assertEqual(self.call(route, payload, token)[0], 503)
        self.assertFalse(self.server.scouting_store.records(profile_id=farm_scouting.STREAM))
        status, saved, _ = self.call(route, payload, token)
        self.assertEqual(status, 200, saved)
        task, visit = self.server.scouting_store.records(profile_id=farm_scouting.STREAM)
        self.assertEqual(visit['payload']['task_id'], task['id'])

    def test_no_archive_allows_a_manual_visit_without_inventing_ground_data(self):
        with (patch.object(guided_advice, 'archived_input', return_value=None),
              patch.object(farm_workspace, 'catalog', return_value={'default': None})):
            status, context, _ = self.call(GUIDED + '?fid=R04')
            self.assertEqual(status, 200, context)
            self.assertIsNone(context['satellite'])
            self.assertTrue(context['unavailableReason'])
            payload = dict(self.payload(context), outcome='not_checked', groundMoisture=None, notes='')
            status, saved, _ = self.call(GUIDED + '/inspections', payload, context['token'])
        self.assertEqual(status, 200, saved)
        task, visit = self.server.scouting_store.records(profile_id=farm_scouting.STREAM)
        self.assertIsNone(task['payload']['evidence'])
        self.assertEqual(visit['payload']['outcome'], 'not_checked')

    def test_archived_advice_binds_the_displayed_scenes_and_reacts_to_agronomist(self):
        _, context, _ = self.call(GUIDED)
        evidence = context['satellite']
        query = urlencode({'fid': 'R11', 'version': evidence['version']})
        route = GUIDED + '/advice?' + query
        status, archive_only, _ = self.call(route)
        self.assertEqual(status, 200, archive_only)
        self.assertEqual(archive_only['satellite'], {
            'beforeDate': evidence['beforeDate'], 'afterDate': evidence['afterDate'],
            'coveragePercent': evidence['coveragePercent'],
        })
        self.assertIn('архивном расчёте', archive_only['explanation'])
        self.assertIn('6–8', archive_only['explanation'])
        dry = self.call(route + '&outcome=observed_change&ground=dry')[1]
        wet = self.call(route + '&outcome=observed_change&ground=wet')[1]
        normal = self.call(route + '&outcome=nothing_notable&ground=normal')[1]
        self.assertEqual(len({dry['action'], wet['action'], normal['action']}), 3)
        self.assertIn('сухую почву', dry['explanation'])
        self.assertIn('застой воды', wet['action'])
        self.assertIn('обычную влажность', normal['explanation'])
        uncertain = self.call(route + '&outcome=unclear&ground=normal')[1]
        self.assertIn('повторную проверку', uncertain['action'])
        conflict = GUIDED + '/advice?' + urlencode({'fid': 'R11', 'version': 'f' * 64})
        self.assertEqual(self.call(conflict)[0], 409)
        self.assertEqual(self.call(route + '&outcome=not_checked&ground=wet')[0], 400)
        self.assertEqual(self.call(route + '&notes=private')[0], 400)
        self.assertEqual(self.server.scouting_store.records(), [])

    def test_portable_rounding_keeps_the_archived_threshold_tie(self):
        pinned = guided_advice.archived_input('R20', datetime(2026, 11, 24, tzinfo=timezone.utc))
        self.assertIsNotNone(pinned)
        self.assertEqual(pinned['issuedScore'], pinned['highThreshold'])
        result = guided_advice.advice(pinned, 'observed_change', 'wet')
        self.assertIn('одним из самых сильных', result['explanation'])
        self.assertIn('скопления воды', result['action'])

    def test_unavailable_model_artifact_keeps_ground_based_advice(self):
        _, context, _ = self.call(GUIDED)
        evidence = context['satellite']
        route = GUIDED + '/advice?' + urlencode({'fid': 'R11', 'version': evidence['version'],
                                               'outcome': 'unclear', 'ground': 'normal'})
        with patch('agro_checker.guided_satellite_model.model_score', side_effect=OSError('TEST artifact')):
            status, body, _ = self.call(route)
        self.assertEqual(status, 200, body)
        self.assertIsNone(body['satellite'])
        self.assertIn('нет сопоставимого расчёта', body['explanation'])
        self.assertIn('повторную проверку', body['action'])

    def test_ground_only_advice_when_no_archived_pair_validates(self):
        with (patch.object(guided_advice, 'archived_input', return_value=None),
              patch.object(farm_workspace, 'catalog', return_value={'default': None})):
            status, body, _ = self.call(GUIDED + '/advice?fid=R11&version=&ground=dry')
        self.assertEqual(status, 200, body)
        self.assertIsNone(body['satellite'])
        self.assertIn('нет сопоставимого расчёта', body['explanation'])
        self.assertIn('сухое место', body['action'])
        self.assertEqual(self.server.scouting_store.records(), [])

    def test_newer_single_scene_does_not_reuse_an_old_advice_calculation(self):
        with (patch.object(agronomist_desk, '_last_usable', return_value='2026-12-04T08:27:45Z'),
              patch.object(agronomist_desk, '_latest_pair', return_value=(None, None))):
            status, context, _ = self.call(GUIDED)
            self.assertEqual(status, 200, context)
            self.assertIsNone(context['satellite'])
            self.assertIn('нет подходящей пары', context['unavailableReason'])
            status, body, _ = self.call(GUIDED + '/advice?fid=R11&version=&ground=dry')
        self.assertEqual(status, 200, body)
        self.assertIsNone(body['satellite'])
        self.assertIn('сухое место', body['action'])

    def test_serves_only_frontend_build_entry_points_under_unchanged_csp(self):
        build = self.root / 'browser'
        with patch.object(scouting_server, 'GUIDED_BUILD', build):
            status, page, _ = self.call('/workstation/guided/')
            self.assertEqual(status, 503)
            self.assertIn('npm ci', page.decode())
            marker = b'<meta name="agropulse-guided-scouting" content="available">'
            self.assertNotIn(marker, self.call('/workstation/')[1])
            build.mkdir()
            (build / 'index.html').write_text('<app-root></app-root>', encoding='utf-8')
            (build / 'main-TEST.js').write_text('const ready = true;', encoding='utf-8')
            (build / 'unexpected.json').write_text('{}', encoding='utf-8')
            status, page, headers = self.call('/workstation/guided/')
            self.assertEqual((status, headers.get_content_type()), (200, 'text/html'))
            self.assertIn(b'<app-root>', page)
            self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
            self.assertEqual(self.call('/workstation/guided/?demo=1')[0], 200)
            self.assertEqual(self.call('/workstation/guided?demo=1')[0], 200)
            self.assertEqual(self.call('/workstation/guided/?demo=0')[0], 400)
            self.assertEqual(self.call('/workstation/guided/?demo=1&demo=1')[0], 400)
            self.assertEqual(self.call('/workstation/guided/main-TEST.js')[2].get_content_type(),
                             'text/javascript')
            self.assertEqual(self.call('/workstation/guided/unexpected.json')[0], 404)
            self.assertEqual(self.call('/workstation/guided/../index.html')[0], 404)
            status, existing, _ = self.call('/workstation/')
            self.assertEqual(status, 200)
            self.assertIn(marker, existing)


if __name__ == '__main__':
    unittest.main()
