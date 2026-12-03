"""Wet-hour estimation from completed hourly weather, shared by training and the pilot."""
from functools import lru_cache
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / 'models/wetness-v2'
MISSING = -999.0


def lag(values, n):
    result = np.full(len(values), np.nan)
    if len(values) > n:
        result[n:] = values[:-n]
    return result


def trailing(values, width, kind):
    """Window ends at the current hour. A gap invalidates the whole window."""
    result = np.full(len(values), np.nan)
    if len(values) < width:
        return result
    windows = np.lib.stride_tricks.sliding_window_view(values, width)
    if kind == 'max':
        result[width - 1:] = windows.max(axis=1)
    else:
        total = np.r_[0., np.cumsum(np.nan_to_num(values))]
        missing = np.r_[0, np.cumsum(~np.isfinite(values))]
        result[width - 1:] = np.where(missing[width:] == missing[:-width],
                                      total[width:] - total[:-width], np.nan)
    return result


def weather_features(timestamps, temperature, humidity, rain, latitude, longitude, extra=None):
    stamps = np.asarray(timestamps, dtype='datetime64[s]')
    if len(stamps) == 0 or np.any(np.isnat(stamps)) or np.any(np.diff(stamps) != np.timedelta64(1, 'h')):
        raise ValueError('Требуется непрерывная почасовая сетка времени.')
    temp, rh, mm = (np.array(v, dtype=float, copy=True) for v in (temperature, humidity, rain))
    if any(v.shape != stamps.shape for v in (temp, rh, mm)) or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError('Проверьте длину рядов и координаты станции.')
    for v, low, high in [(temp, -70, 60), (rh, 0, 100), (mm, 0, 500)]:
        v[~np.isfinite(v) | (v < low) | (v > high)] = np.nan
    usable = np.isfinite(temp) & np.isfinite(rh) & np.isfinite(mm)
    hr = stamps.astype('datetime64[h]').astype('int64') % 24
    day = (stamps.astype('datetime64[D]') - stamps.astype('datetime64[Y]').astype('datetime64[D]')).astype(int)
    seasonal = 2 * np.pi * (day + 1 - 81) / 365.25
    declination = np.deg2rad(23.44) * np.sin(seasonal)
    solar = (hr + longitude / 15 - 12) * np.pi / 12
    lat = np.deg2rad(latitude)
    elevation = np.sin(lat) * np.sin(declination) + np.cos(lat) * np.cos(declination) * np.cos(solar)
    deficit = 0.6108 * np.exp(17.27 * temp / (temp + 237.3)) * (1 - rh / 100)
    cols = {'temperature': temp, 'humidity': rh, 'rain': np.log1p(mm), 'vpd': deficit,
            'solar_height': elevation, 'solar_phase': np.sin(solar), 'season_sin': np.sin(seasonal),
            'season_cos': np.cos(seasonal)}
    for h in (1, 3, 6):
        cols[f'temp_delta_{h}'] = temp - lag(temp, h)
        cols[f'rh_delta_{h}'] = rh - lag(rh, h)
    for h in (3, 6, 12, 24):
        cols[f'rain_{h}'] = np.log1p(trailing(mm, h, 'sum'))
        cols[f'mean_vpd_{h}'] = trailing(deficit, h, 'sum') / h
        cols[f'mean_rh_{h}'] = trailing(rh, h, 'sum') / h
    for h in (24, 72, 168):
        cols[f'from_recent_peak_rh_{h}'] = trailing(rh, h, 'max') - rh
    if extra is not None:
        if len(extra) not in (2, 4):
            raise ValueError('Проверьте набор дополнительных метеоизмерений.')
        channels = [np.array(v, dtype=float, copy=True) for v in extra]
        for v, (low, high) in zip(channels, [(0, 1550), (0, 100), (-70, 80), (0, 1)]):
            v[~np.isfinite(v) | (v > high) | (v < low)] = np.nan
            usable &= np.isfinite(v)
        radiation, wind = channels[:2]
        cols.update(sunlight=radiation, wind=wind)
        if len(channels) == 4:
            cols.update(ground_air=channels[2]-temp, soil_water=channels[3])
        for h in (3, 6, 12):
            cols[f'mean_radiation_{h}'] = trailing(radiation, h, 'sum') / h
            cols[f'mean_wind_{h}'] = trailing(wind, h, 'sum') / h
    matrix = np.column_stack(list(cols.values())).astype('float32')
    matrix[~np.isfinite(matrix)] = MISSING
    return list(cols), matrix, usable


@lru_cache(maxsize=4)
def load_model(mode):
    if mode not in ('station', 'station_extended', 'grid', 'seamless'):
        raise ValueError('Неизвестный источник погоды.')
    return json.loads((MODEL_DIR / f'{mode}.json').read_bytes())


def probabilities(model, names, matrix):
    if model['features'] != names:
        raise ValueError('Версия признаков расходится с версией модели.')
    logits = np.zeros(len(matrix))
    for tree in model['trees']:
        index = np.zeros(len(matrix), dtype=np.int32)
        for level, (column, threshold) in enumerate(tree['splits']):
            index |= (matrix[:, column] > np.float32(threshold)).astype(np.int32) << level
        logits += np.asarray(tree['values'])[index]
    logits = np.clip(model['scale'] * logits + model['bias'], -40., 40.)
    return 1 / (1 + np.exp(-logits))


def predict(model, timestamps, temperature, humidity, rain, latitude, longitude, extra=None):
    names, matrix, valid = weather_features(timestamps, temperature, humidity, rain, latitude, longitude, extra)
    result = probabilities(model, names, matrix)
    result[~valid] = np.nan
    return result
