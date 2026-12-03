/* Morning inspection of the winter crop in field 20, harvest season 2027. */
(() => {
  'use strict';
  const endpoint = '/api/workstation/field20/';
  const fieldRoute = '#today?season=2027&field=20';
  const trainingRoute = fieldRoute + '&mode=training';
  const trainingDay = '2027-05-17';
  const outcomes = {found:'Обнаружены признаки', clear:'Признаков не обнаружено', uncertain:'Результат неясен', not_checked:'Не проверено'};
  const statuses = {risk:'Осмотреть в первую очередь', check:'Проверить в поле', normal:'Внеплановый осмотр не требуется', no_data:'Для сигнала не хватает данных'};
  const order = {risk:0, check:1, no_data:2, normal:3};
  const drafts = new Map();
  let active = null;
  let mapBundle;

  function escape(value) {
    return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
  }
  function dateText(value) {
    if (!value) return '—';
    const instant = new Date(value.length === 10 ? value + 'T12:00:00+03:00' : value);
    if (!Number.isFinite(instant.getTime())) return value;
    return new Intl.DateTimeFormat('ru-RU', {dateStyle:'medium', timeZone:'Europe/Moscow'}).format(instant);
  }
  function moscowInput(value = new Date()) {
    return new Date(new Date(value).getTime() + 3 * 3600000).toISOString().slice(0, 19);
  }
  function visitTime(value) {
    return value ? dateText(value) + ', ' + moscowInput(value).slice(11, 16) : '—';
  }
  function list(values) {
    return '<ul class="morning-list">' + values.map(v => '<li>' + escape(v) + '</li>').join('') + '</ul>';
  }
  function reasonsList(values) {
    return '<ul class="morning-list morning-reasons">' + values.map(value => {
      const parts = /^([^:\n]{2,42}):\s+(.+)$/.exec(value);
      return '<li>' + (parts ? '<strong>' + escape(parts[1]) + '</strong> — ' + escape(parts[2]) : escape(value)) + '</li>';
    }).join('') + '</ul>';
  }
  function coordinates(p) {
    return Number(p.latitude).toFixed(5) + ', ' + Number(p.longitude).toFixed(5);
  }
  function isSignal(point) {
    return point && ['risk','check'].includes(point.status);
  }
  function inspected(card, point) {
    return isSignal(point) && (card.history || []).find(row => row.inspection_kind === 'signal' && row.outcome !== 'not_checked' &&
      row.signal_date === card.date && row.point_id === point.id && row.card_version === card.card_version);
  }
  function later(card, point) { return point?.inspect_from && point.inspect_from > card.date; }
  function sortPoints(card, a, b) {
    return Number(Boolean(inspected(card,a))) - Number(Boolean(inspected(card,b))) ||
      Number(!isSignal(a)) - Number(!isSignal(b)) ||
      Number(Boolean(later(card,a))) - Number(Boolean(later(card,b))) ||
      (order[a.status] - order[b.status]) || String(a.inspect_by || '').localeCompare(String(b.inspect_by || ''));
  }
  async function json(url, options) {
    const response = await fetch(url, {cache:'no-store', ...options});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Object.assign(new Error(data.error || 'Сервис временно недоступен.'), {status:response.status});
    if (!Object.keys(data).length) throw new Error('Ответ сервиса не получен.');
    return data;
  }
  function post(view, path, body) {
    return json(view.api + path, {method:'POST', headers:{'Content-Type':'application/json','X-Field-Token':view.card.token}, body:JSON.stringify(body)});
  }
  function readDraft(key) {
    if (drafts.has(key)) return drafts.get(key);
    try { return JSON.parse(sessionStorage.getItem(key)); } catch { return null; }
  }
  function putDraft(key, draft) {
    if (draft) drafts.set(key, draft); else drafts.delete(key);
    try {
      if (draft) sessionStorage.setItem(key, JSON.stringify(draft));
      else sessionStorage.removeItem(key);
    } catch { /* In-memory edits remain available when browser storage is full. */ }
  }
  function unmount() {
    if (!active) return;
    active.map?.remove();
    active.controller.abort();
    active = null;
  }
  function mount(main, requestedDate, training = false) {
    if (training) requestedDate = trainingDay;
    if (active && active.requestedDate === requestedDate && active.training === training && main.contains(active.root)) return;
    unmount();
    const root = document.createElement('section');
    root.className = training ? 'view morning morning-training' : 'view morning';
    root.setAttribute('aria-labelledby','morning-title');
    const nav = training ? '<a class="btn btn-secondary" href="' + fieldRoute + '">К полю №20 хозяйства</a>' :
      '<a class="btn btn-secondary" href="' + trainingRoute + '">Учебное утро 17 мая</a><a class="btn btn-ghost" href="#today?season=2026">Обзор хозяйства 2026</a>';
    root.innerHTML = '<header class="morning-hero"><div class="morning-hero-copy"><p class="morning-kicker">' + (training ? 'Учебный обход' : 'Утренний обход') + ' <span>Сезон 2027</span></p>' +
      '<h1 id="morning-title">Поле №20</h1><p class="morning-crop"></p></div><nav class="morning-hero-actions" aria-label="Карточки поля">' + nav + '</nav>' +
      '<small class="morning-photo-credit">Иллюстрация поля</small></header>' +
      '<div class="morning-body"><p role="status">Загружаем утреннюю карточку…</p></div>';
    main.replaceChildren(root);
    main.scrollTop = 0;
    const view = {root, requestedDate, training, api:training ? endpoint + 'training/' : endpoint,
      controller:new AbortController(), map:null, selected:null, busy:false, draft:null, notice:''};
    active = view;
    root.addEventListener('click', event => click(view, event));
    root.addEventListener('change', event => change(view, event));
    root.addEventListener('input', event => capture(view, event.target));
    root.addEventListener('submit', event => { event.preventDefault(); save(view, event.target); });
    load(view);
  }
  async function load(view) {
    const body = view.root.querySelector('.morning-body');
    const request = (view.loadRequest || 0) + 1;
    view.loadRequest = request;
    try {
      const data = await json(view.api + 'morning' + (view.requestedDate ? '?date=' + encodeURIComponent(view.requestedDate) : ''), {signal:view.controller.signal});
      if (active !== view || view.loadRequest !== request) return;
      if (Boolean(data.training) !== view.training || (view.training && data.date !== trainingDay)) throw new Error('Не удалось получить выбранную карточку.');
      view.card = data;
      view.points = [...data.zones].sort((a,b) => sortPoints(data,a,b));
      if (data.manual_point) view.points.push(data.manual_point);
      view.draftKey = 'agropulse:field20:2027:' + (view.training ? 'training:' : '') + 'inspection:' + data.date;
      view.draft = readDraft(view.draftKey);
      const best = view.points.find(isSignal) || data.manual_point || view.points[0];
      view.selected = view.draft?.issue.point_id || best?.id;
      view.root.querySelector('.morning-crop').innerHTML = [data.crop, data.area_ha != null ? Number(data.area_ha).toLocaleString('ru-RU') + ' га' : '', data.field_id]
        .filter(Boolean).map(value => '<span>' + escape(value) + '</span>').join('');
      render(view);
    } catch (error) {
      if (active !== view || view.loadRequest !== request) return;
      if (view.card) {
        const feedback = view.root.querySelector('.morning-feedback');
        feedback.textContent = 'Не удалось обновить данные. Показана последняя загруженная карточка.';
        return;
      }
      body.innerHTML = '<section class="card block"><h2>Не удалось открыть карточку</h2><p role="alert">' + escape(error.status ? error.message : 'Проверьте соединение и повторите загрузку.') + '</p><div class="morning-actions"><button class="btn btn-secondary" data-morning="reload">Повторить</button>' +
        (view.training ? '' : '<a class="btn btn-ghost" href="' + fieldRoute + '">На текущий день</a>') + '</div></section>';
    }
  }
  function render(view) {
    const {card, root} = view;
    view.map?.remove();
    view.map = null;
    const missing = [...new Set(card.missing || [])];
    const zoneGaps = card.zones.map(p => ({name:p.name, items:(p.missing || []).filter(s => !missing.includes(s))})).filter(z => z.items.length);
    const haveBoundary = Boolean(card.boundary && card.field_id);
    const imports = view.training ? '' : '<div class="morning-actions"><a class="btn btn-secondary" href="/scouting#today?import=records&amp;field=A20-862&amp;date=' + encodeURIComponent(card.date) + '">Загрузить полевой учёт</a><a class="btn btn-secondary" href="/scouting#today?import=sensor&amp;field=A20-862&amp;date=' + encodeURIComponent(card.date) + '">Добавить данные датчика</a></div>';
    const morningDate = view.training ? '<span class="morning-meta-label">Учебное утро</span><strong>17 мая 2027 · 09:01 МСК</strong>' :
      '<label for="morning-day">Утро на дату</label><input id="morning-day" type="date" required min="' + escape(card.min_date) + '" max="' + escape(card.max_date) + '" value="' + escape(card.date) + '">';
    const updated = view.training ? '' : '<div class="morning-date-cell morning-updated"><span class="morning-meta-label">' + (card.date < moscowInput().slice(0,10) ? 'Сведения к 06:30 МСК' : 'Обновлено') + '</span><strong>' +
      (card.date < moscowInput().slice(0,10) ? escape(dateText(card.date)) : escape(visitTime(card.as_of)) + ' МСК') + '</strong></div>';
    root.querySelector('.morning-body').innerHTML =
      (view.training ? '<nav class="morning-actions" aria-label="Разделы учебного обхода"><button type="button" class="btn btn-sm btn-secondary" data-training-section="morning-map-title">Карта</button><button type="button" class="btn btn-sm btn-secondary" data-training-section="morning-history-title">Журнал</button></nav>' : '') +
      '<div class="morning-datebar"><div class="morning-date-cell">' + morningDate + '</div><div class="morning-date-cell"><span class="morning-meta-label">Период наблюдений</span><strong>' + escape(dateText(card.window_start)) + ' — ' + escape(dateText(card.window_end)) + '</strong></div>' + updated + '<button type="button" class="btn btn-sm btn-secondary" data-morning="reload">Обновить</button></div>' +
      '<div class="morning-overview"><section class="card block morning-route" aria-labelledby="morning-route-title"><div class="morning-route-head"><h2 id="morning-route-title">Куда ехать</h2><div class="morning-status"></div></div><div class="morning-target"></div><p class="morning-feedback" role="status"></p></section>' +
      '<section class="card block morning-map-card" aria-labelledby="morning-map-title"><div class="morning-map-head"><h2 id="morning-map-title">' + (view.training ? 'Учебные точки осмотра' : 'Место осмотра') + '</h2><div class="morning-selector"></div></div>' + (haveBoundary ? '<div class="morning-map" role="region" aria-label="Рабочий контур поля №20"></div>' : '<p>Для карты нужен рабочий контур поля №20.</p>') + '<div class="morning-map-foot"><div class="morning-coords"></div>' + (haveBoundary ? '<p class="hint">Примерный контур по карте хозяйства.</p>' : '') + (card.variety ? '<details class="morning-variety"><summary>Сорта и нормы высева</summary><p>' + escape(card.variety) + '</p></details>' : '') + '</div></section></div>' +
      (missing.length || zoneGaps.length ? '<section class="card block morning-gaps"><h2>Чего не хватает для расчёта</h2>' + list(missing) + zoneGaps.map(z => '<div><h3>' + escape(z.name) + '</h3>' + list(z.items) + '</div>').join('') +
        imports + '</section>' : imports && '<details class="card block morning-import"><summary>Загрузить новые данные поля</summary>' + imports + '</details>') +
      '<section class="card block morning-form" id="morning-inspection" aria-labelledby="morning-inspect-title" hidden></section>' +
      '<section class="card block morning-history" aria-labelledby="morning-history-title"><h2 id="morning-history-title">' + (view.training ? 'Учебный журнал · поле №20' : 'Осмотры по утренним карточкам · сезон 2027') + '</h2><p class="morning-saved" role="status"></p><div class="morning-entries"></div></section>';
    renderTarget(view);
    renderForm(view);
    renderHistory(view);
    if (haveBoundary) drawMap(view);
  }
  function renderTarget(view) {
    const {root, points, selected, card, draft} = view;
    const point = points.find(p => p.id === selected);
    const done = inspected(card,point);
    const pending = points.filter(p => isSignal(p) && !inspected(card,p));
    const badge = root.querySelector('.morning-status');
    const label = isSignal(card) && !pending.length ? 'Осмотры по сигналам завершены' : pending.length && pending.every(p => later(card,p)) ? 'Запланировать осмотр' : statuses[card.status] || statuses.no_data;
    badge.dataset.status = isSignal(card) && !pending.length ? 'normal' : card.status;
    badge.innerHTML = '<i aria-hidden="true"></i>' + escape(label);
    const manual = point && point.id === card.manual_point?.id;
    const today = view.training ? trainingDay : moscowInput().slice(0,10);
    const future = card.date > today;
    const selector = root.querySelector('.morning-selector');
    const choosing = selector.contains(document.activeElement);
    selector.innerHTML = points.length > 1 ? '<label class="morning-control"><span class="sr">Место</span><select id="morning-point"' + (draft || view.busy ? ' disabled' : '') + '>' + points.map(p => '<option value="' + escape(p.id) + '"' + (p.id === selected ? ' selected' : '') + '>' + escape(p.name) + (inspected(card,p) ? ' · осмотрено' : later(card,p) ? ' · с ' + escape(dateText(p.inspect_from)) : isSignal(p) && p.id !== selected ? ' · ' + escape(statuses[p.status]) : '') + '</option>').join('') + '</select></label>' : '';
    if (choosing) selector.querySelector('select:not(:disabled)')?.focus({preventScroll:true});
    let target = '', evidence = '';
    if (isSignal(point)) {
      target = '<h3>' + escape(point.name) + '</h3>' + (done ? '<p class="morning-saved">Осмотрено · ' + escape(visitTime(done.observed_at)) + ' МСК</p><p><b>Решение</b> · ' + escape(done.decision) + '</p>' : '') + (point.inspect_from || point.inspect_by ? '<p class="morning-window">' + (later(card,point) ? 'Запланировать осмотр' : 'Срок осмотра') + (point.inspect_from ? ' с ' + escape(dateText(point.inspect_from)) : '') + (point.inspect_by ? ' по ' + escape(dateText(point.inspect_by)) : '') + '</p>' : '');
      evidence = '<div class="morning-evidence"><h4>Почему здесь</h4>' + reasonsList(point.reasons || []) + '<p class="hint">Расчёт по пилотным порогам. Признаки и необходимость обработки оценивает агроном при осмотре.</p></div>';
    } else {
      const note = future ? 'Расчёт на этот день появится утром выбранной даты.' : isSignal(card) ? 'В этой точке выезд по сигналу не назначен.' : card.status === 'normal' ? 'Порог для выезда по сигналу не достигнут.' : 'На эту дату выезд по сигналу не назначен.';
      target = '';
      if (manual) target = '<h3>Самостоятельный осмотр</h3><p>' + escape(note) + ' Ориентир на карте доступен для планового обхода.</p>';
      else if (point) target += '<h3>' + escape(point.name) + '</h3><p>Здесь можно провести самостоятельный осмотр.</p>' + list(point.reasons || []);
      else target += '<p>' + escape(note) + ' Для записи осмотра нужно подтвердить место на карте.</p>';
    }
    const canStart = point && !future && (!done || view.training) && (!isSignal(point) || !later(card,point) || point.inspect_from <= today);
    const startLabel = view.training ? (done ? 'Повторить учебный осмотр' : 'Начать учебный осмотр') :
      (isSignal(point) ? 'Начать осмотр' : 'Начать самостоятельный осмотр');
    root.querySelector('.morning-target').innerHTML = target + '<div class="morning-route-actions">' +
      (draft ? '<button type="button" class="btn btn-primary" data-morning="continue">Перейти к записи осмотра</button>' : canStart ? '<button type="button" class="btn btn-primary" data-morning="start"' + (view.busy ? ' disabled' : '') + '>' + (view.busy ? 'Фиксируем место…' : startLabel) + '</button>' : '') +
      (point && card.boundary ? '<button type="button" class="btn btn-secondary morning-locate" data-morning="map">Показать на карте</button>' : '') +
      (root.querySelector('.morning-gaps') ? '<button type="button" class="btn btn-ghost" data-morning="gaps">Каких данных не хватает ↓</button>' : '') + '</div>' + evidence;
    const coord = root.querySelector('.morning-coords');
    coord.innerHTML = point ? '<strong>' + escape(point.name) + '</strong><span>' + escape(coordinates(point)) + ' · широта, долгота</span>' : '';
    view.map?.highlight(selected);
  }
  async function drawMap(view) {
    const container = view.root.querySelector('.morning-map');
    try {
      mapBundle ??= json('/scouting/assets/public-context.json').catch(error => { mapBundle = null; throw error; });
      const bundle = await mapBundle;
      if (active !== view || !container.isConnected) return;
      view.map = window.ScoutingMap.sensorMap({container, bundle, fid:view.card.field_id, boundary:view.card.boundary, presentation:true,
        mapTitle:view.training ? 'Поле №20 · учебный обход' : 'Поле №20 · утренний обход',
        candidates:view.points.map((p,index) => ({...p, rank:index+1, inspectionLabel:p.id === view.card.manual_point?.id ? 'Ориентир' : p.name})),
        onSelect:id => choose(view, id)});
      view.map.highlight(view.selected);
    } catch {
      if (container.isConnected) container.textContent = 'Подложка карты недоступна. Используйте координаты места осмотра.';
    }
  }
  function choose(view, id) {
    if (view.draft || view.busy || !view.points.some(p => p.id === id)) return;
    view.selected = id;
    view.root.querySelector('.morning-feedback').textContent = '';
    renderTarget(view);
  }
  function renderHistory(view) {
    const rows = view.card.history || [];
    view.root.querySelector('.morning-history .morning-saved').textContent = view.notice;
    const empty = view.training ? 'Здесь сохраняются ваши учебные осмотры и решения. Журнал хозяйства ведётся отдельно.' : 'За сезон ещё нет сохранённых осмотров поля №20.';
    view.root.querySelector('.morning-entries').innerHTML = rows.length ? '<ol>' + rows.map(row => '<li><div class="morning-history-head"><strong>' + escape(row.zone_name || 'Поле №20') + '</strong><time>' + escape(visitTime(row.observed_at)) + ' МСК</time></div><p class="hint">' + escape(row.actor) + ' · ' + (row.inspection_kind === 'signal' ? 'По сигналу' : 'Самостоятельный осмотр') + '</p><p><b>' + escape(outcomes[row.outcome] || row.outcome) + '</b></p>' + (row.notes ? '<p>' + escape(row.notes) + '</p>' : '') + '<p class="morning-logged-decision"><b>Решение агронома</b>' + escape(row.decision) + '</p></li>').join('') + '</ol>' : '<p>' + empty + '</p>';
  }
  function renderForm(view) {
    const box = view.root.querySelector('.morning-form');
    const d = view.draft;
    box.hidden = !d;
    if (!d) { box.replaceChildren(); return; }
    const values = d.values;
    const locked = Boolean(d.pending || view.busy);
    const atInput = values.time_mode === 'specified';
    const minTime = view.training || d.issue.inspection_kind === 'signal' ? moscowInput(d.issue.issued_at) : d.issue.signal_date + 'T00:00:00';
    const timeMode = view.training ? '' : '<label class="morning-control">Время осмотра, МСК<select name="time_mode"><option value="now">Сейчас, при сохранении</option><option value="specified"' + (atInput ? ' selected' : '') + '>Указать фактическое время</option></select></label>';
    const confirmText = view.training ? 'Подтверждаю запись учебного осмотра' : 'Подтверждаю, что осмотрел(а) это место в поле';
    const saveText = view.training ? 'Сохранить в учебный журнал' : 'Сохранить в журнал';
    box.innerHTML = '<div><div class="eyebrow">' + (d.issue.inspection_kind === 'signal' ? 'Осмотр по сигналу' : 'Самостоятельный осмотр') + ' · ' + escape(dateText(d.issue.signal_date)) + '</div><h2 id="morning-inspect-title" tabindex="-1">' + (view.training ? 'Результат учебного осмотра' : 'Результат осмотра') + '</h2><p>' + escape(d.issue.zone_name) + '</p></div>' +
      '<form id="morning-result"><fieldset' + (locked ? ' disabled' : '') + '><div class="morning-form-grid"><label class="morning-control">Кто осмотрел<input name="actor" autocomplete="name" maxlength="120" required value="' + escape(values.actor) + '"></label>' +
      timeMode + '<label class="morning-control" id="morning-time-label"' + (atInput ? '' : ' hidden') + '>Дата и время, МСК<input type="datetime-local" name="observed_at" step="1" min="' + escape(minTime) + '"' + (view.training ? ' max="' + trainingDay + 'T23:59:59"' : '') + ' value="' + escape(values.observed_at) + '"' + (atInput ? ' required' : '') + '></label></div>' +
      '<label class="morning-control">Что обнаружили<select name="outcome" required><option value="">Выберите результат</option>' + ['found','clear','uncertain'].map(key => '<option value="' + key + '"' + (values.outcome === key ? ' selected' : '') + '>' + outcomes[key] + '</option>').join('') + '</select></label>' +
      '<label class="morning-control">Наблюдения<textarea name="notes" maxlength="10000" rows="3" required placeholder="Какие растения и признаки вы осмотрели?">' + escape(values.notes) + '</textarea></label>' +
      '<label class="morning-control">Решение агронома<textarea name="decision" maxlength="2000" rows="2" required placeholder="Что решили сделать и когда?">' + escape(values.decision) + '</textarea></label>' +
      '<label class="morning-confirm"><input name="confirmed" type="checkbox" required' + (values.confirmed ? ' checked' : '') + '>' + confirmText + '</label></fieldset>' +
      '<div class="morning-actions"><button type="submit" class="btn btn-primary"' + (view.busy ? ' disabled' : '') + '>' + (view.busy ? 'Сохраняем…' : d.pending ? 'Повторить сохранение' : saveText) + '</button>' +
      (!locked ? '<button type="button" class="btn btn-ghost" data-morning="cancel">Отменить осмотр</button>' : '') + '</div><p role="status" class="morning-form-message"></p></form>';
    if (d.pending && !view.busy) box.querySelector('.morning-form-message').textContent = 'Подтверждения записи пока нет. Можно безопасно повторить сохранение.';
  }
  function requestId() {
    return [...crypto.getRandomValues(new Uint8Array(16))].map(byte => byte.toString(16).padStart(2,'0')).join('');
  }
  async function start(view) {
    if (view.busy || view.draft) return;
    view.busy = true;
    renderTarget(view);
    const feedback = view.root.querySelector('.morning-feedback');
    feedback.replaceChildren();
    try {
      const issue = await post(view, 'issues', {date:view.card.date, card_version:view.card.card_version, point_id:view.selected});
      view.draft = {issue, request_id:requestId(), values:{actor:'', time_mode:view.training ? 'specified' : 'now',
        observed_at:view.training ? moscowInput(view.card.suggested_observed_at) : '', outcome:'', notes:'', decision:'', confirmed:false}};
      putDraft(view.draftKey, view.draft);
      if (active !== view) return;
      view.busy = false;
      renderForm(view);
      const heading = view.root.querySelector('#morning-inspect-title');
      heading.focus();
      heading.scrollIntoView({block:'start'});
    } catch (error) {
      if (active !== view) return;
      feedback.textContent = error.status ? error.message : 'Не удалось начать осмотр. Проверьте соединение и попробуйте снова.';
      if ([400,401,403,409].includes(error.status)) {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'btn btn-secondary';
        retry.dataset.morning = 'reload';
        retry.textContent = 'Обновить карточку';
        feedback.append(' ', retry);
      }
    } finally {
      view.busy = false;
      if (active === view) renderTarget(view);
    }
  }
  function capture(view, el) {
    const draft = view.draft;
    if (!draft || draft.pending || !el.closest('#morning-result') || !Object.hasOwn(draft.values, el.name)) return;
    draft.values[el.name] = el.name === 'confirmed' ? el.checked : el.value;
    putDraft(view.draftKey, draft);
  }
  function change(view, event) {
    const el = event.target;
    if (el.id === 'morning-day' && el.reportValidity()) {
      location.hash = fieldRoute + '&date=' + encodeURIComponent(el.value);
    } else if (el.id === 'morning-point') choose(view, el.value);
    else if (view.draft && el.closest('#morning-result')) {
      capture(view, el);
      if (el.name === 'time_mode') {
        const label = view.root.querySelector('#morning-time-label');
        label.hidden = el.value !== 'specified';
        const input = label.querySelector('input');
        input.required = !label.hidden;
        if (!label.hidden && !input.value) {
          input.value = moscowInput();
          capture(view, input);
        }
      }
    }
  }
  function click(view, event) {
    const action = event.target.closest('[data-morning]')?.dataset.morning;
    if (action === 'reload' && !view.busy) load(view);
    if (action === 'start') start(view);
    if (['gaps','continue','map'].includes(action)) {
      const destinations = {gaps:'.morning-gaps h2', continue:'#morning-inspect-title', map:'#morning-map-title'};
      const heading = view.root.querySelector(destinations[action]);
      heading.tabIndex = -1;
      heading.focus();
      heading.scrollIntoView({block:'start'});
    }
    if (action === 'cancel' && view.draft && !view.busy && !view.draft.pending) {
      if ((view.draft.values.notes || view.draft.values.decision || view.draft.values.actor || view.draft.values.outcome) && !window.confirm('Удалить незаписанный результат осмотра?')) return;
      putDraft(view.draftKey, null);
      view.draft = null;
      renderTarget(view);
      renderForm(view);
      view.root.querySelector('[data-morning="start"]')?.focus();
    }
  }
  async function save(view, form) {
    const d = view.draft;
    if (!d || view.busy || form.id !== 'morning-result' || !form.reportValidity()) return;
    if (!d.pending) {
      const v = d.values;
      d.pending = {request_id:d.request_id, issue_id:d.issue.issue_id, point_id:d.issue.point_id,
        observed_at:v.time_mode === 'specified' ? v.observed_at + '+03:00' : new Date().toISOString(),
        actor:v.actor.trim(), outcome:v.outcome, notes:v.notes.trim(), decision:v.decision.trim(),
        [view.training ? 'training_visit_confirmed' : 'real_visit_confirmed']:v.confirmed};
    }
    putDraft(view.draftKey, d);
    view.busy = true;
    renderForm(view);
    try {
      const row = await post(view, 'inspections', d.pending);
      putDraft(view.draftKey, null);
      view.draft = null;
      view.notice = view.training ? 'Результат и решение сохранены в учебном журнале.' : 'Результат осмотра и решение сохранены.';
      if (active !== view) return;
      view.card.history = [row, ...(view.card.history || []).filter(item => item.id !== row.id)];
      renderForm(view);
      renderHistory(view);
      view.root.querySelector('.morning-history').scrollIntoView({block:'start'});
      try {
        const current = await json(view.api + 'morning?date=' + encodeURIComponent(view.card.date), {signal:view.controller.signal});
        if (active !== view) return;
        view.card.history = current.history;
        view.card.token = current.token;
        renderHistory(view);
      } catch { /* The confirmed visit remains visible if refreshing the history fails. */ }
    } catch (error) {
      const recoverable = [400,401,403,404,409,422].includes(error.status);
      if (recoverable) delete d.pending;
      putDraft(view.draftKey,d);
      if (active !== view) return;
      view.busy = false;
      renderForm(view);
      const message = view.root.querySelector('.morning-form-message');
      message.textContent = recoverable ? error.message : 'Подтверждения записи пока нет. Повторите сохранение, когда появится связь.';
      if ([401,403].includes(error.status)) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-secondary';
        button.dataset.morning = 'reload';
        button.textContent = 'Обновить подключение';
        message.append(' ', button);
      }
    } finally {
      view.busy = false;
      if (active === view) renderTarget(view);
    }
  }
  window.Field20Morning = {mount, unmount};
})();
