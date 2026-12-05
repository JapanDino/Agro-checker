"""Archived model evidence and next-visit advice; never writes observations."""
from datetime import datetime, timezone
import math

from . import farm_scouting as scout, farm_workspace as workspace, scouting_review


def archived_input(fid, as_of=None):
    """Find the pinned model scenes in the local maps, or omit the model entirely."""
    as_of = as_of or datetime.now(timezone.utc)
    try:
        saved = scouting_review.latest_release(as_of, scouting_review.STUDY)
        if not saved or fid not in saved[2]:
            return None
        envelope, protocol, _ = saved
        release = envelope['payload']
        rows = release['candidates']
        index = next(i for i, row in enumerate(rows) if row['fid'] == fid)
        row = rows[index]
        before, after = row['previous_scene'], row['issue_scene']
        scenes = {item['id']: item for item in release['source_scenes']}
        first, second = scenes[before], scenes[after]
        t1, t2 = (scouting_review.instant(scene['acquired_at_utc']) for scene in (first, second))
        if not t1 < t2 <= scouting_review.instant(release['feature_cutoff_utc']):
            return None
        if t1.date().isoformat() != row['previous'] or t2.date().isoformat() != row['issue']:
            return None

        ranks = release['scores']['logit']
        budget = release['slots_each']
        if (len(ranks) != len(rows) or not 0 < budget <= len(ranks)
                or not all(scouting_review.finite(score) and 0 <= score <= 1 for score in ranks)):
            return None
        horizon_start, horizon_end = protocol['payload']['horizon_days']

        for item in reversed(scout.archive()[0]['periods']):
            period = item['id']
            ids = {scene['id'] for scene in workspace.catalog(period)['scenes']}
            if not {before, after} <= ids:
                continue
            pair = workspace.area_detail(fid, period, before, after)['pair']
            if pair is None:
                continue
            sources = pair['source_hashes']
            if (sources['before_indices'] != first['indices_sha256']
                    or sources['after_indices'] != second['indices_sha256']
                    or scouting_review.instant(pair['before']['at']) != t1
                    or scouting_review.instant(pair['after']['at']) != t2):
                continue
            return {
                'period': period, 'pair': pair, 'features': row['triage_features'],
                'issuedScore': ranks[index], 'highThreshold': sorted(ranks, reverse=True)[budget - 1],
                'horizon': (horizon_start, horizon_end),
            }
    except (OSError, ValueError, KeyError, TypeError, IndexError, StopIteration):
        # A damaged or incomplete issue cannot turn into evidence for new advice.
        return None
    return None


def _read_model(model_input):
    if model_input is None:
        return None
    from .guided_satellite_model import model_score
    try:
        score = model_score(model_input['features'])
        if not math.isclose(score, model_input['issuedScore'], abs_tol=1e-12, rel_tol=1e-10):
            return None
        # Use the checked issue value to keep borderline ranks stable across
        # the portable and original numerical runtimes.
        return model_input['issuedScore'] >= model_input['highThreshold']
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return None


def advice(model_input, outcome, ground, *, observation=None):
    high = _read_model(model_input)
    observed_pair, notice = observation or (None, None)
    pair = model_input['pair'] if high is not None else observed_pair
    satellite = None
    if pair is not None:
        satellite = {'beforeDate': pair['before']['at'][:10], 'afterDate': pair['after']['at'][:10],
                     'coveragePercent': pair['coverage'] * 100}
    if high is not None:
        start, end = model_input['horizon']
        grade = ('У этого участка сигнал был одним из самых сильных.' if high
                 else 'У других участков сигнал был сильнее.')
        explanation = (f'В архивном расчёте модель оценивала, могут ли снизиться показатели зелёности '
                       f'или влаги растений на снимках через {start}–{end} дней. {grade}')
    elif notice is not None:
        explanation = notice['reason']
    else:
        explanation = 'Для этого участка нет сопоставимого расчёта спутниковой модели.'

    if ground == 'dry':
        action = ('Сравните сухое место с соседней зоной при ближайшем осмотре' if high
                  else 'Перепроверьте сухое место при следующем плановом объезде')
        reason = 'Вы указали сухую почву. Сравните почву на одинаковой глубине в этом месте и в соседней зоне.'
    elif ground == 'wet':
        action = ('Проверьте низины и скопления воды при ближайшем осмотре' if high
                  else 'Проверьте, есть ли застой воды, при следующем объезде')
        reason = 'Вы указали сырую почву. Отметьте, остаётся ли вода на поверхности.'
    elif outcome == 'observed_change':
        action = ('Сравните участок с соседним при ближайшем осмотре' if high
                  else 'Уточните изменение при следующем объезде')
        reason = 'Вы отметили изменение. Сравните этот участок с соседним.'
    elif outcome == 'not_checked' or outcome == 'unclear':
        action = 'Запланируйте повторную проверку участка'
        reason = ('По вашей отметке осмотр не состоялся.' if outcome == 'not_checked'
                  else 'Вы отметили, что результат осмотра пока неясен.')
    elif outcome == 'nothing_notable' or ground == 'normal':
        action = 'Оставьте участок в обычном плане объезда'
        reason = ('Вы указали обычную влажность почвы.' if ground == 'normal'
                  else 'По вашей отметке заметных изменений не было.')
    elif notice is not None:
        return {'action': notice['action'], 'explanation': explanation, 'satellite': satellite}
    else:
        action = 'Уточните состояние участка при плановом объезде'
        reason = 'На месте уточните состояние растений и почвы.'

    return {'action': action, 'explanation': explanation + ' ' + reason, 'satellite': satellite}
