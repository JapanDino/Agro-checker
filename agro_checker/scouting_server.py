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


def make_server(directory, port=8771, field_context_directory=DEFAULT_DIRECTORY):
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
                   ('terrain.png','image/png'),('clay.png','image/png'),('ph.png','image/png')]+[('fonts/'+f,'font/woff2') for f in ['manrope-cyrillic-wght-normal.woff2', 'manrope-latin-wght-normal.woff2']]+[('fonts/'+f,'text/plain') for f in ['manrope-OFL.txt']]:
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
            try:
                url=urlparse(self.path);path=url.path
                q=parse_qs(url.query,keep_blank_values=True,max_num_fields=6)
                def query(keys):
                    if set(q)!=set(keys) or any(len(v)!=1 or len(v[0])>120 for v in q.values()):raise ValueError('Некорректный запрос')
                    return {k:v[0] for k,v in q.items()}
                if path=='/workstation':
                    query([]);self.send_response(308);self.send_header('Location','/workstation/');self.send_header('Content-Length','0')
                    self.send_header('Cache-Control','no-store');self.end_headers();return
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
                    query([]);f,mime=WORKSTATION_FILES[path];return self.reply(200,(ROOT/'web/workstation'/f).read_bytes(),mime)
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
            except (ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Файлы архива недоступны. Данные не подменены.'})

        def do_POST(self):
            if not self.allowed(True):return
            try:
                url=urlparse(self.path);path=url.path
                actions={wetness_pilot.API:lambda store, body: wetness_pilot.weather_upload(body),
                         '/api/scouting/tasks':lambda store, body: scout.save_task(store, body, boundaries=siting.imported_boundaries(field_context_directory), directory=field_context_directory),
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
                self.reply(200,result)
            except (ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
            except OSError:self.reply(503,{'error':'Не удалось сохранить. Проверьте доступ к папке журнала.'})

    server=LocalHTTPServer(('127.0.0.1',port),Handler)
    server.daemon_threads=True
    server.scouting_store=store
    return server


def main():
    parser=argparse.ArgumentParser(description='AgroPulse — самостоятельная архивная сборка')
    parser.add_argument('--port',type=int,default=8771)
    parser.add_argument('--directory',type=Path,default=ROOT/'data/commission-journal')
    args=parser.parse_args()
    with make_server(args.directory,args.port) as server:
        print(f'AgroPulse: http://127.0.0.1:{server.server_port}/scouting',flush=True)
        print(f'Рабочее место агронома: http://127.0.0.1:{server.server_port}/workstation/',flush=True)
        print(f'Журнал хозяйства: {args.directory.resolve()}',flush=True)
        try:server.serve_forever()
        except KeyboardInterrupt:pass


if __name__=='__main__':main()
