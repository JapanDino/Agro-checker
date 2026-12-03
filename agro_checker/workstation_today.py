"""Dated inspection queue and historical replay for the agronomist workstation."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from . import archive_disease_validation
from . import archive_inspections
from . import farm_scouting as scout
from . import field_risk as risk
from . import next_day_minimum, night_wetness
from . import sensor_siting
from .field_store import stamp
from .microzone_pilot import _farm_inputs, _sector_hours, measured_signals, regional_alerts
from .scouting_field_context import archive_parcels, farm_seasons
from .sector_refresh import read, sha


def map_matches(directory):
    path = directory/'scouting-import.json'
    if not path.is_file():
        return {}
    package = read(path)
    if package.get('kind') != 'scouting_field_context_staging':
        return {}
    contour = scout.R/'approximate-areas.geojson'
    evidence = package['alignment']['repository_evidence']
    if not any(item['path'].endswith('/approximate-areas.geojson') and item['sha256'] == sha(contour)
               for item in evidence):
        return {}
    matches = defaultdict(list)
    for field in package['fields']:
        match = field['map_match']
        if match['use_scouting_fid_as_field_context'] and match['fid'] in risk.outlines():
            matches[field['source_field_number']].append((field['reported_area_ha'], match['fid']))
    review_path = directory/'workstation-map-matches.json'
    if review_path.is_file():
        review = read(review_path)
        if review.get('schema_version') == 1 and review.get('scouting_import_sha256') == sha(path):
            used = {fid for entries in matches.values() for _, fid in entries}
            for match in review['matches']:
                fid = match['fid']
                if fid in risk.outlines() and fid not in used:
                    matches[match['field']].append((match['area_ha'], fid))
                    used.add(fid)
    return matches


def daily_context(weather, window):
    if not weather or weather.get('scope') != 'farm_context':
        return None
    columns = [' '.join(name.split()) for name in weather['columns']]
    dates = {day.isoformat() for day in window}
    rows = {row[0]: row for row in weather['rows'] if row[0] <= window[-1].isoformat()}
    if not rows:
        return None
    latest = max(rows)
    indexes = {key: columns.index(label) for key, label in
               [('min_c', 'Мин. температура, °C'), ('max_c', 'Макс. температура, °C'), ('rain_mm', 'Осадки, мм')]}
    def values(day):
        return {key: rows[day][index] if day in rows else None for key, index in indexes.items()}
    return {'last_date': latest, 'days_in_window': len(dates.intersection(rows)),
            **values(latest), 'days': {day: values(day) for day in sorted(dates)}}


def evaluate_parcel(parcel, fid, window, records, marks, sensors, hourly_available, sensor_fid=None):
    day = window[-1]
    rules = risk.rules()
    crop = parcel['crop'].strip().casefold()
    item = {**parcel, 'fid': fid, 'sensor_fid': sensor_fid, 'status': 'no_data', 'reasons': [], 'missing': [],
            'inspect_from': None, 'inspect_by': None}
    if crop not in rules['crops']:
        item.update(status='no_rules', reasons=['Для этой культуры нет правил оценки болезней листа.'])
        return item

    missing = item['missing']
    if not fid:
        missing.append('Для расчёта риска нужна привязка участка к обводке R01–R27, по которой ведётся учёт фаз и обработок.')
    field = next((row for row in records['fields'] if row['id'] == fid), None)
    if not field or field['crop'] != crop or not (date(day.year-1, 1, 1).isoformat() <= field['sowing_date'] <= day.isoformat()):
        field = None
    phase_start = risk._phase_on(field, window[0]) if field else None
    phase_latest = risk._phase_on(field, day) if field else None
    if not phase_start or not phase_latest or phase_latest['date'] < window[0].isoformat():
        missing.append('Датированная фаза культуры на начало окна и актуальная фаза в течение окна.')

    hourly_days = [d for d in window if d in hourly_available or (fid, d) in sensors]
    item['hourly_days'] = len(hourly_days)
    if len(hourly_days) != len(window):
        missing_days = [d.strftime('%d.%m') for d in window if d not in hourly_days]
        missing.append(f'Почасовая температура, влажность воздуха и осадки или показания узла влажности листа: '
                       f'нет полных данных за {len(missing_days)} из {len(window)} суток ({", ".join(missing_days)}).')

    protection_start = window[0] - timedelta(days=rules['protection']['days']-1)
    treatments = [t for t in records['treatments'] if t['id'] == fid and t['kind'] in rules['protection']['kinds']
                  and protection_start.isoformat() <= t['date'] <= day.isoformat()]
    no_fungicide = any(t['id'] == fid and t['kind'] == risk.NO_FUNGICIDE and t['date'] == day.isoformat()
                        for t in records['treatments'])
    if not treatments and not no_fungicide and missing:
        missing.append('Учёт фунгицидных обработок за период или подтверждение, что их не было.')
    if missing:
        return item

    # First find weather events without assuming an undocumented lack of protection.
    potential = risk.evaluate(field, day, [], records['foci'], marks, sensors, hourly=hourly_available)
    susceptible_days = {date.fromisoformat(event['date']) for disease in potential['diseases']
                        for event in disease['events'] if event['susceptible']}
    if susceptible_days:
        if not treatments and not no_fungicide:
            missing.append('Учёт фунгицидных обработок за период или подтверждение, что их не было.')
        treatment_days = {date.fromisoformat(t['date']) for t in treatments}
        relevant = [d for d in treatment_days if any(0 <= (event-d).days < rules['protection']['days'] for event in susceptible_days)]
        if any(not risk._rain_after(fid, d, sensors, hourly_available)[1] for d in relevant):
            missing.append('Почасовые осадки за 24 часа после обработки для проверки смыва фунгицида.')
        if missing:
            return item
    assessed = risk.evaluate(field, day, treatments, records['foci'], marks, sensors, hourly=hourly_available) if treatments else potential
    item.update(status=assessed['status'], reasons=assessed['reasons'] if treatments or no_fungicide else assessed['reasons'][:-1],
                inspect_from=assessed['inspect_from'], inspect_by=assessed['inspect_by'],
                data_source_label=assessed['data_source_label'], hourly_through=day.isoformat())
    return item


def weather_signals(window, hourly, rules):
    signals = []
    for day in window:
        if day not in hourly:
            continue
        rows, _ = risk._day_hours(None, day, {}, hourly)
        for disease in rules['diseases']:
            episode = risk.weather_episode(rows, disease, rules['partial_fraction'])
            if episode is None:
                continue
            wet, full = episode
            signals.append({'date': day.isoformat(), 'disease': disease['name'], 'full': full,
                            'wet_hours': len(wet), 'mean_temp_c': round(sum(wet)/len(wet), 1)})
    return signals


def weather_windows(hourly, rules):
    starts_and_ends = []
    for day in sorted(hourly):
        if not starts_and_ends or day - starts_and_ends[-1][1] != timedelta(days=1):
            starts_and_ends.append([day, day])
        else:
            starts_and_ends[-1][1] = day
    return [{'start': start.isoformat(), 'end': end.isoformat(),
             'days': (end-start).days + 1}
            for start, end in starts_and_ends if (end-start).days + 1 >= rules['lookback_days']]


def _dated_records(store, fids, window):
    imports = [row['payload'] for row in store.records(risk.RECORDS, risk.STREAM)]
    data = {'fields': [], 'treatments': [], 'foci': []}
    for fid in fids:
        if not fid:
            continue
        field, treatments, _, gap, _ = _farm_inputs(imports, fid, window)
        if field:
            data['fields'].append(field)
        data['treatments'].extend(treatments)
        if not treatments and gap is None:
            data['treatments'].append({'id':fid, 'kind':risk.NO_FUNGICIDE, 'date':window[-1].isoformat()})
    data['foci'] = [focus for item in imports for focus in item['foci'] if focus['id'] in fids]
    return data


def _node_days(store, cutoff):
    days = set()
    for row in store.records(risk.SERIES, risk.STREAM):
        for sample in reversed(row['payload']['rows']):
            day = stamp(sample[0]).astimezone(risk.MSK).date()
            if day <= cutoff:
                days.add(day)
                break
    return days


def today(directory, store, day=None):
    data = farm_seasons(directory)
    calendar_day = datetime.now(risk.MSK).date() - timedelta(days=1)
    sector = {d: rows for d, rows in _sector_hours(directory).items() if d <= calendar_day}
    daily_dates = {date.fromisoformat(row[0]) for row in (data['weather'] or {}).get('rows', [])}
    available = {d for d in daily_dates | sector.keys() | _node_days(store, calendar_day) if d <= calendar_day}
    if not data['weather']:
        available.update(d for d in map(date.fromisoformat, next_day_minimum.load_model()['demo']) if d <= calendar_day)
    first_day = date(min(available, default=calendar_day).year, 1, 1)
    latest_day = max(available, default=calendar_day)
    day = day or latest_day
    if not first_day <= day <= latest_day:
        raise ValueError('Дата вне доступного архива')
    rules = risk.rules()
    window = [day-timedelta(days=offset) for offset in range(rules['lookback_days']-1, -1, -1)]
    parcels = (data['rotation'] or {}).get(str(day.year)) or archive_parcels(directory, day.year)
    matches = map_matches(directory) if parcels else {}
    boundaries = sensor_siting.imported_boundaries(directory) if parcels else {}
    sensor_fields = sensor_siting.field_list(boundaries)
    marks = [row['payload'] for row in store.records(risk.MARK, risk.STREAM)]
    sensors = {key: rows for key, rows in risk._sensor_days(store).items() if key[1] <= day}
    hourly = {d: rows for d, rows in sector.items() if d <= day}
    fids = []
    for parcel in parcels:
        nearby = [fid for area, fid in matches.get(parcel['field'], [])
                  if parcel['area_ha'] is not None and abs(area-parcel['area_ha']) <= 0.051]
        fids.append(nearby[0] if len(nearby) == 1 else None)
    counts = Counter(fids)
    records = _dated_records(store, {fid for fid in fids if counts[fid] == 1}, window)
    sensor_fids = []
    for parcel in parcels:
        nearby = [item['id'] for item in sensor_fields if item['field'] == parcel['field']
                  and parcel['area_ha'] is not None and abs(item['area_ha']-parcel['area_ha']) <= .051]
        sensor_fids.append(nearby[0] if len(nearby) == 1 else None)
    sensor_counts = Counter(sensor_fids)
    fields = []
    for parcel, fid, sensor_fid in zip(parcels, fids, sensor_fids):
        fields.append(evaluate_parcel(parcel, fid if counts[fid] == 1 else None, window, records, marks,
                                      sensors, hourly, sensor_fid if sensor_counts[sensor_fid] == 1 else None))
    fields.sort(key=lambda field: (risk.STATUS_ORDER.index(field['status']), field['inspect_by'] or '9999'))
    signals = [field for field in fields if field['status'] in ('risk', 'check')]
    field_by_fid = {fid: field for field in fields for fid in (field['fid'], field['sensor_fid']) if fid}
    measured = measured_signals(store, boundaries, window,
                                {fid: field['crop'].strip().casefold() for fid, field in field_by_fid.items()})
    local = [{'fid': fid, 'field': field_by_fid[fid]['field'], 'crop': field_by_fid[fid]['crop'], **zone}
             for fid, zones in measured.items() for zone in zones]
    local.sort(key=lambda zone: (risk.STATUS_ORDER.index(zone['status']), zone['inspect_by']))
    daily = daily_context(data['weather'], window)
    night_archive = hourly
    if any(day-timedelta(days=n) not in hourly for n in range(9)):
        night_archive = _sector_hours(directory, include_partial=True)
    timeline = []
    for day_in_window in window:
        key = day_in_window.isoformat()
        rows, _ = risk._day_hours(None, day_in_window, {}, hourly)
        timeline.append({'date': key, **(daily['days'][key] if daily else {}),
                         'wet_hours': sum(wet for _, _, wet, _ in rows) if rows is not None else None})
    return {'season': day.year, 'date': day.isoformat(), 'min_date': first_day.isoformat(), 'max_date': latest_day.isoformat(),
            'archive_mode': day < calendar_day, 'weather_archive': weather_windows(sector, rules),
            'archive_validation': archive_disease_validation.validate(
                store, marks, sector, calendar_day, archive_inspections.load(directory)),
            'window_start': window[0].isoformat(), 'window_days': len(window),
            'daily': daily, 'weather_timeline': timeline,
            'wet_night': night_wetness.sector_morning(day, night_archive),
            'next_day_minimum': next_day_minimum.report(data['weather'], day, completed_through=calendar_day),
            'hourly_last_date': max((d.isoformat() for d in hourly if d.year == day.year), default=None),
            'hourly_days_in_window': sum(d in hourly for d in window),
            'weather_signals': weather_signals(window, hourly, rules),
            'regional_alerts': regional_alerts(store)[:3],
            'fields': fields, 'recommendations': signals[:3],
            'microzone_recommendations': local[:3],
            'summary': dict(Counter(field['status'] for field in fields))}
