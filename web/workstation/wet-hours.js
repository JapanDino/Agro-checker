'use strict';

const form = document.querySelector('#station');
const feedback = document.querySelector('#feedback');
const result = document.querySelector('#result');
const download = document.querySelector('#download');
let latest = null;
const nights = document.querySelector('#night-result');
const downloadNights = document.querySelector('#download-nights');
const hoursFormat = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 1});

function showNights(data) {
  const heading = document.createElement('h3');
  heading.textContent = 'С 19:00 до 07:00 · ' + document.querySelector('#zone').value;
  const table = document.createElement('table');
  const tr = table.createTHead().insertRow();
  for (const name of ['Утро', 'Оценка, ч', 'Диапазон, ч', 'Датчик, ч', 'Часов погоды']) {
    const th = document.createElement('th');
    th.textContent = name;
    tr.append(th);
  }
  const body = table.createTBody();
  for (const n of data.nights) {
    const row = body.insertRow();
    const value = x => x === null ? '—' : hoursFormat.format(x);
    const range = n.range_hours ? n.range_hours.map(value).join('–') : '—';
    for (const x of [n.morning, value(n.estimated_hours), range, value(n.sensor_hours), n.available_hours+' / '+n.expected_hours])
      row.insertCell().textContent = x;
  }
  const summary = document.createElement('p');
  const check = data.sensor_check;
  summary.textContent = check.nights ? 'Сопоставимых ночей с датчиком: '+check.nights+
    '. Средняя абсолютная ошибка: '+hoursFormat.format(check.mae_hours)+' ч.' :
    'Для сверки нужны полные ночи с погодой и измеренными минутами увлажнения.';
  if (data.nights.some(n => !n.aligned_hours))
    summary.textContent += ' Границы ночи этого часового пояса не совпадают с часовой сеткой CSV.';
  if (data.nights.some(n => n.estimated_hours !== null && !n.range_hours))
    summary.textContent += ' Диапазон ошибки проверен для полных 12-часовых ночей с одной моделью.';
  const dailyHeading = document.createElement('h3');
  dailyHeading.textContent = 'Суточный подсчёт влажных часов';
  nights.replaceChildren(heading, table, summary, dailyHeading);
  downloadNights.hidden = data.nights.length === 0;
}

function display(data) {
  const table = document.createElement('table');
  const heading = table.createTHead().insertRow();
  for (const title of ['Дата (UTC)', 'Влажные часы', 'Доступные часы']) {
    const th = document.createElement('th');
    th.textContent = title;
    heading.append(th);
  }
  const body = table.createTBody();
  for (const day of data.days) {
    const row = body.insertRow();
    for (const value of [day.date, day.wet, day.hours + ' / 24']) {
      row.insertCell().textContent = value;
    }
  }
  result.replaceChildren(table);
  const labels = {station:'метеостанция', station_extended:'расширенная метеостанция',
    grid:'ERA5', seamless:'ERA5-Seamless'};
  feedback.textContent = Object.entries(data.sources).map(([key, count]) => labels[key] + ' · ' + count + ' ч').join(', ')
    || 'В файле нет часов с полным набором измерений.';
  latest = data;
  download.hidden = false;
  showNights(data);
}

async function calculate(useExample) {
  latest = null;
  result.replaceChildren();
  download.hidden = true;
  downloadNights.hidden = true;
  nights.replaceChildren();
  feedback.textContent = 'Выполняется расчёт…';
  const buttons = form.querySelectorAll('button');
  buttons.forEach(button => { button.disabled = true; });
  try {
    let csv;
    if (useExample) {
      const sample = await fetch('/workstation/wetness-example.csv');
      if (!sample.ok) throw new Error('Не удалось открыть пример.');
      csv = await sample.text();
      form.querySelector('#source').value = 'station';
      form.querySelector('#lat').value = '43.14322';
      form.querySelector('#lon').value = '3.13551';
      form.querySelector('#zone').value = 'Europe/Paris';
      form.querySelector('#csv').value = '';
    } else {
      const file = form.querySelector('#csv').files[0];
      if (!file) throw new Error('Выберите CSV метеостанции.');
      if (file.size > 2000000) throw new Error('Выберите CSV размером до 2 МБ.');
      csv = await file.text();
    }
    const response = await fetch('/api/workstation/wet-hours', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Field-Token': form.dataset.token},
      body: JSON.stringify({csv, source: form.querySelector('#source').value, timezone: form.querySelector('#zone').value.trim(),
        latitude: Number(form.querySelector('#lat').value),
        longitude: Number(form.querySelector('#lon').value)})
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || 'Не удалось рассчитать влажные часы.');
    display(payload);
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}

form.addEventListener('submit', event => { event.preventDefault(); calculate(false); });
form.querySelector('#example').addEventListener('click', () => calculate(true));
function downloadCsv(lines, name) {
  const url = URL.createObjectURL(new Blob([lines.join('\n')], {type: 'text/csv;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
download.addEventListener('click', () => {
  if (!latest) return;
  const hasSensor = latest.hours.some(x => x.leaf_wet_minutes != null);
  const lines = ['end_utc,model_score,wet,mode' + (hasSensor ? ',leaf_wet_minutes' : '')];
  for (const x of latest.hours) {
    const values = [x.end_utc, x.score ?? '', x.wet === null ? '' : Number(x.wet), x.mode ?? ''];
    if (hasSensor) values.push(x.leaf_wet_minutes ?? '');
    lines.push(values.join(','));
  }
  downloadCsv(lines, 'wet-hours.csv');
});
downloadNights.addEventListener('click', () => {
  if (!latest) return;
  const lines = ['morning,timezone,estimated_hours,range_low,range_high,sensor_hours,weather_hours,sensor_coverage,expected_hours,sources'];
  for (const x of latest.nights)
    lines.push([x.morning, x.timezone, x.estimated_hours, ...(x.range_hours || [null,null]), x.sensor_hours,
      x.available_hours, x.sensor_coverage, x.expected_hours, x.sources.join('+')].join(','));
  downloadCsv(lines, 'wet-nights.csv');
});
