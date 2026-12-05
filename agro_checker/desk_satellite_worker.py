"""Check Earth Search and publish only a complete, immutable sector snapshot."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory
import traceback

from . import sector_refresh as sector
from .sentinel_updates import update_lock

STATUS = 'refresh-status.json'


def _now():
    return datetime.now(timezone.utc)


def _write_status(root, status):
    target = root / STATUS
    temporary = target.with_suffix('.json.tmp')
    sector.dump(temporary, status)
    temporary.replace(target)


def _old_status(root):
    try:
        return sector.read(root / STATUS)
    except (OSError, ValueError):
        return {}


def _published(root):
    source = root if (root / 'current.json').is_file() else sector.DIRECTORY
    pointer_path = source / 'current.json'
    if not pointer_path.is_file():
        return None, [], None
    pointer = sector.read(pointer_path)
    protocol = sector.read(sector.BASE / 'protocol.json')
    summary = sector.read(sector.BASE / 'summary.json')
    summary['_scouting_version'] = sector.sha(sector.BASE / 'summary.json')
    _, checked_summary, _ = sector.extend_archive(protocol, summary, {}, root=source)
    if checked_summary['_observation_version'] != pointer['summary_sha256'] or sector.read(pointer_path) != pointer:
        raise ValueError('Published snapshot changed during validation')
    directory = source / pointer['directory']
    catalogue = sector.read(directory / 'catalogue.json')
    if not catalogue.get('pagination_completed'):
        raise ValueError('Published catalogue is incomplete')
    return directory, catalogue['items'], _latest_scene(sector.read(directory / 'satellite.json'))


def _latest_scene(manifest):
    return max((scene['acquired_at_utc'] for scene in manifest['scenes'] if scene['status'] == 'ready'),
               key=sector.instant, default=None)


def _collect(catalogue, folder, previous, old, through):
    if previous is None:
        return sector.collect(through, folder, prepared_catalogue=catalogue)

    manifest = sector.read(previous / 'satellite.json')
    prior = {scene['id']: scene for scene in manifest['scenes']}
    reused = {}
    remaining = []
    for entry in catalogue['items']:
        scene_id = entry['item']['id']
        scene = prior.get(scene_id)
        if old.get(scene_id) != entry or scene is None:
            remaining.append(entry)
            continue
        if scene['status'] == 'outside_full_grid':
            reused[scene_id] = scene
            continue
        source = previous / 'sentinel' / scene_id / 'indices.npz'
        if scene['status'] != 'ready' or not source.is_file() or sector.sha(source) != scene['crop_sha256']['indices.npz']:
            remaining.append(entry)
            continue
        # The archived indices are enough for field analysis and map requests.
        # The research checkout does not include the optional native rasters.
        target = folder / 'sentinel' / scene_id
        target.mkdir(parents=True)
        copy2(source, target / source.name)
        for name in ('manifest.json', 'item.json'):
            if (source.parent / name).is_file():
                copy2(source.parent / name, target / name)
        reused[scene_id] = scene

    extracted = sector.collect(through, folder, prepared_catalogue={**catalogue, 'items': remaining})
    scenes = {**reused, **{scene['id']: scene for scene in extracted['scenes']}}
    ordered = [scenes[entry['item']['id']] for entry in catalogue['items']]
    result = {**extracted, 'scenes': ordered, 'counts': {
        status: sum(scene['status'] == status for scene in ordered)
        for status in ('ready', 'outside_full_grid', 'extraction_error')
    }}
    sector.dump(folder / 'satellite.json', result)
    return result


def refresh(root, now=None):
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    now = now or _now()
    with update_lock(root):
        previous_status = _old_status(root)
        status = {'state': 'updating', 'startedAt': now.isoformat(),
                  'checkedAt': previous_status.get('checkedAt'),
                  'latestSceneAt': previous_status.get('latestSceneAt'),
                  'message': 'Проверяем каталог Sentinel‑2.'}
        _write_status(root, status)
        try:
            previous, old_items, latest = _published(root)
            status['latestSceneAt'] = latest
            with TemporaryDirectory(prefix='catalogue-', dir=root) as temporary:
                candidate = Path(temporary) / 'candidate'
                protocol = sector.initialise(now.isoformat(), candidate)
                catalogue = sector.catalogue(protocol, candidate)
                old = {entry['item']['id']: entry for entry in old_items}
                new = {entry['item']['id']: entry for entry in catalogue['items']}
                if not catalogue.get('pagination_completed') or not new or not old.keys() <= new.keys():
                    raise ValueError('Catalogue no longer covers the published archive')
                changed = new != old
                if changed:
                    folder = root / 'versions' / now.strftime('desk-%Y%m%dT%H%M%S%f')
                    folder.parent.mkdir(exist_ok=True)
                    candidate.rename(folder)
            if changed:
                result = _collect(catalogue, folder, previous, old, now.isoformat())
                if result['counts']['extraction_error'] or not result['counts']['ready']:
                    raise ValueError('Sector extraction incomplete')
                latest = _latest_scene(result)
                if status['latestSceneAt'] and (latest is None or sector.instant(latest) < sector.instant(status['latestSceneAt'])):
                    raise ValueError('New snapshot predates the published archive')
                sector.analyse(folder)
                sector.publish(folder, root)
        except Exception:
            _write_status(root, {**status, 'state': 'error', 'checkedAt': _now().isoformat(),
                                 'message': 'Обновить снимки не удалось. Показываем последнюю проверенную версию.'})
            raise
        status = {**status, 'state': 'ready', 'checkedAt': _now().isoformat(), 'latestSceneAt': latest,
                  'message': ('Каталог обновлён. Пригодность снимков проверяется для каждого поля.'
                              if changed else 'Каталог проверен. Новых съёмок не появилось.')}
        _write_status(root, status)
        return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(refresh(args.root), ensure_ascii=False))
    except Exception:
        traceback.print_exc()
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
