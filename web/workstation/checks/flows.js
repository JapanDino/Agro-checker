/* Main flows: forecast, planning a treatment, inspection with «обработать», marking it applied, alarming journal, passport, brief.
   Run: node web/workstation/checks/flows.js — prints each step; exit code 1 on page errors. */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('path');/* WORKSTATION_URL=http://127.0.0.1:8770/workstation/ checks the served page under the server's CSP; default is the file. */
const PAGE=process.env.WORKSTATION_URL||'file://'+path.resolve(__dirname,'../index.html');

(async()=>{const b=await chromium.launch({channel:process.env.BROWSER_CHANNEL});const p=await b.newPage({viewport:{width:1440,height:900}});const errs=[];p.on('pageerror',e=>errs.push(e.message));p.on('console',m=>{if(m.type()==='error')errs.push(m.text()+' '+m.location().url)});
const U=PAGE;const log=(...a)=>console.log(...a);
const served=!PAGE.startsWith('file:');
if(served){
  await p.goto(U+'#today');
  await p.locator('#farm-today-date').waitFor();
  assert.equal(await p.locator('.example').isVisible(),false);
  const field=p.locator('#farm-parcels [data-parcel]').first();
  if(await field.count()){
    const [number]=(await field.getAttribute('data-parcel')).split('|');
    await p.keyboard.press('Control+k');await p.fill('#pal-q','Поле №'+number);await p.keyboard.press('Enter');
    await p.locator('#farm-parcels details[open] [data-parcel]').first().waitFor();
    assert.match(await p.locator('#farm-parcels details[open]').innerText(),new RegExp('Поле '+number+' '));
  }
  await p.click('nav [data-nav="season"]');
  const catalogue=await (await p.request.get(new URL('/api/scouting/field-context-index',U).href)).json();
  if(catalogue.length)await p.locator('.archive-fields a').first().waitFor();
  else await p.getByText(/нет полей с подтверждённым сопоставлением/).waitFor();
  assert.equal(await p.locator('.archive-fields a').count(),catalogue.length);
  for(const row of catalogue)assert.equal(await p.locator('.archive-fields').getByRole('link',{name:new RegExp('Поле №'+row.field_number+' ')}).getAttribute('href'),'/scouting#map?area='+row.fid+'&card=season');
  await p.click('nav [data-nav="data"]');await p.getByRole('button',{name:'Открыть учебный пример'}).click();
  await p.locator('#leave-example').click();await p.locator('#farm-today-date').waitFor();
  assert.ok(!await p.locator('.digest').count());
  const shell=async()=>p.locator('#agro-top').evaluate(top=>{
    const nav=document.getElementById('rail');
    return {headerHeight:top.getBoundingClientRect().height, background:getComputedStyle(top).backgroundColor,
      railWidth:nav.getBoundingClientRect().width, railBackground:getComputedStyle(nav).backgroundColor,
      entries:[...nav.querySelectorAll('[data-shell-section]')].map(entry=>entry.dataset.shellSection)};
  });
  const commonShell=await shell();
  for(const [name,route] of [['Карта','/scouting#map'],['Выезд','/scouting#plan'],['Журнал','/scouting/inspections']]){
    await p.getByRole('navigation',{name:'Разделы'}).getByRole('link',{name,exact:true}).click();
    assert.ok(p.url().includes(route));
    await p.getByRole('navigation',{name:'Разделы'}).getByRole('link',{name,exact:true}).waitFor();
    assert.deepEqual(await shell(),commonShell);
    await p.goBack();await p.locator('#farm-today-date').waitFor();
  }
  log('Farm navigation and field archive:',catalogue.length);
}
await p.goto(U+(served?'#example':'#today'));await p.locator('.digest').waitFor();
log('digest:',(await p.textContent('.digest')).replace(/\s+/g,' '));

// select R02 via palette, check forecast box
await p.keyboard.press('Control+k');await p.fill('#pal-q','R02');await p.keyboard.press('Enter');await p.waitForTimeout(200);
log('R02 fcbox:',(await p.textContent('.fcbox').catch(()=>'none')).replace(/\s+/g,' ').slice(0,220));
await p.click('.fcbox [data-act="plan"]');await p.waitForTimeout(300);
await p.click('[data-act="save-plan"]');await p.waitForTimeout(200);log('plan toast:',await p.textContent('#toast'));
log('R02 fcbox after:',(await p.textContent('.fcbox').catch(()=>'none')).replace(/\s+/g,' ').slice(0,160));
// inspection on R09 with focus + treat
await p.keyboard.press('Control+k');await p.fill('#pal-q','R09');await p.keyboard.press('Enter');await p.waitForTimeout(200);
await p.keyboard.press('i');await p.waitForTimeout(300);await p.click('[data-pick="focus"]');await p.click('[data-dset="decision"][data-v="обработать"]');await p.waitForTimeout(100);

await p.selectOption('#pho','флаговый лист');await p.waitForTimeout(100);
log('phase hint:',await p.textContent('.dr-body').then(t=>/Сохраним фазу/.test(t)));
await p.click('[data-act="save-mark"]');await p.waitForTimeout(300);log('mark toast:',await p.textContent('#toast'));
// tasks on trips
await p.click('[data-nav="trips"]');await p.waitForTimeout(300);log('tasks:',(await p.textContent('#tasks')).replace(/\s+/g,' ').slice(0,300));
await p.evaluate(()=>document.getElementById('tasks').scrollIntoView());
const actual=await p.inputValue('#tasks [data-tdate]');
await p.click('#tasks [data-act="task-done"]');
await p.fill('#actual-treatment-date',actual);
await p.click('[data-act="confirm-task-done"]');await p.waitForTimeout(200);log('done toast:',await p.textContent('#toast'));
// journal alarm
await p.click('[data-nav="journal"]');await p.click('[data-jf="alarm"]');await p.waitForTimeout(200);log('alarm rows:',await p.$$eval('table.t tbody tr',r=>r.length));

// R09 history passport
await p.click('[data-nav="today"]');await p.keyboard.press('Control+k');await p.fill('#pal-q','R11');await p.keyboard.press('Enter');await p.click('[data-tab="hist"]');await p.waitForTimeout(200);
log('passport:',(await p.textContent('.kv.pass')).replace(/\s+/g,' '));
await p.click('[data-tab="wx"]');await p.waitForTimeout(150);await p.evaluate(()=>document.querySelector('.sgrid').scrollIntoView());
// compact timeline
await p.click('[data-act="tl-toggle"]');await p.waitForTimeout(200);log('compact svg?',await p.$('#tl-svg')!==null);await p.click('[data-act="tl-toggle"]');
// brief
await p.click('[data-act="brief"]');await p.waitForTimeout(200);log('brief:\n'+await p.textContent('.brief'));
log('errors',errs);await b.close();process.exitCode=errs.length?1:0;})();
