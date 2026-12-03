(() => {
  'use strict';
  const sections = [
    ['today', 'Сегодня', '/workstation/#today'],
    ['map', 'Карта', '/scouting#map'],
    ['season', 'Сезон', '/workstation/#season'],
    ['trips', 'Выезд', '/scouting#plan'],
    ['journal', 'Журнал', '/scouting/inspections'],
    ['data', 'Данные', '/workstation/#data'],
    ['sensors', 'Датчики', '/workstation/#sensors']
  ].map(([id,label,href]) => ({id,label,href}));
  const paths = {
    today:'<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4Z"/><path d="M10 21h4"/>',
    map:'<path d="m3 6 6-3 6 3 6-3v15l-6 3-6-3-6 3Z"/><path d="M9 3v15M15 6v15"/>',
    season:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M8 4v16M13 4v16M18 4v16"/>',
    trips:'<circle cx="6" cy="5" r="2"/><circle cx="18" cy="19" r="2"/><path d="M8 5h8a4 4 0 0 1 0 8H8a3 3 0 0 0 0 6h8"/>',
    journal:'<path d="M3 11a9 9 0 1 1 2 7M3 4v7h7"/><path d="M12 7v6l4 2"/>',
    data:'<path d="M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3Z"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    sensors:'<circle cx="12" cy="10" r="2"/><path d="M6 15a8 8 0 0 1 0-10m12 0a8 8 0 0 1 0 10M12 12v9m-4 0h8"/>',
    cloud:'<path d="M7 18h10a4 4 0 0 0 .5-8 6 6 0 0 0-10.5 1.5 3.3 3.3 0 0 0 0 6.5Z"/>',
    search:'<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    help:'<circle cx="12" cy="12" r="9"/><path d="M9.3 8.8a2.8 2.8 0 1 1 4.4 2.3c-1.2.8-1.7 1.4-1.7 2.6m0 3.2h.01"/>'
  };
  const icon = name => '<svg class="i" viewBox="0 0 24 24" aria-hidden="true">'+paths[name]+'</svg>';
  const top = () => document.getElementById('agro-top');
  const rail = () => document.getElementById('rail');
  const formatNumber = new Intl.PluralRules('ru');
  const title = 'Найти поле или раздел';

  function mount() {
    if (!top() || !rail()) return;
    top().innerHTML = '<a class="agro-brand" href="/workstation/" aria-label="AgroPulse, рабочее место">'+
      '<span class="agro-mark" aria-hidden="true"><svg viewBox="0 0 32 32"><path d="M7 25V15M16 25V10M25 25V16"/>'+
      '<path d="M7 15C2 14 3 7 3 7s7 0 7 5c0 2-3 3-3 3ZM16 10c-1-6 6-8 6-8s3 7-3 9M25 16c-4-3-2-8-2-8s7 2 6 6c-1 2-4 2-4 2Z"/><path d="M4 28h24"/></svg></span>'+
      '<span><b>AgroPulse</b><small>ONLYFARMS</small></span></a>'+
      '<div class="agro-farm"><strong id="farm-title">Хозяйство</strong><span id="farm-sub">Данные хозяйства</span></div>'+
      '<div class="agro-tools"><span class="example agro-example" hidden>Пример 2024</span>'+
      '<button id="leave-example" type="button" class="agro-return" hidden>К хозяйству</button><span id="fresh" class="agro-fresh" hidden></span>'+
      '<button type="button" class="agro-search" id="open-pal" aria-label="'+title+' (Ctrl+K)">'+icon('search')+
      '<span>'+title+'</span><kbd>Ctrl K</kbd></button>'+
      '<a class="agro-help" href="/scouting/about" aria-label="Справка" title="Справка">'+icon('help')+'</a></div>';
    renderNav('');
  }

  function renderNav(active, {buttons=new Set(), badges={}}={}) {
    rail().innerHTML = sections.map(({id,label,href}) => {
      const tag = buttons.has(id) ? 'button' : 'a';
      const action = tag==='button' ? ' type="button" data-nav="'+id+'"' : ' href="'+href+'"';
      const badge = badges[id] ? '<span class="agro-nav-badge" aria-label="'+badges[id]+'">'+badges[id]+'</span>' : '';
      return (id==='data' ? '<span class="agro-rail-spacer" aria-hidden="true"></span>' : '')+
        '<'+tag+action+' data-shell-section="'+id+'"'+(id===active?' aria-current="page"':'')+'><span class="ic">'+icon(id)+'</span>'+
        '<span>'+label+'</span>'+badge+'</'+tag+'>';
    }).join('');
  }

  function active(id) {
    for (const control of rail()?.querySelectorAll('[data-shell-section]') || []) {
      if (control.dataset.shellSection===id) control.setAttribute('aria-current','page');
      else control.removeAttribute('aria-current');
    }
  }

  function context({label='Хозяйство', caption='Данные хозяйства', date, training=false, localData=false}={}) {
    document.getElementById('farm-title').textContent = label;
    document.getElementById('farm-sub').textContent = caption;
    top().classList.toggle('agro-training', training);
    const fresh = document.getElementById('fresh');
    fresh.hidden = !/^\d{4}-\d{2}-\d{2}$/.test(date || '');
    if (fresh.hidden) { fresh.replaceChildren(); return; }
    const formatted = date.split('-').reverse().join('.');
    fresh.innerHTML = '<a href="/workstation/#data"'+(localData?' data-nav="data"':'')+
      ' aria-label="Погода по '+formatted+'">'+icon('cloud')+'<span>Погода по</span> <b>'+formatted+'</b></a>';
  }

  function farmCaption(data) {
    const years = Object.keys(data?.rotation || {}).filter(year => year<=data?.weather?.last_date?.slice(0,4)).sort();
    const count = data?.rotation?.[years.at(-1)]?.length;
    if (count==null) return 'Данные хозяйства';
    return count+' '+({one:'участок',few:'участка',many:'участков',other:'участка'}[formatNumber.select(count)])+' в севообороте';
  }

  window.AgroShell = {sections, icon, mount, renderNav, active, context, farmCaption};
  if (!document.getElementById('agro-top') || document.getElementById('main')) return;
  if (location.pathname==='/scouting/inspections' && window.parent!==window) return;
  document.documentElement.dataset.agroShell = 'scouting';
  mount();
  active(location.pathname==='/scouting/about'?'':location.pathname.endsWith('/inspections')?'journal':'today');
  const openSearch = () => location.assign('/workstation/#today?search=1');
  document.getElementById('open-pal').addEventListener('click',openSearch);
  document.addEventListener('keydown',event=>{
    if ((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')) {
      event.preventDefault(); openSearch();
    }
  });
  fetch('/api/workstation/farm-seasons').then(response=>response.ok?response.json():null).then(data=>{
    if(data)context({caption:farmCaption(data),date:data.weather?.last_date});
  }).catch(()=>{});
})();
