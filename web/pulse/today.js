/* Экран «Сегодня» · «Пульс 2.0».
   Разметка строится через DOM API (textContent), без вставки HTML-строк и без атрибутов style,
   чтобы страница работала под CSP script-src 'self'; style-src 'self'. */
(() => {
  'use strict';

  const STATUS = {
    risk: {label: 'Риск', chip: 'chip-risk', order: 0},
    check: {label: 'Проверить', chip: 'chip-check', order: 1},
    normal: {label: 'Норма', chip: 'chip-normal', order: 2},
    no_rules: {label: 'Нет правил', chip: 'chip-muted', order: 3},
    no_data: {label: 'Нет данных', chip: 'chip-muted', order: 4}
  };
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const TRIP_KEY = 'agropulse:pulse2:trip';

  const $ = id => document.getElementById(id);
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const parseDay = iso => {
    const [y, m, d] = iso.split('-').map(Number);
    return new Date(y, m - 1, d);
  };
  const longDate = iso => parseDay(iso).toLocaleDateString('ru-RU', {weekday: 'long', day: 'numeric', month: 'long'});
  const shortDate = iso => parseDay(iso).toLocaleDateString('ru-RU', {day: 'numeric', month: 'long'});
  const weekday = iso => parseDay(iso).toLocaleDateString('ru-RU', {weekday: 'short', day: 'numeric', month: 'long'});
  const temp = t => (t > 0 ? '+' : t < 0 ? '−' : '') + Math.abs(t) + '°';
  const plural = (n, one, few, many) => {
    const a = n % 10, b = n % 100;
    return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many;
  };

  let trip = [];
  try { trip = JSON.parse(localStorage.getItem(TRIP_KEY) || '[]'); } catch { trip = []; }
  const saveTrip = () => { try { localStorage.setItem(TRIP_KEY, JSON.stringify(trip)); } catch { /* хранилище недоступно */ } };

  function renderSummary(fields) {
    const box = $('summary');
    box.replaceChildren();
    const count = s => fields.filter(f => f.status === s).length;
    const tiles = [
      ['risk', count('risk'), plural(count('risk'), 'поле', 'поля', 'полей') + ' в зоне риска'],
      ['check', count('check'), 'стоит проверить'],
      ['normal', count('normal'), 'в норме']
    ];
    for (const [status, n, text] of tiles) {
      const tile = el('div', 'tile tile-' + status);
      tile.append(el('span', 'tile-num', String(n)), el('span', 'tile-text', text));
      box.append(tile);
    }
  }

  function renderQueue(fields) {
    const list = $('field-list');
    list.replaceChildren();
    const queue = fields.filter(f => f.status === 'risk' || f.status === 'check');
    if (!queue.length) {
      list.append(el('li', 'empty', 'Сегодня осматривать срочно нечего. Все поля в норме.'));
      return;
    }
    for (const f of queue) {
      const meta = STATUS[f.status];
      const item = el('li', 'field-card field-' + f.status);
      const id = el('span', 'field-id', f.field);
      const body = el('div', 'field-body');
      const title = el('div', 'field-title');
      title.append(el('strong', null, f.crop + ' · ' + f.stage), el('span', 'chip ' + meta.chip, meta.label));
      body.append(title);
      for (const reason of f.reasons) body.append(el('p', 'field-reason', reason));
      const due = el('div', 'field-due');
      due.append(el('span', 'due', f.inspect_by ? 'до ' + shortDate(f.inspect_by) : '—'), el('span', 'caption', f.cause));
      const inTrip = trip.includes(f.field);
      const btn = el('button', 'btn ' + (inTrip ? 'btn-soft' : f.status === 'risk' ? 'btn-primary' : 'btn-soft'),
        inTrip ? 'В выезде ✓' : 'В выезд');
      btn.type = 'button';
      btn.setAttribute('aria-pressed', String(inTrip));
      btn.setAttribute('aria-label', (inTrip ? 'Убрать из выезда поле ' : 'Добавить в выезд поле ') + f.field);
      btn.addEventListener('click', () => {
        trip = trip.includes(f.field) ? trip.filter(x => x !== f.field) : [...trip, f.field];
        saveTrip();
        render();
      });
      item.append(id, body, due, btn);
      list.append(item);
    }
  }

  function renderTrip() {
    const box = $('trip');
    box.hidden = !trip.length;
    $('trip-count').textContent = trip.length + ' ' + plural(trip.length, 'поле', 'поля', 'полей');
    $('trip-fields').textContent = trip.join(', ');
  }

  function renderMap(fields) {
    const svg = $('farm-map');
    svg.replaceChildren();
    for (const f of fields) {
      if (!f.shape) continue;
      const g = document.createElementNS(SVG_NS, 'g');
      g.setAttribute('class', 'parcel parcel-' + f.status);
      const poly = document.createElementNS(SVG_NS, 'polygon');
      poly.setAttribute('points', f.shape.map(p => p.join(',')).join(' '));
      const cx = f.shape.reduce((s, p) => s + p[0], 0) / f.shape.length;
      const cy = f.shape.reduce((s, p) => s + p[1], 0) / f.shape.length;
      const label = document.createElementNS(SVG_NS, 'text');
      label.setAttribute('x', cx.toFixed(1));
      label.setAttribute('y', (cy + 5).toFixed(1));
      label.setAttribute('text-anchor', 'middle');
      label.textContent = f.field;
      g.append(poly, label);
      svg.append(g);
    }
    const flagged = fields.filter(f => f.status === 'risk' || f.status === 'check')
      .map(f => f.field + ' — ' + STATUS[f.status].label.toLowerCase());
    svg.setAttribute('aria-label', 'Схема полей хозяйства' + (flagged.length ? ': ' + flagged.join(', ') : ''));
  }

  function renderWeather(days, source) {
    const dl = $('weather');
    dl.replaceChildren();
    for (const d of days) {
      const row = el('div', 'weather-row' + (d.t_min <= 0 ? ' is-frost' : ''));
      row.append(el('dt', null, weekday(d.date)), el('dd', null, temp(d.t_max) + ' / ' + temp(d.t_min)));
      dl.append(row);
    }
    $('weather-source').textContent = source || '';
  }

  let data = null;
  function render() {
    const fields = [...data.fields].sort((a, b) =>
      STATUS[a.status].order - STATUS[b.status].order || String(a.inspect_by || '9999').localeCompare(String(b.inspect_by || '9999')));
    $('farm-name').textContent = data.farm + ' · ' + fields.length + ' ' + plural(fields.length, 'поле', 'поля', 'полей');
    $('data-badge').hidden = !data.sample;
    $('page-date').textContent = longDate(data.date);
    renderSummary(fields);
    renderQueue(fields);
    renderTrip();
    renderMap(fields);
    renderWeather(data.weather || [], data.weather_source);
  }

  document.addEventListener('DOMContentLoaded', () => {
    data = window.AgroPulseSample;
    render();
    $('refresh').addEventListener('click', render);
    $('trip-clear').addEventListener('click', () => { trip = []; saveTrip(); render(); });
  });
})();
