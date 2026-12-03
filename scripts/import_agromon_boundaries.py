"""Import the reviewed vector boundaries from the local 2025 Agromon PDF export."""
import argparse
from hashlib import sha256
from io import BytesIO
import math
from pathlib import Path
import sys
from zipfile import ZipFile

import numpy as np
from pypdf import PdfReader
from pypdf.generic import ContentStream
import rasterio
from shapely import make_valid, transform
from shapely.geometry import Polygon, mapping
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agro_checker import sensor_siting as siting
from agro_checker.farm_context_analysis import masks, soil_weights, weighted
from agro_checker.scouting_field_context import DEFAULT_DIRECTORY
from agro_checker.sector_refresh import read, sha
from import_farm_seasons import read_rows, save_json


PDF_HASH = '754a5a1793c5bde53507b99c1967804c17eaeb257cd6d3bf7aa4ba30ca750b0d'
MAP_MEMBER = 'Карта полей 2025.pdf'
# Number labels were read from the rendered PDF in the order of its filled paths.
FIELD_NUMBERS = (35, 34, 33, 25, 24, 23, 22, 22, 21, 21, 20, 19, 19, 18, 17, 15, 14, 13,
                 31, 32, 32, 29, 26, 30, 27, 16, 8, 9, 10, 11, 6, 5, 36, 4, 4, 2, 3, 3,
                 1, 7, 12, 37, 21, 28)
CROPS = {(0, .62, .28): 'Озимая пшеница', (.48, .51, 1): 'Соя', (1, 0, 0): 'Кукуруза',
         (.07, .2, 1): 'Озимый рапс', (1, .25, 1): 'Подсолнечник'}
RECONSTRUCTION = siting.farm_scouting.R
CONTEXT = siting.farm_scouting.D
# The PDF-to-reference fit was checked on nine landmarks (up to 2.6 PDF pixels).
# At about 18 m per PDF pixel, keep a 50 m inset before selecting DSM cells.
BOUNDARY_INSET_M = 50


def pdf_fields(pdf):
    """Read filled polygon paths. Later fills in this form are number label glyphs."""
    reader = PdfReader(BytesIO(pdf))
    page = reader.pages[0]
    form = page['/Resources']['/XObject']['/x7']
    operations = ContentStream(form, reader).operations
    for args, op in operations:
        if op == b'rg':
            color = tuple(round(float(n), 2) for n in args)
            rings = []
        elif op == b'm':
            ring = [tuple(map(float, args))]
        elif op == b'l':
            ring.append(tuple(map(float, args)))
        elif op == b'h' and len(ring) >= 3:
            rings.append(make_valid(Polygon(ring)))
        elif op == b'f' and rings:
            yield color, unary_union(rings)


def import_boundaries(archive_path, directory, context_directory):
    package_path = directory/'scouting-import.json'
    package = read(package_path)
    with ZipFile(archive_path, metadata_encoding='cp866') as archive:
        pdf = archive.read(MAP_MEMBER)
        header, _, *rows = read_rows(archive, 'Севооборот', sheet='Севооборот')
    if sha256(pdf).hexdigest() != PDF_HASH or package['sources']['map']['sha256'] != PDF_HASH:
        raise ValueError('The PDF export differs from the reviewed map')
    alignment = package['alignment']
    files = {Path(item['path']).name: item['sha256'] for item in alignment['repository_evidence']}
    for name in ('registration.json', 'satellite-reference.json', 'approximate-areas.geojson'):
        if sha(RECONSTRUCTION/name) != files.get(name):
            raise ValueError(f'The reviewed map registration has changed: {name}')
    matrix = np.array(read(RECONSTRUCTION/'registration.json')['matrix_source_to_reference'])
    reference = read(RECONSTRUCTION/'satellite-reference.json')
    e = reference['extent']
    dx, dy = (e['xmax']-e['xmin'])/reference['width'], (e['ymax']-e['ymin'])/reference['height']
    a, _, _, d, tx, ty = alignment['matrix']
    scale = alignment['render_size_px'][0]/2631

    def to_wgs84(points):
        # Page transformation for /x7, followed by the reviewed map-to-map alignment.
        px = (points*.5625+[89.510306, 89.25])*scale
        source = (px-[tx, ty])/[a, d]
        rx, ry = (source @ matrix[:, :2].T+matrix[:, 2]).T
        return np.column_stack(siting.MERC_TO_GEO.transform(e['xmin']+rx*dx, e['ymax']-ry*dy))

    rotation = [(str(row[1]), row[2], row[header.index('2025')]) for row in rows if row[1] is not None]
    features = []
    ids = set()
    dem_path = context_directory/'dem/surface.tif'
    if sha(dem_path) != read(context_directory/'dem/manifest.json')['surface_sha256']:
        raise ValueError('The local DSM failed its checksum')
    soil_paths = [context_directory/'soil'/name for name in ('clay_0-5cm_mean.tif', 'phh2o_0-5cm_mean.tif')]
    with rasterio.open(dem_path) as dem, rasterio.open(soil_paths[0]) as clay, rasterio.open(soil_paths[1]) as ph:
        if dem.crs.to_epsg() != 32637:
            raise ValueError('Unexpected DSM projection')
        height = dem.read(1, masked=True).astype(float).filled(np.nan)
        soils = [(r, r.read(1, masked=True).astype(float).filled(np.nan)/10) for r in (clay, ph)]
        for field, (color, pdf_polygon) in zip(FIELD_NUMBERS, pdf_fields(pdf)):
            geo = transform(pdf_polygon, to_wgs84)
            poly = transform(geo, siting.TO_UTM.transform, interleaved=False)
            hectares = poly.area/10000
            match, = [area for name, area, crop in rotation
                      if name == str(field) and crop == CROPS[color] and abs(hectares-area)/area <= .02]
            fid = f'A{field:02d}-{round(match*10)}'
            if fid in ids or not poly.is_valid or poly.geom_type != 'Polygon':
                raise ValueError(f'Invalid or duplicate geometry for {fid}')
            ids.add(fid)
            indices = masks([('field', poly), ('core', poly.buffer(-BOUNDARY_INSET_M))], dem.transform, dem.shape)
            values = height.ravel()
            base = values[indices['field']]
            base = base[np.isfinite(base)]
            spread = np.quantile(base, [.1, .9]).tolist() if len(base) >= 10 else None
            cells = indices['core'][np.isfinite(values[indices['core']])]
            core = values[cells]
            core_spread = np.quantile(core, [.1, .9]).tolist() if len(core) >= 10 else None
            candidates = []
            used = []
            if core_spread and core_spread[1]-core_spread[0] >= 1:
                for kind, quantile in [('low', .1), ('high', .9)]:
                    target = core_spread[0 if quantile == .1 else 1]
                    for index in np.argsort(abs(core-target)):
                        row, col = np.unravel_index(cells[index], height.shape)
                        x, y = rasterio.transform.xy(dem.transform, row, col)
                        if any(math.hypot(x-u, y-v) < 100 for u, v in used):
                            continue
                        used.append((x, y))
                        candidates.append({'kind': kind, 'utm_x': float(x), 'utm_y': float(y),
                                           'surface_height_m': float(core[index])})
                        break
            soil = {}
            for key, (raster, array) in zip(('clay_0_5cm_pct', 'ph_0_5cm'), soils):
                indices, weights = soil_weights(poly, raster)
                soil[key] = weighted(array, indices, weights)
            features.append({'type': 'Feature', 'geometry': mapping(geo),
                             'properties': {'id': fid, 'field': str(field), 'area_ha': match,
                                            'crop_2025': CROPS[color], 'boundary_confirmed': False,
                                            'dsm': {'base_p10_p90_m': spread, 'core_p10_p90_m': core_spread},
                                            'candidate_sites': candidates,
                                            'soil': soil}})
    if len(ids) != len(rotation) or len(features) != len(FIELD_NUMBERS):
        raise ValueError('The PDF boundaries do not cover the field register one-to-one')
    features.sort(key=lambda item: (int(item['properties']['field']), item['properties']['area_ha']))
    save_json(directory/'sensor-boundaries.geojson', {
        'type': 'FeatureCollection', 'schema_version': 1, 'source': MAP_MEMBER, 'source_sha256': PDF_HASH,
        'scouting_import_sha256': sha(package_path), 'boundary_inset_m': BOUNDARY_INSET_M,
        'features': features})
    print(f'Imported {len(features)} approximate boundaries')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--directory', type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument('--context-directory', type=Path, default=CONTEXT)
    args = parser.parse_args()
    import_boundaries(args.archive, args.directory, args.context_directory)
