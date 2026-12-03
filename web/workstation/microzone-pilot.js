(() => {
  'use strict';

  const endpoint = '/api/workstation/microzones';
  const status = {risk:'Риск', check:'Проверить', normal:'Без сигнала', no_data:'Недостаточно данных'};
  const outcomes = {focus:'Очаг подтверждён', clear:'Очаг не обнаружен', uncertain:'Неясно'};
  const deploymentState = {active:'Действует на дату расчёта', planned:'После даты расчёта', past:'Завершено'};
  const format = new Intl.NumberFormat('ru-RU', {maximumFractionDigits:2});
  const rub = value => format.format(value) + ' ₽';
  const esc = value => String(value ?? '').replace(/[&<>"']/g, char =>
    ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[char]));
  const displayDate = value => value?.split('-').reverse().join('.') || '—';
  const opened = new Set();
  const scenario = {};

  function moscowNow() {
    return moscowTime(Date.now());
  }

  function moscowTime(milliseconds) {
    return new Date(milliseconds + 3 * 3600 * 1000).toISOString();
  }

  async function request(url, body, token) {
    const response = await fetch(url, body ? {
      method:'POST', headers:{'Content-Type':'application/json', 'X-Field-Token':token},
      body:JSON.stringify(body)
    } : undefined);
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Запрос не выполнен');
    return payload;
  }

  function button(text) {
    return '<button type="submit" class="btn btn-sm btn-secondary">' + text + '</button>';
  }

  function form(action, content) {
    return '<form data-pilot-action="' + action + '" class="pilot-form">' + content +
      '<p class="hint pilot-message" role="status"></p></form>';
  }

  function details(name, title, content) {
    return '<details class="farm-gap-group" data-pilot-details="' + name + '"' + (opened.has(name) ? ' open' : '') +
      '><summary>' + title + '</summary>' + content + '</details>';
  }

  function zoneCard(zone) {
    const window = zone.inspect_by ? 'Осмотр ' +
      (zone.inspect_from ? displayDate(zone.inspect_from) + ' – ' : 'до ') + displayDate(zone.inspect_by) : '';
    const reasons = zone.missing.length ? zone.missing : zone.reasons;
    const source = zone.source === 'estimate' ? 'По двум ближайшим узлам (' + zone.nearby_m.join(' и ') + ' м) · общие часы в ' :
      esc(zone.name) + ' · замеры в ';
    return '<li class="farm-inspection"><button type="button" class="sensor-site" data-act="sensor-site" data-site="' +
      esc(zone.id) + '" aria-pressed="false"><b>' + esc(zone.zone_name) + '</b><span>' +
      esc(status[zone.status]) + '</span></button><p class="hint">' + source +
      zone.hourly_days + ' сутках из ' + zone.leaf_wet_days.length + '</p>' +
      (window ? '<p><b>' + window + '</b></p>' : '') +
      (reasons.length ? '<ul>' + reasons.map(item => '<li>' + esc(item) + '</li>').join('') + '</ul>' : '') + '</li>';
  }

  function schedule(data) {
    const records = data.deployments.map(move => '<li>' + esc(move.node_name) + ' · ' + esc(move.zone_name) +
      ' · с ' + displayDate(move.starts_on) + ' · ' + deploymentState[move.state] + '</li>').join('');
    const locations = new Map();
    for (const item of [...data.deployments, ...data.zones]) {
      const name = item.node_name || item.name;
      locations.set(JSON.stringify([name, item.latitude, item.longitude]),
        name + ' · ' + item.zone_name + ' (' + item.latitude.toFixed(5) + ', ' + item.longitude.toFixed(5) + ')');
    }
    const options = [...locations].map(([value,label]) =>
      '<option value="' + esc(value) + '">' + esc(label) + '</option>').join('');
    const move = form('move', '<p>При переносе сохраните то же имя узла и укажите новую точку на дату начала замеров. ' +
      'Координаты можно взять с карты или ввести с GPS.</p><div class="pilot-controls">' +
      '<label>Имя узла<input name="node_name" required maxlength="60" placeholder="Например, Узел 01"></label>' +
      '<label>Микрозона<input name="zone_name" required maxlength="80" placeholder="Например, западная низина"></label>' +
      '<label>Дата установки<input type="date" name="starts_on" required value="' + moscowNow().slice(0,10) + '"></label>' +
      '<label>Широта<input type="number" name="latitude" required step="any" min="-90" max="90"></label>' +
      '<label>Долгота<input type="number" name="longitude" required step="any" min="-180" max="180"></label>' +
      button('Записать установку или перенос') + '</div>');
    const upload = options ? form('upload', '<div class="pilot-controls"><label>Место, где сделаны замеры<select name="node">' +
      options + '</select></label><label>Почасовые замеры CSV<input name="file" type="file" accept=".csv,text/csv" required></label>' +
      button('Загрузить замеры') + '</div><p class="hint">Заголовок CSV в UTF‑8 «время;лист_влажный;температура;влажность;осадки». ' +
      'Влажность листа укажите как 0 или 1, осадки в мм.</p>') : '';
    return details('schedule', 'Установки, переносы и загрузка замеров',
      (records ? '<ul>' + records + '</ul>' : '<p>Установки на этом поле пока не записаны.</p>') + move + upload);
  }

  function trials(data) {
    const options = data.zones.map(zone => '<option value="' + esc(zone.id) + '">' +
      esc(zone.zone_name + ' · ' + zone.name) + '</option>').join('');
    const diseases = data.diseases.map(item => '<option value="' + esc(item.id) + '">' + esc(item.name) + '</option>').join('');
    const start = options && data.crop ? form('plan',
      '<div class="pilot-controls"><label>Микрозона<select name="zone_id">' + options + '</select></label>' +
      '<label>Болезнь<select name="disease">' + diseases + '</select></label>' + button('Зафиксировать расчёт перед осмотром') +
      '</div>') : '<p>Для сравнения загрузите учёт поля и добавьте измеряемую точку.</p>';
    const history = data.trials.map(trial => {
      const result = trial.result ? '<p><b>' + outcomes[trial.result.outcome] + '</b></p>' : trial.task_id ?
        '<a href="/scouting/inspections?field='+ encodeURIComponent(trial.fid) + '#history?area='+
        encodeURIComponent(trial.fid)+'&amp;task='+encodeURIComponent(trial.task_id)+'">Записать результат в журнале</a>' : form('outcome',
        '<input type="hidden" name="trial_id" value="' + esc(trial.id) + '"><div class="pilot-controls">' +
        '<label>Дата и время осмотра, МСК<input type="datetime-local" name="observed_at" required step="1"></label>' +
        '<label>Результат<select name="outcome"><option value="focus">Очаг подтверждён</option><option value="clear">' +
        'Очаг не обнаружен</option><option value="uncertain">Неясно</option></select></label>' + button('Сохранить осмотр') +
        '</div><label class="pilot-confirm"><input name="confirm" type="checkbox" required> Подтверждаю, что осмотр состоялся</label>');
      return '<li class="farm-inspection"><b>' + esc(trial.zone_name + ' · ' + trial.disease_name) + '</b>' +
        '<p>Расчёт за ' + displayDate(trial.date) + ' · Узел — ' + esc(status[trial.local_status] || 'нет оценки') +
        ' · ERA5 — ' + esc(status[trial.sector_status] || 'нет оценки') + '</p>' + result + '</li>';
    }).join('');
    const count = (label, m) => '<li>' + label + ' · нашли ' + m.found + ' · пропустили ' + m.missed +
      ' · ложные сигналы ' + m.false_signals + ' · без очага и сигнала ' + m.clear + '</li>';
    return details('trials', 'Полевые осмотры и сравнение с ERA5',
      '<p>При назначении из очереди оценки сохраняются вместе с задачей. Результат из журнала попадёт сюда. '+
      'Для сравнения нужны оба расчёта и определённый исход. Отсутствие очага учитывается с начала расчётного окна осмотра.</p>' + start +
      '<p><b>Сопоставимые осмотры: ' + data.metrics.paired + '</b></p>' +
      (data.metrics.paired ? '<ul>' + count('Узел',data.metrics.local) + count('ERA5',data.metrics.sector) + '</ul>' : '') +
      (history ? '<ul class="farm-inspections">' + history + '</ul>' : ''));
  }

  function economics() {
    const input = (name, label, step) => '<label>' + label + '<input type="number" name="' + name +
      '" min="0" max="1000000000" step="' + step + '" value="' + esc(scenario[name] ?? '') + '"></label>';
    return details('economics', 'Затраты для хозяйства', '<p>Сравните годовой бюджет двух вариантов размещения. ' +
      'Укажите стоимость одного узла с обслуживанием и полную стоимость одного переноса.</p>' +
      '<form id="pilot-economics" class="pilot-form"><div class="pilot-controls">' +
      input('area','Площадь, га','0.01') + input('fixed','Стационарных узлов','1') + input('mobile','Переносных узлов','1') +
      input('unit','Затраты на узел в год, ₽','0.01') + input('moves','Переносов в год','1') +
      input('moveCost','Затраты на перенос, ₽','0.01') + '</div><p class="hint" role="status"></p></form>');
  }

  function alerts(data) {
    const records = data.regional_alerts.map(alert => '<li>' + esc(alert.region + ' · ' + alert.crop + ' · ' + alert.disease) +
      ' · ' + displayDate(alert.observed_on) + '</li>').join('');
    const reports = data.trials.filter(trial => trial.result?.outcome === 'focus').map(trial =>
      '<option value="' + esc(trial.id) + '">' + esc(trial.crop + ' · ' + trial.disease_name) + ' · ' +
      displayDate(moscowTime(Date.parse(trial.result.observed_at)).slice(0, 10)) + '</option>').join('');
    return details('alerts', 'Региональные сообщения', '<p>Хозяйства могут передать друг другу карточку подтверждённого очага ' +
      'в виде JSON-файла. В карточке указываются район, культура, болезнь и дата наблюдения.</p>' +
      (records ? '<ul>' + records + '</ul>' : '<p>Полученных сообщений пока нет.</p>') +
      form('import-alert', '<div class="pilot-controls"><label>Карточка от другого хозяйства' +
      '<input type="file" name="file" accept=".json,application/json" required></label>' + button('Добавить сообщение') + '</div>') +
      (reports ? form('export-alert', '<div class="pilot-controls"><label>Подтверждённый очаг<select name="trial_id">' +
        reports + '</select></label><label>Район<input name="region" required maxlength="80"></label>' +
        button('Скачать карточку для обмена') + '</div>') : ''));
  }

  function render(data) {
    if (!data) return '<section class="card block"><h2>Пилот микрозон</h2><p role="status">Данные пилота недоступны.</p></section>';
    const zones = data.zones.map(zoneCard).join('');
    const estimates = data.estimates.map(zoneCard).join('');
    const sector = data.sector;
    const reason = sector.missing.length ? sector.missing[0] : sector.reasons[0];
    const date = form('date', '<div class="pilot-controls"><label>Последний день расчёта, МСК' +
      '<input type="date" name="date" required value="' + esc(data.date) + '" max="' + esc(data.max_date) + '"></label>' +
      button('Показать') + '</div>');
    return '<section id="microzone-pilot" class="card block farm-seasons" tabindex="-1"><h2>Пилот микрозон</h2>' + date +
      '<p class="hint">Окно с ' + displayDate(data.window_start) + ' по ' + displayDate(data.date) +
      ' · Черновые правила определяют приоритет осмотра.</p>' +
      (zones ? '<ol class="farm-inspections">' + zones + '</ol>' : '<p>Добавьте точку и загрузите её замеры для локальной оценки.</p>') +
      (estimates ? details('estimates','Расчётные оценки для точек без узлов',
        '<p>Пробная оценка по двум ближайшим узлам. Погрешность уточним при контрольных измерениях на месте.</p>' +
        '<ul class="farm-inspections">' + estimates + '</ul>') : '') +
      '<p><b>Секторный фон ERA5</b> · ' + esc(status[sector.status]) + ' · ' + sector.hourly_days +
      ' сут. с погодой. ' + esc(reason) + '</p><p class="hint">Когда для локального расчёта не хватает узлов, доступен общий погодный фон.</p>' +
      (data.crop ? '' : '<p><a href="/scouting#today">Открыть загрузку учёта хозяйства</a></p>') +
      schedule(data) + trials(data) + economics() + alerts(data) + '</section>';
  }

  async function fileText(file, max) {
    if (!file?.size || file.size > max) throw new Error('Проверьте размер выбранного файла');
    return file.text();
  }

  function downloadAlert(data, fields) {
    const trial = data.trials.find(item => item.id === fields.trial_id && item.result?.outcome === 'focus');
    if (!trial || !fields.region.trim()) throw new Error('Укажите район и выберите очаг');
    const observed = moscowTime(Date.parse(trial.result.observed_at)).slice(0,10);
    const alert = {schema:'agropulse-regional-alert-v1', region:fields.region.trim(),
      crop:trial.crop, disease:trial.disease_name, observed_on:observed};
    const url = URL.createObjectURL(new Blob([JSON.stringify(alert,null,2)], {type:'application/json'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'agropulse-regional-alert.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function bind(root, data, reload, onDate) {
    const panel = root.querySelector('#microzone-pilot');
    if (!panel || !data) return;
    panel.querySelectorAll('[data-pilot-details]').forEach(el => el.addEventListener('toggle', () => {
      if (el.open) opened.add(el.dataset.pilotDetails);
      else opened.delete(el.dataset.pilotDetails);
    }));
    const budget = panel.querySelector('#pilot-economics');
    const calculate = () => {
      const values = Object.fromEntries(new FormData(budget));
      Object.assign(scenario, values);
      const output = budget.querySelector('[role="status"]');
      if (!budget.checkValidity() || ['fixed','mobile','unit','moves','moveCost'].some(name => values[name] === '')) {
        output.textContent = 'Заполните затраты и количество узлов.';
        return;
      }
      const fixed = values.fixed * values.unit;
      const mobile = values.mobile * values.unit + values.moves * values.moveCost;
      const delta = fixed - mobile;
      const amount = Math.abs(delta);
      const difference = delta === 0 ? 'Годовые расходы одинаковы.' :
        'Разница ' + (delta > 0 ? 'в пользу переноса' : 'в пользу стационарного размещения') +
        ' — ' + rub(amount) + (+values.area > 0 ? ' (' + rub(amount / values.area) + '/га).' : '.');
      output.textContent = 'Стационарно — ' + rub(fixed) + ' в год. С переносом — ' + rub(mobile) + ' в год. ' + difference;
    };
    budget.addEventListener('input',calculate);
    budget.addEventListener('submit',event => event.preventDefault());
    calculate();
    panel.querySelectorAll('input[name="observed_at"]').forEach(input => { input.value = moscowNow().slice(0,19); });
    panel.addEventListener('submit', async event => {
      const form = event.target;
      const action = form.dataset.pilotAction;
      if (!action) return;
      event.preventDefault();
      const fields = Object.fromEntries(new FormData(form));
      if (action === 'date') { onDate(fields.date); return; }
      const output = form.querySelector('[role="status"]');
      const submit = form.querySelector('button[type="submit"]');
      const save = payload => request(endpoint, {action,payload}, data.token);
      submit.disabled = true;
      try {
        if (action === 'move') {
          await save({...fields, fid:data.fid});
        } else if (action === 'upload') {
          const [node_name,latitude,longitude] = JSON.parse(fields.node);
          const csv = await fileText(fields.file, 2000000);
          const body = {fid:data.fid,node_name,latitude,longitude,csv};
          const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(body)));
          const request_id = Array.from(new Uint8Array(hash).slice(0,16), byte => byte.toString(16).padStart(2,'0')).join('');
          await request('/api/scouting/sensor-series', {...body,request_id}, data.token);
        } else if (action === 'plan') {
          await save({...fields,fid:data.fid,date:data.date});
        } else if (action === 'outcome') {
          await save({trial_id:fields.trial_id, outcome:fields.outcome,
            observed_at:fields.observed_at + '+03:00', confirm:fields.confirm === 'on'});
        } else if (action === 'import-alert') {
          await save(JSON.parse(await fileText(fields.file, 5000)));
        } else if (action === 'export-alert') {
          downloadAlert(data, fields);
          output.textContent = 'Карточка готова к передаче.';
          return;
        }
        output.textContent = 'Сохранено.';
        await reload();
      } catch (error) {
        output.textContent = error instanceof SyntaxError ? 'Проверьте формат файла.' : error.message;
      } finally {
        submit.disabled = false;
      }
    });
  }

  function select(root, point) {
    const panel = root.querySelector('#microzone-pilot');
    if (!panel || !point) return;
    const move = panel.querySelector('[data-pilot-action="move"]');
    const plan = panel.querySelector('[data-pilot-action="plan"]');
    move.elements.latitude.value = point.latitude;
    move.elements.longitude.value = point.longitude;
    move.elements.zone_name.value = point.zone_name || point.name;
    if (plan && Array.from(plan.elements.zone_id.options).some(option => option.value === point.id)) {
      plan.elements.zone_id.value = point.id;
    }
  }

  window.MicrozonePilot = {
    load(fid,date) {
      const params = new URLSearchParams({fid});
      if (date) params.set('date',date);
      return request(endpoint + '?' + params);
    },
    render, bind, select
  };
})();
