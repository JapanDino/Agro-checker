"""Exercise the agronomist desk against the checked-in archive and disposable journal."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from agro_checker import agronomist_desk, farm_scouting, guided_advice, scouting_server

API = '/api/workstation/desk'
ROUTE = '/workstation/desk/'


class AgronomistDeskTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = scouting_server.make_server(self.root / 'journal', 0)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def call(self, path, data=None, token=None):
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        if token is not None:
            headers['X-Field-Token'] = token
        request = Request(self.base + path, data=None if data is None else json.dumps(data).encode(),
                          headers=headers)
        try:
            response = urlopen(request, timeout=25)
        except HTTPError as error:
            response = error
        with response:
            body = response.read()
            if response.headers.get_content_type() == 'application/json':
                body = json.loads(body)
            return response.status, body, response.headers

    def test_series_uses_whole_contour_real_values_and_preserves_cloud_gaps(self):
        status, desk, _ = self.call(API)
        self.assertEqual(status, 200, desk)
        self.assertEqual(desk['field']['id'], 'R11')
        self.assertEqual(len(desk['fields']), 27)
        series = desk['series']
        self.assertGreaterEqual(len(series), 20)
        self.assertEqual([line['date'] for line in series], sorted({line['date'] for line in series}))

        series_sources = {
            (row['acquired_at_utc'][:10], (row.get('ndvi') or {}).get('base'),
             (row.get('ndmi') or {}).get('base'))
            for row in farm_scouting.fragment('R11')[1]['history']
            if row['source_status'] == 'ready' and row['processing_baseline'] == '05.13'
        }
        self.assertTrue(all((row['date'], row['ndvi'], row['ndmi']) in series_sources for row in series))
        dates = {row['date']: row for row in series}
        self.assertIn('2026-11-22', dates)
        self.assertIn('2026-11-25', dates)
        self.assertGreater(dates['2026-11-25']['ndmi'], dates['2026-11-22']['ndmi'])
        self.assertEqual(dates['2026-12-03'], {'date': '2026-12-03', 'ndvi': None, 'ndmi': None})

        notice = next(n for n in desk['notices'] if n['fieldId'] == 'R11')
        self.assertEqual(notice['date'], '2026-11-25')
        self.assertFalse(notice['fresh'])
        self.assertTrue(desk['latestUsableAt'].startswith('2026-11-25T'))
        self.assertEqual(desk['archiveVersion'], farm_scouting.archive()[1]['_scouting_version'])
        self.assertIsNone(notice['feedback'])
        self.assertIsNone(notice['feedbackVersion'])
        self.assertIn('22.11.2026', notice['reason'])
        self.assertIn('25.11.2026', notice['reason'])
        self.assertIn('0,09', notice['reason'])
        self.assertIn('вырос', notice['reason'])
        self.assertIn('Архивная модель', notice['reason'])
        self.assertIn('6–8 дней', notice['reason'])
        self.assertIn('сигнал был сильнее', notice['reason'])
        self.assertIn('влажность почвы в двух зонах', notice['action'])
        self.assertLessEqual(len(desk['notices']), 4)
        self.assertEqual(desk['notices'][0]['fieldId'], 'R11')
        self.assertNotIn('засуха', notice['reason'])
        self.assertFalse(self.server.scouting_store.records())

    def test_field_outside_model_input_pool_still_has_history(self):
        status, desk, _ = self.call(API + '?fid=R18')
        self.assertEqual(status, 200, desk)
        self.assertEqual(desk['field']['id'], 'R18')
        self.assertGreater(len(desk['series']), 0)
        self.assertTrue(any(row['ndvi'] is not None for row in desk['series']))
        self.assertEqual(self.call(API + '?fid=R99')[0], 400)
        self.assertEqual(self.call(API + '?fid=R18&fid=R11')[0], 400)
        self.assertFalse(self.server.scouting_store.records())

    def test_feedback_is_idempotent_editable_and_fenced_to_current_notice(self):
        _, desk, _ = self.call(API)
        r11 = next(n for n in desk['notices'] if n['fieldId'] == 'R11')
        another = next(n for n in desk['notices'] if n['fieldId'] != 'R11')
        _, other_desk, _ = self.call(API + '?fid=' + another['fieldId'])
        self.assertEqual({n['id'] for n in desk['notices']}, {n['id'] for n in other_desk['notices']})
        self.assertEqual(other_desk['notices'][0]['fieldId'], another['fieldId'])
        self.assertEqual(other_desk['notices'][-1]['fieldId'], 'R11')
        route = API + '/feedback'
        first = {'id': r11['id'], 'feedback': 'checking', 'expected': None}
        self.assertEqual(self.call(route, first)[0], 403)
        self.assertEqual(self.call(route, {**first, 'feedback': 'wrong'}, desk['token'])[0], 400)
        self.assertEqual(self.call(route, {**first, 'fieldId': another['fieldId']}, desk['token'])[0], 400)
        self.assertEqual(self.call(route, {**first, 'id': another['fieldId'] + r11['id'][3:]},
                                   desk['token'])[0], 409)
        self.assertFalse(self.server.scouting_store.records())

        status, saved, _ = self.call(route, first, desk['token'])
        self.assertEqual((status, saved['id'], saved['feedback']), (200, r11['id'], 'checking'))
        self.assertEqual(self.call(route, first, desk['token'])[1], saved)
        self.assertEqual(len(self.server.scouting_store.records()), 1)
        terminal = {**first, 'feedback': 'confirmed', 'expected': saved['feedbackVersion']}
        status, confirmed, _ = self.call(route, terminal, desk['token'])
        self.assertEqual((status, confirmed['feedback']), (200, 'confirmed'))
        self.assertEqual(self.call(route, first, desk['token'])[0], 409)

        checked_again = {**first, 'expected': confirmed['feedbackVersion']}
        status, newer, _ = self.call(route, checked_again, desk['token'])
        self.assertEqual((status, newer['feedback']), (200, 'checking'))
        self.assertNotEqual(newer['feedbackVersion'], saved['feedbackVersion'])
        self.assertEqual(self.call(route, terminal, desk['token'])[0], 409)

        _, refreshed, _ = self.call(API + '?fid=' + another['fieldId'])
        notices = {n['id']: n for n in refreshed['notices']}
        self.assertEqual(notices[r11['id']]['feedback'], 'checking')
        self.assertEqual(notices[r11['id']]['feedbackVersion'], newer['feedbackVersion'])
        self.assertIsNone(notices[another['id']]['feedback'])
        self.assertEqual(len(self.server.scouting_store.records()), 3)

    def test_notice_identity_ignores_unrelated_archive_changes_but_pins_scene_hashes(self):
        archived = guided_advice.archived_input('R11')
        pair = archived['pair']
        model_rank = guided_advice._read_model(archived)
        original, _ = agronomist_desk._notice('R11', pair, model_rank, archived['horizon'])
        unrelated = {**pair, 'version': 'another archive',
                     'source_hashes': {**pair['source_hashes'], 'satellite_manifest': 'another manifest'}}
        same, _ = agronomist_desk._notice('R11', unrelated, model_rank, archived['horizon'])
        self.assertEqual(original['id'], same['id'])
        changed_scene = {**pair, 'source_hashes': {**pair['source_hashes'], 'before_indices': 'different'}}
        changed, _ = agronomist_desk._notice('R11', changed_scene, model_rank, archived['horizon'])
        self.assertNotEqual(original['id'], changed['id'])

    def test_new_usable_observation_links_evidence_and_keeps_feedback_when_aging(self):
        now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
        acquired = '2026-12-04T08:27:45Z'
        archived = guided_advice.archived_input('R11', now)
        original = archived['pair']
        pair = {**original, 'after': {'id': 'new-scene', 'at': acquired}}
        daily_rows = agronomist_desk._daily_rows

        def with_new_scene(fid, preferred=()):
            rows = daily_rows(fid, preferred)
            if fid == 'R11':
                row = next(row for row in rows if row['id'] == original['after']['id'])
                return [*rows, {**row, 'id': 'new-scene', 'acquired_at_utc': acquired}]
            return rows

        original_pair = agronomist_desk._latest_pair

        def with_comparison(fid, rows):
            return (archived['period'], pair) if fid == 'R11' else original_pair(fid, rows)

        agronomist_desk._snapshot.cache_clear()
        self.addCleanup(agronomist_desk._snapshot.cache_clear)
        store = self.server.scouting_store
        with (patch.object(agronomist_desk, '_daily_rows', side_effect=with_new_scene),
              patch.object(agronomist_desk, '_latest_pair', side_effect=with_comparison)):
            desk = agronomist_desk.context(store, 'R11', 'token', now)
            self.assertEqual(desk['latestUsableAt'], acquired)
            self.assertEqual(len(desk['notices']), 1)
            notice = desk['notices'][0]
            self.assertTrue(notice['fresh'])
            self.assertNotIn('Архивная модель', notice['reason'])
            url = urlsplit(notice['comparisonUrl'])
            self.assertEqual(url.path, '/scouting')
            self.assertEqual(parse_qs(url.fragment.split('?', 1)[1]), {
                'area': ['R11'], 'period': [archived['period']], 'metric': ['ndmi'],
                'before': [pair['before']['id']], 'after': ['new-scene'],
            })
            agronomist_desk.save_feedback(store, {'id': notice['id'], 'feedback': 'confirmed', 'expected': None}, now)
            later = agronomist_desk.context(store, 'R11', 'token', now + timedelta(days=7))
        aged = next(n for n in later['notices'] if n['fieldId'] == 'R11')
        self.assertFalse(aged['fresh'])
        self.assertEqual((aged['id'], aged['feedback']), (notice['id'], 'confirmed'))

    def test_desk_serves_compiled_app_with_own_base_and_same_csp(self):
        build = self.root / 'browser'
        with patch.object(scouting_server, 'GUIDED_BUILD', build):
            self.assertEqual(self.call(ROUTE)[0], 503)
            build.mkdir()
            (build / 'index.html').write_text('<base href="/workstation/guided/"><agro-guided></agro-guided>',
                                              encoding='utf-8')
            (build / 'main-TEST.js').write_text('const ready = true;', encoding='utf-8')
            status, page, headers = self.call(ROUTE.rstrip('/'))
            self.assertEqual(status, 200)
            self.assertIn(b'<base href="/workstation/desk/">', page)
            self.assertEqual(self.call(ROUTE + '?fid=R18')[0], 200)
            self.assertEqual(self.call(ROUTE + '?fid=R99')[0], 400)
            with urlopen(self.base + ROUTE.rstrip('/') + '?fid=R18', timeout=20) as response:
                self.assertEqual(response.geturl(), self.base + ROUTE + '?fid=R18')
            self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
            status, guide, guide_headers = self.call('/workstation/guided/')
            self.assertEqual(status, 200)
            self.assertIn(b'<base href="/workstation/guided/">', guide)
            self.assertEqual(headers['Content-Security-Policy'], guide_headers['Content-Security-Policy'])
            status, asset, headers = self.call(ROUTE + 'main-TEST.js')
            self.assertEqual((status, headers.get_content_type()), (200, 'text/javascript'))
            self.assertEqual(asset, b'const ready = true;')
            self.assertEqual(self.call(ROUTE + 'package.json')[0], 404)
            self.assertEqual(self.call(ROUTE + '../index.html')[0], 404)
