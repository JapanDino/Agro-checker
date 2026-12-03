"""Read-only AgroMon inspection history. Imported visits stay separate from the live journal."""

from .sector_refresh import read


FILENAME = 'archive-inspections-2024.json'


def load(directory):
    path = directory / FILENAME
    if not path.is_file():
        return []
    archive = read(path)
    if archive.get('schema_version') != 1:
        raise ValueError('Неизвестный формат архива осмотров АгроМон')
    return archive['visits']
