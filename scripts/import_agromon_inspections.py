"""Import AgroMon inspections and the optional materials summary into the local archive."""

import argparse
from datetime import date, datetime, time
from hashlib import sha256
from io import BytesIO
from itertools import takewhile
from pathlib import Path
import re
import sys

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agro_checker import archive_inspections, sensor_siting
from import_farm_seasons import DEFAULT_DIRECTORY, save_json


BROWN_RUST = re.compile(r'^\d+\.\s*Возбудитель листовой \(бурой\) ржавчины пшеницы\.', re.I)
UNCERTAIN = re.compile(r'предполож|подозрен|возможно|похож|не (?:обнаруж|подтверж)', re.I)


def import_inspections(source, directory):
    raw = source.read_bytes()
    fields = sensor_siting.field_list(sensor_siting.imported_boundaries(directory))
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        lines = workbook['Scout'].values
        names = next(lines)
        columns = {key: names.index(key) for key in (
            'Поле', 'Площадь поля', 'Культура', 'Дата осмотра', 'Время осмотра',
            'Фаза вегетации', 'Комментарии', 'Проблемы', 'Рекомендации',
        )}
        visits = []
        seen = set()
        for line, values in enumerate(lines, 2):
            if not any(value is not None for value in values):
                continue
            row = {key: values[index] for key, index in columns.items()}
            number = str(row['Поле']).strip()
            area = row['Площадь поля']
            observed = row['Дата осмотра']
            clock = row['Время осмотра']
            crop = str(row['Культура'] or '').strip()
            if type(area) not in (int, float) or not isinstance(observed, date) or observed.year != 2024 or not crop:
                raise ValueError(f'Scout, строка {line}: неверная площадь, дата или культура')
            if isinstance(observed, datetime):
                observed = observed.date()
            if not isinstance(clock, time):
                raise ValueError(f'Scout, строка {line}: нет времени осмотра')
            matches = [f for f in fields if f['field'] == number and abs(f['area_ha'] - area) <= .051]
            if len(matches) != 1:
                raise ValueError(f'Scout, строка {line}: номер и площадь не определяют один участок')
            fid = matches[0]['id']
            key = (fid, observed, clock)
            if key in seen:
                raise ValueError(f'Scout, строка {line}: повторная запись')
            seen.add(key)
            problems = str(row['Проблемы'] or '').strip()
            rust = next((issue.strip() for issue in problems.splitlines()
                         if BROWN_RUST.match(issue.strip()) and not UNCERTAIN.search(issue)), None)
            finding = {'disease': 'brown_rust', 'result': 'focus', 'description': rust} if (
                crop.casefold() == 'озимая пшеница' and rust
            ) else None
            visits.append({
                'fid': fid, 'field': number, 'area_ha': area, 'crop': crop,
                'observed_on': observed.isoformat(), 'time': clock.isoformat(),
                'phase': row['Фаза вегетации'], 'notes': row['Комментарии'], 'problems': problems,
                'recommendation': row['Рекомендации'], 'finding': finding, 'source_row': line,
            })
    finally:
        workbook.close()
    if not visits:
        raise ValueError('В Scout нет осмотров')
    visits.sort(key=lambda row: (row['observed_on'], row['time'], row['fid']))
    save_json(directory / archive_inspections.FILENAME, {
        'schema_version': 1, 'source': source.name, 'source_sha256': sha256(raw).hexdigest(), 'visits': visits,
    })
    return visits


def import_materials(source, directory):
    raw = source.read_bytes()
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        rows = workbook['Сводная информация'].values
        if next(rows)[:3] != ('Культуры 2025', 'Площадь под культурой 2025, га', 'Количество полей под культурой'):
            raise ValueError('Не найдена сводка использования материалов за 2025 год')
        crops = [{'crop': crop, 'area_ha': area, 'fields': fields, 'spraying_pct': operations}
                 for crop, area, fields, _, operations, *_ in takewhile(lambda row: row[0], rows)]
    finally:
        workbook.close()
    if not crops:
        raise ValueError('В сводке использования материалов нет культур')
    save_json(directory / 'materials-2025.json', {
        'source': source.name, 'source_sha256': sha256(raw).hexdigest(), 'crops': crops,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workbook', type=Path)
    parser.add_argument('--materials', type=Path)
    parser.add_argument('--directory', type=Path, default=DEFAULT_DIRECTORY)
    args = parser.parse_args()
    visits = import_inspections(args.workbook, args.directory)
    if args.materials:
        import_materials(args.materials, args.directory)
    print(f'AgroMon 2024: {len(visits)} inspections on {len({row["fid"] for row in visits})} parcels')


if __name__ == '__main__':
    main()
