"""Collect the same 00 UTC ECMWF runs used by the interactive farm outlook."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import gzip
import json
from pathlib import Path
import sys
from time import sleep
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agro_checker import field_outlook as outlook

CACHE = ROOT/'tmp/field-outlook/ifs'
FIRST, LAST = date(2024, 4, 1), date(2026, 11, 10)


def fetch(day):
    path = CACHE/(day.isoformat()+'.json')
    if path.exists():
        return json.loads(path.read_bytes())
    for attempt in range(3):
        try:
            row = outlook.download_run(day)
            break
        except (HTTPError, URLError, OSError, ValueError) as error:
            if getattr(error, 'code', None) in (400, 404) or attempt == 2:
                print(day, type(error).__name__, str(error)[:120], flush=True)
                return None
            sleep(65 if getattr(error, 'code', None) == 429 else 2**attempt)
    temp = path.with_suffix('.part')
    temp.write_text(json.dumps(row, separators=(',', ':')), encoding='utf-8')
    temp.replace(path)
    sleep(.45)
    return row


def main():
    CACHE.mkdir(parents=True, exist_ok=True)
    days = [FIRST+timedelta(days=i) for i in range((LAST-FIRST).days+1)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = []
        for i, row in enumerate(pool.map(fetch, days), 1):
            if row is not None:
                rows.append(row)
            if i % 100 == 0:
                print('Runs inspected', i, '/', len(days), flush=True)
    if len(rows) < .95*len(days):
        raise ValueError('Too many missing runs to publish this archive')
    content = ''.join(json.dumps(r, separators=(',', ':'))+'\n' for r in rows).encode()
    outlook.ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    stage = outlook.ARCHIVE.with_suffix('.part')
    stage.write_bytes(gzip.compress(content, compresslevel=9, mtime=0))
    stage.replace(outlook.ARCHIVE)
    print('Published', len(rows), 'out of', len(days), 'single runs', flush=True)


if __name__ == '__main__':
    main()
