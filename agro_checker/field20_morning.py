"""Field 20, harvest 2027. Only measurements at a mapped node can generate a route."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from shapely.geometry import Point, shape

from . import field_risk as risk
from . import sensor_siting
from .field_store import digest
from .sector_refresh import read

SEASON = 2027
FIRST = date(2026, 9, 1)
LAST = date(2027, 8, 31)
FID = risk.FIELD20_ID


def _records_before(store, kind, cutoff):
    if store is None:
        return []
    return [r['payload'] for r in store.records(kind, risk.STREAM)
            if datetime.fromisoformat(r['recorded_at_utc']) <= cutoff]


def _farm_inputs(store, cutoff, end):
    field, phases, treatments = None, {}, {}
    for payload in _records_before(store, risk.RECORDS, cutoff):
        for f in payload['fields']:
            if f['id'] != FID or not FIRST.isoformat() <= f['sowing_date'] <= end.isoformat():
                continue
            if field and (f['crop'], f['sowing_date']) != (field['crop'], field['sowing_date']):
                phases.clear()
            field = f.copy()
            phases.update({p['date']: p for p in f['phases'] if p['date'] <= end.isoformat()})
        for t in payload['treatments']:
            if t['id'] == FID and FIRST.isoformat() <= t['date'] <= end.isoformat():
                treatments[t['date'], t['product'].casefold() or t['kind']] = t
    if field:
        field['phases'] = [phases[d] for d in sorted(phases)]
    return field, [treatments[k] for k in sorted(treatments)]


def _nodes(store, cutoff, feature, earliest, end):
    """Deduplicate overlapping CSVs at the same location, retaining latest corrections."""
    polygon = shape(feature['geometry'])
    nodes = defaultdict(dict)
    schedules = risk.node_schedules(store, cutoff)
    for payload in _records_before(store, risk.SERIES, cutoff):
        if payload['fid'] != FID:
            continue
        lat, lon = payload.get('latitude'), payload.get('longitude')
        if lat is None or lon is None or not polygon.covers(Point(lon, lat)):
            continue
        name = payload['node_name']
        key = (name, lat, lon)
        moves = schedules.get(name, ())
        if risk.matches_node_location(risk.active_node_location(moves, end), FID, lat, lon):
            nodes.setdefault(key, {})
        for row in payload['rows']:
            observed = datetime.fromisoformat(row[0])
            day = observed.astimezone(risk.MSK).date()
            if earliest <= day <= end and observed <= cutoff and risk.matches_node_location(
                risk.active_node_location(moves, day), FID, lat, lon
            ):
                nodes[key][row[0]] = row
    return nodes


def _dates(first, last):
    return f'{first:%d.%m.%Y} – {last:%d.%m.%Y}'


def _leaf_wet_days(window, days):
    result = []
    for day in window:
        hours = days.get(day, ())
        wet_temperatures = [temperature for _, temperature, wet, _ in hours if wet]
        mean_temperature = sum(wet_temperatures) / len(wet_temperatures) if wet_temperatures else None
        result.append({'date': day.isoformat(), 'observed_hours': len(hours),
                       'wet_hours': len(wet_temperatures) if hours else None,
                       'wet_temperature_c': mean_temperature})
    return result


def _assess_zone(key, samples, window, field, treatments, rules, common, protection_gap, *, fid=FID, hourly=None,
                 include_diseases=False):
    name, lat, lon = key
    end = window[-1]
    days = risk.sensor_hours(samples.values())
    minimum = rules['wet_hour']['sensor_min_hours_per_day']
    sensors = {(fid, d): (name, rows) for d, rows in days.items() if len(rows) >= minimum}
    background = hourly if hourly is not None else {}
    missing = list(common)
    incomplete = [f'{d:%d.%m} ({len(days.get(d, []))} ч)' for d in window
                  if (fid, d) not in sensors and d not in background]
    if incomplete:
        source = 'Секторная погода ERA5' if hourly is not None else f'Почасовые замеры узла: требуется от {minimum} ч за сутки'
        missing.append(f'{source}. Неполные дни: {", ".join(incomplete)}.')
    zone = {'id': digest([fid, name, lat, lon])[:24], 'name': name, 'latitude': lat, 'longitude': lon,
            'status': 'no_data', 'missing': missing, 'reasons': [], 'inspect_from': None, 'inspect_by': None,
            'evidence': digest({d.isoformat(): rows for d, rows in days.items()}),
            'leaf_wet_days': _leaf_wet_days(window, days),
            'hourly_days': len(window) - len(incomplete)}
    if missing:
        if protection_gap:
            missing.append(protection_gap)
        return zone

    # Determine whether protection evidence affects a weather episode before claiming risk or normality.
    potential = risk.evaluate(field, end, [], [], [], sensors, hourly=background)
    events = {date.fromisoformat(event['date']) for dz in potential['diseases']
              for event in dz['events'] if event['susceptible']}
    relevant = [t for t in treatments if any(0 <= (e-date.fromisoformat(t['date'])).days
                                              < rules['protection']['days'] for e in events)]
    if events and protection_gap:
        missing.append(protection_gap)
    # Rainfall can be needed on days with less than 20 measurements. Count the 24 actual hours.
    all_hours = {(fid, d): (name, rows) for d, rows in days.items()}
    for applied in sorted({date.fromisoformat(t['date']) for t in relevant}):
        if not risk._rain_after(fid, applied, all_hours, background)[1]:
            source = 'ERA5' if hourly is not None else 'узла'
            missing.append(f'Осадки {source} за 24 часа после обработки {applied:%d.%m.%Y} '
                           '(с 12:00 МСК) для проверки смыва фунгицида.')
    if missing:
        return zone
    result = risk.evaluate(field, end, treatments, [], [], all_hours, hourly=background) if treatments else potential
    reasons = result['reasons']
    if protection_gap:  # No susceptible event; the absence of a treatment record is not evidence of no application.
        reasons = reasons[:-1] + [f'Фаза культуры — {result["phase"]}.']
    zone.update(status=result['status'], reasons=reasons, inspect_from=result['inspect_from'],
                inspect_by=result['inspect_by'])
    if include_diseases:
        zone['diseases'] = [{key: item[key] for key in ('id', 'status', 'inspect_from', 'inspect_by')}
                            for item in result['diseases']]
    return zone


def farm_context(directory):
    rotation_path = directory/'crop-rotation.json'
    rotation = read(rotation_path) if rotation_path.is_file() else {}
    parcels = [p for p in rotation.get(str(SEASON), []) if p['field'] == '20']
    parcel = parcels[0] if len(parcels) == 1 else {}
    return parcel, risk.field20_boundary(sensor_siting.imported_boundaries(directory))


def morning(directory, store, day=None, now=None, *, training_context=None):
    now = (now or datetime.now(risk.MSK)).astimezone(risk.MSK)
    if isinstance(day, str):
        day = risk._date(day, 'Дата карточки')
    day = day or min(max(now.date(), FIRST), LAST)
    if not FIRST <= day <= LAST:
        raise ValueError('Дата вне сезона поля №20 (01.09.2026 – 31.08.2027)')
    cutoff = (datetime.combine(day, time(6, 30), risk.MSK) if day < now.date() else now)
    rules = risk.rules()
    window = [day-timedelta(days=n) for n in range(rules['lookback_days'], 0, -1)]
    first, end = window[0], window[-1]
    protection_start = first-timedelta(days=rules['protection']['days']-1)
    missing = []
    parcel, feature = training_context if training_context is not None else farm_context(directory)
    if not feature or (parcel and parcel['area_ha'] != feature['properties']['area_ha']):
        feature = None
        missing.append('Нужен отдельный контур поля №20 площадью 86,2 га на карте хозяйства.')
    if not parcel:
        missing.append('Нужна запись поля №20 в севообороте сезона 2027 с площадью и культурой.')
    if day > now.date():
        missing.append(f'Дата ещё не наступила. Расчёт возможен утром {day:%d.%m.%Y}.')

    field, farm_treatments = _farm_inputs(store, cutoff, min(end, cutoff.date()))
    crop = (parcel.get('crop') or '').strip().casefold()
    if not field:
        missing.append('Нужны фактическая культура и дата сева сезона 2027 в учёте поля №20.')
    elif field['crop'] != crop:
        missing.append('Сверьте культуру поля в севообороте и в загруженном учёте.')
    elif crop not in rules['crops']:
        missing.append(f'Для культуры «{crop}» в сезоне 2027 нет настроенных правил осмотра.')
    phase_start = risk._phase_on(field, first) if field else None
    latest_phase = risk._phase_on(field, end) if field else None
    if not phase_start:
        missing.append(f'Укажите фазу культуры с датой наблюдения на {first:%d.%m.%Y} или раньше.')
    if not latest_phase or latest_phase['date'] < first.isoformat():
        missing.append(f'Нужна запись фактической фазы культуры за {_dates(first, end)}.')

    treatments = [t for t in farm_treatments if t['kind'] in rules['protection']['kinds']
                  and t['date'] >= protection_start.isoformat()]
    no_fungicide = any(t['kind'] == risk.NO_FUNGICIDE and t['date'] == end.isoformat() for t in farm_treatments)
    protection_gap = None
    if not treatments and not no_fungicide:
        protection_gap = (f'Нужны даты фунгицидных обработок за {_dates(protection_start, end)} '
                          f'или запись «без фунгицида» на {end:%d.%m.%Y}.')
    # The rule uses completed days. A treatment on the last such day may also need today's rain.
    rain_through = day if any(t['date'] == end.isoformat() for t in treatments) else end
    nodes = _nodes(store, cutoff, feature, protection_start, rain_through) if feature else {}
    zones = [_assess_zone(key, samples, window, field, treatments, rules, missing, protection_gap)
             for key, samples in nodes.items()]
    zones.sort(key=lambda z: (risk.STATUS_ORDER.index(z['status']), z['inspect_by'] or '9999',
                              z['name'], z['id']))
    if not nodes:
        missing.append('Нужны название и координаты установленного измерительного узла внутри контура поля №20.')
        missing.append(f'Нужен ряд узла за {_dates(first, end)}: влажность листа, температура, '
                       f'влажность воздуха и осадки, от {rules["wet_hour"]["sensor_min_hours_per_day"]} ч за сутки.')
    if protection_gap and (not zones or any(protection_gap in z['missing'] for z in zones)):
        missing.append(protection_gap)
    # Report the blocking reason once when shared by all points.
    if zones:
        missing.extend(reason for reason in zones[0]['missing'] if reason not in missing
                       and all(reason in z['missing'] for z in zones))
    status = 'no_data'
    if zones and zones[0]['status'] in ('risk', 'check'):
        status = zones[0]['status']
    elif zones and all(z['status'] == 'normal' for z in zones):
        status = 'normal'
    reference = None
    if feature:
        point = shape(feature['geometry']).representative_point()
        reference = {'id': 'field-reference', 'name': 'Ориентир внутри контура поля №20',
                     'latitude': point.y, 'longitude': point.x}
    return {**({'training': True} if training_context is not None else {}),
            'season': SEASON, 'field': '20', 'field_id': FID if feature else None, 'crop': parcel.get('crop'),
            'variety': parcel.get('variety'), 'area_ha': parcel.get('area_ha'), 'date': day.isoformat(),
            'min_date': FIRST.isoformat(), 'max_date': LAST.isoformat(), 'as_of': cutoff.isoformat(),
            'window_start': first.isoformat(), 'window_end': end.isoformat(), 'status': status,
            'rules_version': rules['version'], 'missing': missing, 'zones': zones, 'manual_point': reference,
            'boundary': sensor_siting.map_boundary(feature) if feature else None,
            'records_evidence': digest([field, treatments, no_fungicide])}
