"""Replay Bavaria's 2026 winter wheat scouting schedules on published AELF inspections."""
import argparse
import csv
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
from itertools import permutations
import json
from math import ceil
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from evaluate_rust_scouting import ROOT, VARS, WEATHER, cell, load, signals

SURVEYS = ROOT / 'data/farm-research/bavaria-wheat-rust-2026.json'
BERLIN = ZoneInfo('Europe/Berlin')


def observations(data, cache, sources, signal_fn=signals):
    tours, sites = data['rounds'], data['sites']
    days = [date.fromisoformat(t['date']) for t in tours]
    assert days == sorted(set(days)) and len({s['site'] for s in sites}) == len(sites)
    grid = sorted({cell(s) for s in sites})
    query = {'latitude': ','.join(str(x) for x, _ in grid), 'longitude': ','.join(str(y) for _, y in grid),
             'start_date': days[0] - timedelta(days=11), 'end_date': days[-1] - timedelta(days=7),
             'hourly': ','.join(VARS), 'models': 'era5', 'timezone': 'GMT',
             'elevation': ','.join(['nan'] * len(grid)), 'cell_selection': 'nearest'}
    raw = load(cache / 'era5-2026.json', WEATHER + '?' + urlencode(query), sources)
    windows = {}
    for coord, series in zip(grid, raw, strict=True):
        if coord != (series['latitude'], series['longitude']):
            raise ValueError(f'Unexpected ERA5 grid cell for {coord}')
        windows[coord] = signal_fn(series, days, BERLIN)
    rows = []
    for i, tour in enumerate(tours):
        assert days[i].isocalendar().week == tour['week']
        for site, ratings in zip(sites, tour['rust'], strict=True):
            assert ratings is None or (ratings and all(type(v) is int and 0 <= v <= 100 for v in ratings))
            episodes = windows[cell(site)][i]
            rows.append({'site': site['site'], 'cultivar': site['cultivar'], 'week': tour['week'],
                         'date': tour['date'], 'reported_percentages': '|'.join(map(str, ratings or [])),
                         'positive': int(max(ratings) > 0) if ratings else None,
                         'signal': int(bool(episodes)) if episodes is not None else None,
                         'source': data['pdf_base_url'] + tour['file']})
    return rows


def budgets(n, tours, revisit):
    if revisit:
        return [ceil(n / 3)] * tours
    cumulative = [(2 * k * n + tours) // (2 * tours) for k in range(tours + 1)]
    return [b - a for a, b in zip(cumulative, cumulative[1:])]


def replay(order, weeks, budget, values, revisit, use_signal):
    previous, found, visits = {}, set(), set()
    for week, slots in zip(weeks, budget, strict=True):
        candidates = [s for s in order if revisit or s not in previous]
        # Current outcomes become visible only after every slot has been assigned.
        selected = sorted(candidates, key=lambda s: (s in found,
                          -values[s, week]['signal'] if use_signal else 0, previous.get(s, 0)))[:slots]
        assert len(selected) == slots
        for s in selected:
            previous[s] = week
            visits.add((s, week))
            if values[s, week]['positive']:
                found.add(s)
    assert len(visits) == sum(budget)
    return visits, found


def compare(order, weeks, budget, values, revisit):
    return [replay(order, weeks, budget, values, revisit, signal) for signal in (False, True)]


def calendar_order(sites, seed):
    return sorted(sites, key=lambda s: sha256(f'rust-calendar-v1|{seed}|2026|{s}'.encode()).digest())


def summarize(histogram):
    total = sum(histogram.values())
    return {'orders': total, 'signal_ahead': sum(n for d, n in histogram.items() if d > 0),
            'tie': histogram[0], 'calendar_ahead': sum(n for d, n in histogram.items() if d < 0),
            'mean_signal_minus_calendar': sum(n * d for d, n in histogram.items()) / total,
            'difference_distribution': dict(sorted(histogram.items()))}


def exact_orders(sites, weeks, budget, values, revisit):
    outcomes = Counter()
    for order in permutations(sites):
        (_, cal), (_, sig) = compare(order, weeks, budget, values, revisit)
        outcomes[len(sig) - len(cal)] += 1
    return summarize(outcomes)


def neighbor_cell_check(data, cache, sources, weeks, sites, values, signal_fn=signals):
    # Ettleben's village center is about 160 m west of the 10.125° ERA5 cell boundary.
    # The source identifies the village and cultivar, but does not give field coordinates.
    days = [date.fromisoformat(t['date']) for t in data['rounds']]
    query = {'latitude': 50.0, 'longitude': 10.25, 'start_date': days[0] - timedelta(days=11),
             'end_date': days[-1] - timedelta(days=7), 'hourly': ','.join(VARS), 'models': 'era5',
             'timezone': 'GMT', 'elevation': 'nan', 'cell_selection': 'nearest'}
    raw = load(cache / 'era5-ettleben-east.json', WEATHER + '?' + urlencode(query), sources)
    assert (raw['latitude'], raw['longitude']) == (50.0, 10.25)
    nearby = values.copy()
    for t, episode in zip(data['rounds'], signal_fn(raw, days, BERLIN), strict=True):
        assert episode is not None
        key = ('Ettleben', t['week'])
        nearby[key] = {**values[key], 'signal': int(bool(episode))}
    budget = budgets(len(sites), len(weeks), True)
    (_, cal), (_, sig) = compare(calendar_order(sites, 0), weeks, budget, nearby, True)
    return {'calendar_found': len(cal), 'signal_found': len(sig), 'visits_each': sum(budget),
            'all_calendar_orders': exact_orders(sites, weeks, budget, nearby, True)}


def evaluate_panel(label, weeks, sites, values):
    panel_sites = [s for s in sites if all(values[s, w]['positive'] is not None
                   and values[s, w]['signal'] is not None for w in weeks)]
    if not panel_sites:
        raise ValueError(f'Empty panel: {label}')
    panel = [values[s, w] for s in panel_sites for w in weeks]
    report = {'sites': panel_sites, 'weeks': weeks, 'observations': len(panel),
              'ever_positive_sites': len({r['site'] for r in panel if r['positive']}),
              'positive_visits': sum(r['positive'] for r in panel),
              'signals': sum(r['signal'] for r in panel),
              'signal_and_positive': sum(r['positive'] * r['signal'] for r in panel)}
    for revisit, mode in [(False, 'single'), (True, 'weekly')]:
        budget = budgets(len(panel_sites), len(weeks), revisit)
        cal, sig = compare(calendar_order(panel_sites, 0), weeks, budget, values, revisit)
        for policy, (visits, found) in [('calendar', cal), ('signal', sig)]:
            assert found == {s for s, w in visits if values[s, w]['positive'] == 1}
            assert [sum(w == t for _, w in visits) for t in weeks] == budget
            col = f'{label}_{mode}_{policy}'
            for row in values.values():
                key = (row['site'], row['week'])
                row[col] = int(key in visits) if key[0] in panel_sites and key[1] in weeks else None
        def difference(order):
            (_, a), (_, b) = compare(order, weeks, budget, values, revisit)
            return len(b) - len(a)
        seeds = Counter(difference(calendar_order(panel_sites, s)) for s in range(1, 1001))
        report[mode] = {'weekly_budget': budget, 'visits_each': len(cal[0]), 'calendar_found': len(cal[1]),
                        'signal_found': len(sig[1]), 'different_visits_per_strategy': len(sig[0] - cal[0]),
                        'seed_sensitivity': summarize(seeds),
                        'all_calendar_orders': exact_orders(panel_sites, weeks, budget, values, revisit)}
    return report


def run(cache, output):
    data = json.loads(SURVEYS.read_text(encoding='utf-8'))
    sources = []
    cache.mkdir(parents=True, exist_ok=True)
    rows = observations(data, cache, sources)
    weeks = [r['week'] for r in data['rounds']]
    values = {(r['site'], r['week']): r for r in rows}
    sites = [s['site'] for s in data['sites']]
    tail = []
    for w in reversed(weeks):
        if (tail and w != tail[-1] - 1) or any(values[s, w]['positive'] is None or
                                              values[s, w]['signal'] is None for s in sites):
            break
        tail.append(w)
    if not tail:
        raise ValueError('No complete consecutive panel ending in June')
    consecutive_weeks = tail[::-1]
    report = {'source': SURVEYS.name, 'source_sha256': sha256(SURVEYS.read_bytes()).hexdigest(),
              'rule_sha256': sha256((ROOT / 'config/field_risk_rules.json').read_bytes()).hexdigest(),
              'weather': sources, 'n_rated': sum(r['positive'] is not None for r in rows),
              'missing_weather': sum(r['signal'] is None for r in rows),
              'all_published_rounds': evaluate_panel('season', weeks, sites, values),
              'consecutive_weeks': evaluate_panel('consecutive', consecutive_weeks, sites, values)}
    report['consecutive_weekly_budget_sensitivity'] = {
        n: exact_orders(sites, consecutive_weeks, [n] * len(consecutive_weeks), values, True)
        for n in range(1, len(sites) + 1)}
    report['ettleben_eastern_cell_weekly_sensitivity'] = neighbor_cell_check(
        data, cache, sources, consecutive_weeks, sites, values)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    with (output / 'bavaria-visits.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=ROOT / 'tmp/rust-bavaria')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/grid-final/rust-bavaria')
    args = parser.parse_args()
    print(json.dumps(run(args.cache, args.output), ensure_ascii=False, indent=2))
