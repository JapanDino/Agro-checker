"""Agronomist workstation (web/workstation): served by the product server under the same strict CSP."""
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from agro_checker.scouting_server import make_server

ROOT = Path(__file__).resolve().parents[1]
DESK = ROOT/'web/workstation'


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):return None


class _Inline(HTMLParser):
    """Collects what a `script-src 'self'; style-src 'self'` policy would block."""
    def __init__(self):
        super().__init__();self.blocked = []
        self._script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'style':self.blocked.append('<style>')
        if tag == 'script':
            if 'src' not in a:self._script = True
        if 'style' in a:self.blocked.append(f'style attribute on <{tag}>')
        if any(k.startswith('on') for k in a):self.blocked.append(f'inline handler on <{tag}>')
        if tag == 'link' and a.get('rel') == 'stylesheet' and re.match(r'https?://', a.get('href', '')):self.blocked.append('external stylesheet')

    def handle_endtag(self, tag):
        if tag == 'script':self._script = False

    def handle_data(self, data):
        if self._script and data.strip():self.blocked.append('inline <script>')


class WorkstationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.farm_data = Path(cls.directory.name)/'farm-data'
        cls.farm_data.mkdir()
        cls.server = make_server(Path(cls.directory.name), 0, field_context_directory=cls.farm_data)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True);cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.directory.cleanup()

    def get(self, path):
        try:
            with urlopen(self.base+path) as response:return response.status, response.read(), response.headers
        except HTTPError as error:return error.code, error.read(), error.headers

    def test_routes_and_policy(self):
        for path, mime in [('/workstation/', 'text/html'), ('/workstation/workstation.css', 'text/css'),
                           ('/workstation/workstation.js', 'text/javascript'), ('/workstation/farm-basemap.jpg', 'image/jpeg'),
                           ('/workstation/field20-map.css', 'text/css'), ('/workstation/field20-presentation.css', 'text/css'),
                           ('/workstation/field20-landscape.jpg', 'image/jpeg'),
                           ('/scouting/assets/fonts/manrope-latin-wght-normal.woff2', 'font/woff2')]:
            status, body, headers = self.get(path)
            self.assertEqual((status, headers.get_content_type()), (200, mime), path)
            self.assertGreater(len(body), 0)
            self.assertIn("script-src 'self'; style-src 'self'", headers['Content-Security-Policy'])
        try:
            build_opener(_NoRedirect).open(Request(self.base+'/workstation'))
            self.fail('expected a redirect')
        except HTTPError as error:
            self.assertEqual((error.code, error.headers['Location']), (308, '/workstation/'))
        self.assertEqual(self.get('/workstation/?design=pulse')[0], 400)
        self.assertEqual(self.get('/workstation/../config/field_risk_rules.json')[0], 404)
        status, _, headers = self.get('/scouting/inspections?field=R11')
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'self'", headers['Content-Security-Policy'])
        self.assertEqual(self.get('/scouting/inspections?field=R28')[0], 400)
        self.assertIn("frame-ancestors 'none'", self.get('/scouting')[2]['Content-Security-Policy'])

    def test_temperature_history_demo_api(self):
        status, body, _ = self.get('/api/workstation/temperature-history')
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual((data['source'], len(data['days'])), ('demo', 7))
        self.assertEqual(data['days'][0]['date'], '2025-04-02')
        self.assertEqual(self.get('/workstation/temperature-history.js')[0], 200)
        self.assertEqual(self.get('/api/workstation/temperature-history?unexpected=1')[0], 400)

    def test_local_farm_seasons_with_and_without_import(self):
        route = '/api/workstation/farm-seasons'
        status, body, headers = self.get(route)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'weather': None, 'rotation': None})
        self.assertEqual(headers['Cache-Control'], 'no-store')
        weather = {'last_date': '2026-11-12', 'rows': [['2026-11-12', 2.2]]}
        rotation = {'2026': [{'field': '19', 'area_ha': 43.2}, {'field': '19', 'area_ha': 45.9}],
                    '2027': [{'field': '19', 'yield_centners_ha': None}]}
        for name, data in [('weather-daily.json', weather), ('crop-rotation.json', rotation)]:
            path = self.farm_data/name
            path.write_text(json.dumps(data), encoding='utf-8')
            self.addCleanup(path.unlink)
        status, body, _ = self.get(route)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'weather': weather, 'rotation': rotation})

    def test_field_index_is_available_without_a_private_import(self):
        path = '/api/scouting/field-context-index'
        status, body, _ = self.get(path)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), [])
        status, state, _ = self.get('/api/scouting/state')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(state)['field_context_index'], [])
        self.assertEqual(self.get(path+'?field=R08')[0], 400)

    def test_today_does_not_treat_daily_weather_as_hourly_or_merge_parcels(self):
        from datetime import date
        from unittest.mock import patch
        from agro_checker import workstation_today

        path = self.farm_data/'crop-rotation.json'
        path.write_text(json.dumps({'2026': [{'field': '19', 'area_ha': area, 'crop': 'Озимая пшеница'}
                                              for area in (43.2, 45.9)]}), encoding='utf-8')
        self.addCleanup(path.unlink)
        weather = {'scope': 'farm_context', 'columns': ['День', 'Мин. температура, °C', 'Макс. температура, °C', 'Осадки, мм'],
                   'rows': [['2026-11-12', 12, 12, 2.2]]}
        path = self.farm_data/'weather-daily.json'
        path.write_text(json.dumps(weather), encoding='utf-8')
        self.addCleanup(path.unlink)
        with patch.object(workstation_today, 'datetime') as clock:
            clock.now.return_value.date.return_value = date(2026, 11, 14)
            status, body, _ = self.get('/api/workstation/today')
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result['daily']['last_date'], '2026-11-12')
        self.assertEqual(result['daily']['days_in_window'], 1)
        self.assertEqual(result['summary'], {'no_data': 2})
        self.assertEqual(result['recommendations'], [])
        self.assertEqual([f['area_ha'] for f in result['fields']], [43.2, 45.9])
        self.assertTrue(all(any('Почасовая' in gap for gap in f['missing']) for f in result['fields']))

    def test_today_generates_a_signal_only_with_supported_inputs(self):
        from datetime import date, timedelta
        from agro_checker import workstation_today

        day = date(2026, 11, 12)
        window = [day-timedelta(days=i) for i in range(9, -1, -1)]
        hourly = {d: [(hour, 17, 93, 0) for hour in range(24)] for d in window}
        parcel = {'field': '1', 'area_ha': 82.8, 'crop': 'Озимая пшеница'}
        records = {'fields': [{'id': 'R27', 'crop': 'озимая пшеница', 'sowing_date': '2025-10-01',
                               'phases': [{'date': window[0].isoformat(), 'phase': 'выход в трубку'}]}],
                   'treatments': [], 'foci': []}
        def assess():
            return workstation_today.evaluate_parcel(parcel, 'R27', window, records, [], {}, hourly)

        self.assertEqual(assess()['status'], 'no_data')
        records['treatments'].append({'id': 'R27', 'kind': 'без фунгицида', 'date': day.isoformat()})
        self.assertEqual(assess()['status'], 'risk')
        self.assertIsNotNone(assess()['inspect_by'])
        del hourly[window[0]]
        self.assertEqual(assess()['status'], 'no_data')

    def test_era5_import_counts_only_complete_moscow_days(self):
        from datetime import date, datetime, timedelta
        from agro_checker.workstation_era5 import complete_days

        start = datetime(2026, 11, 6, 21)
        stamps = [(start + timedelta(hours=i)).isoformat(timespec='minutes') for i in range(48)]
        payload = {'latitude': 45, 'longitude': 38, 'utc_offset_seconds': 0,
                   'hourly_units': {'temperature_2m': '°C', 'relative_humidity_2m': '%', 'precipitation': 'mm'},
                   'hourly': {'time': stamps, 'temperature_2m': [10]*27 + [None]*21,
                              'relative_humidity_2m': [90]*48, 'precipitation': [0]*48}}
        days = complete_days(payload)
        self.assertEqual(list(days), [date(2026, 11, 7)])
        self.assertEqual([row[0] for row in days[date(2026, 11, 7)]], list(range(24)))

    def test_page_has_nothing_the_csp_blocks(self):
        page = _Inline();page.feed((DESK/'index.html').read_text(encoding='utf-8'))
        self.assertEqual(page.blocked, [])
        script = (DESK/'workstation.js').read_text(encoding='utf-8')
        # Generated markup must carry styles as data-style (applied through the CSSOM), never as style="…".
        self.assertEqual(re.findall(r'(?<![\w.-])style="', script), [])
        self.assertNotIn('fonts.googleapis', (DESK/'workstation.css').read_text(encoding='utf-8'))
        self.assertNotRegex(script, r'\beval\(|new Function\(')

    def test_page_uses_the_rules_file_thresholds(self):
        """The in-page engine mirrors config/field_risk_rules.json; a threshold change must be made in both."""
        rules = json.loads((ROOT/'config/field_risk_rules.json').read_text(encoding='utf-8'))
        script = (DESK/'workstation.js').read_text(encoding='utf-8')
        for dz in rules['diseases']:
            self.assertRegex(script, rf"wet:{dz['wet_hours']},tmin:{dz['temp_min']},tmax:{dz['temp_max']},from:'{dz['susceptible_from']}',after:{dz['inspect_after_days']}")
        self.assertIn(f"const LATENT={rules['inspect_window']['latent_days']};", script)
        self.assertIn(f"protDays:{rules['protection']['days']},washMm:{rules['protection']['washoff_rain_mm']},endingSoon:{rules['protection']['ending_soon_days']}", script)


if __name__ == '__main__':unittest.main()
