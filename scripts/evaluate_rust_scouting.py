"""Replay equal-budget wheat scouting calendars on Austrian visual brown-rust surveys."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import mean, median
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agro_checker import field_risk

SURVEY = 'https://warndienst.at/src_project/external/maps/weizen_monitoring/api.php'
WEATHER = 'https://archive-api.open-meteo.com/v1/archive'
VARS = {'temperature_2m': '°C', 'relative_humidity_2m': '%', 'precipitation': 'mm'}
VIENNA = ZoneInfo('Europe/Vienna')


def load(path, url, sources):
    if not path.exists():
        with urlopen(url, timeout=90) as response:
            payload = response.read()
        json.loads(payload)
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temp.write(payload)
        Path(temp.name).replace(path)
    payload = path.read_bytes()
    sources.append({'file': path.name, 'url': url, 'sha256': sha256(payload).hexdigest()})
    return json.loads(payload)


def cell(site):
    return tuple(round(n * 4) / 4 for n in site['latlng'])


def signals(raw, rounds, timezone_local=VIENNA, *, wet_by_stamp=None):
    if raw['utc_offset_seconds'] != 0 or any(raw['hourly_units'][k] != v for k, v in VARS.items()):
        raise ValueError('Unexpected ERA5 units or timezone')
    days = defaultdict(dict)
    wet_overrides = {}
    hourly = raw['hourly']
    for stamp, temp, rh, rain in zip(hourly['time'], *(hourly[k] for k in VARS), strict=True):
        time = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).astimezone(timezone_local)
        if time.minute != 0 or time.hour in days[time.date()]:
            raise ValueError('Repeated/non-hourly timestamp in spring window')
        if not all(isinstance(n, (float, int)) and isfinite(n) for n in (temp, rh, rain)):
            continue
        if not 0 <= rh <= 100 or rain < 0:
            raise ValueError('Invalid ERA5 measurements')
        if wet_by_stamp is not None:
            if stamp not in wet_by_stamp:
                continue
            wet_overrides[time.date(), time.hour] = wet_by_stamp[stamp]
        days[time.date()][time.hour] = (time.hour, temp, rh, rain)
    complete = {d: [mapping[h] for h in range(24)] for d, mapping in days.items() if len(mapping) == 24}
    rules = field_risk.rules()
    disease = next(d for d in rules['diseases'] if d['id'] == 'brown_rust')
    result = []
    for day in rounds:
        window = [day - timedelta(days=lag) for lag in
                  range(disease['inspect_after_days'], rules['inspect_window']['latent_days'] - 1, -1)]
        if not all(d in complete for d in window):
            result.append(None)
            continue
        episodes = []
        for d in window:
            hours, _ = field_risk._day_hours(None, d, {}, complete)
            if wet_by_stamp is not None:
                hours = [(h, t, wet_overrides[d, h], rain) for h, t, _, rain in hours]
            wet = field_risk.weather_episode(hours, disease, rules['partial_fraction'])
            if wet and wet[1]:
                episodes.append(d.isoformat())
        result.append(episodes)
    return result


def season(year, cache, sources, signal_fn=signals):
    data = load(cache / f'{year}.json', f'{SURVEY}?date=latest&idKey=6705&year={year}', sources)
    rounds = [datetime.strptime(d, '%d.%m.%Y').date() for d in data['lauf_date']]
    sites = data['data']
    if (len(rounds) != 3 or rounds != sorted(set(rounds)) or any(d.year != year for d in rounds)
            or len({s['id'] for s in sites}) != len(sites)):
        raise ValueError(f'Unexpected schedule or duplicate site for {year}')
    cells = sorted({cell(s) for s in sites})
    windows = {}
    for i in range(0, len(cells), 10):
        group = cells[i:i + 10]
        args = {'latitude': ','.join(str(x) for x, _ in group), 'longitude': ','.join(str(y) for _, y in group),
                'start_date': rounds[0] - timedelta(days=11), 'end_date': rounds[-1] - timedelta(days=7),
                'hourly': ','.join(VARS), 'models': 'era5', 'timezone': 'GMT',
                'elevation': ','.join(['nan'] * len(group)), 'cell_selection': 'nearest'}
        raw = load(cache / f'era5-{year}-{i//10}.json', WEATHER + '?' + urlencode(args), sources)
        series = raw if isinstance(raw, list) else [raw]
        for key, data_cell in zip(group, series, strict=True):
            if key != (data_cell['latitude'], data_cell['longitude']):
                raise ValueError(f'Wrong grid cell for {key}')
            windows[key] = signal_fn(data_cell, rounds)
    rows = []
    for s in sites:
        if [r['date'] for r in s['lauf']] != data['lauf_date']:
            raise ValueError(f'Unexpected round dates for {year}/{s["id"]}')
        for index, visit in enumerate(s['lauf']):
            rust = visit['bonitur']['braunrost']
            if rust is not None and (type(rust) not in (int, float) or not 0 <= rust <= 100):
                raise ValueError(f'Invalid visual incidence for {year}/{s["id"]}')
            episodes = windows[cell(s)][index]
            rows.append({'season': year, 'site': s['id'], 'city': s['city'], 'state': s['state'],
                         'lat': s['latlng'][0], 'lon': s['latlng'][1], 'cell_lat': cell(s)[0], 'cell_lon': cell(s)[1],
                         'round': index + 1, 'date': rounds[index].isoformat(), 'brown_rust_pct': rust,
                         'signal': None if episodes is None else int(bool(episodes)),
                         'episode_dates': None if episodes is None else ' '.join(episodes)})
    return rows


def schedules(block, seed):
    year = block[0]['season']
    by_site = defaultdict(dict)
    for row in block:
        by_site[row['site']][row['round']] = row
    order = sorted(by_site, key=lambda site: sha256(f'rust-calendar-v1|{seed}|{year}|{site}'.encode()).digest())
    base, extra = divmod(len(order), 3)
    model, calendar, pending = {}, {}, order.copy()
    seen, confirmed, flexible = set(), set(), []
    cursor = 0
    for tour in (1, 2, 3):
        budget = base + int(tour <= extra)
        for site in order[cursor:cursor + budget]:
            calendar[site] = tour
        cursor += budget
        # A stable sort retains calendar priority within each of the two groups.
        chosen = sorted(pending, key=lambda s: -by_site[s][tour]['signal'])[:budget]
        for site in chosen:
            model[site] = tour
        chosen = set(chosen)
        pending = [s for s in pending if s not in chosen]
        # Sensitivity check: a previous clean visit permits a return under an active signal.
        candidates = [s for s in order if s not in confirmed]
        selected = sorted(candidates, key=lambda s: (-by_site[s][tour]['signal'], s in seen))[:budget]
        assert len(selected) == budget
        for site in selected:
            row = by_site[site][tour]
            flexible.append(row)
            seen.add(site)
            if row['brown_rust_pct'] > 0:
                confirmed.add(site)
    assert not pending and Counter(model.values()) == Counter(calendar.values())
    return [(by_site[s][calendar[s]], by_site[s][model[s]]) for s in order], flexible


def evaluate(rows):
    site_rows = defaultdict(list)
    for row in rows:
        site_rows[row['season'], row['site']].append(row)
    blocks = defaultdict(list)
    for group in site_rows.values():
        eligible = all(r['brown_rust_pct'] is not None and r['signal'] is not None for r in group)
        for r in group:
            r.update(eligible=int(eligible), calendar_visit=None, signal_visit=None, flexible_visit=None)
            if eligible:
                blocks[r['season'], r['state']].append(r)
    counts = defaultdict(Counter)
    sensitivity = []
    flexible_differences = []
    flex_counts = defaultdict(Counter)
    for seed in range(1001):
        diff = flexible_diff = 0
        for (year, _), block in blocks.items():
            paired, flexible = schedules(block, seed)
            flexible_found = sum(r['brown_rust_pct'] > 0 for r in flexible)
            flexible_diff += flexible_found - sum(r['brown_rust_pct'] > 0 for r, _ in paired)
            if seed == 0:
                flex_counts[year].update({'visits': len(flexible), 'found': flexible_found,
                                          'unique_sites': len({r['site'] for r in flexible})})
                for r in flexible:
                    r['flexible_visit'] = 1
            for cal, sig in paired:
                a, b = cal['brown_rust_pct'] > 0, sig['brown_rust_pct'] > 0
                diff += int(b) - int(a)
                if seed == 0:
                    c = counts[year]
                    c.update({'visits': 1, 'calendar_found': int(a), 'signal_found': int(b),
                              'only_calendar': int(a and not b), 'only_signal': int(b and not a),
                              'changed_tour': int(cal['round'] != sig['round'])})
                    cal['calendar_visit'] = sig['signal_visit'] = 1
        if seed:
            sensitivity.append(diff)
            flexible_differences.append(flexible_diff)
    for row in rows:
        if row['eligible']:
            for name in ('calendar_visit', 'signal_visit', 'flexible_visit'):
                if row[name] is None:
                    row[name] = 0
    total = {key: sum(c[key] for c in counts.values()) for key in next(iter(counts.values()))}
    def sensitivity_summary(differences):
        return {'runs': len(differences), 'mean_difference': mean(differences),
                'median_difference': median(differences), 'min': min(differences), 'max': max(differences),
                'better': sum(n > 0 for n in differences), 'tied': differences.count(0),
                'worse': sum(n < 0 for n in differences)}
    return {'source_site_seasons': len(site_rows), 'observations': len(rows),
            'explicit_zero': sum(r['brown_rust_pct'] == 0 for r in rows),
            'positive': sum((r['brown_rust_pct'] or 0) > 0 for r in rows),
            'missing_outcome': sum(r['brown_rust_pct'] is None for r in rows),
            'missing_signal': sum(r['signal'] is None for r in rows),
            'eligible_site_seasons_ever_positive': sum(all(r['eligible'] for r in g) and
                any(r['brown_rust_pct'] > 0 for r in g) for g in site_rows.values()),
            'eligible_active_windows': sum((r['signal'] or 0) for r in rows if r['eligible']),
            'eligible_active_positive': sum(r['signal'] and r['brown_rust_pct'] > 0 for r in rows if r['eligible']),
            'primary': dict(total), 'by_season': counts,
            'calendar_sensitivity': sensitivity_summary(sensitivity), 'with_revisits': {
                'primary_seed': dict(sum(flex_counts.values(), Counter())), 'by_season': flex_counts,
                'calendar_sensitivity': sensitivity_summary(flexible_differences)}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=ROOT/'tmp/rust-monitoring')
    parser.add_argument('--output', type=Path, default=ROOT/'outputs/grid-final/rust-scouting')
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    sources = []
    rows = [r for year in range(2021, 2027) for r in season(year, args.cache, sources)]
    report = evaluate(rows)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output/'austria-rust-visits.csv').open('w', newline='', encoding='utf-8-sig') as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(report, indent=2))
    report.update(rules_sha256=sha256(field_risk.RULES_PATH.read_bytes()).hexdigest(), sources=sources)
    (args.output/'results.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
