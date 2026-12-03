"""Import local Agromon weather and crop rotation exports from a Gmail ZIP."""
import argparse
from datetime import date, datetime, timedelta
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from openpyxl import load_workbook


DEFAULT_DIRECTORY = Path(__file__).resolve().parents[1] / 'data/agromon-private/gmail-2026-11-12'
YEARS = ('2026', '2027')


def read_rows(archive, prefix, includes='', sheet=None):
    matches = [name for name in archive.namelist()
               if name.startswith(prefix) and includes in name and name.endswith('.xlsx')]
    if len(matches) != 1:
        raise ValueError(f'Expected one workbook matching {prefix} {includes}')
    workbook = load_workbook(BytesIO(archive.read(matches[0])), read_only=True, data_only=True)
    try:
        return list((workbook[sheet] if sheet else workbook.active).values)
    finally:
        workbook.close()


def read_weather(archive):
    columns, *source_rows = read_rows(archive, 'История погоды', '2021-01-01')
    if columns[0] != 'День' or not source_rows:
        raise ValueError('Missing daily weather data')
    rows = sorted(([row[0].date().isoformat() if isinstance(row[0], datetime)
                    else date.fromisoformat(str(row[0])).isoformat(), *row[1:]]
                   for row in source_rows if row[0] is not None), key=lambda row: row[0])
    first = date.fromisoformat(rows[0][0])
    if any(row[0] != (first + timedelta(days=offset)).isoformat() for offset, row in enumerate(rows)):
        raise ValueError('Duplicate or missing days in the weather export')
    return {'scope': 'farm_context', 'first_date': rows[0][0], 'last_date': rows[-1][0],
            'columns': columns, 'rows': rows}


def read_rotation(archive):
    header, columns, *rows = read_rows(archive, 'Севооборот', sheet='Севооборот')
    if columns[:3] != (None, None, None) or header[1:3] != ('Наименование поля', 'Площадь, га'):
        raise ValueError('Unexpected crop rotation field columns')
    rotation = {}
    for year in YEARS:
        start = header.index(year)
        if columns[start:start + 3] != ('Культура', 'Сорт/гибрид', 'Урожайность, ц/га'):
            raise ValueError(f'Unexpected crop rotation columns for {year}')
        rotation[year] = []
        for row in rows:
            crop, variety, yield_value = row[start:start + 3]
            if not crop:
                continue
            field = str(row[1]).strip() if row[1] is not None else ''
            if not field:
                raise ValueError(f'Missing field number for {year}')
            # The source repeats some field numbers for parcels of different areas.
            rotation[year].append({'field': field, 'area_ha': row[2], 'crop': crop,
                                   'variety': variety, 'yield_centners_ha': yield_value})
    return rotation


def save_json(path, payload):
    content = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, encoding='utf-8', mode='w', delete=False) as temp:
        temp_path = Path(temp.name)
        temp.write(content)
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--directory', type=Path, default=DEFAULT_DIRECTORY)
    args = parser.parse_args()
    with ZipFile(args.archive, metadata_encoding='cp866') as archive:
        weather = read_weather(archive)
        rotation = read_rotation(archive)
    # Keep the provenance and quality metadata on an identical, previously imported series.
    weather_path = args.directory / 'weather-daily.json'
    previous = json.loads(weather_path.read_text(encoding='utf-8')) if weather_path.is_file() else {}
    if not all(previous.get(key) == value for key, value in {**weather, 'columns': list(weather['columns'])}.items()):
        save_json(weather_path, weather)
    save_json(args.directory / 'crop-rotation.json', rotation)
    print(f"Weather: {len(weather['rows'])} days, {weather['first_date']} to {weather['last_date']}")
    for year, fields in rotation.items():
        print(f'Crop rotation {year}: {len(fields)} fields')


if __name__ == '__main__':
    main()
