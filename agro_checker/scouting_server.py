"""Standalone loopback product server. Archive reads never call external services."""
import argparse
from datetime import date, datetime, timedelta
import json
from http.server import BaseHTTPRequestHandler
from pathlib import Path
import re
import secrets
from urllib.parse import parse_qs, urlparse

from . import farm_scouting as scout
from . import farm_workspace as workspace
from . import agronomist_desk, desk_field_views, desk_outings, desk_radar, desk_radar_refresh, desk_satellite, guided_scouting
from . import field_risk as risk
from . import sensor_siting as siting
from . import scouting_field_context
from . import workstation_today
from . import archive_inspections
from . import field_outlook, leaf_wetness_report, next_day_minimum, wetness_pilot
from .scouting_field_context import DEFAULT_DIRECTORY, farm_seasons, field_context, operation_image
from .field_store import FieldStore, encoded
from .local_http import LocalHTTPServer
from .pipeline import ROOT

WORKSTATION_FILES = {
    '/workstation/field-outlook.js': ('field-outlook.js', 'text/javascript; charset=utf-8'),
    '/workstation/temperature-history.js': ('temperature-history.js', 'text/javascript; charset=utf-8'),
    '/workstation/wet-hours.js': ('wet-hours.js', 'text/javascript; charset=utf-8'),
    '/workstation/wetness-example.csv': ('wetness-example.csv', 'text/csv; charset=utf-8'),
    '/workstation/leaf-wetness.css': ('leaf-wetness.css', 'text/css; charset=utf-8'),
    '/workstation/': ('index.html', 'text/html; charset=utf-8'),
    '/workstation/workstation.css': ('workstation.css', 'text/css; charset=utf-8'),
    '/workstation/field20-presentation.css': ('field20-presentation.css', 'text/css; charset=utf-8'),
    '/workstation/field20-map.css': ('field20-map.css', 'text/css; charset=utf-8'),
    '/workstation/field20-landscape.jpg': ('field20-landscape.jpg', 'image/jpeg'),
    '/workstation/workstation.js': ('workstation.js', 'text/javascript; charset=utf-8'),
    '/workstation/field20-morning.js': ('field20-morning.js', 'text/javascript; charset=utf-8'),
    '/workstation/microzone-pilot.js': ('microzone-pilot.js', 'text/javascript; charset=utf-8'),
    '/workstation/farm-basemap.jpg': ('farm-basemap.jpg', 'image/jpeg'),
}

GUIDED_ROUTE = '/workstation/guided/'
DESK_ROUTE = '/workstation/desk/'
GUIDED_BUILD = ROOT / 'frontend/guided-scouting/dist/browser'
GUIDED_ASSET = re.compile(r'(?:main|polyfills|runtime|chunk)(?:-[A-Za-z0-9_-]+)?\.js|styles(?:-[A-Za-z0-9_-]+)?\.css')
GUIDED_BUILD_REQUIRED = (
    '<!doctype html><html lang="ru"><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>Простой осмотр</title><h1>Простой осмотр ещё не собран</h1>'
    '<p>В папке <code>frontend/guided-scouting</code> выполните '
    '<code>npm ci</code> и <code>npm run build</code>, затем обновите страницу.</p>'
    '<p><a href="/workstation/">Вернуться в рабочее место</a></p></html>'
).encode('utf-8')

FIELD20_API = '/api/workstation/field20'
FIELD20_TRAINING_API = FIELD20_API + '/training'
MICROZONE_API = '/api/workstation/microzones'
OUTLOOK_API = '/api/workstation/field-outlook'
WORKSTATION_API = {'/api/workstation/farm-seasons', '/api/workstation/today', '/api/workstation/temperature-history', OUTLOOK_API,
                   FIELD20_API + '/morning', FIELD20_TRAINING_API + '/morning', MICROZONE_API}
FIELD20_WRITES = {prefix + action for prefix in (FIELD20_API, FIELD20_TRAINING_API)
                  for action in ('/issues', '/inspections')}
WORKSTATION_WRITES = FIELD20_WRITES | {MICROZONE_API, OUTLOOK_API+'/refresh'}
FARM_IMPORTS = {'/api/scouting/records/preview': risk.records_preview,
                '/api/scouting/records': risk.save_records,
                '/api/scouting/sensor-series': risk.save_sensor_series}


def workstation_data(path, params, directory, store, token=None):
    if path == OUTLOOK_API:
        if not params:
            return {**field_outlook.overview(store, directory), 'token': token}
        if set(params) != {'issue'} or len(params['issue']) != 1 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', params['issue'][0]):
            raise ValueError('Укажите одну дату выпуска ГГГГ-ММ-ДД.')
        return {**field_outlook.overview(store, directory, issue=params['issue'][0]), 'token': token}
    if path == '/api/workstation/temperature-history' and not params:
        return next_day_minimum.history(farm_seasons(directory)['weather'],
                                        completed_through=datetime.now(risk.MSK).date() - timedelta(days=1))
    if path == MICROZONE_API:
        from . import microzone_pilot
        if set(params) not in ({'fid'}, {'fid', 'date'}) or any(len(v) != 1 or not v[0] or len(v[0]) > 64 for v in params.values()):
            raise ValueError('Укажите поле и дату расчёта')
        return {**microzone_pilot.overview(directory, store, params['fid'][0],
                                          params.get('date', [None])[0]), 'token': token}
    if path == '/api/workstation/farm-seasons' and not params:
        return farm_seasons(directory)
    if path in ('/api/workstation/today', FIELD20_API + '/morning', FIELD20_TRAINING_API + '/morning'):
        day = None
        if params:
            if set(params) != {'date'} or len(params['date']) != 1:
                raise ValueError('Некорректные параметры рабочего места')
            selected = params['date'][0]
            if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', selected):
                raise ValueError('Укажите дату в формате ГГГГ-ММ-ДД')
            try:
                day = date.fromisoformat(selected)
            except ValueError:
                raise ValueError('Укажите существующую календарную дату') from None
        if path == '/api/workstation/today':
            return workstation_today.today(directory, store, day)
        if path == FIELD20_TRAINING_API + '/morning':
            from . import field20_training
            return {**field20_training.morning(store, day), 'token': token}
        from . import field20_journal, field20_morning
        card = field20_morning.morning(directory, store, day)
        return {**card, 'card_version': field20_journal.card_version(card),
                'history': field20_journal.history(store), 'token': token}
    raise ValueError('Некорректные параметры рабочего места')


def field_action(path, directory, store, body):
    if path == OUTLOOK_API+'/refresh':
        if body != {}:
            raise ValueError('Обновление использует текущую дату и сектор хозяйства.')
        return field_outlook.overview(store, directory, refresh=True)
    if path == MICROZONE_API:
        from . import microzone_pilot
        return microzone_pilot.save(directory, store, body)
    if path in FARM_IMPORTS:
        return FARM_IMPORTS[path](store, body, boundaries=siting.imported_boundaries(directory))
    if path.startswith(FIELD20_TRAINING_API + '/'):
        from . import field20_training
        if path == FIELD20_TRAINING_API + '/issues':
            return field20_training.prepare(store, body)
        if path == FIELD20_TRAINING_API + '/inspections':
            return field20_training.save_visit(store, body)
    from . import field20_journal
    if path == FIELD20_API + '/issues':
        return field20_journal.prepare(directory, store, body)
    if path == FIELD20_API + '/inspections':
        return field20_journal.save_visit(store, body)
    raise ValueError('Неизвестное действие с полем')


def scouting_state(store, directory):
    return {**scout.overview(), **scout.listing(store), 'plans': workspace.plans(store),
            'farm_fields': siting.journal_fields(siting.imported_boundaries(directory)),
            'field_context_index': scouting_field_context.field_context_index(directory),
            'archived_inspections': archive_inspections.load(directory)}


def make_server(directory, port=8771, field_context_directory=DEFAULT_DIRECTORY, *,
                satellite_root=None, satellite_refresh_seconds=0, radar_root=None):
    if satellite_refresh_seconds < 0 or (satellite_refresh_seconds and satellite_root is None and radar_root is None):
        raise ValueError('Для автообновления задайте отдельную папку снимков и положительный интервал')
    satellite = desk_satellite.RefreshService(satellite_root, satellite_refresh_seconds if satellite_root is not None else 0)
    radar_refresh = desk_radar_refresh.RefreshService(radar_root, satellite_refresh_seconds)
    if radar_refresh.root is not None and radar_refresh.root == satellite.root:
        raise ValueError('Для Sentinel-1 и Sentinel-2 нужны разные папки архива')
    radar = desk_radar.RadarPilot(radar_refresh.root)

    def refresh_sources(body):
        if not isinstance(body, dict) or body:
            raise ValueError('Обновление снимков не принимает параметры')
        if radar_refresh.root is None:
            return satellite.refresh(body)
        status = satellite.refresh(body) if satellite.root is not None else satellite.status()
        return {**status, 'radar': radar_refresh.refresh()}

    store=FieldStore(directory)  # No legacy profile, forecasts or observations are seeded.
    token=secrets.token_urlsafe(32)
    static={'/favicon.ico':('assets/agropulse-symbol.svg','image/svg+xml'),
            '/':('index.html','text/html; charset=utf-8'),
            '/scouting':('index.html','text/html; charset=utf-8'),
            '/scouting/about':('about.html','text/html; charset=utf-8'),
            '/scouting/inspections':('index.html','text/html; charset=utf-8')}
    for f in ['app.js', 'map.js', 'plans.js', 'styles.css', 'workspace.css', 'theme.css', 'interior.css', 'experience.css', 'experience-interior.css', 'drafts.js', 'hightech.css', 'design.js', 'design-controls.css', 'pulse.css', 'pulse-screens.css', 'pulse.js', 'showcase.js', 'today.js', 'visit-drafts.js', 'offline.js', 'review-card.js', 'review-card.css', 'today.css', 'shell.js', 'shell.css']:
        static['/scouting/'+f]=(f,'text/javascript; charset=utf-8' if f.endswith('.js') else 'text/css; charset=utf-8')
    for f,mime in [('leaflet.js','text/javascript'),('leaflet.css','text/css'),('LEAFLET-LICENSE.txt','text/plain'),
                   ('public-context.json','application/json'),('basemap.jpg','image/jpeg'),('wide-basemap.jpg','image/jpeg'),
                   ('terrain.png','image/png'),('clay.png','image/png'),('ph.png','image/png'),
                   ('agropulse-symbol.svg','image/svg+xml')]+[('fonts/'+f,'font/woff2') for f in ['manrope-cyrillic-wght-normal.woff2', 'manrope-latin-wght-normal.woff2']]+[('fonts/'+f,'text/plain') for f in ['manrope-OFL.txt']]:
        static['/scouting/assets/'+f]=('assets/'+f,mime)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass

        def reply(self,code,body,mime='application/json; charset=utf-8'):
            raw=encoded(body).encode('utf-8') if isinstance(body,(dict,list)) else body
            ancestors = "'self'" if urlparse(self.path).path == '/scouting/inspections' else "'none'"
            self.send_response(code)
            for name,value in [('Content-Type',mime),('Content-Length',str(len(raw))),('Cache-Control','no-store'),
                               ('X-Content-Type-Options','nosniff'),('Cross-Origin-Resource-Policy','same-origin'),
                               ('Content-Security-Policy',f"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors {ancestors}")]:self.send_header(name,value)
            if urlparse(self.path).path=='/scouting/offline.js':
                self.send_header('Service-Worker-Allowed','/')
            self.end_headers();self.wfile.write(raw)

        def allowed(self,write=False):
            hosts={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
            if self.headers.get('Host') not in hosts or self.headers.get('Origin') and self.headers['Origin'] not in {'http://'+h for h in hosts}:
                self.reply(403,{'error':'Только локальный доступ с этого приложения'});return False
            if write and self.headers.get('X-Field-Token')!=token:
                self.reply(403,{'error':'Обновите страницу перед сохранением'});return False
            return True

        def do_GET(self):
            if not self.allowed():return
            with satellite.read_scope():
                self._get()

        def _get(self):
            try:
                url=urlparse(self.path);path=url.path
                q=parse_qs(url.query,keep_blank_values=True,max_num_fields=6)
                def query(keys):
                    if set(q)!=set(keys) or any(len(v)!=1 or len(v[0])>120 for v in q.values()):raise ValueError('Некорректный запрос')
                    return {k:v[0] for k,v in q.items()}
                if path=='/workstation':
                    query([]);self.send_response(308);self.send_header('Location','/workstation/');self.send_header('Content-Length','0')
                    self.send_header('Cache-Control','no-store');self.end_headers();return
                if path in (DESK_ROUTE.rstrip('/'), DESK_ROUTE, GUIDED_ROUTE.rstrip('/'), GUIDED_ROUTE):
                    route = DESK_ROUTE if path.startswith(DESK_ROUTE.rstrip('/')) else GUIDED_ROUTE
                    suffix = ''
                    if route == DESK_ROUTE and q:
                        fid = query(['fid'])['fid']
                        if fid not in scout.archive()[2]:
                            raise ValueError('Выберите участок из списка')
                        suffix = '?fid=' + fid
                    elif q:
                        if query(['demo'])['demo'] != '1':
                            raise ValueError('Некорректный режим осмотра')
                        suffix = '?demo=1'
                    if not path.endswith('/'):
                        self.send_response(308)
                        self.send_header('Location', route + suffix)
                        self.send_header('Content-Length', '0')
                        self.send_header('Cache-Control', 'no-store')
                        self.end_headers()
                        return
                    try:
                        body = (GUIDED_BUILD / 'index.html').read_bytes()
                    except FileNotFoundError:
                        missing = GUIDED_BUILD_REQUIRED
                        if route == DESK_ROUTE:
                            missing = missing.replace('Простой осмотр'.encode(), 'Рабочий стол'.encode())
                        return self.reply(503, missing, 'text/html; charset=utf-8')
                    if route == DESK_ROUTE:
                        body = body.replace(
                            b'<base href="/workstation/guided/">', b'<base href="/workstation/desk/">', 1)
                    return self.reply(200, body, 'text/html; charset=utf-8')
                if path.startswith((GUIDED_ROUTE, DESK_ROUTE)):
                    query([])
                    route = DESK_ROUTE if path.startswith(DESK_ROUTE) else GUIDED_ROUTE
                    filename = path[len(route):]
                    if not GUIDED_ASSET.fullmatch(filename):
                        return self.reply(404, {'error': 'Файл сборки не найден'})
                    try:
                        body = (GUIDED_BUILD / filename).read_bytes()
                    except FileNotFoundError:
                        return self.reply(404, {'error': 'Файл сборки не найден'})
                    mime = 'text/javascript' if filename.endswith('.js') else 'text/css'
                    return self.reply(200, body, mime + '; charset=utf-8')
                if path == desk_satellite.API:
                    query([])
                    status = satellite.status()
                    if radar_refresh.root is not None:
                        status['radar'] = radar_refresh.status()
                    return self.reply(200, status)
                if path == desk_radar.API:
                    fid = query(['fid'])['fid']
                    agronomist_desk._field(fid)
                    return self.reply(200, radar.context(fid))
                if path == desk_radar.API + '/map':
                    image = radar.map_image(query(['id'])['id'])
                    if image is None:
                        return self.reply(404, {'error': 'Карта сравнения не найдена.'})
                    return self.reply(200, image, 'image/png')
                if path == agronomist_desk.API:
                    params = query(['fid'] if q else [])
                    fid = params.get('fid', agronomist_desk.DEFAULT_FIELD)
                    desk = agronomist_desk.context(store, fid, token)
                    return self.reply(200, {**desk, **radar.desk_notices(store)})
                if path == desk_field_views.FIELD:
                    fid = query(['fid'])['fid']
                    return self.reply(200, desk_field_views.field(store, field_context_directory, fid))
                if path == desk_field_views.SUMMARY:
                    query([])
                    return self.reply(200, desk_field_views.summary(store, field_context_directory))
                if path == guided_scouting.API:
                    params = query(['fid'] if q else [])
                    return self.reply(200, guided_scouting.context(params.get('fid', guided_scouting.DEFAULT_FIELD), token))
                if path == guided_scouting.ADVICE:
                    params = query(['fid', 'version'] + [key for key in ('outcome', 'ground') if key in q])
                    return self.reply(200, guided_scouting.inspection_advice(
                        params['fid'], params['version'] or None, params.get('outcome') or None,
                        params.get('ground') or None,
                    ))
                if path == leaf_wetness_report.ROUTE:
                    body = leaf_wetness_report.page(field_context_directory, q)
                    return self.reply(200, body.encode('utf-8'), 'text/html; charset=utf-8')
                if path == wetness_pilot.ROUTE:
                    if 'morning' in q:
                        params = query(['morning'])
                        body = wetness_pilot.morning_page(field_context_directory, date.fromisoformat(params['morning']))
                    else:
                        body = wetness_pilot.page(q, token=token)
                    return self.reply(200, body.encode('utf-8'), 'text/html; charset=utf-8')
                if path in WORKSTATION_FILES:
                    query([])
                    filename, mime = WORKSTATION_FILES[path]
                    body = (ROOT / 'web/workstation' / filename).read_bytes()
                    if path == '/workstation/' and (GUIDED_BUILD / 'index.html').is_file():
                        marker = b'<meta name="agropulse-guided-scouting" content="available">'
                        body = body.replace(b'</head>', marker + b'</head>', 1)
                    return self.reply(200, body, mime)
                if path in WORKSTATION_API:
                    return self.reply(200, workstation_data(path, q, field_context_directory, store, token))
                if path in static:
                    if q and path == '/scouting/inspections':
                        fid = query(['field'])['field']
                        if not re.fullmatch(r'R(?:0[1-9]|1[0-9]|2[0-7])',fid) and fid not in siting.imported_boundaries(field_context_directory):
                            raise ValueError('Неизвестная площадь')
                    elif q and path in ('/','/scouting','/scouting/about'):
                        if query(['design'])['design'] not in ('pulse','atlas','hightech'):raise ValueError('Неизвестный дизайн')
                    else:query([])
                    f,mime=static[path];return self.reply(200,(ROOT/'web/scouting'/f).read_bytes(),mime)
                if path=='/api/scouting/state':
                    query([])
                    return self.reply(200, {**scouting_state(store, field_context_directory), 'token':token})
                if path=='/api/scouting/export':
                    query([]);return self.reply(200,scout.listing(store))
                if path=='/api/scouting/today':
                    from .scouting_review import today
                    query([]);return self.reply(200,today())
                if path=='/api/scouting/workspace':
                    return self.reply(200,workspace.comparison(**query(['period']+(['before','after'] if 'before' in q or 'after' in q else []))))
                if path=='/api/scouting/area':
                    return self.reply(200,workspace.area_detail(**query(['fid','period','before','after'])))
                if path=='/api/scouting/field-context':
                    return self.reply(200,field_context(field_context_directory,query(['fid'])['fid']))
                if path=='/api/scouting/field-context-index':
                    query([])
                    return self.reply(200, scouting_field_context.field_context_index(field_context_directory))
                if path=='/api/scouting/operation-image':
                    return self.reply(200,operation_image(field_context_directory,**query(['fid','event','scene'])),'image/png')
                if path=='/api/scouting/review':
                    from .scouting_review import review
                    return self.reply(200,review(**query(['fid','period','before','after','place_id'])))
                if path=='/api/scouting/detail':
                    return self.reply(200,scout.detail(**query(['fid','period']+(['before','after'] if 'before' in q or 'after' in q else []))))
                if path=='/api/scouting/map':
                    return self.reply(200,scout.map_png(**query(['fid','period','before','after','key','side'])),'image/png')
                if path=='/api/scouting/history':
                    return self.reply(200,scout.place_series(query(['place_id'])['place_id']))
                if path=='/api/scouting/location':
                    v=query(['fid','period','before','after','relative']);relative=json.loads(v.pop('relative'));d=workspace.area_detail(**v)
                    if not d['pair']:raise ValueError('Для места нет пригодной пары')
                    loc=scout.location(v['fid'],relative=relative,crop=d['pair']['crop'])
                    return self.reply(200,{'location':loc,'comparison':scout.window_comparison(loc['id'],v['before'],v['after'])})
                if path=='/api/scouting/risk':
                    return self.reply(200,risk.risk_view(store,**query(['date','source'])))
                if path in ('/api/scouting/records/template','/api/scouting/records/example'):
                    query([]);return self.reply(200,risk.records_template() if path.endswith('template') else risk.records_example(),'text/csv; charset=utf-8')
                if path=='/api/scouting/siting':
                    boundaries = siting.imported_boundaries(field_context_directory)
                    if not q:
                        return self.reply(200, siting.field_list(boundaries))
                    return self.reply(200,siting.siting(store,query(['fid'])['fid'],boundaries))
                if path=='/api/scouting/plans/export':
                    return self.reply(200,workspace.plan_export(store,query(['id'])['id']))
                match=re.fullmatch(r'/api/scouting/visits/([a-f0-9]{32})/photos/([a-f0-9]{64})',path)
                if match:
                    query([]);data,mime=scout.saved_photo(store,match[1],match[2]);return self.reply(200,data,mime)
                self.reply(404,{'error':'Раздел не найден'})
            except guided_scouting.StaleEvidence as error:self.reply(409,{'error':str(error)})
            except (ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Файлы архива недоступны. Данные не подменены.'})

        def do_POST(self):
            if not self.allowed(True):return
            with satellite.read_scope():
                self._post()

        def _post(self):
            try:
                url=urlparse(self.path);path=url.path
                actions={wetness_pilot.API:lambda store, body: wetness_pilot.weather_upload(body),
                         '/api/scouting/tasks':lambda store, body: scout.save_task(store, body, boundaries=siting.imported_boundaries(field_context_directory), directory=field_context_directory),
                         guided_scouting.INSPECTIONS: guided_scouting.save_inspection,
                         agronomist_desk.FEEDBACK: agronomist_desk.save_feedback,
                         desk_satellite.API: lambda store, body: refresh_sources(body),
                         desk_radar.API: radar.open_task,
                         desk_outings.API: lambda store, body: desk_outings.save_outing(store, field_context_directory, body),
                         '/api/scouting/visits':scout.save_visit,'/api/scouting/plans':workspace.save_plan,
                         '/api/scouting/marks':risk.save_mark}
                if path not in actions and path not in FARM_IMPORTS and path not in WORKSTATION_WRITES:
                    return self.reply(404,{'error':'Действие не найдено'})
                if url.query:raise ValueError('Параметры URL для сохранения не поддерживаются')
                limit=21_000_000 if path.endswith('/visits') else 3_000_000 if path.startswith(('/api/scouting/records','/api/scouting/sensor-series',wetness_pilot.API)) else 100_000
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=limit:raise ValueError('Превышен размер запроса')
                body=json.loads(self.rfile.read(length).decode('utf-8'))
                result = actions[path](store,body) if path in actions else field_action(path, field_context_directory, store, body)
                if path == desk_satellite.API:
                    sources = (result, result.get('radar', {}))
                    active = [source['state'] for source in sources if source.get('enabled')]
                    code = 202 if 'updating' in active else 503 if all(state == 'error' for state in active) else 200
                    return self.reply(code, result)
                self.reply(200,result)
            except (guided_scouting.StaleEvidence, agronomist_desk.StaleNotice, desk_outings.OutingConflict,
                    desk_radar.ComparisonChanged) as error:
                self.reply(409, {'error': str(error)})
            except (ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Не удалось сохранить. Проверьте доступ к папке журнала.'})

    class ScoutingServer(LocalHTTPServer):
        def server_close(self):
            satellite.close()
            radar_refresh.close()
            super().server_close()

    server=ScoutingServer(('127.0.0.1',port),Handler)
    server.daemon_threads=True
    server.scouting_store=store
    satellite.start_scheduler()
    radar_refresh.start_scheduler()
    return server


def main():
    parser=argparse.ArgumentParser(description='AgroPulse — самостоятельная архивная сборка')
    parser.add_argument('--port',type=int,default=8771)
    parser.add_argument('--directory',type=Path,default=ROOT/'data/commission-journal')
    parser.add_argument('--satellite-root', type=Path, help='Отдельная папка для обновлений Sentinel-2')
    parser.add_argument('--satellite-refresh-seconds', type=int, default=0,
                        help='Интервал автообновления Sentinel-1 и Sentinel-2, 0 отключает')
    parser.add_argument('--radar-root', type=Path, help='Отдельная папка пилота Sentinel-1 для R11')
    args=parser.parse_args()
    try:
        server = make_server(args.directory, args.port, satellite_root=args.satellite_root,
                             satellite_refresh_seconds=args.satellite_refresh_seconds, radar_root=args.radar_root)
    except ValueError as error:
        parser.error(str(error))
    with server:
        print(f'AgroPulse: http://127.0.0.1:{server.server_port}/scouting',flush=True)
        print(f'Рабочее место агронома: http://127.0.0.1:{server.server_port}/workstation/',flush=True)
        print(f'Журнал хозяйства: {args.directory.resolve()}',flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass


if __name__=='__main__':main()
