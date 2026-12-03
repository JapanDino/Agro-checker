"""Local, read-only wet-hour estimates for a farm weather archive or an uploaded weather station file."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
from html import escape
from io import StringIO
import json
from math import isfinite

import numpy as np

from . import night_wetness, wetness_model as wm

ROUTE = '/workstation/wet-hours'
API = '/api/workstation/wet-hours'
CORE = ('temperature_2m', 'relative_humidity_2m', 'precipitation')
EXTRA = ('shortwave_radiation', 'wind_speed_10m')
SOIL = ('soil_temperature_0_to_7cm', 'soil_moisture_0_to_7cm')
FARM = wm.ROOT / 'data/farm-research/field4-seamless-2024.json'
FARM_GRID = wm.ROOT / 'data/farm-research/field4-era5-2024.json'
SAMPLE = wm.ROOT / 'web/workstation/wetness-example.csv'
FARM_FIRST, FARM_LAST = date(2024, 4, 1), date(2024, 6, 24)


def daily(hourly):
    days = defaultdict(list)
    for row in hourly:
        days[row['day']].append(row)
    return [{'date': day, 'wet': sum(r['wet'] is True for r in rows),
             'hours': sum(r['wet'] is not None for r in rows)}
            for day, rows in sorted(days.items())]


def results(times, scores, modes, *, utc_offset=0):
    rows = []
    for t, score, mode in zip(times, scores, modes, strict=True):
        stamp = datetime.fromtimestamp(int(t.astype('datetime64[s]').astype('int64')), timezone.utc)
        # Measurements describe the hour ending at this timestamp.
        day = (stamp + timedelta(hours=utc_offset, seconds=-1)).date().isoformat()
        known = bool(np.isfinite(score))
        rows.append({'end_utc': stamp.isoformat(), 'day': day,
                     'wet': bool(score >= wm.load_model(mode)['threshold']) if known else None,
                     'score': round(float(score), 5) if known else None, 'mode': mode if known else None})
    return {'days': daily(rows), 'hours': rows, 'sources': dict(Counter(r['mode'] for r in rows if r['mode']))}


def weather_upload(payload):
    if not isinstance(payload, dict):
        raise ValueError('Ожидается CSV и координаты метеостанции.')
    text = payload.get('csv')
    source = payload.get('source', 'station')
    if source not in ('station', 'grid', 'seamless'):
        raise ValueError('Укажите источник почасовой погоды.')
    timezone_name = payload.get('timezone', 'UTC')
    night_wetness.local_zone(timezone_name)
    lat, lon = payload.get('latitude'), payload.get('longitude')
    if (type(lat) not in (float, int) or type(lon) not in (float, int) or
            not (-90 <= lat <= 90 and -180 <= lon <= 180)):
        raise ValueError('Укажите широту и долготу метеостанции.')
    if not isinstance(text, str) or not text.strip() or len(text) > 2_000_000:
        raise ValueError('Нужен непустой CSV в кодировке UTF-8 размером до 2 МБ.')
    text = text.strip().lstrip('\ufeff')
    delimiter = ';' if ';' in text.splitlines()[0] else ','
    try:
        reader = csv.DictReader(StringIO(text), delimiter=delimiter, strict=True)
        names = reader.fieldnames or []
        records = list(reader)
    except csv.Error as error:
        raise ValueError('Не удалось разобрать CSV. Проверьте разделитель и кавычки.') from error
    if not {'time', *CORE}.issubset(names) or len(names) != len(set(names)):
        raise ValueError('Обязательные заголовки CSV: time, temperature_2m, relative_humidity_2m, precipitation.')
    extended = source == 'station' and all(key in names for key in EXTRA)
    keys = CORE + EXTRA if extended else CORE
    if source == 'seamless':
        keys = CORE + EXTRA + SOIL
        if not set(keys).issubset(names):
            raise ValueError('Для ERA5-Seamless нужны также поля радиации, ветра, температуры и влажности почвы.')
    data = {}
    measured = {}
    for n, row in enumerate(records, 2):
        try:
            if None in row:
                raise ValueError
            t = datetime.fromisoformat(row['time'].replace('Z', '+00:00'))
            if t.tzinfo is None:
                raise ValueError
            t = t.astimezone(timezone.utc)
            if t.minute or t.second or t.microsecond or not 1900 <= t.year <= 2100 or t in data:
                raise ValueError
            vals = []
            bounds = [(-70, 60), (0, 100), (0, 500), (0, 1550), (0, 100), (-70, 80), (0, 1)]
            for key, (low, high) in zip(keys, bounds):
                raw = (row[key] or '').strip()
                if not raw:
                    vals.append(np.nan)
                    continue
                value = float(raw.replace(',', '.') if delimiter == ';' else raw)
                if not isfinite(value) or not low <= value <= high:
                    raise ValueError
                vals.append(value)
            data[t] = vals
            minutes = (row.get('leaf_wet_minutes') or '').strip()
            if minutes:
                value = float(minutes.replace(',', '.') if delimiter == ';' else minutes)
                if not isfinite(value) or not 0 <= value <= 60:
                    raise ValueError
                measured[t] = value
        except (ValueError, AttributeError, OverflowError):
            raise ValueError(f'Строка {n}: проверьте дату с часовым поясом, уникальность часа, единицы и диапазоны значений.') from None
    if not data:
        raise ValueError('В файле нет измерений.')
    first, last = min(data), max(data)
    count = (last - first) // timedelta(hours=1) + 1
    if count > 17568:
        raise ValueError('За раз можно рассчитать до двух лет почасовых данных.')
    times = np.datetime64(first.replace(tzinfo=None), 's') + np.arange(count) * np.timedelta64(1, 'h')
    weather = np.full((len(keys), count), np.nan)
    for stamp, obs in data.items():
        weather[:, (stamp - first) // timedelta(hours=1)] = obs
    scores = wm.predict(wm.load_model(source), times, *weather[:3], lat, lon,
                        weather[3:] if source == 'seamless' else None)
    modes = np.full(count, source, dtype=object)
    if extended:
        other = wm.predict(wm.load_model('station_extended'), times, *weather[:3], lat, lon, weather[3:])
        available = np.isfinite(other)
        scores[available] = other[available]
        modes[available] = 'station_extended'
    output = results(times, scores, modes)
    for i, row in enumerate(output['hours']):
        row['leaf_wet_minutes'] = measured.get(first + timedelta(hours=i))
    output['nights'] = night_wetness.summarize(
        ({**row, 'score':float(s) if np.isfinite(s) else None} for row, s in zip(output['hours'], scores, strict=True)),
        timezone_name)
    paired = [n for n in output['nights'] if n['sensor_hours'] is not None and n['estimated_hours'] is not None]
    output['sensor_check'] = {'nights': len(paired),
        'mae_hours': round(sum(abs(n['sensor_hours']-n['estimated_hours']) for n in paired)/len(paired), 2) if paired else None}
    return output


def farm_days(day, mode):
    if not FARM_FIRST <= day <= FARM_LAST:
        raise ValueError('Для поля №4 доступны даты с 1 апреля по 24 июня 2024 года.')
    raw = json.loads((FARM if mode == 'seamless' else FARM_GRID).read_bytes())
    h = raw['hourly']
    times = np.asarray(h['time'], dtype='datetime64[s]')
    # Moscow midnight at the end of the selected date, converted to UTC.
    end = np.datetime64(day + timedelta(days=1), 's') - np.timedelta64(3, 'h')
    within = (times <= end) & (times > end - np.timedelta64(17, 'D'))
    keys = CORE + EXTRA + SOIL if mode == 'seamless' else CORE
    cols = [np.asarray(h[k], dtype=float)[within] for k in keys]
    times = times[within]
    scores = wm.predict(wm.load_model(mode), times, *cols[:3], 45.05, 37.96, cols[3:] or None)
    show = times > end - np.timedelta64(10, 'D')
    count = int(show.sum())
    return results(times[show], scores[show], [mode] * count, utc_offset=3)['days']


def _stylesheet(offline):
    if offline:
        return '<style>' + (wm.ROOT/'web/workstation/leaf-wetness.css').read_text(encoding='utf-8') + '</style>'
    return '<link rel="stylesheet" href="/workstation/leaf-wetness.css">'


def morning_page(directory, day, *, offline=False):
    from .microzone_pilot import _sector_hours
    if not date(1941, 1, 1) <= day <= date(2100, 1, 1):
        raise ValueError('Дата вне диапазона расчёта.')
    summary = night_wetness.sector_morning(day, _sector_hours(directory, include_partial=True), detail=True)
    quality = json.loads((wm.MODEL_DIR/'night-test.json').read_bytes())['grid']
    def num(v):
        return '—' if v is None else format(v, '.1f').replace('.', ',')
    low_high = summary['range_hours']
    if low_high:
        headline = f'{num(summary["estimated_hours"])} ч увлажнения'
        detail = f'Исторический диапазон ошибки даёт оценку от {num(low_high[0])} до {num(low_high[1])} ч.'
    else:
        headline = 'Недостаточно погоды для оценки всей ночи'
        detail = 'Для полной оценки нужны все 12 часов.'
    rows = ''.join('<tr>' + ''.join(f'<td>{v}</td>' for v in
        (r['end_local'][11:16], num(r['temperature']), num(r['humidity']), num(r['rain']),
         '—' if r['estimated_minutes'] is None else r['estimated_minutes'])) + '</tr>' for r in summary['hours'])
    nav = 'AgroPulse' if offline else '<a href="/workstation/">← Рабочее место агронома</a>'
    link = ('<a href="AgroPulse-wet-hours.html">Качество модели и архивное сравнение выездов</a>'
            if offline else f'<a href="{ROUTE}">Сверить со своей станцией и датчиком листа</a>')
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Ночной отчёт · AgroPulse</title>{_stylesheet(offline)}</head><body>
    <main><header>{nav}</header><h1>Увлажнение за ночь</h1>
    <p>С {(day-timedelta(days=1)):%d.%m.%Y} 19:00 до {day:%d.%m.%Y} 07:00 МСК · ERA5, сектор хозяйства.</p>
    <section class="decision"><h2>{headline}</h2><p>{detail} Погода за {summary['available_hours']} из 12 часов.</p>
    <p>Эталон для проверки дали датчики 17 станций Франции. Средняя ошибка за ночь снизилась
    с {num(quality['count_mae_h'])} до {num(quality['mae_h'])} ч. Улучшение было на {quality['gain_vs_count']['stations_improved']} станциях.
    Исторический диапазон охватил {num(100*quality['range_coverage'])}% полных тестовых ночей.</p>
    <p>Для самой ночи в хозяйстве доступны данные погоды. Местную ошибку можно проверить по показаниям датчика листа.</p></section>
    <section><h2>Почасовое основание</h2><div class="table-wrap"><table><thead><tr><th>Конец часа, МСК</th>
    <th>°C</th><th>Влажность воздуха, %</th><th>Осадки, мм</th><th>Увлажнение по ML, мин</th>
    </tr></thead><tbody>{rows}</tbody></table></div></section>
    <p>{link}</p></main></body></html>'''


def page(params, *, token='', offline=False):
    if params and (set(params) != {'date'} or len(params['date']) != 1):
        raise ValueError('Укажите одну дату расчёта.')
    day = date.fromisoformat(params['date'][0]) if params else date(2024, 6, 3)
    grid_days = farm_days(day, 'grid')
    fine_days = farm_days(day, 'seamless')
    report = json.loads((wm.MODEL_DIR/'test.json').read_bytes())
    night_report = json.loads((wm.MODEL_DIR/'night-test.json').read_bytes())
    scouting = json.loads((wm.MODEL_DIR/'scouting.json').read_bytes())
    bavaria = scouting['bavaria']['ml']
    austria = scouting['austria']['ml']
    orders = bavaria['all_calendar_orders']
    labels = [('station', 'Местная метеостанция'), ('station_extended', 'Метеостанция с радиацией и ветром'),
              ('grid', 'Архив ERA5'), ('seamless', 'Архив ERA5-Seamless')]
    def number(x, places=3):
        return f'{x:.{places}f}'.replace('.', ',')
    statrows = ''.join(
        f'<tr><td>{label}</td><td>{number(report[mode]["model"]["f1"])}</td>'
        f'<td>{number(report[mode]["rule"]["f1"])}</td>'
        f'<td>{number(report[mode]["model"]["precision"]*100,1)}%</td>'
        f'<td>{number(report[mode]["model"]["recall"]*100,1)}%</td>'
        f'<td>{number(night_report[mode]["mae_h"],2)} ч</td>'
        f'<td>{report[mode]["model"]["hours"]}</td></tr>' for mode, label in labels)
    dayrows = ''.join(f'<tr><td>{g["date"]}</td><td>{g["wet"]} / {g["hours"]}</td>'
                      f'<td>{s["wet"]} / {s["hours"]}</td></tr>' for g, s in zip(grid_days, fine_days, strict=True))
    station = '' if offline else f'''
    <section><h2>Рассчитать по своей погоде</h2>
    <p>Загрузите почасовые температуру (°C), относительную влажность (%) и осадки (мм).
    Если есть солнечная радиация (Вт/м²) и ветер (м/с), сервис применит расширенную модель в часах, где есть оба измерения.
    Время в CSV указывает конец часа и содержит часовой пояс. Пустые измерения сохраняются как пропуски.</p>
    <form id="station" data-token="{escape(token, quote=True)}">
    <label>Источник <select id="source"><option value="station">Метеостанция</option>
    <option value="grid">ERA5</option><option value="seamless">ERA5-Seamless</option></select></label>
    <label>Файл CSV <input id="csv" type="file" accept=".csv,text/csv"></label>
    <label>Широта <input id="lat" type="number" min="-90" max="90" step="any" required></label>
    <label>Долгота <input id="lon" type="number" min="-180" max="180" step="any" required></label>
    <label>Часовой пояс ночного отчёта <input id="zone" value="Europe/Moscow" list="zones" required></label>
    <datalist id="zones"><option value="Europe/Moscow"><option value="Europe/Paris"><option value="UTC"></datalist>
    <button>Рассчитать</button><button type="button" id="example">Проверить на примере INRAE</button></form>
    <details><summary>Столбцы CSV и единицы</summary><p><code>time</code> содержит время с часовым поясом,
    <code>temperature_2m</code> — °C, <code>relative_humidity_2m</code> — %, <code>precipitation</code> — мм за час.
    Для расширенного варианта укажите <code>shortwave_radiation</code> в Вт/м² и <code>wind_speed_10m</code> в м/с.
    ERA5-Seamless также требует <code>soil_temperature_0_to_7cm</code> в °C и
    <code>soil_moisture_0_to_7cm</code> в м³/м³. Для сверки добавьте <code>leaf_wet_minutes</code> —
    от 0 до 60 измеренных минут за этот час. Пустая ячейка означает пропуск измерения.</p></details>
    <p><a href="/workstation/wetness-example.csv" download>Скачать пример CSV с показаниями датчика</a> · AgroClim INRAE,
    Грюиссан, 25 мая – 3 июня 2020 года, Licence Ouverte 2.0. Пример из обучающего периода.</p>
    <p role="status" id="feedback"></p><div id="night-result" class="table-wrap"></div><div id="result" class="table-wrap"></div>
    <button type="button" id="download-nights" hidden>Скачать ночной отчёт</button>
    <button type="button" id="download" hidden>Скачать почасовой расчёт</button></section>'''
    select = (f'<form><label>Расчёт на конец суток <input type="date" name="date" min="{FARM_FIRST}" '
              f'max="{FARM_LAST}" value="{day}" required></label><button>Пересчитать</button></form>'
              if not offline else f'<p>Расчёт на конец {day:%d.%m.%Y}.</p>')
    css = _stylesheet(offline)
    script = '' if offline else '<script defer src="/workstation/wet-hours.js"></script>'
    nav = 'AgroPulse' if offline else '<a href="/workstation/">← Рабочее место агронома</a>'
    return f'''<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Влажность листа · AgroPulse</title>
    {css}{script}</head><body><main><header>{nav}</header><h1>Влажность листа</h1>
    <p>Модель оценивает, в какие завершившиеся часы датчик листа показал бы увлажнение не менее 30 минут.</p>
    {station}<section><h2>Поле №4 · погода сектора, 2024</h2>{select}
    <p>Время московское. В таблице указано число влажных часов из числа часов с погодой.
    Модель ERA5 использует температуру, влажность воздуха и осадки. Версия ERA5-Seamless также учитывает
    ветер, солнечную радиацию и верхний слой почвы.</p>
    <table><thead><tr><th>Дата</th><th>По ERA5</th><th>По ERA5-Seamless</th></tr></thead><tbody>{dayrows}</tbody></table></section>
    <section><h2>Проверка на новых станциях</h2><p>Франция, 2023–2025 годы. F1 объединяет точность и полноту обнаружения влажных часов.
    Ночную ошибку считаем по сумме минут увлажнения, измеренных датчиком с 19:00 до 07:00 местного времени.</p>
    <div class="table-wrap"><table><thead><tr><th>Источник погоды</th><th>F1 модели</th><th>F1 правила</th><th>Точность ML</th><th>Полнота ML</th><th>Средняя абсолютная ошибка за ночь</th><th>Часы теста F1</th></tr></thead>
    <tbody>{statrows}</tbody></table></div><p>Датчики французских станций дают эталон увлажнения.
    Оценка эффективности выездов и подтверждение болезни требуют результатов полевых осмотров.</p>
    <p><a href="https://doi.org/10.57745/BQ0BWB">AgroClim INRAE v4.0</a> ·
    <a href="https://open-meteo.com/en/docs/historical-weather-api">Архив погоды Open-Meteo / ECMWF</a></p></section>
    <section><h2>Сколько участков с бурой ржавчиной нашли при одинаковом числе выездов</h2>
    <p>В архивном сравнении очередь осмотров использовала почасовой сигнал CatBoost по ERA5.
    Участок с подтверждённой ржавчиной засчитывали один раз за сезон.</p>
    <div class="table-wrap"><table><thead><tr><th>Архив</th><th>Выездов у каждой стратегии</th>
    <th>Нашёл календарь</th><th>Нашёл сигнал</th></tr></thead><tbody>
    <tr><td>Бавария, 2026</td><td>{bavaria['visits_each']}</td><td>{bavaria['calendar_found']}</td><td>{bavaria['signal_found']}</td></tr>
    <tr><td>Австрия, 2021–2026</td><td>{austria['visits']}</td><td>{austria['calendar_found']}</td><td>{austria['signal_found']}</td></tr>
    </tbody></table></div><p>В Баварии обследовали {scouting['bavaria']['sites']} участков {scouting['bavaria']['weeks']} недель подряд.
    Из {orders['orders']} вариантов исходного порядка сигнал нашёл больше участков в {orders['signal_ahead']},
    в остальных {orders['tie']} результат совпал. Пользу для хозяйства предстоит проверить по его собственным осмотрам.</p></section>
    </main></body></html>'''
