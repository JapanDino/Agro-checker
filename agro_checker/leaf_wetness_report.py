"""A read-only season replay. The same page can be saved for an offline presentation."""
import argparse
from datetime import date, timedelta
from html import escape
import json
from pathlib import Path

from . import archive_inspections, field_risk
from .leaf_wetness import MODEL, daily_estimates
from .microzone_pilot import _sector_hours
from .pipeline import ROOT
from .scouting_field_context import DEFAULT_DIRECTORY


ROUTE = '/workstation/leaf-wetness'
CSS = 'leaf-wetness.css'
REFERENCE_DAY = date(2024, 6, 3)


def fmt(day):
    return date.fromisoformat(day).strftime('%d.%m.%Y')


def number(value, places=0):
    if value is None:
        return '—'
    return f'{value:,.{places}f}'.replace(',', ' ').replace('.', ',')


def table(headers, rows):
    headings = ''.join(f'<th scope="col">{escape(title)}</th>' for title in headers)
    body = ''.join('<tr>' + ''.join(f'<td>{escape(str(cell))}</td>' for cell in row) + '</tr>' for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table></div>'


def metrics(model):
    test = model['test']
    def compare(title, data):
        return [title, number(data['f1'], 3), number(100 * data['precision'], 1) + ' %',
                number(100 * data['recall'], 1) + ' %', number(data['daily_mae_hours'], 2)]
    scores = table(['Оценка', 'F1', 'Точность сигнала', 'Полнота', 'Ошибка, ч/сутки'], [
        compare('Погодное правило', test['baseline']), compare('Логистическая регрессия', test['model'])])
    return (f'<section><h2>Проверка на независимых датчиках</h2>'
            f'<p>Цель — час, в котором датчик был мокрым не менее 30 минут. Логистическая регрессия обучена на '
            f'{number(model["train_hours"])} часах шести французских станций за 2015–2021 годы. '
            f'Две другие станции целиком оставлены для проверки за 2022–2025 годы. Обе оценки используют ERA5.</p>'
            f'{scores}<p class="muted">{number(test["hours"])} проверенных станционных часов, в том числе '
            f'{number(test["wet_hours"])} влажных. Ошибка — среднее абсолютное отклонение количества '
            f'влажных часов за {number(test["complete_days"])} полных станционных суток.</p>'
            '<p>У регрессии меньше ложных сигналов и больше пропущенных влажных часов. Для календаря осмотров '
            'в пилоте используется прежнее погодное правило.</p>'
            '<p class="muted">Источники · <a href="https://doi.org/10.57745/BQ0BWB">датчики INRAE AgroClim, v4.0</a>'
            ' · <a href="https://open-meteo.com/en/docs/historical-weather-api">архив ERA5 через Open-Meteo</a>. '
            'Сопоставимой серии датчика листа хозяйства пока нет.</p></section>')


def season_coverage(archive):
    # From the recorded start of stem elongation to the eve of the first harvest day.
    first, last = date(2024, 4, 2), date(2024, 6, 23)
    rules = field_risk.rules()
    lead = rules['inspect_window']['latent_days']
    end = next(r['inspect_after_days'] for r in rules['diseases'] if r['id'] == 'brown_rust')
    records = daily_estimates(archive, last, (last - first).days + end + 1)
    lookup = {date.fromisoformat(r['date']): r for r in records}
    covered = inside = 0
    for index in range((last - first).days + 1):
        day = first + timedelta(days=index)
        prior = [lookup[day - timedelta(days=lag)] for lag in range(lead, end + 1)]
        if all(r['baseline_hours'] is not None for r in prior):
            covered += 1
            inside += any(r['window'] and r['window'][0] <= day.isoformat() <= r['window'][1] for r in prior)
    return (f'С 2 апреля до начала уборки 24 июня погода позволила проверить {covered} из '
            f'{(last - first).days + 1} календарных дней. Открытое погодное окно приходилось '
            f'на {inside} из них. Один осмотр, попавший в окно, не даёт оценки точности по болезни.')


def season_evidence(directory, through, archive, offline):
    source = directory / 'field4-season-2024.json'
    if not source.is_file():
        return '<section><h2>История поля</h2><p>Локальная выгрузка работ по полю №4 не подключена.</p></section>'
    case = json.loads(source.read_bytes())
    events = case['events']
    known = [e for e in events if e['end'] <= through.isoformat() and e['revision'] <= through.isoformat()]
    sprays = [e for e in known if e['kind'] == 'Опрыскивание']
    latest = ''
    if sprays and through.year == case['season']:
        last_day = max(e['end'] for e in sprays)
        notes = ' '.join(e['detail'] for e in sprays if e['end'] == last_day)
        latest = f'<p><strong>Последнее видимое опрыскивание · {fmt(last_day)}</strong><br>{escape(notes)}</p>'
    events_table = table(['Дата работы', 'Работа', 'Что зафиксировано', 'Скриншот'], [
        (fmt(e['start']) if e['start'] == e['end'] else fmt(e['start']) + ' – ' + fmt(e['end']),
         e['kind'], e['detail'], e['screen']) for e in events])
    visits = [v for v in archive_inspections.load(directory) if v['fid'] == case['fid'] and
              v['observed_on'] == '2024-06-10' and v.get('finding') and v['finding']['disease'] == 'brown_rust']
    outcome = ('<p><strong>10 июня 2024 года.</strong> ' + escape(visits[0]['finding']['description']) +
               '. В графе фазы указана полная спелость. Число осмотренных растений в строке не указано.</p>'
               if visits else '<p>Строка исходного осмотра по бурой ржавчине не подключена.</p>')
    journal = ('<p><a href="/scouting/inspections?field=A04-1562">Открыть журнал осмотров участка</a></p>'
               if visits and not offline else '')
    return ('<section><h2>История поля №4 · сезон 2024</h2>'
            + latest + f'<p>К концу выбранной даты в журнале видно {len(known)} из {len(events)} записей в их доступной редакции. '
            'Учтены дата выполнения и дата добавления или изменения на скриншоте. Действие препаратов и '
            'отсутствие обработок в промежутках неизвестны.</p>'
            '<details><summary>Открыть исход осмотра и полную историю сезона</summary>'
            + outcome + journal + '<p>' + season_coverage(archive) + '</p><p>Урожайность на скриншоте уборки — 51,4 ц/га. В севообороте за 2024 год такое значение '
            'стоит у поля №4 площадью 156,2 га, сорт Баграт. В осмотре указано 156,17 га. У второго участка №4 '
            'площадь 74,82 га и урожайность 31 ц/га. На нём описан лисохвост, отдельной оценки ржавчины нет. '
            'Площадь сева в журнале — 160 га.</p>' + events_table +
            '<p class="muted">Письмо «4 поле» от 2 декабря 2026 года, семь скриншотов. В таблице приведены '
            'описания работ, состав смесей сокращён. Севооборот, лист «Севооборот», строки 40–41, колонки AN–AP. '
            'Осмотры за 2024 год, лист Scout, строки 2–3. Продолжительность защиты, точность выявления '
            'болезни и эффект обработки по этим данным определить нельзя.</p></details></section>')


def page(directory, params, *, offline=False):
    if params and (set(params) != {'date'} or len(params['date']) != 1):
        raise ValueError('Укажите одну дату расчёта')
    day = date.fromisoformat(params['date'][0]) if params else REFERENCE_DAY
    if not date(1941, 1, 1) <= day <= date(2100, 12, 31):
        raise ValueError('Дата вне диапазона архива')
    archive = _sector_hours(directory)
    weather = daily_estimates(archive, day)
    rows = [(fmt(r['date']), number(r['baseline_hours']), number(r['model_hours']),
             ' – '.join(fmt(x)[:5] for x in r['window']) if r['window'] else '—') for r in weather]
    tomorrow = day + timedelta(days=1)
    windows = [r for r in weather if r['window'] and r['window'][1] >= tomorrow.isoformat()]
    intervals = []
    for row in windows:
        start, end = map(date.fromisoformat, row['window'])
        start = max(tomorrow, start)
        if intervals and start <= intervals[-1][1] + timedelta(days=1):
            intervals[-1] = intervals[-1][0], max(intervals[-1][1], end)
        else:
            intervals.append((start, end))
    covered = sum(r['baseline_hours'] is not None for r in weather)
    if intervals:
        result = 'Погодное окно для осмотра ' + ', '.join(
            f'{start:%d.%m}–{end:%d.%m}' for start, end in intervals)
    elif covered < len(weather):
        result = 'Недостаточно погоды для полного расчёта'
    else:
        result = 'После выбранной даты открытых погодных окон нет'
    date_control = (f'<form action="{ROUTE}"><label>Расчёт на конец суток '
                    f'<input name="date" type="date" value="{day.isoformat()}" required></label>'
                    '<button>Пересчитать</button></form>') if not offline else f'<p>Расчёт на конец {day:%d.%m.%Y}.</p>'
    forecast = table(['Дата, МСК', 'Правило, ч', 'Модель, ч', 'Окно осмотра'], rows)
    css = ('<style>' + (ROOT / 'web/workstation' / CSS).read_text(encoding='utf-8') + '</style>'
           if offline else f'<link rel="stylesheet" href="/workstation/{CSS}">')
    navigation = ('AgroPulse' if offline else '<a href="/workstation/">← Рабочее место агронома</a> · '
                  '<a href="/workstation/wet-hours">ML по архиву погоды и своей метеостанции</a>')
    return (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" '
            f'content="width=device-width,initial-scale=1"><title>Влажные часы · AgroPulse</title>{css}</head>'
            f'<body><main><header>{navigation}</header><h1>Влажные часы и окно осмотра</h1>'
            '<p>Архивный расчёт для озимой пшеницы по погоде сектора хозяйства. '
            'Он помогает выбрать дни, когда стоит проверить восприимчивую культуру в поле.</p>'
            f'{date_control}<section class="decision"><h2>{result}</h2>'
            f'<p>Погодой покрыто {covered} из {len(weather)} суток. Правило бурой ржавчины отмечает дни '
            'с шестью и более влажными часами при средней температуре этих часов 15–25 °C. Для них '
            'черновой протокол команды открывает окно через 7–10 суток. Перед выездом агроном сверяет '
            'фазу и обработки конкретного участка.</p></section>'
            f'<section><h2>На чём основан расчёт</h2>{forecast}<p class="muted">Ячейка ERA5 45° с. ш., 38° в. д. '
            'Правило считает влажным час с относительной влажностью ≥90 % или осадками ≥0,2 мм. '
            'Обе колонки — реконструкция завершившихся часов. Прочерк в колонке часов означает пропуск данных.</p></section>'
            + season_evidence(directory, day, archive, offline) + metrics(json.loads(MODEL.read_bytes())) + '</main></body></html>')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', default=REFERENCE_DAY.isoformat())
    parser.add_argument('--export', required=True, type=Path)
    args = parser.parse_args()
    args.export.parent.mkdir(parents=True, exist_ok=True)
    args.export.write_text(page(DEFAULT_DIRECTORY, {'date': [args.date]}, offline=True), encoding='utf-8')
