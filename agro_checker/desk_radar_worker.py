"""Fetch comparable Sentinel-1 RTC crops and select two R11 check locations."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from json import loads
from math import ceil, floor
from pathlib import Path
import re
from urllib.parse import urlencode, urlsplit
import warnings

import certifi
import numpy as np
import rasterio
from PIL import Image, ImageDraw, ImageFont
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import Window, from_bounds
from shapely import geometry, transform

from . import sector_refresh as source
from .field_store import digest
from .sentinel_updates import update_lock


FIELD = 'R11'
CONTOURS = source.ROOT / 'data/farm-research/reconstruction/approximate-areas.geojson'
CATALOGUE = 'https://planetarycomputer.microsoft.com/api/stac/v1/search'
TOKEN_URL = ('https://planetarycomputer.microsoft.com/api/sas/v1/token/'
             'sentinel1euwestrtc/sentinel1-grd-rtc')
COLLECTION = 'sentinel-1-rtc'
RASTER_HOST = 'sentinel1euwestrtc.blob.core.windows.net'
GRID_CRS = 'EPSG:32637'
FIELD_TIME = timezone(timedelta(hours=3))
CELL = 20
PATCH = 5
MIN_PATCH_CELLS = 20
MIN_DISTANCE_M = 160
MIN_CONTRAST_DB = 1
CURRENT = 'current.json'
STATUS = 'refresh-status.json'
RTC_SCENE = re.compile(
    r'(?P<platform>S1[A-D])_IW_GRDH_1S[A-Z]{2}_(?P<start>\d{8}T\d{6})_\d{8}T\d{6}_'
    r'(?P<orbit>\d{6})_(?P<datatake>[0-9A-F]{6})_rtc'
)


def _catalogue(bounds, through):
    query = urlencode({'collections': COLLECTION, 'limit': 100,
                       'bbox': ','.join(str(value) for value in bounds),
                       'datetime': f'{(through - timedelta(days=45)).isoformat()}/{through.isoformat()}'})
    response = loads(source.curl_bytes(CATALOGUE + '?' + query))
    if any(link.get('rel') == 'next' for link in response['links']):
        raise ValueError('Radar catalogue pagination exceeded the pilot window')
    return [item for item in response['features'] if item['collection'] == COLLECTION]


def _token():
    response = loads(source.curl_bytes(TOKEN_URL))
    if source.instant(response['msft:expiry']) <= datetime.now(timezone.utc):
        raise ValueError('Sentinel-1 asset token has expired')
    return response['token']


def _track(item):
    p = item['properties']
    return p.get('platform'), p.get('sat:relative_orbit'), p.get('sat:orbit_state')


def _pairs(items):
    ready = [item for item in items if item['properties'].get('sar:instrument_mode') == 'IW'
             and 'vv' in item['assets'] and all(_track(item))]
    ready.sort(key=lambda item: (source.instant(item['properties']['datetime']), item['id']), reverse=True)
    for index, after in enumerate(ready):
        end = source.instant(after['properties']['datetime'])
        for before in ready[index + 1:]:
            gap = end - source.instant(before['properties']['datetime'])
            if gap > timedelta(days=24):
                break
            if gap >= timedelta(days=4) and _track(before) == _track(after):
                yield before, after


def _grid(poly):
    x0, y0, x1, y1 = poly.bounds
    west, south = floor(x0 / CELL) * CELL, floor(y0 / CELL) * CELL
    east, north = ceil(x1 / CELL) * CELL, ceil(y1 / CELL) * CELL
    return (west, south, east, north), ((north - south) // CELL, (east - west) // CELL), from_origin(west, north, CELL, CELL)


def _raster(item, token, bounds, dimensions, grid):
    href = item['assets']['vv']['href']
    remote = urlsplit(href)
    if remote.scheme != 'https' or remote.netloc != RASTER_HOST or remote.query:
        raise ValueError('Unexpected Sentinel-1 RTC file host')
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', GDAL_HTTP_CAINFO=certifi.where(),
                      GDAL_HTTP_TIMEOUT='25', GDAL_HTTP_MAX_RETRY='1',
                      CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tiff,.tif'):
        try:
            with rasterio.open(href + '?' + token) as dataset:
                window = from_bounds(*transform_bounds(GRID_CRS, dataset.crs, *bounds), dataset.transform)
                col, row = floor(window.col_off), floor(window.row_off)
                clip = Window(col, row, ceil(window.col_off + window.width) - col,
                              ceil(window.row_off + window.height) - row)
                if clip.width * clip.height > 1_000_000:
                    raise ValueError('Oversized Sentinel-1 field crop')
                raw = dataset.read(1, window=clip, boundless=True, masked=True).astype('float32').filled(np.nan)
                valid = np.isfinite(raw) & (raw > 0)
                power = np.full(dimensions, np.nan, dtype='float32')
                support = np.zeros(dimensions, dtype='float32')
                options = dict(src_transform=dataset.window_transform(clip), src_crs=dataset.crs,
                               dst_transform=grid, dst_crs=GRID_CRS, resampling=Resampling.average)
                reproject(np.where(valid, raw, np.nan), power, src_nodata=np.nan, dst_nodata=np.nan, **options)
                reproject(valid.astype('float32'), support, **options)
        except (rasterio.errors.RasterioError, OSError):
            # GDAL errors can contain the temporary asset token.
            raise OSError('Sentinel-1 RTC crop could not be downloaded') from None
    power[support < 0.8] = np.nan
    return power


def _select_points(change, inside):
    if min(change.shape) < PATCH:
        return None
    windows = np.lib.stride_tricks.sliding_window_view(np.abs(change), (PATCH, PATCH))
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', message='All-NaN slice encountered', category=RuntimeWarning)
        medians = np.nanmedian(windows, axis=(-2, -1))
    radius = PATCH // 2
    eligible = inside[radius:-radius, radius:-radius] & np.isfinite(change[radius:-radius, radius:-radius])
    eligible &= np.isfinite(windows).sum(axis=(-2, -1)) >= MIN_PATCH_CELLS
    cells = np.argwhere(eligible)
    if len(cells) < 2:
        return None
    values = medians[eligible]
    low, high = np.quantile(values, [.2, .8])
    targets = np.argsort(np.abs(values - high), kind='stable')
    for target in targets:
        distant = np.sum((cells - cells[target]) ** 2, axis=1) * CELL ** 2 >= MIN_DISTANCE_M ** 2
        candidates = np.flatnonzero(distant & (values <= values[target] - MIN_CONTRAST_DB))
        if len(candidates):
            reference = candidates[np.argmin(np.abs(values[candidates] - low))]
            return [tuple(int(v) for v in cells[index] + radius) for index in (target, reference)]
    return None


def _image(change, cells, ring, grid):
    magnitude = np.abs(change)
    scale_limit = max(1, np.nanquantile(magnitude, .95))
    strength = np.clip(np.nan_to_num(magnitude) / scale_limit, 0, 1)
    colours = np.array([[236, 244, 239], [142, 188, 164], [29, 99, 77]])
    rgb = np.stack([np.interp(strength, [0, .5, 1], band) for band in colours.T], axis=-1).astype('uint8')
    rgb[~np.isfinite(change)] = (247, 247, 243)
    height, width = change.shape
    factor = max(2, 440 // max(height, width))
    image = Image.fromarray(rgb).resize((width * factor, height * factor), Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(image)
    to_pixels = ~grid
    draw.line([(u * factor, v * factor) for u, v in (to_pixels * p for p in ring)], fill='#294135', width=2)
    font = ImageFont.load_default(size=17)
    for label, (row, col) in zip(('A', 'B'), cells):
        x, y = (col + .5) * factor, (row + .5) * factor
        draw.ellipse((x - 13, y - 13, x + 13, y + 13), fill='#1b3e31', outline='white', width=2)
        draw.text((x, y), label, fill='white', font=font, anchor='mm')
    stream = BytesIO()
    image.save(stream, format='PNG')
    return stream.getvalue()


def _write(root, name, data):
    path = root / name
    temporary = path.with_suffix('.json.tmp')
    source.dump(temporary, data)
    temporary.replace(path)


def _read(root, name):
    try:
        return source.read(root / name)
    except FileNotFoundError:
        return None


def _acquired(item):
    return source.instant(item['properties']['datetime'])


def _scene_ids(pair):
    return tuple(item['id'] for item in pair)


def _acquisition_id(scene_id):
    # Adjacent, overlapping RTC slices from the same datatake may have
    # different timestamps. Treat them as one observation of this field.
    match = RTC_SCENE.fullmatch(scene_id)
    return match.group('platform', 'orbit', 'datatake') if match else (scene_id,)


def _previous_acquisition(previous, items):
    before_id, after_id = previous['scenes']
    if not all(isinstance(identifier, str) and identifier for identifier in (before_id, after_id)):
        raise ValueError('Published Sentinel-1 scene identifiers are invalid')
    if before_id == after_id:
        raise ValueError('Published Sentinel-1 pair repeats a scene')
    # Older publications lack an exact timestamp. Use the catalogue entry
    # for the same scene, or the acquisition start encoded in its RTC ID.
    match = RTC_SCENE.fullmatch(after_id)
    start = (datetime.strptime(match['start'], '%Y%m%dT%H%M%S').replace(tzinfo=timezone.utc)
             if match else None)
    known = next((_acquired(item) for item in items if item['id'] == after_id), None)
    recorded = source.instant(previous['afterAt']) if 'afterAt' in previous else None
    if recorded is not None:
        if known is not None and known != recorded:
            raise ValueError('Published timestamp does not match the Sentinel-1 scene')
        if start is not None and not start <= recorded <= start + timedelta(minutes=1):
            raise ValueError('Published timestamp does not match the Sentinel-1 scene')
    acquired = recorded or known or start
    if acquired is None:
        raise ValueError('Published Sentinel-1 acquisition time is unknown')
    return acquired


def _patch_change(change, cell):
    row, col = cell
    radius = PATCH // 2
    patch = change[row - radius:row + radius + 1, col - radius:col + radius + 1]
    return float(np.nanmedian(np.abs(patch)))


def _new_pairs(pairs, after_at, after_id):
    same_pass = _acquisition_id(after_id)
    return [pair for pair in pairs if _acquired(pair[1]) > after_at
            and _acquisition_id(pair[1]['id']) != same_pass]


def _signature(pairs):
    return digest([_scene_ids(pair) for pair in pairs])


def _sample(root, pairs, field, outline, now, previous=None):
    poly = transform(outline, Transformer.from_crs(4326, GRID_CRS, always_xy=True).transform, interleaved=False)
    bounds, dimensions, grid = _grid(poly)
    mask = geometry_mask([geometry.mapping(poly)], out_shape=dimensions, transform=grid, invert=True)
    inner = geometry_mask([geometry.mapping(poly.buffer(-field['properties']['working_band_m']))],
                          out_shape=dimensions, transform=grid, invert=True)
    to_gps = Transformer.from_crs(GRID_CRS, 4326, always_xy=True)
    token = _token()
    rasters = {}
    for before, after in pairs:
        for item in (before, after):
            if item['id'] not in rasters:
                rasters[item['id']] = _raster(item, token, bounds, dimensions, grid)
        one, two = rasters[before['id']], rasters[after['id']]
        common = mask & np.isfinite(one) & np.isfinite(two)
        if common.sum() < .8 * mask.sum():
            continue
        change = np.full(dimensions, np.nan, dtype='float32')
        change[common] = 10 * (np.log10(two[common]) - np.log10(one[common]))
        cells = _select_points(change, inner)
        saved = {'comparison': None, 'checkedAt': now.isoformat(), 'afterAt': _acquired(after).isoformat(),
                 'scenes': list(_scene_ids((before, after))), 'track': _track(after),
                 'commonCells': int(common.sum()), 'totalCells': int(mask.sum())}
        enriching = previous is not None and saved['scenes'] == previous['scenes']
        if cells:
            points = []
            for key, (row, col) in zip(('A', 'B'), cells):
                longitude, latitude = to_gps.transform(*(grid * (col + .5, row + .5)))
                points.append({'id': key, 'latitude': round(latitude, 7), 'longitude': round(longitude, 7)})
            if enriching:
                # The old comparison and map identify already assigned points.
                # Keep them intact when attaching statistics to the same pair.
                comparison = previous['comparison']
                if comparison is None or comparison['points'] != points:
                    raise ValueError('The published Sentinel-1 points could not be reproduced')
                saved['comparison'] = comparison
            else:
                raster = _image(change, cells, poly.exterior.coords, grid)
                days = [_acquired(item).astimezone(FIELD_TIME).date().isoformat() for item in (before, after)]
                identifier = digest({'scenes': saved['scenes'], 'points': points,
                                     'image': sha256(raster).hexdigest()})[:32]
                saved['comparison'] = {'id': identifier, 'beforeDate': days[0], 'afterDate': days[1], 'points': points}
                folder = root / 'maps'
                folder.mkdir(exist_ok=True)
                temporary_map = folder / (identifier + '.tmp')
                temporary_map.write_bytes(raster)
                temporary_map.replace(folder / (identifier + '.png'))
            strong, reference = (_patch_change(change, cell) for cell in cells)
            saved['signal'] = {'afterAt': saved['afterAt'], 'changeDb': strong, 'contrastDb': strong - reference}
        elif enriching and previous['comparison'] is not None:
            raise ValueError('The published Sentinel-1 points could not be reproduced')
        return saved
    return None


def _check(root, now, last_signature):
    previous = _read(root, CURRENT)
    field = next(feature for feature in source.read(CONTOURS)['features'] if feature['properties']['id'] == FIELD)
    outline = geometry.shape(field['geometry'])
    items = [item for item in _catalogue(outline.bounds, now) if _acquired(item) <= now]
    pairs = list(_pairs(items))
    if previous is not None:
        last = _previous_acquisition(previous, items)
        previous_ids = tuple(previous['scenes'])
        candidates = _new_pairs(pairs, last, previous_ids[1])
        if 'signal' not in previous and previous['comparison'] is not None:
            candidates.extend(pair for pair in pairs if _scene_ids(pair) == previous_ids)
        pairs = candidates
    signature = _signature(pairs)
    if previous is not None and (not pairs or last_signature == signature):
        return previous, signature, False
    if not pairs:
        raise ValueError('No matching Sentinel-1 RTC pair for R11')
    saved = _sample(root, pairs, field, outline, now, previous)
    if saved is None:
        if previous is None:
            raise ValueError('No Sentinel-1 RTC pair covers enough of R11')
        return previous, signature, False
    _write(root, CURRENT, saved)
    # Candidates newer than the result were already attempted during this check.
    # Key the next check to those that are still newer than the saved acquisition.
    future = _new_pairs(pairs, source.instant(saved['afterAt']), saved['scenes'][1])
    return saved, _signature(future), True


def refresh(root, now=None):
    started = now or datetime.now(timezone.utc)
    root = Path(root).resolve()
    with update_lock(root):
        try:
            previous_status = _read(root, STATUS)
        except ValueError:
            previous_status = None
        if not isinstance(previous_status, dict):
            previous_status = {}
        status = {'state': 'updating', 'startedAt': started.isoformat(),
                  'checkedAt': previous_status.get('checkedAt'), 'candidateHash': previous_status.get('candidateHash'),
                  'message': 'Проверяем доступные снимки Sentinel‑1.'}
        _write(root, STATUS, status)
        try:
            saved, signature, updated = _check(root, started, status['candidateHash'])
        except Exception:
            _write(root, STATUS, {**status, 'state': 'error', 'checkedAt': (now or datetime.now(timezone.utc)).isoformat(),
                                  'message': 'Не удалось проверить снимки Sentinel‑1. Доступно последнее сохранённое сравнение.'})
            raise
        message = ('Сравнение снимков Sentinel‑1 обновлено.' if updated else
                   'Каталог Sentinel‑1 проверен. Новой пригодной пары снимков для R11 нет.')
        _write(root, STATUS, {**status, 'state': 'ready', 'checkedAt': (now or datetime.now(timezone.utc)).isoformat(),
                              'candidateHash': signature, 'message': message})
        return saved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(refresh(args.root))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f'Не удалось обновить снимки Sentinel-1. {error}\n')


if __name__ == '__main__':
    main()
