"""Verify the desk's real archive fields and canonical journal workflows."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agro_checker import agronomist_desk, desk_outings, farm_scouting, farm_workspace, scouting_server

API = '/api/workstation/desk'


class DeskWorkflowsTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.context_directory = self.root / 'farm'
        self.server = scouting_server.make_server(self.root / 'journal', 0, self.context_directory)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.store = self.server.scouting_store

    def call(self, path, data=None, token=None):
        headers = {} if data is None else {'Content-Type': 'application/json'}
        if token:
            headers['X-Field-Token'] = token
        request = Request(self.base + path, data=None if data is None else json.dumps(data).encode(),
                          headers=headers)
        try:
            response = urlopen(request, timeout=25)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def plan_body(self, **extra):
        day = (date.today() + timedelta(days=10)).isoformat()
        body = {'requestId': 'a' * 32, 'fieldIds': ['R11', 'R18'], 'date': day,
                'actor': 'Агроном', **extra}
        body.setdefault('noticeIds', [None] * len(body['fieldIds']))
        return body

    def visit(self, task_id, char, *, outcome='observed_change'):
        farm_scouting.save_visit(self.store, {
            'request_id': char * 32, 'task_id': task_id, 'actor': 'Агроном',
            'observed_at': '2026-12-01T10:00:00Z', 'notes': 'Запись из журнала',
            'outcome': outcome, 'follow_up': '', 'photos': [], 'real_visit_confirmed': True,
        }, now=datetime(2026, 12, 5, tzinfo=timezone.utc))

    def test_real_r11_contour_without_farm_package(self):
        status, field = self.call(API + '/field?fid=R11')
        self.assertEqual(status, 200, field)
        self.assertEqual(field, {
            'fieldId': 'R11', 'areaHa': 68.9, 'areaSource': 'approximate',
            'crop': None, 'cropSource': None, 'boundaryConfirmed': False, 'hasFarmContext': False,
            'events': [], 'journalUrl': '/scouting/inspections?field=R11#history?area=R11',
            'mapUrl': '/scouting#map?area=R11',
        })
        self.assertEqual(self.call(API + '/field?fid=R11&fid=R18')[0], 400)
        self.assertEqual(self.call(API + '/field?fid=R99')[0], 400)
        self.assertEqual(self.call(API + '/summary?fid=R11')[0], 400)
        status, summary = self.call(API + '/summary')
        self.assertEqual(status, 200, summary)
        self.assertEqual(summary, {'openTasks': 0, 'inspections': 0, 'plans': [],
                                   'farmContextAvailable': False})
        self.assertEqual(self.store.records(), [])

    def test_plan_uses_canonical_tasks_and_scope_and_reports_real_visits(self):
        _, desk = self.call(API)
        notice = next(row for row in desk['notices'] if row['fieldId'] == 'R11')
        body = self.plan_body(noticeIds=[notice['id'], None])
        status, saved = self.call(API + '/outings', body, desk['token'])
        self.assertEqual(status, 200, saved)
        tasks = self.store.records(farm_scouting.TASK, farm_scouting.STREAM)
        self.assertEqual([task['payload']['place']['fragment'] for task in tasks], ['R11', 'R18'])
        self.assertTrue(all(task['payload']['place']['scope'] == 'field' for task in tasks))
        self.assertEqual(self.store.records(farm_scouting.VISIT, farm_scouting.STREAM), [])
        status, summary = self.call(API + '/summary')
        self.assertEqual(status, 200, summary)
        self.assertEqual((summary['openTasks'], summary['inspections']), (2, 0))
        plan, = summary['plans']
        self.assertEqual((plan['id'], plan['date']), (saved['id'], self.plan_body()['date']))
        self.assertEqual([row['id'] for row in plan['fields']], ['R11', 'R18'])
        self.assertFalse(any(row['done'] for row in plan['fields']))
        first = plan['fields'][0]
        self.assertEqual(first['taskId'], tasks[0]['id'])
        self.assertEqual(first['inspectionUrl'],
                         f"/scouting/inspections?field=R11#history?area=R11&task={tasks[0]['id']}&action=inspect")
        self.assertIn(notice['action'], first['action'])
        self.assertIn('25.11.2026', first['action'])
        self.assertEqual(tasks[0]['payload']['evidence']['before']['at'][:10], '2026-11-22')
        self.assertEqual(tasks[0]['payload']['evidence']['after']['at'][:10], notice['date'])
        self.assertIsNone(tasks[1]['payload']['evidence'])
        self.visit(tasks[0]['id'], 'b', outcome='not_checked')
        self.visit(tasks[1]['id'], 'c')
        _, summary = self.call(API + '/summary')
        self.assertEqual((summary['openTasks'], summary['inspections']), (1, 1))
        self.assertEqual([row['done'] for row in summary['plans'][0]['fields']], [False, True])
        export_status, exported = self.call(plan['exportUrl'])
        self.assertEqual(export_status, 200, exported)
        self.assertEqual(exported['plan']['id'], saved['id'])
        self.assertEqual([task['id'] for task in exported['tasks']], [task['id'] for task in tasks])
        _, field = self.call(API + '/field?fid=R18')
        self.assertEqual(len(field['events']), 1)
        self.assertEqual(field['events'][0]['date'], '2026-12-01')
        self.assertEqual(field['events'][0]['kind'], 'inspection')
        self.assertEqual(field['events'][0]['notes'], 'Запись из журнала')

        second_status, second = self.call(API + '/outings', self.plan_body(requestId='d' * 32), desk['token'])
        self.assertEqual(second_status, 200, second)
        later_tasks = self.store.records(farm_scouting.TASK, farm_scouting.STREAM)[2:]
        self.visit(later_tasks[0]['id'], 'e')
        _, exported = self.call(plan['exportUrl'])
        self.assertEqual([visit['payload']['task_id'] for visit in exported['visits']],
                         [task['id'] for task in tasks])
        _, r11 = self.call(API + '/field?fid=R11')
        self.assertEqual(len(r11['events']), 2)
        self.assertEqual({event['title'] for event in r11['events']}, {'Осмотр участка', 'Проверить участок не удалось'})

    def test_csv_upload_populates_passport_and_replaces_previous_full_snapshot(self):
        _, desk = self.call(API)
        template = ('тип;обводка;культура;дата_сева;дата;вид;препарат\n'
                    'поле;R11;озимая пшеница;2026-10-01;;;\n'
                    'обработка;R11;;;2026-10-07;фунгицид;{}\n')
        for prefix, name in [('c', 'Альфа'), ('d', 'Бета')]:
            data = {'request_id': prefix * 32, 'filename': 'учёт.csv',
                    'csv': template.format(name), 'confirm_farm_data': True}
            status, saved = self.call('/api/scouting/records', data, desk['token'])
            self.assertEqual(status, 200, saved)
        _, passport = self.call(API + '/field?fid=R11')
        self.assertEqual(passport['crop'], 'озимая пшеница')
        self.assertIn('01.10.2026', passport['cropSource'])
        self.assertTrue(passport['hasFarmContext'])
        treatments = [row['notes'] for row in passport['events'] if row['title'].startswith('Обработка')]
        self.assertEqual(treatments, ['Бета'])
        self.assertTrue(self.call(API + '/summary')[1]['farmContextAvailable'])

    def test_outing_uses_only_a_current_notice_selected_by_the_agronomist(self):
        _, desk = self.call(API)
        notice = next(row for row in desk['notices'] if row['fieldId'] == 'R11')
        token = desk['token']
        archived_plan = self.plan_body(noticeIds=[notice['id'], None])
        self.assertEqual(self.call(API + '/feedback', {'id': notice['id'], 'feedback': 'false_alarm',
                                                       'expected': None}, token)[0], 200)
        self.assertEqual(self.call(API + '/outings', archived_plan, token)[0], 409)
        self.assertEqual(self.store.records(farm_scouting.TASK), [])
        action = self.plan_body(noticeIds=[None, None])
        self.assertEqual(self.call(API + '/outings', action, token)[0], 200)
        tasks = self.store.records(farm_scouting.TASK)
        self.assertEqual(tasks[0]['payload']['objective'], desk_outings.DEFAULT_ACTION)
        self.assertIsNone(tasks[0]['payload']['evidence'])

    def test_replay_uses_saved_plan_and_rejects_another_payload(self):
        _, desk = self.call(API)
        token = desk['token']
        body = self.plan_body()
        self.assertEqual(self.call(API + '/outings', body)[0], 403)
        for bad in (self.plan_body(fieldIds=['R11', 'R11']), self.plan_body(fieldIds=['R99']),
                    self.plan_body(date='2026-02-30'), self.plan_body(actor='  ')):
            self.assertEqual(self.call(API + '/outings', bad, token)[0], 400)
        self.assertEqual(self.store.records(), [])
        first = self.call(API + '/outings', body, token)
        self.assertEqual(first[0], 200)
        with patch.object(agronomist_desk, '_items', side_effect=OSError('changed archive')):
            self.assertEqual(self.call(API + '/outings', body, token), first)
            self.assertEqual(self.call(API + '/outings', self.plan_body(fieldIds=['R18', 'R11']), token)[0], 409)
        self.assertEqual(len(self.store.records()), 3)

    def test_an_error_creating_the_plan_rolls_back_all_its_tasks(self):
        _, desk = self.call(API)
        with patch.object(farm_workspace, 'save_plan', side_effect=OSError('disk write')):
            self.assertEqual(self.call(API + '/outings', self.plan_body(), desk['token'])[0], 503)
        self.assertEqual(self.store.records(), [])
        self.assertEqual(self.call(API + '/outings', self.plan_body(), desk['token'])[0], 200)
        self.assertEqual(len(self.store.records()), 3)


    def test_mapped_farm_context_labels_historical_crop_and_filters_partial_overlaps(self):
        self.context_directory.mkdir()
        evidence = {'path': 'farm/approximate-areas.geojson',
                    'sha256': farm_scouting.sha(farm_scouting.R / 'approximate-areas.geojson')}
        fields = [{
            'field_key': fid, 'map_match': {'fid': fid, 'use_scouting_fid_as_field_context': full},
            'reported_area_ha': 67.5, 'crop_2025': 'Озимая пшеница',
            'operations': [{'date': '2025-04-02', 'type': 'sowing', 'details': {'method': 'Прямой посев'}}],
        } for fid, full in (('R11', True), ('R18', False))]
        package = {'schema_version': 1, 'kind': 'scouting_field_context_staging',
                   'alignment': {'repository_evidence': [evidence]}, 'fields': fields}
        (self.context_directory / 'scouting-import.json').write_text(json.dumps(package), encoding='utf-8')

        _, farm = self.call(API + '/field?fid=R11')
        self.assertEqual((farm['areaHa'], farm['areaSource']), (67.5, 'farm'))
        self.assertEqual((farm['crop'], farm['cropSource']), ('Озимая пшеница', 'Журнал хозяйства · сезон 2025'))
        self.assertFalse(farm['boundaryConfirmed'])
        self.assertTrue(farm['hasFarmContext'])
        self.assertEqual(farm['events'], [{'date': '2025-04-02', 'kind': 'operation',
                                          'title': 'Сев', 'notes': 'Прямой посев'}])
        _, partial = self.call(API + '/field?fid=R18')
        self.assertIsNone(partial['crop'])
        self.assertEqual(partial['events'], [])
        _, summary = self.call(API + '/summary')
        self.assertTrue(summary['farmContextAvailable'])

    def test_moscow_day_validation_does_not_break_a_delayed_retry(self):
        now = datetime(2026, 12, 4, 21, 1, tzinfo=timezone.utc)
        stale_date = self.plan_body(date='2026-12-04')
        with self.assertRaisesRegex(ValueError, 'сегодняшнюю дату'):
            desk_outings.save_outing(self.store, self.context_directory, stale_date, now)
        self.assertEqual(self.store.records(), [])
        body = self.plan_body(date='2026-12-05')
        saved = desk_outings.save_outing(self.store, self.context_directory, body, now)
        self.assertEqual(desk_outings.save_outing(self.store, self.context_directory, body,
                                                now + timedelta(days=2)), saved)

    def test_parallel_replay_creates_one_plan(self):
        _, desk = self.call(API)

        def save(_):
            return self.call(API + '/outings', self.plan_body(), desk['token'])

        with ThreadPoolExecutor(max_workers=3) as workers:
            replies = list(workers.map(save, range(3)))
        self.assertEqual(replies[0][0], 200)
        self.assertEqual(replies, [replies[0]] * 3)
        self.assertEqual(len(self.store.records()), 3)
