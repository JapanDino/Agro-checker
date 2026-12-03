"""Retrospective estimates against dated scouting outcomes, with no inferred labels."""

from collections import defaultdict
from datetime import date, timedelta
from statistics import median

from . import field_risk as risk
from .field20_morning import _assess_zone
from .microzone_pilot import _farm_inputs

TARGET = 'septoria'
CROP = 'озимая пшеница'


def _assess(imports, fid, day, hourly, rules, target):
    window = [day - timedelta(days=offset) for offset in range(rules['lookback_days'] - 1, -1, -1)]
    field, treatments, missing, gap, _ = _farm_inputs(imports, fid, window)
    if field and field['crop'] != CROP:
        return None, ['В учёте на эту дату указана другая культура.']
    if not field:
        missing.append('Нужна датированная фаза культуры до осмотра.')
    estimate = _assess_zone(('ERA5', None, None), {}, window, field, treatments, rules, missing, gap,
                            fid=fid, hourly=hourly, include_diseases=True)
    result = next((item for item in estimate.get('diseases', []) if item['id'] == target), None)
    return result, estimate['missing']


def _weather_replay(observed, hourly, rules, disease):
    lead = rules['inspect_window']['latent_days']
    first = observed - timedelta(days=lead + rules['lookback_days'] - 1)
    days = [first + timedelta(days=offset) for offset in range((observed - first).days)]
    episodes = []
    for day in days:
        if day not in hourly:
            continue
        rows, _ = risk._day_hours(None, day, {}, hourly)
        episode = risk.weather_episode(rows, disease, rules['partial_fraction'])
        start = day + timedelta(days=lead)
        end = day + timedelta(days=disease['inspect_after_days'])
        if episode and episode[1] and start <= observed <= end:
            wet_hours, _ = episode
            episodes.append({'date': day.isoformat(), 'wet_hours': len(wet_hours),
                             'mean_temp_c': round(sum(wet_hours) / len(wet_hours), 1),
                             'inspect_from': start.isoformat(), 'inspect_by': end.isoformat()})
    return {'days': len(days), 'covered_days': sum(day in hourly for day in days), 'episodes': episodes}


def _report(imports, marks, hourly, through, rules, disease, archived):
    target = disease['id']
    aliases = {target, disease['name'].casefold()}
    if target == TARGET:
        aliases.add('септориоз')
    labels = defaultdict(set)
    for mark in marks:
        if (mark.get('real_visit_confirmed') is True and mark['result'] in ('focus', 'clean') and
            mark['disease'].strip().casefold() in aliases and
            mark['observed_on'] <= through.isoformat()):
            labels[mark['fid'], mark['observed_on']].add(mark['result'])
    cases = {}
    for visit in archived:
        finding = visit.get('finding')
        if (finding and finding['disease'] == target and visit['crop'].casefold() == CROP and
                visit['observed_on'] <= through.isoformat()):
            key = visit['fid'], visit['observed_on']
            labels[key].add(finding['result'])
            cases[key] = {name: visit[name] for name in ('fid', 'field', 'area_ha', 'observed_on')}
            cases[key]['finding'] = finding['description']
    scores = dict(found=0, missed=0, false_signals=0, clear=0)
    conflicting, unavailable, lead = 0, 0, []
    estimates = {}
    lead_window = rules['inspect_window']['latent_days']
    for (fid, observed), outcomes in sorted(labels.items()):
        case = cases.get((fid, observed))
        observed_day = date.fromisoformat(observed)
        if case is not None:
            case['weather'] = _weather_replay(observed_day, hourly, rules, disease)
        if len(outcomes) != 1:
            conflicting += 1
            if case is not None:
                case['status'] = 'conflicting'
            continue
        prior = [observed_day - timedelta(days=offset) for offset in range(lead_window, 0, -1)]
        for day in prior:
            if (fid, day) not in estimates:
                # Hours after the calculation date cannot influence fungicide wash-off or any risk signal.
                available = {d: rows for d, rows in hourly.items() if d <= day}
                estimates[fid, day] = _assess(imports, fid, day, available, rules, target)
        statuses = [estimates[fid, day][0] for day in prior]
        if not all(item and item['status'] in ('risk', 'check', 'normal') for item in statuses):
            unavailable += 1
            if case is not None:
                case['status'] = 'no_data'
                case['missing'] = list(dict.fromkeys(reason for day in prior for reason in estimates[fid, day][1]))
            continue
        first_signal = next((day for day, item in zip(prior, statuses)
                             if item['status'] in ('risk', 'check') and item['inspect_by']
                             and (item['inspect_from'] or day.isoformat()) <= observed <= item['inspect_by']), None)
        if 'focus' in outcomes:
            outcome = 'found' if first_signal else 'missed'
            if first_signal:
                lead.append((observed_day - first_signal).days)
        else:
            outcome = 'false_signals' if first_signal else 'clear'
        scores[outcome] += 1
        if case is not None:
            case['status'] = outcome
            case['signal_date'] = first_signal.isoformat() if first_signal else None
    return {'crop': CROP, 'disease': disease['name'], 'rules_version': rules['version'], 'lead_window': lead_window,
            'observations': len(labels), 'scored': sum(scores.values()), 'unavailable': unavailable,
            'conflicting': conflicting, 'scores': scores, 'median_lead_days': median(lead) if lead else None,
            'cases': list(cases.values())}


def validate(store, marks, hourly, through, archived=()):
    rules = risk.rules()
    diseases = {disease['id']: disease for disease in rules['diseases']}
    imports = [record['payload'] for record in store.records(risk.RECORDS, risk.STREAM)] if marks or archived else []
    source = _report(imports, marks, hourly, through, rules, diseases[TARGET], archived)
    new_report = _report(imports, marks, hourly, through, rules, diseases['brown_rust'], archived)
    source['additional'] = [new_report] if new_report['observations'] else []
    return source
