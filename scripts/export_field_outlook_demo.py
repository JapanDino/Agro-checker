"""Build a self-contained jury example with the workstation's actual component."""
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agro_checker.field_outlook import MSK, overview
from agro_checker.field_store import FieldStore

OUT = ROOT/'outputs/grid-final/AgroPulse-field-outlook.html'


def main():
    with TemporaryDirectory() as temp:
        # Empty context ensures that only public forecasts and aggregate model metrics travel.
        data = overview(FieldStore(temp), Path(temp), issue='2026-03-04',
                        now=datetime(2026,12,4,0,0,tzinfo=MSK))
    styles = (ROOT/'web/workstation/workstation.css').read_text(encoding='utf-8')
    start = styles.index('field-outlook{')
    stop = styles.index('field-outlook details{',start)
    component_style = styles[start:styles.index('}', stop)+1]
    script = (ROOT/'web/workstation/field-outlook.js').read_text(encoding='utf-8')
    data = json.dumps(data, ensure_ascii=False, separators=(',', ':')).replace('<','\\u003c')
    page = '''<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>AgroPulse · План полевых проверок</title>
<style>
:root{--line:#c5d3c7;--line-strong:#91a694;--r-sm:5px;color:#172c21;background:#f3f6f0;font:16px/1.5 system-ui,sans-serif}
*{box-sizing:border-box}body{max-width:960px;margin:0 auto;padding:clamp(12px,4vw,48px)}main{border:1px solid var(--line);border-radius:14px;background:white;padding:clamp(14px,3.5vw,38px)}
h1{margin:0 0 .3em;font-size:clamp(1.7rem,6vw,2.7rem)}h2{font-size:clamp(1.25rem,4vw,1.7rem);margin:.7em 0}
header p,.hint,.fo-status{color:#455a4d}header{border-bottom:1px solid var(--line);padding-bottom:12px}
button,summary,input{font:inherit}button,summary{cursor:pointer}button{background:white;border:1px solid #799880;border-radius:5px;padding:6px 12px;color:#20362a}
summary{color:#245838}a{color:#176245}summary:focus-visible,button:focus-visible,input:focus-visible{outline:3px solid #527fb6;outline-offset:2px}
.fo-days article{background:#fbfcfa}.fo-days article.fo-cold{background:#fffaf2}
''' + component_style + '''</style>
<main><header><h1>AgroPulse</h1><p>Архивный пример для финала GRID · Сектор хозяйства · Выпуск 4 марта 2026 года</p></header>
<field-outlook></field-outlook></main><script type="application/json" id="outlook-example">''' + data + '</script><script>'+script+'</script></html>\n'
    OUT.write_text(page,encoding='utf-8',newline='\n')


if __name__ == '__main__':
    main()
