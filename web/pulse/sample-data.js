/* Пример данных для экрана «Сегодня» в стиле «Пульс 2.0».
   Форма повторяет ответ /api/workstation/today (fields, summary, date),
   чтобы позже заменить пример на настоящий расчёт без переделки разметки. */
(() => {
  'use strict';
  window.AgroPulseSample = Object.freeze({
    sample: true,
    farm: 'Хозяйство «Пример»',
    date: '2024-05-20',
    weather_source: 'ERA5 · сектор 0,25°',
    weather: [
      {date: '2024-05-20', t_max: 19, t_min: 9},
      {date: '2024-05-21', t_max: 14, t_min: 3},
      {date: '2024-05-22', t_max: 11, t_min: -2}
    ],
    fields: [
      {field: 'R11', crop: 'Озимая пшеница', stage: 'выход в трубку', area_ha: 42.6, status: 'risk',
       cause: 'септориоз', inspect_by: '2024-05-21',
       reasons: ['Влажный лист 31 ч при 12–22 °C за пять суток.', 'Последняя обработка 24 дня назад.'],
       shape: [[10, 14], [120, 8], [128, 92], [14, 98]]},
      {field: 'R4', crop: 'Озимая пшеница', stage: 'кущение', area_ha: 31.2, status: 'risk',
       cause: 'заморозок', inspect_by: '2024-05-22',
       reasons: ['Заморозок −2 °C в ночь на 22 мая, низина у лесополосы.'],
       shape: [[140, 98], [210, 94], [214, 182], [134, 182]]},
      {field: 'R7', crop: 'Ячмень яровой', stage: 'всходы', area_ha: 27.9, status: 'check',
       cause: 'снимок', inspect_by: '2024-05-24',
       reasons: ['NDVI ниже соседних полей на 0,08 по снимку Sentinel-2 от 18 мая.'],
       shape: [[14, 106], [128, 100], [122, 180], [18, 182]]},
      {field: 'R2', crop: 'Подсолнечник', stage: 'всходы', area_ha: 55.0, status: 'normal',
       cause: '', inspect_by: null, reasons: [],
       shape: [[134, 8], [292, 16], [286, 84], [140, 90]]},
      {field: 'R9', crop: 'Кукуруза', stage: '3 листа', area_ha: 38.4, status: 'normal',
       cause: '', inspect_by: null, reasons: [],
       shape: [[220, 94], [288, 92], [292, 180], [222, 182]]}
    ]
  });
})();
