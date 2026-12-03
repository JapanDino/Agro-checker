/* Exercises the real training API in a disposable journal on an ephemeral port. */
const assert = require('node:assert/strict');
const path = require('node:path');
const {existsSync} = require('node:fs');
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const {once} = require('node:events');
const {chromium} = require('playwright');

const repository = path.resolve(__dirname, '../../..');
const day = '2027-05-17';
const field = '/api/workstation/field20';
const serverProgram = `
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from agro_checker.scouting_server import make_server

with TemporaryDirectory() as directory, make_server(Path(directory), 0) as server:
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    print(f'http://127.0.0.1:{server.server_port}', flush=True)
    sys.stdin.buffer.read()
    server.shutdown()
    worker.join()
`;

async function check(browser, base) {
  const live = base + '/workstation/#today?season=2027&field=20&date=' + day;
  const page = await browser.newPage({viewport:{width:1280,height:900}, locale:'ru-RU'});
  // A fixed real-world date catches accidental use of the browser clock in the training season.
  await page.clock.setFixedTime(new Date('2026-11-21T09:00:00Z'));
  const errors = [], writes = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (request.method() === 'POST') writes.push(new URL(request.url()).pathname);
  });
  await page.goto(live);
  const enterTraining = page.locator('.morning a[href*="mode=training"]').first();
  await enterTraining.click();
  const choice = page.locator('#morning-point');
  await choice.waitFor();
  const response = await page.request.get(base + field + '/training/morning');
  assert.equal(response.status(), 200);
  const card = await response.json();
  const western = card.zones.find(zone => zone.status === 'risk' && /Запад/i.test(zone.name));
  assert.ok(western);
  assert.equal(card.date, day);
  assert.equal(card.history.length, 0);
  assert.match(await page.locator('.morning-target').innerText(), /8 ч/);
  const map = page.locator('.morning-map');
  const westMarker = map.getByRole('button', {name:/Западный узел/});
  await map.getByRole('tooltip').filter({hasText:'Ориентир'}).click();
  assert.equal(await choice.inputValue(), card.manual_point.id);
  await westMarker.click();
  assert.equal(await choice.inputValue(), western.id);
  assert.equal(await westMarker.getAttribute('aria-pressed'), 'true');
  const expand = page.getByRole('button', {name:'Развернуть карту'});
  await expand.click();
  const expanded = page.getByRole('dialog', {name:/учебный обход/});
  const reading = expanded.locator('.field-map-chart-value');
  assert.match(await reading.innerText(), /9 мая · влажный лист 8 ч · \+19 °C/);
  const dryDay = expanded.getByRole('button', {name:/10 мая · влажный лист 0 ч/});
  await dryDay.click();
  assert.match(await reading.innerText(), /10 мая · влажный лист 0 ч · измерено 24 из 24 ч/);
  await dryDay.press('ArrowLeft');
  assert.match(await reading.innerText(), /9 мая · влажный лист 8 ч/);
  await expanded.getByRole('button', {name:/Ориентир/}).click();
  assert.equal(await expanded.locator('.field-map-chart').isVisible(), false);
  await page.keyboard.press('Escape');
  await expanded.waitFor({state:'detached'});
  assert.ok(await expand.evaluate(el=>el===document.activeElement));
  await expand.click();
  await expanded.getByRole('button', {name:/Западный узел/}).click();
  await expanded.getByRole('button', {name:'Начать учебный осмотр', exact:true}).click();
  await expanded.waitFor({state:'detached'});

  const decision = 'Вернуться к западному узлу 20 мая.';
  const form = page.locator('#morning-result');
  await form.locator('[name=actor]').fill('Учебный агроном');
  await form.locator('[name=outcome]').selectOption('clear');
  await form.locator('[name=notes]').fill('На осмотренных листьях пятен нет.');
  await form.locator('[name=decision]').fill(decision);
  assert.match(await form.locator('[name=observed_at]').inputValue(), /^2027-05-17T10:25/);
  await page.getByRole('link', {name:'К полю №20 хозяйства'}).click();
  await page.goto(live);
  await enterTraining.waitFor();
  await page.locator('.morning-entries').waitFor();
  assert.equal(await form.count(), 0, 'training draft leaked into a live card for the same date');
  assert.equal(await page.locator('.morning-entries li').count(), 0);
  await enterTraining.click();
  await form.waitFor();
  assert.equal(await form.locator('[name=decision]').inputValue(), decision);
  await page.reload();
  assert.equal(await form.locator('[name=decision]').inputValue(), decision);
  await form.locator('[name=confirmed]').check();
  await form.getByRole('button', {name:'Сохранить в учебный журнал'}).click();
  const entries = page.locator('.morning-entries li');
  await entries.filter({hasText:decision}).waitFor();
  assert.equal(await entries.count(), 1);
  await page.reload();
  await entries.filter({hasText:decision}).waitFor();
  await westMarker.focus();
  await westMarker.press('Enter');
  await page.getByRole('button', {name:'Повторить учебный осмотр'}).click();
  await form.locator('[name=actor]').fill('Второй агроном');
  await form.locator('[name=outcome]').selectOption('uncertain');
  await form.locator('[name=notes]').fill('Результат повторной проверки требует уточнения.');
  await form.locator('[name=decision]').fill('Осмотреть соседний ряд.');
  await form.locator('[name=confirmed]').check();
  await form.getByRole('button', {name:'Сохранить в учебный журнал'}).click();
  await entries.filter({hasText:'Осмотреть соседний ряд.'}).waitFor();
  assert.equal(await entries.count(), 2);
  await page.getByRole('button', {name:'Журнал', exact:true}).click();
  assert.match(page.url(), /mode=training/);
  await page.getByRole('heading', {name:'Учебный журнал · поле №20'}).waitFor();
  const history = (await (await page.request.get(base + field + '/training/morning')).json()).history;
  assert.equal(new Set(history.map(row => row.id)).size, 2);
  assert.equal(history[0].decision, 'Осмотреть соседний ряд.');
  assert.ok(history.every(row => row.point_id === western.id && row.inspection_kind === 'signal'));
  const liveData = await (await page.request.get(base + field + '/morning?date=' + day)).json();
  assert.deepEqual(liveData.history, []);
  const state = await (await page.request.get(base + '/api/scouting/state')).json();
  assert.equal(state.tasks.length, 0);
  assert.equal(state.visits.length, 0);
  assert.ok(writes.length >= 4 && writes.every(url => url.startsWith(field + '/training/')));
  assert.deepEqual(errors, []);
}

(async () => {
  const venv = path.join(repository, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const python = process.env.PYTHON || (existsSync(venv) ? venv : 'python');
  const child = spawn(python, ['-X', 'utf8', '-c', serverProgram], {
    cwd:repository, windowsHide:true, stdio:['pipe', 'pipe', 'inherit']
  });
  const closed = once(child, 'close');
  try {
    const lines = createInterface({input:child.stdout});
    const {value:base, done} = await Promise.race([lines[Symbol.asyncIterator]().next(),
      closed.then(() => { throw new Error('Temporary server exited before startup'); })]);
    assert.ok(!done && /^http:\/\/127\.0\.0\.1:\d+$/.test(base));
    const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL});
    try { await check(browser, base); } finally { await browser.close(); }
  } finally {
    child.stdin.end();
    await closed;
  }
  console.log('Field 20 training passed: map selection, draft isolation, saved result, repeat and live journal.');
})().catch(error => { console.error(error); process.exitCode = 1; });
