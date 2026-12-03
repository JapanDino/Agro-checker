/* Isolated signal fixtures. All requests to the field 20 API are intercepted. */
const assert = require('node:assert/strict');
const {chromium} = require('playwright');

(async () => {
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL});
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const day = '2026-10-12';
    const card = {
      date:day, min_date:'2026-09-01', max_date:'2027-08-31', card_version:'v1',
      window_start:'2026-10-02', window_end:'2026-10-11', as_of:day + 'T06:30:00+03:00',
      crop:'Озимая пшеница', area_ha:86.2, status:'risk', missing:[], token:'test',
      manual_point:{id:'field-reference',name:'Ориентир',latitude:45.08,longitude:37.96},
      zones:[], history:[]
    };
    const zone = {latitude:45.08, longitude:37.96, status:'risk', missing:[], reasons:['Длительное увлажнение листа'], inspect_from:day, inspect_by:'2026-10-16'};
    card.zones = [{...zone,id:'later',name:'Запад',inspect_from:'2026-10-14'},
      {...zone,id:'today',name:'Восток',status:'check'}, {...zone,id:'gap',name:'Север',status:'no_data',missing:['Нет осадков за 11 октября'],inspect_from:null,inspect_by:null}];
    let failed = false, firstBody;
    let selectedIssue;
    await page.route('**/api/workstation/field20/**', async route => {
      const req = route.request();
      let data = card;
      if (req.url().endsWith('/issues')) {
        const body = req.postDataJSON();
        assert.equal(body.card_version,card.card_version);
        const point = card.zones.find(z => z.id === body.point_id);
        data = selectedIssue = {issue_id:'testissue',point_id:point.id,zone_name:point.name,signal_date:day,
          inspection_kind:'signal',issued_at:day+'T10:00:00+03:00'};
      }
      if (req.url().endsWith('/inspections')) {
        const body = req.postDataJSON();
        if (!failed) {
          firstBody = body;
          failed = true;
          return route.abort();
        }
        assert.deepEqual(body,firstBody);
        data = {...body,...selectedIssue,id:'visit',card_version:card.card_version};
        card.history = [data];
      }
      await route.fulfill({json:data});
    });
    const base = process.env.WORKSTATION_URL || 'http://127.0.0.1:8770/workstation/';
    await page.goto(base+'#today?season=2027&field=20&date='+day);
    const choice = page.locator('#morning-point');
    await choice.waitFor();
    assert.equal(await choice.inputValue(),'today');
    await page.getByText('Длительное увлажнение листа',{exact:true}).waitFor();
    await page.getByText('Нет осадков за 11 октября',{exact:true}).waitFor();
    assert.ok((await page.getByRole('link',{name:'Добавить данные датчика'}).getAttribute('href')).endsWith('&date='+day));
    await choice.selectOption('later');
    assert.match(await page.locator('.morning-window').innerText(),/Запланировать осмотр с 14/);
    await choice.selectOption('today');
    await page.getByRole('button',{name:'Начать осмотр',exact:true}).click();
    await page.getByLabel('Кто осмотрел').fill('Тестовый агроном');
    await page.getByLabel('Что обнаружили').selectOption('clear');
    await page.getByLabel('Наблюдения').fill('Осмотрены листья.');
    await page.getByLabel('Решение агронома').fill('Повторить через три дня.');
    await page.getByLabel('Подтверждаю, что осмотрел').check();
    await page.reload();
    assert.equal(await page.getByLabel('Решение агронома').inputValue(),'Повторить через три дня.');
    await page.getByRole('button',{name:'Сохранить в журнал'}).click();
    await page.getByRole('button',{name:'Повторить сохранение'}).click();
    await page.locator('.morning-target .morning-saved').waitFor();
    assert.match(await page.locator('.morning-entries').innerText(),/Повторить через три дня/);
    await page.reload();
    await choice.waitFor();
    assert.equal(await choice.inputValue(),'later');
    await choice.selectOption('today');
    await page.locator('.morning-target .morning-saved').waitFor();
    card.card_version = 'v2';
    await page.getByRole('button',{name:'Обновить',exact:true}).click();
    await page.waitForFunction(() => !document.querySelector('.morning-target .morning-saved'));
    await page.setViewportSize({width:375,height:812});
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
    assert.deepEqual(errors,[]);
    console.log('Field 20: priority, gaps by node, inspection windows, retry, saved decision and new evidence passed.');
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
