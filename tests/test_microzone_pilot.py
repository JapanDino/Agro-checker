"""The pilot keeps measurements, deployments, and observed outcomes tied to place."""

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agro_checker import field_risk as risk
from agro_checker import farm_scouting as scout
from agro_checker import microzone_pilot as pilot
from agro_checker import sensor_siting
from agro_checker import workstation_today
from agro_checker.field_store import FieldStore


def node_point(fid):
    point = sensor_siting.outline(fid)[1].representative_point()
    return {'latitude': round(point.y, 7), 'longitude': round(point.x, 7)}


def node_csv(first, last, wet):
    rows = ['time;leaf_wet;temperature;humidity;rain']
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        rows.extend(f'{day}T{hour:02}:00;{int(wet)};18;70;0' for hour in range(24))
    return '\n'.join(rows)


class MicrozonePilotTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.store = FieldStore(self.directory / 'journal')
        self.now = datetime(2027, 5, 17, 8, tzinfo=timezone.utc)
        self.first, self.last = date(2027, 5, 7), date(2027, 5, 16)
        self.mid = self.first + timedelta(days=5)
        self.point = node_point('R11')
        self.other = node_point('R12')
        self.records()
        days = {self.first + timedelta(days=i): [(h, 18, 60, 0) for h in range(24)] for i in range(10)}
        self.enterContext(patch.object(pilot, '_sector_hours', return_value=days))
        self.enterContext(patch.object(workstation_today, '_sector_hours', return_value=days))

    def records(self):
        csv = ('тип;обводка;культура;дата_сева;фаза;дата_фазы;дата;вид\n'
               f'поле;R11;озимая пшеница;2026-10-10;выход в трубку;{self.first};;\n'
               f'обработка;R11;;;;;{self.last};без фунгицида')
        risk.save_records(self.store, {'request_id':'a' * 32, 'filename':'farm.csv', 'csv':csv,
                                       'confirm_farm_data':True}, self.now)

    def save(self, action, payload, now=None):
        return pilot.save(self.directory, self.store, {'action':action, 'payload':payload}, now or self.now)

    def overview(self, field='R11'):
        return pilot.overview(self.directory, self.store, field, self.last.isoformat(), self.now)

    def move(self, fid, point, start, node='node-01'):
        return self.save('move', {'fid':fid, **point, 'node_name':node, 'zone_name':'Точка ' + fid,
                                  'starts_on': start.isoformat()})

    def upload(self, fid, point, first, last, wet, request_id, node='node-01'):
        return risk.save_sensor_series(self.store, {'request_id':request_id * 32, 'fid':fid, 'node_name':node,
                                                    **point, 'csv':node_csv(first,last,wet)}, self.now)

    def test_move_cannot_copy_hours_to_new_zone_or_whole_field(self):
        self.move('R11', self.point, self.first)
        self.upload('R11', self.point, self.first, self.last, True, 'b')
        self.assertEqual(self.overview()['zones'][0]['status'], 'risk')
        self.assertFalse(risk._sensor_days(self.store))  # no field-wide override
        self.move('R12', self.other, self.mid)
        self.upload('R12', self.other, self.mid, self.last, False, 'c')
        old = self.overview()
        new = self.overview('R12')
        self.assertEqual(old['deployments'][0]['state'], 'past')
        self.assertEqual(new['deployments'][0]['state'], 'active')
        self.assertEqual((old['zones'][0]['hourly_days'], new['zones'][0]['hourly_days']), (5, 5))
        self.assertEqual(old['zones'][0]['status'], 'no_data')
        self.assertEqual(new['zones'][0]['status'], 'no_data')
        with self.assertRaises(ValueError):
            self.move('R11', self.point, self.mid)
        with self.assertRaisesRegex(ValueError, 'за пределами'):
            self.move('R11', {'latitude':0, 'longitude':0}, self.last)

    def test_different_nodes_and_paired_outcome(self):
        second = sensor_siting.siting(None, 'R11')['sites'][0]
        other = {key: second[key] for key in self.point}
        self.upload('R11', self.point, self.first, self.last, True, 'b')
        self.upload('R11', other, self.first, self.last, False, 'c', node='node-02')
        card = self.overview()
        self.assertEqual([z['status'] for z in card['zones']], ['risk', 'normal'])
        self.assertEqual(card['sector']['status'], 'normal')
        self.assertTrue(card['estimates'])
        self.assertTrue(all(zone['source'] == 'estimate' and zone['status'] == 'check' for zone in card['estimates']))
        payload = {'fid':'R11', 'date':self.last.isoformat(), 'zone_id':card['zones'][0]['id'],
                   'disease':'septoria'}
        case = self.save('plan', payload)
        self.assertEqual((case['local_status'], case['sector_status']), ('risk', 'normal'))
        self.assertEqual(self.save('plan', payload, self.now + timedelta(minutes=1)), case)
        observed = self.now + timedelta(hours=1)
        outcome = {'trial_id':case['id'], 'outcome':'focus', 'observed_at':observed.isoformat(), 'confirm':True}
        with self.assertRaises(ValueError):
            self.save('outcome', outcome)
        self.save('outcome', outcome, observed)
        metrics = self.overview()['metrics']
        self.assertEqual((metrics['paired'], metrics['local']['found'], metrics['sector']['missed']), (1, 1, 1))

    def test_regional_card_is_local_and_cannot_change_node_deployments(self):
        report = {'schema':pilot.ALERT_SCHEMA, 'region':'Крымский район', 'crop':'Пшеница',
                  'disease':'Септориоз', 'observed_on':self.last.isoformat()}
        self.save('import-alert', report)
        self.save('import-alert', report)
        self.assertEqual(pilot.regional_alerts(self.store), [report])
        with self.assertRaises(ValueError):
            self.save('import-alert', {**report, **self.point})
        self.assertEqual(self.overview()['deployments'], [])

    def test_measured_zone_reaches_today_without_overriding_field_weather(self):
        self.move('R11', self.point, self.first)
        self.upload('R11', self.point, self.first, self.last, True, 'b')
        (self.directory/'crop-rotation.json').write_text(json.dumps({'2027': [
            {'field':'11', 'area_ha':100.0, 'crop':'Озимая пшеница'}
        ]}), encoding='utf-8')
        with patch.object(workstation_today, 'map_matches', return_value={'11': [(100.0,'R11')]}), \
                patch.object(workstation_today, 'datetime') as clock:
            clock.now.return_value.date.return_value = self.now.date()
            queue = workstation_today.today(self.directory, self.store, self.last)
        self.assertEqual(queue['season'], 2027)
        self.assertEqual(queue['fields'][0]['status'], 'normal')
        self.assertEqual(queue['recommendations'], [])
        self.assertEqual([(z['fid'], z['status'], z['zone_name']) for z in queue['microzone_recommendations']],
                         [('R11', 'risk', 'Точка R11')])

    def test_journal_visit_counts_once_for_its_frozen_microzone_signal(self):
        self.upload('R11', self.point, self.first, self.last, True, 'b')
        zone = self.overview()['zones'][0]
        raw = {'request_id':'d' * 32, 'fragment':'R11', 'source':'manual',
               'actor':'Агроном', 'objective':'Проверить сигнал',
               'planned_date':self.now.date().isoformat(),
               'coordinates':[zone['longitude'], zone['latitude']],
               'microzone':{'date':self.last.isoformat(), 'zone_id':zone['id']}}
        task = scout.save_task(self.store, raw, self.now, directory=self.directory)
        self.assertEqual(task['payload']['microzone_trial']['disease'], 'septoria')
        self.assertEqual(scout.save_task(self.store, raw, self.now, directory=self.directory)['id'], task['id'])
        self.assertEqual(self.overview()['trials'][0]['task_id'], task['id'])
        earlier = self.now - timedelta(minutes=2)
        observed = self.now + timedelta(hours=1)
        visit = {'request_id':'e' * 32, 'task_id':task['id'], 'actor':'Агроном',
                 'observed_at':earlier.isoformat(), 'notes':'Септориоз подтверждён.',
                 'outcome':'observed_change', 'follow_up':'', 'photos':[], 'real_visit_confirmed':True}
        with self.assertRaisesRegex(ValueError,'после назначения'):
            scout.save_visit(self.store, visit, observed)
        visit['observed_at'] = observed.isoformat()
        scout.save_visit(self.store, visit, observed)
        scout.save_visit(self.store, visit, observed)
        replay = self.overview()
        self.assertEqual(replay['metrics']['paired'], 1)
        self.assertEqual(replay['trials'][0]['result']['outcome'], 'focus')
        self.assertEqual(len(self.store.records(scout.VISIT, scout.STREAM)), 1)


if __name__ == '__main__':
    unittest.main()
