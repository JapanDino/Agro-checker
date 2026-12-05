'use strict';
(async () => {
  const $ = id => document.getElementById(id), NS = 'http://www.w3.org/2000/svg';
  const S = {step:6, fid:'R11', metric:'ndmi', detail:null, data:null, geometry:null, relative:null, selectedLocation:null, placeComparison:null, task:null, series:null, busy:false, locationPending:false, visitPreview:false, comparison:null, commonBusy:false,locationConfirmed:false,compareView:"pair"};
  const drafts = new Map();let detailRun = 0, historyRun = 0, locationRun = 0, routeRun = 0, draftKey = '', taskRequest = '', commonRun = 0;
  let reviewRun=0,reviewKey='',reviewData=null;
  let linkedVisit=null,lastMapArea=S.fid,mapField=null;
  const date = v => v!=null&&Number.isFinite(new Date(v).getTime()) ? new Date(v).toLocaleDateString('ru-RU',{timeZone:'Europe/Moscow'}) : '—';
  const datetime = v => new Date(v).toLocaleString('ru-RU',{timeZone:'Europe/Moscow',dateStyle:'medium',timeStyle:'short'});
  const num = (v,d=3) => typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d).replace('.',',') : '—';
  const signed = v => typeof v === 'number' ? (v>0?'+':'')+num(v) : '—';
  const daySpan = value => {const n=Math.round(value),r=n%100;return `${n} ${r>=11&&r<=14?'дней':n%10===1?'день':n%10>=2&&n%10<=4?'дня':'дней'}`;};
  const localDay = value => new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Moscow'}).format(value);
  const uid = () => crypto.randomUUID().replaceAll('-','');
  const el = (tag,text,parent,cls) => {const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;if(parent)parent.appendChild(n);return n;};
  const svgEl = (tag,attrs,parent,text) => {const n=document.createElementNS(NS,tag);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;if(parent)parent.appendChild(n);return n;};
  const message = (text,error=false) => {$('message').textContent=text;$('message').classList.toggle('error',error);$('message').setAttribute('role',error?'alert':'status');$('message').hidden=!text;};
  const routes=['','map','changes','task','history','plan','today'];
  const inspectionsOnly=location.pathname==='/scouting/inspections';
  const requestedArea=new URLSearchParams(location.search).get('field');
  const fieldFilter=inspectionsOnly&&/^(?:R\d{2}|A\d{2}-\d+)$/.test(requestedArea||'')?requestedArea:null;
  if(inspectionsOnly)document.body.classList.add('scouting-inspections',window.parent===window?'inspections-standalone':'inspections-embedded');
  const help=$('scouting-help');
  document.addEventListener('click',e=>{if(help.open&&(!help.contains(e.target)||e.target.closest('.scouting-help-links')))help.open=false;});
  help.addEventListener('keydown',e=>{if(e.key==='Escape'){help.open=false;help.querySelector('summary').focus();}});
  document.querySelector('.skip-link').addEventListener('click',e=>{
    e.preventDefault();
    const target=$('workspace').hidden?$('loading'):$('workspace').querySelector('[data-panel]:not([hidden])');
    if(target){target.tabIndex=-1;target.focus();}
  });
  $('back-to-inspections').addEventListener('click',()=>go(6));
  const farmMap=()=>$('map-layer').value==='fields';
  function writeRoute(replace=false){
    if(!S.data)return;
    const query=new URLSearchParams({area:S.fid,period:$('period').value,metric:S.metric});
    if(S.step===1&&$('field-context-dialog').open&&$('field-context-dialog').dataset.fid===S.fid)query.set('card','season');
    if(S.comparison?.pair){query.set('before',S.comparison.pair.before.id);query.set('after',S.comparison.pair.after.id);}
    if((S.step===2||S.step===3)&&S.locationConfirmed)query.set('point',S.relative?JSON.stringify(S.relative):'reference');
    if(S.step===4&&S.task)query.set('task',S.task.id);
    if(S.step===4&&linkedVisit&&linkedVisit.taskId===S.task?.id)query.set('visit',linkedVisit.id);
    let hash=S.step===6?'#today':'#'+routes[S.step]+'?'+query;
    if(S.step===1&&farmMap()){
      const fields=new URLSearchParams({layer:'fields'});
      if(mapField)fields.set('field',mapField.id);
      hash='#map?'+fields;
    }else if(S.step===1&&!['ndmi','ndvi'].includes($('map-layer').value)){
      query.set('layer',$('map-layer').value);hash='#map?'+query;
    }
    if(location.hash!==hash)history[replace?'replaceState':'pushState'](null,'',hash);
  }
  function context(){
    const fieldView=S.step===1&&farmMap();
    const name=fieldView?(mapField?'Поле № '+mapField.field:'Поля АгроМон'):S.fid;
    if(S.data)document.title=`${name} · ${$('page-title').textContent} · AgroPulse`;
    if($('period-mobile'))$('period-mobile').value=$('period').value;
    $('context-area').textContent=name;
    $('focus-label').textContent=fieldView?(mapField?'К полю № '+mapField.field:'К выбранному полю'):'К площади '+S.fid;
    $('focus-map').disabled=fieldView&&!mapField;
    $('context-period').textContent=fieldView?'Карта 2025':S.data?.periods.find(p=>p.id===$('period').value)?.label.replace('Последние 90 дней 2026','Июль–октябрь 2026')||'Архив';
    $('imagery-column')?.setAttribute('aria-busy',String(S.commonBusy||!S.detail?.pair));
    $('mobile-action').hidden=!S.data||S.step===6||fieldView;$('start-demo').disabled=!S.data||S.busy||S.commonBusy;
    if(S.step===6||fieldView)return;
    const plan=S.planner?.state()||{};
    const copy={1:[`Площадь ${S.fid}`,'Архивное сравнение','Смотреть снимки →'],2:[`${S.fid} · окно 60 м`,S.locationConfirmed?'Место подтверждено':S.detail?.pair?'Выберите место для проверки':'Проверяем снимки',S.locationConfirmed?'Создать задачу →':'Выбрать место →'],3:[`Задача · ${S.fid}`,'Сохраняем вопрос и основание','Сохранить →'],4:[`История · ${S.fid}`,S.task?'Выбранное место':'Посещений пока нет',S.task?'Записать результат':'Выбрать место →'],5:['Выезд',plan.saving?'Сохраняем план…':plan.hasDraft?'Проверьте название и места':plan.hasReport?'Готовый маршрутный лист':'Места и вопросы для выезда',plan.hasReport&&!plan.hasDraft?'Скачать лист ↓':'Сохранить план →']}[S.step];
    $('mobile-action-title').textContent=copy[0];$('mobile-action-note').textContent=copy[1];$('mobile-primary').textContent=copy[2];
    $('mobile-primary').disabled=S.busy||S.commonBusy||(S.step===5&&(plan.saving||(!plan.canSave&&!(plan.hasReport&&!plan.hasDraft))))||((S.step===1||S.step===2||S.step===3)&&(!S.detail?.pair||S.locationPending));
  }
  async function api(path,body){
    const options=body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Field-Token':S.data.token},body:JSON.stringify(body)};
    if(path==='/api/scouting/state'||path==='/api/scouting/visits')options.signal=AbortSignal.timeout(30000);
    const response=await fetch(path,options);
    const data=await response.json();
    if(!response.ok)throw Object.assign(Error(data.error||'Не удалось выполнить запрос'),{status:response.status});
    if(path==='/api/scouting/state')await saveOfflineWorkspace(data);
    return data;
  }
  let todayRun=0,manualRequest='',manualPicker=null,manualCoordinates=null,manualRisk=null;
  function renderTodayInspections(drafts){
    if(S.step!==6)return;
    const openList=$('today-inspections'),completed=$('today-completed-list');
    openList.replaceChildren();completed.replaceChildren();
    const visits=S.data.visitStatuses??S.data.visits.map(visit=>({...visit.payload,recorded_at_utc:visit.recorded_at_utc}));
    const latest=new Map(),savedRequests=new Set(),measured=new Set();
    for(const visit of visits){
      savedRequests.add(visit.request_id);
      if(visit.measured||visit.moisture_check)measured.add(visit.task_id);
      const previous=latest.get(visit.task_id);
      if(!previous||Date.parse(visit.observed_at_utc)>Date.parse(previous.observed_at_utc)||
        (visit.observed_at_utc===previous.observed_at_utc&&visit.recorded_at_utc>previous.recorded_at_utc)){
        latest.set(visit.task_id,visit);
      }
    }
    const local=new Map(drafts.filter(draft=>!savedRequests.has(draft.request)).map(draft=>[draft.taskId,draft]));
    const day=localDay(new Date()),tasks=S.data.tasks.filter(task=>!fieldFilter||task.payload.place.fragment===fieldFilter).sort((a,b)=>
      (a.payload.planned_date||day).localeCompare(b.payload.planned_date||day)||a.recorded_at_utc.localeCompare(b.recorded_at_utc));
    let needsVisit=0,awaitingUpload=0,done=0;
    const pending=[],localCards=[];
    for(const task of tasks){
      const {place,objective,planned_date:planned,actor}=task.payload;
      const draft=local.get(task.id),visit=latest.get(task.id);
      const radar=!!task.payload.radar_check;
      const needsCheck=radar?!measured.has(task.id):!visit||visit.outcome==='not_checked';
      const finished=!draft&&!needsCheck;
      const activity=visit&&localDay(new Date(visit.observed_at_utc));
      if(!inspectionsOnly&&finished&&planned!==day&&activity!==day)continue;
      if(!inspectionsOnly&&!draft&&needsCheck&&planned>day&&visit?.outcome!=='not_checked')continue;
      if(draft)awaitingUpload++;
      else if(needsCheck)needsVisit++;
      else done++;
      const key=draft?.queued?'queued':draft?'draft':visit?'saved':'assigned';
      const label=radar&&!draft&&needsCheck?'Ожидает замеров':
        {assigned:'Назначен',draft:'Есть офлайн-черновик',queued:'Ждёт отправки',saved:'Сохранён в журнале'}[key];
      const card=el('article',undefined,finished?completed:null,'card today-place today-inspection');
      if(!finished)(draft?localCards:pending).push(card);
      const heading=el('div',undefined,card,'today-inspection-heading');
      el('h3',placeLabel(place.fragment),heading);
      const badge=el('span',label,heading,'tag today-inspection-badge');badge.dataset.status=key;
      el('p',objective,card);
      const description=place.scope==='field'?'Осмотр поля':`${place.latitude.toFixed(5)}, ${place.longitude.toFixed(5)}`;
      el('p',description+' · '+actor,card,'muted');
      el('p',planned?`${planned<day&&!finished?'Срок прошёл · ':'Назначено на '}${date(planned+'T12:00:00+03:00')}`:'Без плановой даты',card,'muted');
      if(!draft&&visit?.outcome==='not_checked')el('p','Проверить не удалось · нужен повторный осмотр',card);
      if(draft?.error)el('p','Перед отправкой нужно исправить запись.',card);
      const button=el('button',draft?.queued?'Открыть запись':draft?'Продолжить черновик':finished?'Открыть журнал':'Записать результат',card,'secondary');
      button.type='button';
      button.addEventListener('click',()=>{openSavedTask(task);if(!finished)openVisit();});
    }
    openList.append(...pending,...localCards);
    $('today-completed').hidden=!done;
    $('today-completed-label').textContent=`${inspectionsOnly?'Сохранённые осмотры':'Сохранённые осмотры сегодня'} · ${done}`;
    const summary=needsVisit||awaitingUpload?`Требуют осмотра: ${needsVisit} · Черновики и очередь: ${awaitingUpload}`:
      inspectionsOnly?'Нет открытых назначений.':'На сегодня и раньше нет осмотров без результата.';
    $('today-inspections-status').textContent=summary+
      (offlineCached&&!S.data.visitStatuses?' Сведения о журнале появятся после подключения.':'');
  }
  async function loadToday(){
    const run=++todayRun,list=$('today-places'),status=$('today-status');
    list.replaceChildren();status.textContent='Проверяем список мест…';status.hidden=false;
    $('today-display-date').textContent=date(Date.now());
    try{
      const data=await api('/api/scouting/today');
      if(run!==todayRun)return;
      $('today-display-date').textContent=date(data.as_of_utc);
      status.textContent=data.status==='unavailable'?'Не удалось проверить спутниковый список. Ручное назначение доступно.':
        data.suggestions.length?'Места по экспериментальному спутниковому списку. Точка внутри площади служит ориентиром для осмотра.':
        data.status==='no_supported_places'?'В актуальном выпуске нет мест с подтверждённым снижением индекса. Можно назначить осмотр вручную.':
        'Недостаточно данных для актуальной спутниковой подсказки. Можно назначить осмотр вручную.';
      for(const {place,reason,acquired_at_utc:acquired,target_window:window} of data.suggestions){
        const card=el('article',undefined,list,'card today-place');
        el('h3','Площадь '+place.fragment,card);
        el('p',`Опорная точка · ${place.latitude.toFixed(5)}, ${place.longitude.toFixed(5)}`,card,'muted');
        el('p',reason,card);
        const details=el('dl',undefined,card);
        el('dt','Окно проверки',details);
        el('dd',`${datetime(window.start_utc)} — ${datetime(window.end_exclusive_utc)} МСК`,details);
        el('dt','Снимок для сигнала',details);
        const age=Math.floor((Date.parse(data.as_of_utc)-Date.parse(acquired))/86400000);
        el('dd',`${date(acquired)} · ${age===0?'меньше суток назад':daySpan(age)+' назад'}`,details);
        const assign=el('button','Назначить осмотр',card,'secondary');
        assign.type='button';
        const windowStart=localDay(new Date(window.start_utc));
        const planned=windowStart>data.date?windowStart:data.date;
        assign.addEventListener('click',()=>openManualTask(place.fragment,null,reason,planned));
      }
    }catch(error){
      if(run===todayRun)status.textContent='Список мест недоступен. Ручное назначение доступно.';
    }
  }
  function manualArea(fid){
    return S.data.items.find(item=>item.id===fid)||S.data.farm_fields?.find(item=>item.id===fid);
  }
  function placeLabel(fid){
    const field=S.data.farm_fields?.find(item=>item.id===fid);
    return field?'Поле № '+field.field:'Обводка '+fid;
  }
  function renderArchivedInspections(){
    const history=$('archived-inspections');
    const visits=inspectionsOnly?(S.data.archived_inspections||[]).filter(visit=>!fieldFilter||visit.fid===fieldFilter):[];
    history.hidden=!visits.length;
    if(!visits.length)return;
    if(fieldFilter)history.open=true;
    $('archived-inspections-label').textContent='Осмотры из АгроМон · 2024 · '+visits.length;
    const list=$('archived-inspections-list');
    for(const visit of [...visits].reverse()){
      const card=el('article',undefined,list,'card today-place');
      el('h3','Поле № '+visit.field+' · '+num(visit.area_ha,2)+' га',card);
      el('p',date(visit.observed_on)+' · '+visit.time.slice(0,5)+' · '+visit.crop,card,'muted');
      if(visit.phase)el('p','Фаза при осмотре · '+visit.phase,card,'muted');
      if(visit.notes)el('p',visit.notes,card);
      if(visit.problems||visit.recommendation){
        const details=el('details',undefined,card);
        el('summary','Запись агронома',details);
        if(visit.problems)el('p',visit.problems,details,'archived-inspection-text');
        if(visit.recommendation)el('p',visit.recommendation,details,'archived-inspection-text');
      }
    }
  }
  function renderArchiveLinks(){
    const fields=[...(S.data.field_context_index||[])].sort((a,b)=>Number(a.field_number)-Number(b.field_number));
    $('today-field-archive').hidden=inspectionsOnly||!fields.length||offlineCached||!navigator.onLine;
    $('today-field-links').replaceChildren();
    if($('today-field-archive').hidden)return;
    for(const field of fields){
      const link=el('a',undefined,$('today-field-links'));
      link.href='#map?'+new URLSearchParams({area:field.fid,card:'season'});
      el('strong','Поле № '+field.field_number,link);
      el('span',field.crop+' · '+field.season,link);
    }
  }
  function manualPoint(){
    const reference=manualArea($('manual-task-area').value).reference;
    const point=manualCoordinates||reference;
    manualPicker?.showPoint(point.latitude,point.longitude);
    $('manual-task-reference').hidden=!manualCoordinates||!!manualRisk;
    $('manual-task-point').textContent=`${manualCoordinates?'Выбранная точка':'Опорная точка'}: ${point.latitude.toFixed(5)}, ${point.longitude.toFixed(5)}`;
  }
  function setManualPoint(place){
    manualCoordinates=place;
    $('manual-task-status').textContent='';
    manualPoint();
  }
  function openManualTask(fid=S.fid,place=null,objective='',planned=localDay(new Date()),riskSelection=null){
    if(!S.data||S.busy||!manualArea(fid))return;
    $('manual-task-form').reset();manualRequest=uid();
    manualRisk=riskSelection;
    $('manual-task-area').value=fid;
    $('manual-task-area').disabled=!!manualRisk;
    $('manual-map-help').textContent=manualRisk?'Точка привязана к сигналу измерительного узла.':
      'Нажмите внутри выделенной обводки, чтобы выбрать точку осмотра.';
    $('manual-task-objective').value=objective;$('manual-task-date').value=planned;
    $('manual-task-dialog').showModal();
    manualPicker??=window.ScoutingMap.pointPicker({container:$('manual-task-map'),bundle:S.public,
      onPick:({lat,lng})=>{if(!manualRisk)setManualPoint({latitude:lat,longitude:lng});},
      onOutside:()=>$('manual-task-status').textContent='Выберите точку внутри выделенной обводки.'});
    manualPicker.showArea(fid,manualArea(fid).boundary);
    setManualPoint(place);
  }
  $('open-manual-task').addEventListener('click',()=>openManualTask(fieldFilter||S.fid));
  $('open-area-manual-task').addEventListener('click',()=>openManualTask());
  $('manual-task-area').addEventListener('change',()=>{
    const fid=$('manual-task-area').value;
    manualPicker.showArea(fid,manualArea(fid).boundary);
    setManualPoint(null);
  });
  $('manual-task-reference').addEventListener('click',()=>setManualPoint(null));
  $('close-manual-task').addEventListener('click',()=>{if(!S.busy)$('manual-task-dialog').close();});
  $('manual-task-dialog').addEventListener('cancel',e=>{if(S.busy)e.preventDefault();});
  $('manual-task-form').addEventListener('submit',async e=>{
    e.preventDefault();if(S.busy)return;
    const status=$('manual-task-status'),button=$('save-manual-task');
    const raw={request_id:manualRequest,source:'manual',fragment:$('manual-task-area').value,
      coordinates:manualCoordinates?[manualCoordinates.longitude,manualCoordinates.latitude]:null,actor:$('manual-task-actor').value,
      planned_date:$('manual-task-date').value,objective:$('manual-task-objective').value,
      ...(manualRisk?{microzone:manualRisk}:{})};
    S.busy=true;button.disabled=true;status.textContent='Сохраняем задачу…';
    try{
      const task=await api('/api/scouting/tasks',raw);
      if(!S.data.tasks.some(item=>item.id===task.id))S.data.tasks.push(task);
      await saveOfflineWorkspace(S.data);
      $('manual-task-dialog').close();S.busy=false;
      openSavedTask(task);
      if(inspectionsOnly&&window.parent!==window)window.parent.postMessage('scouting-journal-updated',location.origin);
      message('Осмотр назначен. Здесь можно записать результат или добавить задачу в план выезда.');
    }catch(error){status.textContent=error.message;}
    finally{S.busy=false;button.disabled=false;context();}
  });
  function openSavedTask(task){
    S.fid=task.payload.place.fragment;S.task=task;S.selectedLocation=null;S.detail=null;
    $('selected-area').textContent=S.fid;
    ++detailRun;++locationRun;S.locationPending=false;S.locationConfirmed=false;S.relative=null;
    highlightMap();journalCounts();go(4);
  }
  function saveDraft(){
    if(S.step!==3||!draftKey)return;
    const value={actor:$('task-actor').value,date:$('task-date').value,objective:$('task-objective').value,request:taskRequest};
    drafts.set(draftKey,value);
    const stored=window.ScoutingDrafts.save(draftKey,value);
    $('draft-status').textContent=stored?'Черновик сохранён в этой вкладке. Задача ещё не создана.':'Черновик в памяти. Хранилище вкладки недоступно; обновление страницы удалит текст.';
  }
  function go(step,recordRoute=true){
    if(S.busy)return;
    if(!S.data){message('Загружаем архив. Разделы откроются через несколько секунд.');return;}
    if((step===2||step===3)&&S.commonBusy){message('Рассчитываем общую пару снимков. Дождитесь результата.');return;}
    if(step===3&&S.locationPending){message('Проверяем выбранное место. Дождитесь привязки к карте.');return;}
    if((step===2||step===3)&&!S.detail?.pair){message('Для этой площади пока нет пригодной пары снимков выбранного периода. Можно выбрать другую площадь или период.',true);return;}
    if(step===3&&!S.locationConfirmed){go(2);message('Выберите место на снимке или подтвердите опорную точку.');return;}
    if(recordRoute)++routeRun;
    message('');
    saveDraft();
    if(step===3){prepareTask();taskReadiness();$('draft-status').textContent='Черновик в этой вкладке. Задача ещё не создана.';}
    S.step=step;
    $('back-to-inspections').hidden=!inspectionsOnly||step===6;
    document.body.dataset.stage=String(step);
    for(const n of document.querySelectorAll('[data-panel]'))n.hidden=Number(n.dataset.panel)!==step;
    for(const n of document.querySelectorAll('[data-step]')){if(Number(n.dataset.step)===step)n.setAttribute('aria-current','step');else n.removeAttribute('aria-current');}
    window.AgroShell.active(step===6?(inspectionsOnly?'journal':'today'):step===5?'trips':step===4?'journal':'map');
    for(const button of document.querySelectorAll('.primary-nav [data-step]')){
      const active=Number(button.dataset.step)===(step===2||step===3?1:step);
      button.classList.toggle('is-active',active);
      if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
    }
    if(step===1){
      if(!S.data.items.some(area=>area.id===S.fid)){
        const field=manualArea(S.fid);
        if(field?.boundary){
          mapField=field;S.explorer?.setLayer('fields');
          requestAnimationFrame(()=>{if(S.step===1&&farmMap()&&mapField===field)focusMap();});
        }
        S.fid=lastMapArea;S.task=null;S.detail=null;S.locationConfirmed=false;S.relative=null;
      }
      renderAreaList();highlightMap();
      if(!farmMap()){
        const layer=$('map-layer').value;
        if(['ndvi','ndmi'].includes(layer)&&layer!==S.metric)S.explorer?.setLayer(S.metric);
        ensureArchive();
      }
    }
    if(step===4)renderHistory();if(step===5)S.planner?.render();
    if(step===6){
      if(inspectionsOnly)$('today-display-date').textContent=fieldFilter?placeLabel(fieldFilter):'Задачи и журнал хозяйства';
      else{loadToday();if(navigator.onLine)S.today.render();}
    }
    renderFieldDrafts();
    $('page-title').textContent=['','Карта хозяйства','Сравнение снимков','Задача на осмотр','История места','План обследования','Сегодня'][step];
    document.title=`${S.fid} · ${$('page-title').textContent} · AgroPulse`;
    $('page-subtitle').textContent=['','От спутникового изменения к вопросу агроному и проверке на месте.','Сравните две даты и выберите место, которое хотите проверить.','Сохраните место, ответственного и вопрос для проверки на месте.','Заметки и фото реальных посещений рядом со спутниковыми наблюдениями.','Объедините вопросы и места в проверяемый план выезда.','Места для ближайшего осмотра'][step];
    context();if(step===1)S.explorer?.resize();if(recordRoute)writeRoute();
    window.scrollTo({top:0,behavior:'instant'});
    if(recordRoute){const heading=$(step===1?'farm-heading':'page-title');heading.setAttribute('tabindex','-1');heading.focus({preventScroll:true});}
  }
  $('mobile-primary').addEventListener('click',()=>{
    if(S.step===5){const plan=S.planner.state();if(plan.saving)return;if(plan.hasReport&&!plan.hasDraft)S.planner.downloadReport();else $('plan-form').requestSubmit($('save-plan'));return;}if(S.step===1)go(2);else if(S.step===2){if(S.locationConfirmed)go(3);else{$('location-box').scrollIntoView({behavior:'smooth',block:'center'});$('use-reference').focus({preventScroll:true});}}else if(S.step===3)$('task-form').requestSubmit($('task-form').querySelector('button[type="submit"]'));else if(S.task)openVisit();else go(2);
  });
  for(const n of document.querySelectorAll('[data-step]'))n.addEventListener('click',()=>go(Number(n.dataset.step)));
  for(const n of document.querySelectorAll('[data-go]'))n.addEventListener('click',()=>go(Number(n.dataset.go)));
  $('open-change').addEventListener('click',()=>go(2));$('prepare-task').addEventListener('click',()=>go(3));
  $('open-area-history').addEventListener('click',()=>{S.task=null;go(4);});
  $('repeat-task').addEventListener('click',async()=>{
    if(offlineCached||!navigator.onLine)return;
    const place=S.task?.payload.place;
    if(place?.scope==='field'){
      window.top.location.assign('/workstation/guided/#'+new URLSearchParams({fid:place.fragment}));
      return;
    }
    if(!S.task?.payload.evidence||!S.detail?.pair){openManualTask(S.fid,S.task?.payload.place);return;}
    if(S.task){const t=S.task.payload,crop=S.detail?.pair?.crop;if(crop&&!await chooseLocation([(t.place.utm_x-crop.west)/(crop.width*20),(crop.north-t.place.utm_y)/(crop.height*20)]))return;}
    draftKey='';go(3);
  });
  function journalCounts(){
    $('area-journal-count').textContent=`${S.data.tasks.filter(t=>t.payload.place.fragment===S.fid).length} / ${S.data.visits.filter(t=>t.payload.place.fragment===S.fid).length}`;
  }
  function renderAreaList(){
    const list=$('area-list');
    list.replaceChildren();
    const search=$('area-search').value.toUpperCase().trim();
    const number=/^(?:ПОЛЕ\s*)?№?\s*(\d+)$/.exec(search)?.[1];
    if(farmMap()){
      const fields=S.data.farm_fields.filter(field=>!search||(number?field.field===number:field.id.includes(search)));
      for(const field of fields){
        const button=el('button',undefined,list,'area-row');
        button.type='button';button.dataset.fid=field.id;
        button.setAttribute('aria-pressed',String(field.id===mapField?.id));
        el('b','Поле № '+field.field,button);
        el('small',num(field.area_ha,1)+' га',button);
        button.addEventListener('click',()=>selectFarmField(field.id));
      }
      if(!fields.length)el('p','Участок не найден. Введите номер поля.',list,'search-empty');
      return;
    }
    const rows=S.comparison?.rows||[],lookup=new Map(rows.map(r=>[r.id,r]));
    const fields=new Map((S.data.field_context_index||[]).map(field=>[field.fid,field]));
    const items=S.data.items.filter(item=>{
      const field=fields.get(item.id);
      return number?field?.field_number.toString()===number:item.id.includes(search)||field?.crop?.toUpperCase().includes(search);
    }),order=$('area-sort').value;
    if(order==='change')items.sort((a,b)=>(lookup.get(a.id)?.[S.metric]?.base??Infinity)-(lookup.get(b.id)?.[S.metric]?.base??Infinity)||a.id.localeCompare(b.id));
    if(order==='quality')items.sort((a,b)=>(lookup.get(b.id)?.coverage??-1)-(lookup.get(a.id)?.coverage??-1)||a.id.localeCompare(b.id));
    for(const item of items){
      const button=el('button',undefined,$('area-list'),'area-row');button.type='button';button.dataset.fid=item.id;button.setAttribute('aria-pressed',String(item.id===S.fid));
      const snapshot=lookup.get(item.id),value=snapshot?.[S.metric]?.base;
      const span=el('span',undefined,button);el('i',undefined,span,'area-dot'+(snapshot?.status!=='ready'?' empty':''));
      const field=fields.get(item.id),name=el('span',undefined,span,'area-row-name');
      el('b','Обводка '+item.id,name);
      if(field)el('small','Связанный журнал · поле № '+field.field_number,name);
      const hint=el('small',S.commonBusy?'…':typeof value==='number'?'Δ '+signed(value):'Нет сравнения',button);
      const pair=S.comparison?.pair;if(pair)hint.title=`${date(pair.before.at)} → ${date(pair.after.at)} · ${snapshot?.reason||S.metric.toUpperCase()}${snapshot?.coverage!=null?' · '+Math.round(snapshot.coverage*100)+'%':''}`;
      button.addEventListener('click',()=>{if(!S.commonBusy)selectArea(item.id,true);});
    }
    if(!$('area-list').children.length)el('p','Ничего не найдено. Укажите номер архивного поля или код обводки R01–R27.',$('area-list'),'search-empty');
    const active=$('area-list').querySelector('[aria-pressed="true"]');
    if(active){const list=$('area-list'),r=active.getBoundingClientRect(),b=list.getBoundingClientRect();list.scrollTop+=r.top-b.top-list.clientHeight/2+r.height/2;}
  }
  $('area-sort').addEventListener('change',renderAreaList);
  function commonControls(){
    const c=S.comparison;if(!c)return;
    for(const [id,side]of [['common-before','before'],['common-after','after']]){
      const target=$(id);target.replaceChildren();for(const scene of c.scenes){const option=el('option',`${date(scene.at)} · ${scene.usable_areas}/27`,target);option.value=scene.id;option.disabled=scene.usable_areas===0;}
      if(c.pair)target.value=c.pair[side].id;
      else {const usable=c.scenes.filter(v=>v.usable_areas>0);if(usable.length)target.value=(side==='before'?usable[0]:usable[usable.length-1]).id;}
    }
    $('common-quality').textContent=c.pair?`Данные: ${c.available_areas} из ${c.total_areas} площадей · ${daySpan(c.pair.days)}`:'Нет пары для автовыбора — выберите даты вручную';
    $('date-summary').textContent=c.pair?`${date(c.pair.before.at)} → ${date(c.pair.after.at)}`:'Выбрать даты';
    $('atlas-availability').textContent=c.pair?`${c.available_areas} из ${c.total_areas} площадей · ${daySpan(c.pair.days)} между съёмками`:'Наблюдения доступны по датам; общей пары для автовыбора нет';
    $('common-quality').title='Пригодные сравнения на одинаковых датах. Это полнота данных, не точность модели. Даты по умолчанию выбираются по покрытию, версии и интервалу, без подбора величины изменения.';
  }
  async function loadCommon(before,after,route=true){
    if(S.step===3){saveDraft();go(2,false);}
    const run=++commonRun;++detailRun;++locationRun;S.commonBusy=true;S.locationConfirmed=false;S.detail=null;S.relative=null;S.task=null;S.series=null;
    $('apply-common').disabled=true;$('open-change').disabled=true;$('prepare-task').disabled=true;$('selected-dates').textContent='Проверяем общие даты…';$('selected-ndvi').textContent='—';$('selected-ndmi').textContent='—';$('selection-summary').textContent='';$('selection-quality').textContent='';$('common-quality').textContent='Проверяем…';context();
    S.explorer?.setComparison({rows:[]});
    requestReview();
    try{
      const q=new URLSearchParams({period:$('period').value});if(before&&after){q.set('before',before);q.set('after',after);}
      const data=await api('/api/scouting/workspace?'+q);if(run!==commonRun)return;
      S.comparison=data;commonControls();$('date-picker').open=false;$('comparison-dates').open=false;S.explorer?.setComparison(data);renderAreaList();
      await loadDetail();if(run!==commonRun)return;if(route)writeRoute(true);
    }catch(error){if(run!==commonRun)return;S.comparison=null;renderAreaList();if(S.step===2||S.step===3)go(1,false);message(error.message,true);$('common-quality').textContent='Сравнение недоступно';$('selected-dates').textContent='Нет сравнения';}
    finally{if(run===commonRun){S.commonBusy=false;$('apply-common').disabled=false;context();requestReview();}}
  }
  function ensureArchive(){
    if(S.commonBusy)return;
    if(!S.comparison)loadCommon();
    else if(!S.detail)loadDetail();
  }
  $('apply-common').addEventListener('click',()=>loadCommon($('common-before').value,$('common-after').value));
  function expandInspector(){document.querySelector('.selection-card').classList.remove('mobile-collapsed');document.body.classList.add('inspector-open');$('toggle-details').setAttribute('aria-expanded','true');$('toggle-details').textContent='Свернуть ↓';}
  function showAside(name){
    document.querySelector('.selection-card').dataset.aside=name;
    for(const n of document.querySelectorAll('[data-aside-panel]'))n.hidden=n.dataset.asidePanel!==name;
    for(const n of document.querySelectorAll('[data-aside]'))n.setAttribute('aria-pressed',String(n.dataset.aside===name));
  }
  for(const n of document.querySelectorAll('[data-aside]'))n.addEventListener('click',()=>{showAside(n.dataset.aside);if(n.dataset.aside==='sensors')S.explorer?.setLayer('sensors');if(n.dataset.aside==='change')S.explorer?.setLayer(S.metric);});
  $('toggle-details').addEventListener('click',()=>{const closed=$('toggle-details').closest('.selection-card').classList.toggle('mobile-collapsed');document.body.classList.toggle('inspector-open',!closed);$('toggle-details').setAttribute('aria-expanded',String(!closed));$('toggle-details').textContent=closed?'О площади ↑':'Свернуть ↓';});
  $('toggle-area-list').addEventListener('click',()=>{const open=document.body.classList.toggle('map-list-open');$('toggle-area-list').setAttribute('aria-expanded',String(open));if(open){$('date-picker').open=false;collapseInspector();$('area-search').focus();}});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'){document.body.classList.remove('map-list-open');$('toggle-area-list').setAttribute('aria-expanded','false');}});
  async function selectCandidate(site){
    if(!S.detail?.pair||S.busy)return;
    const c=S.detail.pair.crop;const ok=await chooseLocation([(site.utm_x-c.west)/(c.width*20),(c.north-site.utm_y)/(c.height*20)]);
    if(ok){S.explorer?.showSite(S.selectedLocation);go(2);}
  }
  function renderPublicContext(){
    const v=S.public?.features[S.fid],target=$('public-conditions');target.replaceChildren();$('candidate-sites').replaceChildren();if(!v)return;
    const row=(parent,label,value)=>{const n=el('div',undefined,parent,'public-stat');el('span',label,n);el('strong',value,n);};
    el('h4','Поверхность и почва',target);
    row(target,'Высота DSM',num(v.dsm.height.base,1)+' м');
    row(target,'Наклон, 90-й перцентиль',num(v.dsm.slope.base,1)+'°');
    for(const[prop,label,unit]of [['clay','Глина, 0–5 см','%'],['phh2o','pH, 0–5 см','']]){
      const soil=v.soil.find(q=>q.property===prop&&q.depth==='0-5cm');
      row(target,label,soil?num(soil.sensitivity.base,1)+' '+unit:'Нет данных');
      if(soil){const note=el('p',`Размах квантилей Q05–Q95 ячеек: ${soil.provider_cell_quantile_span.map(z=>num(z,1)).join('…')} ${unit}. Не интервал среднего поля.`,target,'data-footnote');}
    }
    el('h4','Погодный фон архива',target);const weather=S.public.weather[$('period').value],end=S.detail?.pair?.after?.at?.slice(0,10);
    if(weather?.status==='available'&&end){
      const through=Date.parse(end+'T00:00:00Z'),days=n=>weather.daily.filter(r=>Date.parse(r.date+'T00:00:00Z')<=through&&Date.parse(r.date+'T00:00:00Z')>through-n*86400000);
      const seven=days(7),thirty=days(30),sumRain=rows=>rows.every(r=>r.precipitation!==null)?rows.reduce((a,r)=>a+r.precipitation,0):null;
      row(target,'Осадки за 7 дней',seven.length===7&&sumRain(seven)!==null?num(sumRain(seven),1)+' мм':'Нет полного окна');
      row(target,'Осадки за 30 дней',thirty.length===30&&sumRain(thirty)!==null?num(sumRain(thirty),1)+' мм':'Нет полного окна');
      const last=weather.daily.find(r=>r.date===end);
      row(target,'Минимум воздуха за дату',last?.temperature_2m!==null&&last?.temperature_2m!==undefined?num(last.temperature_2m,1)+' °C':'Нет данных');
      row(target,'Почвенная влага, модель 0–7 см',last?.soil_moisture_0_to_7cm!==null&&last?.soil_moisture_0_to_7cm!==undefined?num(last.soil_moisture_0_to_7cm*100,1)+' об.%':'Нет данных');
      const humid=seven.every(r=>r.relative_humidity_2m!==null)?seven.reduce((a,r)=>a+r.relative_humidity_2m,0):null;
      row(target,'Часы RH ≥90% за 7 дней',seven.length===7&&humid!==null?String(humid)+' ч':'Нет полного окна');
      el('p',`Окно по ${date(end+'T00:00:00Z')} UTC. Последняя полная дата источника: ${weather.last_complete_date?date(weather.last_complete_date+'T00:00:00Z'):'нет'}; дней с пропусками: ${weather.missing_days}. ERA5, сетка 0,25°, общая модельная ячейка ${weather.grid_latitude}, ${weather.grid_longitude}. Это ретроспективная модель, не датчик и не прогноз. Не разрешает различия соседних полей. Высокая влажность воздуха не равна мокрому листу.`,target,'data-footnote');
    }else el('p','Для выбранной пары нет погодной сводки. Значения не подставлены из другого года. Построение новых локальных прогнозов по этим данным не подтверждено.',target,'data-footnote');
    if(!v.candidate_sites.length)el('p','Недостаточно ядра или контраста высот для двух разных мест. Точки не сгенерированы.', $('candidate-sites'),'data-footnote');
    for(const site of v.candidate_sites){
      const b=el('button',undefined,$('candidate-sites'),'candidate-site');b.type='button';b.disabled=!S.detail?.pair;
      el('span',site.kind==='low'?'Нижняя часть поверхности':'Верхняя часть поверхности',b);
      el('strong',num(site.surface_height_m,1)+' м DSM',b);el('small','Выбрать место на снимках →',b);b.addEventListener('click',()=>selectCandidate(site));
    }
  }
  function renderMap(){
    const fields=S.data.farm_fields||[];
    const option=$('map-layer').querySelector('[value="fields"]');
    option.hidden=option.disabled=!fields.length;
    S.explorer=window.ScoutingMap.create({bundle:S.public,farmFields:fields,
      onSelect:id=>{if(!S.busy&&!S.commonBusy)selectArea(id,true);},onField:selectFarmField,onSite:selectCandidate,onLayer:layer=>{
      const farm=layer==='fields';
      document.body.classList.toggle('farm-boundaries',farm);
      $('archive-selection').hidden=farm;
      $('map-list-label').textContent=farm?'Участки АгроМон':'Архивные обводки';
      $('map-list-count').textContent=$('area-count').textContent=String(farm?fields.length:S.data.items.length);
      $('map-list-source').textContent=farm?'Границы из карты АгроМон за 2025 год. Привязка приблизительная.':'Обводки со скриншота · R01–R27. Границы уточняются.';
      $('area-search').placeholder=farm?'Номер поля':'Номер поля или код R10';
      $('reset-map').textContent=farm?'Все участки':'Все обводки';
      if(['terrain','clay','ph'].includes(layer)){showAside('context');expandInspector();}
      if(layer==='sensors'){showAside('sensors');expandInspector();}
      if(['ndvi','ndmi'].includes(layer)){showAside('change');S.metric=layer;if(S.detail?.pair)renderChange();}
      if(farm)collapseInspector();
      renderFarmField();
      renderAreaList();
      context();
    }});
  }
  function renderFarmField(){
    $('farm-selection').hidden=!farmMap()||!mapField;
    S.explorer?.selectField(mapField?.id);
    if(!mapField)return;
    $('farm-selection-title').textContent='Поле № '+mapField.field;
    $('farm-selection-area').textContent=num(mapField.area_ha,1)+' га по учёту';
    const query=new URLSearchParams({field:mapField.id});
    $('farm-field-journal').href='/scouting/inspections?'+query;
    $('farm-field-sensors').href='/workstation/#sensors?'+query;
  }
  function selectFarmField(fid){
    mapField=S.data.farm_fields?.find(field=>field.id===fid)||null;
    document.body.classList.remove('map-list-open');
    $('toggle-area-list').setAttribute('aria-expanded','false');
    renderFarmField();renderAreaList();context();
    if(mapField)focusMap();
    else S.explorer.fitAll();
    writeRoute(true);
  }
  $('farm-field-assign').addEventListener('click',()=>{if(mapField)openManualTask(mapField.id);});
  $('map-layer').addEventListener('change',event=>{
    $('area-search').value='';
    S.explorer.setLayer(event.target.value);
    if(!farmMap())ensureArchive();
    writeRoute(true);
  });
  function highlightMap(){if(S.data.items.some(item=>item.id===S.fid)){lastMapArea=S.fid;S.explorer?.select(S.fid,$('period').value);}}
  function collapseInspector(){if(true){document.querySelector('.selection-card').classList.add('mobile-collapsed');document.body.classList.remove('inspector-open');$('toggle-details').setAttribute('aria-expanded','false');$('toggle-details').textContent='О площади ↑';}}
  function focusMap(){collapseInspector();S.explorer?.focus(farmMap()?mapField?.id:S.fid);}
  $('focus-map').addEventListener('click',focusMap);
  $('zoom-in').addEventListener('click',()=>S.explorer?.zoom(1));
  $('zoom-out').addEventListener('click',()=>S.explorer?.zoom(-1));
  $('reset-map').addEventListener('click',()=>{if(farmMap())selectFarmField(null);else{collapseInspector();S.explorer?.fitAll();}});
  window.addEventListener('resize',()=>{if(S.step===1&&S.data){renderAreaList();S.explorer?.resize();}});
  window.addEventListener('scouting-design-change',()=>{if(S.step===1&&S.data)requestAnimationFrame(()=>S.explorer?.showAll());});
  function selectArea(fid,focus=false){document.body.classList.remove('map-list-open');$('toggle-area-list').setAttribute('aria-expanded','false');++routeRun;saveDraft();S.fid=fid;S.relative=null;S.selectedLocation=null;S.task=null;S.series=null;S.detail=null;draftKey='';if(farmMap())S.explorer.setLayer(S.metric);highlightMap();renderAreaList();journalCounts();context();if(focus)focusMap();writeRoute(true);ensureArchive();}
  $('area-search').addEventListener('input',renderAreaList);
  $('period').addEventListener('change',()=>{saveDraft();loadCommon();});
  $('period-mobile').addEventListener('change',()=>{$('period').value=$('period-mobile').value;saveDraft();loadCommon();});
  async function loadDetail(before,after){
    const run=++detailRun;++locationRun;S.locationPending=false;S.locationConfirmed=false;S.selectedLocation=null;S.explorer?.clearSite();S.detail=null;$('open-change').disabled=true;$('prepare-task').disabled=true;
    requestReview();loadFieldContext(run,S.fid);context();
    $('selected-area').textContent=S.fid;$('selected-dates').textContent='Проверяем архив…';$('selected-ndvi').textContent='—';$('selected-ndmi').textContent='—';$('selection-summary').textContent='';$('selection-quality').textContent='';
    const pair=S.comparison?.pair;if(!pair){$('selected-dates').textContent='Выберите две даты';$('selection-summary').textContent='Автовыбор требует достаточного покрытия хозяйства и совместимой обработки. Выберите даты вручную: качество будет проверено отдельно для каждой площади.';$('date-picker').open=true;renderPublicContext();highlightMap();context();return;}
    const query=new URLSearchParams({fid:S.fid,period:$('period').value,before:pair.before.id,after:pair.after.id});
    try{
      const d=await api('/api/scouting/area?'+query);if(run!==detailRun)return;S.detail=d;S.placeComparison=d.default_place_comparison;renderPublicContext();highlightMap();
      if(!d.pair){$('selected-dates').textContent='Нет пригодной пары';$('selection-summary').textContent=d.unavailable_reason||'Недостаточно общих пригодных данных выбранной пары. Другие даты не подставлены.';if(S.step===2||S.step===3)go(1,false);context();return;}
      $('selected-dates').textContent=`${date(d.pair.before.at)} → ${date(d.pair.after.at)}`;
      for(const key of ['ndvi','ndmi'])$('selected-'+key).textContent=signed(d.pair.metrics[key].base);
      const mi=d.pair.metrics.ndmi,nd=d.pair.metrics.ndvi;
      $('selection-summary').textContent=mi.base===null?'Общего пригодного покрытия не хватает для сводки.':mi.base<-.05&&nd.base<-.05?'Снизились оба индекса. Причину и необходимость осмотра уточняет агроном.':'Архив показывает изменение поверхности. Значимость и причину оценивает агроном.';
      $('selection-quality').textContent=`Общее покрытие ${Math.round(d.pair.coverage*100)}% · ${daySpan(d.pair.days)} между съёмками.`;
      $('open-change').disabled=false;$('prepare-task').disabled=!S.locationConfirmed;renderChange();context();
    }catch(e){if(run!==detailRun)return;$('selected-dates').textContent='Архив недоступен';message(e.message,true);}
  }
  function datesSelect(id,selected){const node=$(id);node.replaceChildren();for(const v of S.detail.dates){const option=el('option',`${date(v.at)} · ${Math.round(v.coverage*100)}%${v.usable?'':' · пропуск'}`,node);option.value=v.id;option.disabled=!v.usable;}node.value=selected;}
  $('apply-dates').addEventListener('click',()=>{message('');saveDraft();loadCommon($('before-date').value,$('after-date').value);});
  for(const n of document.querySelectorAll('[data-metric]'))n.addEventListener('click',()=>{S.metric=n.dataset.metric;renderChange();writeRoute(true);});
  function renderChange(){
    const d=S.detail;if(!d?.pair)return;const p=d.pair,m=p.metrics[S.metric];
    $('change-area').textContent=d.fragment;datesSelect('before-date',p.before.id);datesSelect('after-date',p.after.id);
    for(const n of document.querySelectorAll('[data-metric]'))n.setAttribute('aria-pressed',String(n.dataset.metric===S.metric));
    for(const side of ['before','after','delta']){
      const q=new URLSearchParams({fid:d.fragment,period:d.period,before:p.before.id,after:p.after.id,key:S.metric,side});
      const img=$(side+'-image');img.hidden=true;img.onload=()=>{img.hidden=false;};img.onerror=()=>{img.hidden=false;img.alt='Карта не загрузилась. Повторите сравнение.';message('Не удалось открыть карту индекса. Числа относятся к сохранённой паре съёмок; изображение не заменено другим.',true);};img.src='/api/scouting/map?'+q;
    }
    $('before-label').textContent=date(p.before.at);$('after-label').textContent=date(p.after.at);
    $('analysis-date-summary').textContent=`${date(p.before.at)} → ${date(p.after.at)} · изменить`;
    $('swipe-before-label').textContent=date(p.before.at);$('swipe-after-label').textContent=date(p.after.at);
    for(const side of ['before','after'])$('swipe-'+side).src=$(side+'-image').src;
    $('index-legend-label').textContent=`${S.metric.toUpperCase()} · единая шкала −1…+1`;$('index-gradient').classList.toggle('ndmi',S.metric==='ndmi');
    $('index-explainer').textContent=S.metric==='ndmi'?'NDMI · индекс, чувствительный к содержанию влаги в растительности. Это не измерение влажности почвы.':'NDVI · индекс зелёной растительности. Снижение может быть связано с сезоном, уборкой и другими изменениями.';
    $('comparison-coverage').textContent=`${Math.round(p.coverage*100)}% общих пригодных пикселей · ${daySpan(p.days)}`;
    $('evidence-title').textContent=`Наблюдаемое изменение ${S.metric.toUpperCase()}`;$('evidence-delta').textContent=signed(m.base);
    $('evidence-values').textContent=m.base===null?'Недостаточно общего пригодного покрытия.':`${num(m.before)} раньше → ${num(m.after)} позже · на общей пригодной части`;
    $('evidence-method').textContent='Изменение — медиана попиксельных разностей. Она может отличаться от разности медиан, показанных выше. Карты обеих дат используют одну шкалу; разность вычисляется только на общих пригодных пикселях.';
    const quality=$('quality-list');quality.replaceChildren();
    for(const[text,ok]of [[`Общее пригодное покрытие: ${Math.round(p.coverage*100)}%`,p.coverage>=.8],[`${p.same_baseline?'Одна версия обработки':'Разные версии обработки'}: ${p.before.baseline||'неизвестна'} / ${p.after.baseline||'неизвестна'}`,p.same_baseline],[`${daySpan(p.days)} между съёмками${p.days>14?' · возможны сезонные изменения':''}`,p.days<=14],[m.all_scenario_min!==null?`Сценарии границ: ${signed(m.all_scenario_min)}…${signed(m.all_scenario_max)}`:'Для сценариев границ недостаточно данных',m.robust]]){
      const n=el('div',undefined,quality,'quality-item'+(ok?'':' caution'));el('span',ok?'✓':'·',n);el('span',text,n);
    }
    const lo=m.all_scenario_min,hi=m.all_scenario_max;
    $('boundary-verdict').textContent=Number.isFinite(lo)&&Number.isFinite(hi)?(hi<0?'Направление устойчиво: во всех рассчитанных смещениях индекс снизился.':lo>0?'Направление устойчиво: во всех рассчитанных смещениях индекс вырос.':'Направление зависит от обводки: в рассчитанных смещениях есть разные знаки или нулевое изменение.'):'Устойчивость направления пока оценить нельзя.';
    $('boundary-note').textContent=`Условные смещения обводки на ${d.working_band_m} м, сужение и расширение. ${m.all_scenario_min===null?'Полной сводки сценариев нет.':`Разность в сценариях: ${signed(m.all_scenario_min)}…${signed(m.all_scenario_max)}.`}`;
    $('pair-source').textContent=`${p.before.id} → ${p.after.id}. Сравнение по архиву; даты выбираются из пригодных съёмок. Версия набора ${p.version.slice(0,12)}. Край обводки исключается из сводок.`;
    renderLocation();chart($('area-chart'),d.dates,S.data.periods.find(v=>v.id===d.period),[],[p.before.at,p.after.at]);
  }
  function currentLocation(){
    if(!S.detail?.pair)return null;const crop=S.detail.pair.crop;
    if(!S.relative)return S.detail.default_location;
    const x=crop.west+S.relative[0]*crop.width*20,y=crop.north-S.relative[1]*crop.height*20;
    return {utm_x:x,utm_y:y};
  }
  function reviewContext(){
    const d=S.detail,p=d?.pair,place=S.selectedLocation||d?.default_location;
    if(!p||!place?.id||d.fragment!==S.fid)return null;
    const query={fid:d.fragment,period:d.period,before:p.before.id,after:p.after.id,place_id:place.id};
    return {query,key:JSON.stringify([query,p.version])};
  }
  function renderReview(){
    const root=$('inspection-review');if(!root||!reviewData)return;
    window.ScoutingReviewCard.render(root,reviewData,{confirmed:S.locationConfirmed&&!S.locationPending&&!S.commonBusy,onQuestion:question=>{
      if(!S.locationConfirmed||S.locationPending||S.commonBusy)return;
      go(3);const field=$('task-objective');
      if(!field.value.trim())field.value=question;
      else if(!field.value.includes(question)){if(field.value.length+question.length+2>2000){message('Вопрос не добавлен: сократите существующий текст задачи.',true);return;}field.value+='\n\n'+question;}
      field.dispatchEvent(new Event('input',{bubbles:true}));field.focus();
    }});
  }
  async function requestReview(){
    const root=$('inspection-review'),c=reviewContext();if(!root)return;
    if(!c){++reviewRun;reviewKey='';reviewData=null;root.replaceChildren();return;}
    if(c.key===reviewKey){renderReview();return;}
    const run=++reviewRun;reviewKey=c.key;reviewData=null;root.textContent='Проверяем основание выбранного места…';
    try{
      const data=await api('/api/scouting/review?'+new URLSearchParams(c.query));
      if(run!==reviewRun||reviewContext()?.key!==c.key)return;reviewData=data;renderReview();
    }catch(error){if(run===reviewRun){reviewKey='';root.textContent='Карточка недоступна. Повторите выбор места; прогноз не подставлен.';}}
  }
  function renderLocation(){
    const loc=currentLocation(),crop=S.detail?.pair?.crop;if(!loc||!crop)return;
    const relative=S.relative||[(loc.utm_x-crop.west)/(crop.width*20),(crop.north-loc.utm_y)/(crop.height*20)];
    for(const side of ['before','after']){const pin=$(side+'-wrap').querySelector('.map-pin');pin.hidden=false;pin.style.left=relative[0]*100+'%';pin.style.top=relative[1]*100+'%';}
    const geo=S.selectedLocation||(!S.relative?loc:null);
    $('chosen-location').textContent=geo?`${geo.latitude.toFixed(5)}, ${geo.longitude.toFixed(5)}`:'Выбрано на карте · окно внутри обводки';
    $('location-choice-status').textContent=S.locationConfirmed?(S.relative?'Выбрано вами':'Опорная точка подтверждена'):'Опорная точка · не подтверждена';
    $('location-box').classList.toggle('confirmed',S.locationConfirmed);$('reset-location').hidden=!S.locationConfirmed;
    $('prepare-task').disabled=!S.locationConfirmed||S.locationPending||S.commonBusy;
    $('location-readiness').textContent=S.locationConfirmed?'Сохранится окно 60 м и исходные съёмки.':'Выберите место или подтвердите опорную точку.';
    $('location-source').textContent=S.relative?'Фиксируем окно 60 м внутри обводки; не GPS датчика':'Опорная точка внутри обводки; не измеренный GPS';
    const m=S.placeComparison;
    $('location-indices').textContent=m?`В выбранном окне: ΔNDVI ${signed(m.ndvi)} · ΔNDMI ${signed(m.ndmi)}. Общие ячейки: ${m.paired_cells}/${m.total_cells}.${m.ndvi===null?' Недостаточно данных; сводка не вычислена.':''}`:'Сводка выбранного окна недоступна.';
    requestReview();
  }
  async function chooseLocation(relative){
    const d=S.detail,run=++locationRun;
    if(!d?.pair)return;S.locationPending=true;$('prepare-task').disabled=true;context();
    const q=new URLSearchParams({fid:d.fragment,period:d.period,before:d.pair.before.id,after:d.pair.after.id,relative:JSON.stringify(relative)});
    try{const result=await api('/api/scouting/location?'+q);if(run!==locationRun)return false;const loc=result.location,c=d.pair.crop;S.selectedLocation=loc;S.locationConfirmed=true;S.placeComparison=result.comparison;S.relative=[(loc.utm_x-c.west)/(c.width*20),(c.north-loc.utm_y)/(c.height*20)];renderLocation();S.explorer?.showSite(loc);message('Место выбрано внутри обводки. Повторные посещения будут связаны с этим же окном 60 м.');return true;}
    catch(error){if(run===locationRun)message(error.message,true);return false;}finally{if(run===locationRun){S.locationPending=false;$('prepare-task').disabled=!S.locationConfirmed;context();requestReview();writeRoute(true);}}
  }
  for(const side of ['before','after'])$(side+'-image').addEventListener('click',e=>{const rect=e.currentTarget.getBoundingClientRect();chooseLocation([(e.clientX-rect.left)/rect.width,(e.clientY-rect.top)/rect.height]);});
  $('reset-location').addEventListener('click',()=>{++locationRun;S.locationPending=false;S.locationConfirmed=false;$('prepare-task').disabled=true;S.relative=null;S.selectedLocation=null;S.placeComparison=S.detail.default_place_comparison;renderLocation();context();writeRoute(true);});
  const operationLabels={tillage:'Обработка почвы',fertilization:'Внесение удобрений',sowing:'Сев',crop_protection:'Защита растений',harvest:'Уборка'};
  const fieldTimelines=new Map(),fieldViews=new Map(),contextRequests=new Map();
  let mapFieldData=null,modalRun=0;
  function fetchFieldContext(fid){
    if(mapFieldData?.field.map_match.fid===fid)return Promise.resolve(mapFieldData);
    if(!contextRequests.has(fid)){
      const request=api('/api/scouting/field-context?'+new URLSearchParams({fid})).finally(()=>contextRequests.delete(fid));
      contextRequests.set(fid,request);
    }
    return contextRequests.get(fid);
  }
  function attachFieldContext(parent,result){
    const fid=result.field.map_match.fid,timeline=fieldTimelines.get(fid)??{eventKey:null,days:14};
    fieldTimelines.set(fid,timeline);
    const update=change=>{
      Object.assign(timeline,change);
      for(const view of fieldViews.values())if(view.fid===fid)view.draw();
    };
    fieldViews.set(parent,{fid,draw:renderFieldContext(parent,result,timeline,update)});
  }
  async function openFieldDialog(fid){
    const run=++modalRun,dialog=$('field-context-dialog'),body=$('field-context-body');
    fieldViews.delete(body);body.replaceChildren();dialog.dataset.fid=fid;dialog.scrollTop=0;
    $('field-context-title').textContent='Архив полевых работ';
    const status=el('p','Открываем карточку поля…',body,'muted');status.setAttribute('role','status');
    if(!dialog.open)dialog.showModal();
    try{
      const result=await fetchFieldContext(fid);
      if(run!==modalRun||!dialog.open)return;
      if(result.status!=='ready'){status.textContent='Для этой обводки нет доступной привязки к журналу работ.';return;}
      $('field-context-title').textContent='Поле № '+result.field.source_field_number+' · сезон 2025';
      attachFieldContext(body,result);
    }catch{
      if(run===modalRun&&dialog.open)status.textContent='Не удалось загрузить журнал работ. Проверьте подключение и откройте карточку ещё раз.';
    }
  }
  async function loadFieldContext(run,fid){
    const button=$('open-field-context'),inline=$('field-context-inline');
    if(mapFieldData?.field.map_match.fid!==fid)mapFieldData=null;
    fieldViews.delete(inline);button.hidden=true;inline.hidden=true;inline.replaceChildren();
    const field=S.data.field_context_index?.find(item=>item.fid===fid),label=$('mapped-field-label');
    label.hidden=!field;label.textContent=field?'Журнал поля № '+field.field_number+' · '+field.crop+' · '+field.season:'';
    try{
      const result=await fetchFieldContext(fid);
      if(run!==detailRun||result.status!=='ready')return;
      mapFieldData=result;
      attachFieldContext(inline,result);
      inline.hidden=false;button.hidden=false;
      button.textContent=`Работы и снимки · поле № ${result.field.source_field_number}`;
    }catch{
      if(run!==detailRun)return;
      el('p','История полевых работ недоступна.',inline,'muted');
      inline.hidden=false;
    }
  }
  $('open-field-context').addEventListener('click',()=>{openFieldDialog(S.fid);writeRoute(true);});
  $('field-context-dialog').addEventListener('close',()=>{
    if($('field-context-dialog').open)return;
    ++modalRun;fieldViews.delete($('field-context-body'));
    const [name,query]=location.hash.slice(1).split('?'),params=new URLSearchParams(query);
    if(name==='map'&&params.has('card')&&params.get('area')===$('field-context-dialog').dataset.fid){
      params.delete('card');history.replaceState(history.state,'','#map?'+params);
    }
  });
  function renderFieldContext(parent,data,timeline,update){
    const {field}=data,match=field.map_match;
    parent.replaceChildren();
    if(parent.id==='field-context-inline')el('h3',`Поле № ${field.source_field_number} · сезон 2025`,parent);
    el('p',`${field.crop_2025||'Культура не указана'} · ${num(field.reported_area_ha,2)} га · предшественник ${field.predecessor_2025||'не указан'}`,parent,'field-crop');
    const facts=el('dl',undefined,parent,'field-season-facts');
    for(const [name,value] of [['Сев',date(field.reported_sowing_date_2025)],['Уборка',date(field.reported_harvest_date_2025)],['Урожайность',field.reported_yield_2025_centners_per_ha==null?'—':num(field.reported_yield_2025_centners_per_ha,1)+' ц/га']]){
      const fact=el('div',undefined,facts);el('dt',name,fact);el('dd',value,fact);
    }
    el('p',match.use_scouting_fid_as_field_context
      ?`По карте АгроМон поле примерно соответствует ${match.fid}. Граница требует подтверждения.`
      :`Поле занимает северную часть ${match.fid}. Спутниковые индексы рассчитаны по отдельному приближённому контуру поля № ${field.source_field_number}.`,parent,'muted');

    const heading=el('h4','Индексы, осадки и работы',parent);
    heading.tabIndex=-1;
    const controls=el('div',undefined,parent,'segmented field-timeline-window');
    controls.setAttribute('role','group');controls.setAttribute('aria-label','Окно графика');
    const windowButtons=new Map();
    for(const [days,label] of [[14,'±14 дней'],[30,'±30 дней'],[null,'Сезон']]){
      const button=el('button',label,controls);
      button.type='button';button.addEventListener('click',()=>update({days}));
      windowButtons.set(days,button);
    }
    const works=el('details',undefined,parent);
    el('summary',`Выбрать работу из журнала · ${field.operations.length}`,works);
    const events=el('ul',undefined,works,'field-operation-list');
    const eventButtons=new Map();
    for(const operation of field.operations){
      const details=operation.details;
      const note=details.method||details.product||details.products||details.cultivar_or_hybrid;
      const row=el('li',undefined,events);
      const button=el('button',`${date(operation.date)} · ${operationLabels[operation.type]}`,row,'field-operation');
      button.type='button';
      if(note)el('small',note,button);
      button.addEventListener('click',()=>{
        update({eventKey:operation.event_key,days:timeline.days??14});
        works.open=false;
        heading.focus();
      });
      eventButtons.set(operation.event_key,button);
    }
    el('p',`Источник: ${data.source}`,works,'muted');
    const plot=el('div',undefined,parent);
    const focus=el('p',undefined,plot);
    focus.setAttribute('aria-live','polite');
    const series=el('div',undefined,plot);
    const rotation=el('details',undefined,parent);
    el('summary','Севооборот',rotation);
    const seasons=el('ul',undefined,rotation);
    for(const season of [...field.seasons].reverse()){
      const status=season.status==='future_season_record'?' · будущий сезон':'';
      el('li',`${season.season} · ${season.crop||'культура не указана'}${status}`,seasons);
    }
    function draw(){
      const operation=field.operations.find(item=>item.event_key===timeline.eventKey)
        ??field.operations.find(item=>item.type==='harvest')??field.operations.at(-1);
      for(const [days,button] of windowButtons)button.setAttribute('aria-pressed',String(days===timeline.days));
      for(const [key,button] of eventButtons)button.setAttribute('aria-pressed',String(key===operation?.event_key));
      focus.textContent=operation?`${operationLabels[operation.type]} · ${date(operation.date)}`:'';
      renderOperationTimeline(series,data,operation,timeline.days);
    }
    draw();
    return draw;
  }
  function renderOperationTimeline(parent,data,operation,days){
    const {field,harvest_review:harvest,operation_reviews:operationReviews={},season_satellite:satellite,
      operation_weather:weather,season_window:season}=data;
    parent.replaceChildren();
    if(!operation)return;
    const shift=offset=>new Date(Date.parse(operation.date)+offset*86400000).toISOString().slice(0,10);
    const range=days===null?season:{start:shift(-days),end:shift(days)};
    if(!range)return;
    const inWindow=day=>day>=range.start&&day<=range.end;
    const satelliteRows=new Map();
    for(const review of satellite?[satellite]:[harvest,...Object.values(operationReviews)]){
      for(const row of review?.rows??[])if(inWindow(row.at.slice(0,10)))satelliteRows.set(row.id,row);
    }
    const rows=[...satelliteRows.values()].sort((a,b)=>a.at.localeCompare(b.at)||a.id.localeCompare(b.id));
    const rain=(weather?.rows??[]).filter(row=>inWindow(row.date));
    const measured=rain.filter(row=>Number.isFinite(row.precipitation_mm));
    const operationReview=operationReviews[operation.event_key];
    const comparison=satellite?satellite.pairs[operation.event_key]?.[days??30]
      :(operationReview??(operation.type==='harvest'?harvest:null))?.pair;
    const pair=comparison&&inWindow(comparison.before.at.slice(0,10))&&inWindow(comparison.after.at.slice(0,10))?comparison:null;
    const calendarWindow={start:range.start+'T00:00:00+03:00',end:range.end+'T23:59:59+03:00'};
    const plot=el('div',undefined,parent);
    chart(plot,rows,calendarWindow,[],pair?[pair.before.at,pair.after.at]:[],field.operations,rain,operation.date);
    if(measured.length){
      const total=measured.reduce((sum,row)=>sum+row.precipitation_mm,0);
      const coverage=measured.length===rain.length?'':` · данные за ${measured.length} из ${rain.length} дней`;
      el('p',`Осадки по хозяйству · ${num(total,1)} мм за показанные дни${coverage}. Точка наблюдения в выгрузке не указана.`,parent,'muted');
    }else{
      el('p','Суточные осадки за это окно недоступны.',parent,'muted');
    }
    if(!rows.length){
      el('p','В этом окне нет снимков в загруженном архиве.',parent,'muted');
    }else if(pair){
      el('p',`Пара для расчёта ${date(pair.before.at)} → ${date(pair.after.at)} · ${Math.round(pair.coverage*100)}% общих пригодных пикселей · версия обработки ${pair.before.baseline}`,parent);
      const stats=el('ul',undefined,parent);
      for(const [key,metric] of Object.entries(pair.metrics)){
        el('li',`${key.toUpperCase()} ${num(metric.before)} → ${num(metric.after)} · медиана попиксельного изменения ${signed(metric.delta)}`,stats);
      }
    }else if(!rows.some(row=>Number.isFinite(row.ndvi)&&Number.isFinite(row.ndmi))){
      el('p','В этом окне нет пригодных спутниковых наблюдений.',parent,'muted');
    }else if(satellite||operationReview){
      el('p','Для сравнения до и после работы нужна пара с достаточным общим покрытием.',parent,'muted');
    }
    if(rows.length)el('p',data.satellite_source,parent,'muted');
    if(satellite||operationReview)renderOperationImages(parent,field,operation,satellite??operationReview,pair,inWindow);
  }
  function renderOperationImages(parent,field,operation,review,pair,inWindow){
    const rows=review.rows.filter(row=>row.raster_sha256&&row.coverage>0&&inWindow(row.at.slice(0,10)));
    if(!rows.length)return;
    el('h5','Снимки Sentinel‑2 · NDVI',parent);
    el('p','В списках дат указано пригодное покрытие поля. Шкала NDVI от −1 до +1, клетчатая заливка отмечает пропуски.',parent,'muted');
    const figures=el('div',undefined,parent,'field-operation-images');
    const representative=dates=>dates.find(row=>row.ndvi!==null)
      ?? dates.reduce((best,row)=>!best||row.coverage>best.coverage?row:best,null);
    const before=rows.filter(row=>row.at.slice(0,10)<operation.date).reverse();
    const after=rows.filter(row=>row.at.slice(0,10)>=operation.date);
    for(const [label,options,selected] of [
      ['До работы',before,pair?.before],['В день работы и после',after,pair?.after]
    ]){
      if(!options.length){
        el('p',label+' · нет снимков с пригодными пикселями',figures,'muted');
        continue;
      }
      const figure=el('figure',undefined,figures);
      const caption=el('label',label,el('figcaption',undefined,figure));
      const picker=el('select',undefined,caption);
      const describe=row=>`${datetime(row.at)} · ${Math.round(row.coverage*100)}%${row.ndvi===null?' · частичное покрытие':''}`;
      for(const row of options)el('option',describe(row),picker).value=row.id;
      picker.value=(selected??representative(options)).id;
      const link=el('a',undefined,figure);
      link.target='_blank';link.rel='noopener';
      const image=el('img',undefined,link);
      image.loading='lazy';
      const error=el('p','Не удалось открыть снимок.',figure,'muted');
      error.hidden=true;
      image.onerror=()=>{link.hidden=true;error.hidden=false;};
      function show(){
        const row=options.find(row=>row.id===picker.value);
        const query=new URLSearchParams({fid:field.map_match.fid,event:operation.event_key,scene:row.id});
        link.href='/api/scouting/operation-image?'+query;
        image.alt=`Карта NDVI за ${date(row.at)} · поле № ${field.source_field_number}`;
        error.hidden=true;link.hidden=false;image.src=link.href;
      }
      picker.addEventListener('change',show);
      show();
    }
  }
  function chart(parent,rows,period,visits=[],selected=[],operations=[],rain=[],focusedDay=null){
    parent.replaceChildren();if(!period){el('p','Нет периода для отображения',parent,'muted');return;}
    const rainShown=rain.some(row=>Number.isFinite(row.precipitation_mm));
    const label=operations.length?'Наблюдаемые NDVI и NDMI. Крестики — пропуски. Вертикальные линии отмечают полевые работы.':'Наблюдаемые NDVI и NDMI по датам. Крестики — пропуски; вертикальные отметки — реальные посещения.';
    const width=Math.min(850,Math.max(270,Math.round(parent.clientWidth||window.innerWidth-44)));
    const svg=svgEl('svg',{viewBox:`0 0 ${width} 215`,role:'img','aria-label':label+(rainShown?' Столбцы — суточные осадки по хозяйству в миллиметрах, шкала справа.':''),class:'chart-svg'},parent);
    const start=Date.parse(period.start),end=Date.parse(period.end),right=width-(rainShown?42:20);
    const x=t=>46+(right-46)*(Date.parse(t)-start)/(end-start),y=v=>167-(v+1)*68;
    for(const v of [-1,0,1]){svgEl('line',{x1:46,y1:y(v),x2:right,y2:y(v),stroke:'#e3e8dc'},svg);svgEl('text',{x:31,y:y(v)+4,'text-anchor':'end','font-size':10,fill:'#7e8977'},svg,String(v));}
    if(rainShown)drawRainfall(svg,rain,x,right);
    for(const at of selected)svgEl('line',{x1:x(at),x2:x(at),y1:20,y2:183,stroke:'#a0b18c','stroke-dasharray':'3 5'},svg);
    const versioned=rows.filter(r=>r.baseline);
    for(let i=1;i<versioned.length;i++)if(versioned[i].baseline!==versioned[i-1].baseline){const xx=x(versioned[i].at);svgEl('line',{x1:xx,x2:xx,y1:20,y2:175,stroke:'#bc9f73','stroke-dasharray':'2 5'},svg);svgEl('text',{x:Math.min(xx+4,right-60),y:14,'font-size':10,fill:'#9b825c'},svg,`PB ${versioned[i].baseline}`);}
    for(const v of visits){const at=v.payload.observed_at_utc;if(Date.parse(at)<start||Date.parse(at)>end)continue;const n=svgEl('line',{x1:x(at),x2:x(at),y1:13,y2:183,stroke:'#b47c4a','stroke-width':2},svg);svgEl('title',{},n,`Посещение: ${datetime(at)} · ${v.payload.actor}`);}
    const operationDays=new Map();
    for(const operation of operations){
      const at=operation.date+'T12:00:00+03:00';
      if(Date.parse(at)<start||Date.parse(at)>end)continue;
      if(!operationDays.has(at))operationDays.set(at,new Set());
      operationDays.get(at).add(operation.type);
    }
    for(const [at,types] of operationDays){
      const harvest=types.has('harvest'),focused=at.slice(0,10)===focusedDay,xx=x(at);
      const n=svgEl('line',{x1:xx,x2:xx,y1:20,y2:183,stroke:focused?'#d9a141':harvest?'#b47c4a':'#8b9d7c','stroke-width':focused?3:harvest?2:1,'stroke-dasharray':harvest||focused?'0':'4 4'},svg);
      svgEl('title',{},n,`${date(at)} · ${[...types].map(type=>operationLabels[type]).join(', ')}`);
      if(focused&&xx>116&&xx<right-70)svgEl('text',{x:xx,y:210,'text-anchor':'middle','font-size':11,fill:'#7e8977'},svg,date(at).slice(0,5));
    }
    for(const row of rows){if(Date.parse(row.at)<start||Date.parse(row.at)>end)continue;for(const[key,colour,offset]of [['ndvi','#416b45',0],['ndmi','#448796',5]]){const value=row[key];const xx=x(row.at);if(value===null||value===undefined){const yy=182+offset;const n=svgEl('path',{d:`M${xx-2},${yy-2}L${xx+2},${yy+2}M${xx+2},${yy-2}L${xx-2},${yy+2}`,stroke:colour,'stroke-width':1,opacity:.5},svg);svgEl('title',{},n,`${date(row.at)} · ${key.toUpperCase()}: пропуск`);}else{const n=svgEl('circle',{cx:xx,cy:y(value),r:3,fill:colour},svg);svgEl('title',{},n,`${date(row.at)} · ${key.toUpperCase()} ${num(value)} · покрытие ${Math.round((row.coverage||0)*100)}%`);}}}
    for(const [at,anchor]of [[period.start,'start'],[period.end,'end']])svgEl('text',{x:x(at),y:210,'font-size':10,fill:'#7e8977','text-anchor':anchor},svg,date(at));
    const legend=el('div',undefined,parent,'chart-legend');for(const[text,cls]of [['NDVI',''],['NDMI','blue'],['Пропуск','gap']]){const n=el('span',undefined,legend);el('i',undefined,n,cls);el('span',text,n);}if(visits.length)el('span','│ Посещение',legend);
    if(operationDays.size){el('span','│ Уборка',legend);el('span','┆ Другие работы',legend);}
    if(focusedDay){
      const item=el('span',undefined,legend);
      el('i',undefined,item,'focused-operation');el('span','Выбранная работа',item);
    }
    if(rainShown){
      const item=el('span',undefined,legend);
      el('i',undefined,item,'rainfall');el('span','Осадки по хозяйству · мм',item);
      if(rain.some(row=>row.precipitation_mm===null))el('span','× Нет данных об осадках',legend);
    }
  }
  function drawRainfall(svg,rows,x,right){
    const baseline=167,top=31,peak=Math.max(2,Math.ceil(Math.max(...rows.map(row=>row.precipitation_mm??0))/2)*2);
    const rainY=mm=>baseline-(baseline-top)*mm/peak;
    const width=Math.min(24,(right-46)/rows.length*.65);
    const group=svgEl('g',{class:'chart-rainfall'},svg);
    svgEl('line',{x1:right,y1:top,x2:right,y2:baseline,stroke:'#5799d7',opacity:.6},group);
    for(const tick of [0,peak/2,peak]){
      svgEl('line',{x1:right,y1:rainY(tick),x2:right+4,y2:rainY(tick),stroke:'#5799d7'},group);
      svgEl('text',{x:right+8,y:rainY(tick)+4,'font-size':11,fill:'#7e8977'},group,String(tick));
    }
    svgEl('text',{x:right+8,y:19,'font-size':11,fill:'#7e8977'},group,'мм');
    for(const row of rows){
      const at=row.date+'T12:00:00+03:00',mm=row.precipitation_mm;
      if(mm===null){
        const gap=svgEl('text',{x:x(at),y:177,'text-anchor':'middle','font-size':12,fill:'#5799d7'},group,'×');
        svgEl('title',{},gap,`${date(at)} · нет данных об осадках`);
        continue;
      }
      if(!Number.isFinite(mm)||mm<=0)continue;
      const yy=rainY(mm);
      const bar=svgEl('rect',{x:x(at)-width/2,y:yy,width,height:baseline-yy,fill:'#5799d7',opacity:.55},group);
      svgEl('title',{},bar,`${date(at)} · осадки ${num(mm,1)} мм`);
    }
  }
  function taskDraftKey(){const p=S.detail?.pair;if(!p)return null;const placeId=S.selectedLocation?.id||S.detail.default_location.id;return window.ScoutingDrafts.key('task',[S.fid,S.detail.period,p.before.id,p.after.id,p.version,placeId,S.metric]);}
  function prepareTask(){
    const p=S.detail.pair,key=taskDraftKey();
    if(draftKey!==key){draftKey=key;const old=drafts.get(key)||window.ScoutingDrafts.load(key);$('task-form').reset();$('task-actor').value=old?.actor||S.task?.payload.actor||'';$('task-date').value=old?.date||'';$('task-objective').value=old?.objective||'';taskRequest=old?.request||uid();$('task-status').textContent='';}
    $('task-context-title').textContent=`Площадь ${S.fid}`;const body=$('task-context-body');body.replaceChildren();
    $('task-context-brief').textContent=`${date(p.before.at)} → ${date(p.after.at)} · ${S.metric.toUpperCase()} ${signed(p.metrics[S.metric].base)}`;
    for(const[label,value]of [['Съёмки',`${date(p.before.at)} → ${date(p.after.at)}`],['Индекс',S.metric.toUpperCase()],['Изменение по площади',signed(p.metrics[S.metric].base)],['Изменение в окне 60 м',signed(S.placeComparison?.[S.metric])],['Общее покрытие площади',`${Math.round(p.coverage*100)}%`],['Место',S.relative?'Выбрано на карте':'Внутренняя опорная точка'],['Границы','Не подтверждены']]){const n=el('div',undefined,body,'context-line');el('span',label,n);el('strong',value,n);}
  }
  const questionStarters={plants:'Что изменилось в состоянии растений в выбранном месте? Зафиксировать наблюдения и фото.',operations:'Какие полевые работы проводились между выбранными съёмками? Уточнить даты и сопоставить с изменением индексов.',sensor:'Подходит ли выбранное место для установки датчика? Проверить поверхность, доступ, связь, питание и безопасность.'};
  function taskReadiness(){const ready=$('task-actor').value.trim()&&$('task-objective').value.trim();$('task-readiness').textContent=ready?'Вопрос подготовлен. После сохранения откроется история этого места.':'Укажите ответственного и вопрос для проверки.';}
  for(const button of document.querySelectorAll('[data-question]'))button.addEventListener('click',()=>{const input=$('task-objective'),text=questionStarters[button.dataset.question];if(!input.value.includes(text))input.value+=(input.value.trim()?'\n\n':'')+text;taskReadiness();input.focus();saveDraft();});
  for(const id of ['task-actor','task-objective','task-date'])$(id).addEventListener('input',()=>{taskReadiness();saveDraft();});
  $('open-demo').addEventListener('click',()=>{$('demo-dialog').showModal();});
  $('footer-capabilities').addEventListener('click',()=>$('open-capabilities').click());
  $('close-demo').addEventListener('click',()=>{$('demo-dialog').close();});
  $('start-demo').addEventListener('click',async()=>{
    if(S.busy||S.commonBusy||!S.data)return;
    const button=$('start-demo');
    button.disabled=true;saveDraft();++routeRun;S.fid='R11';$('period').value='recent2026';
    S.relative=null;S.selectedLocation=null;S.task=null;draftKey='';$('demo-dialog').close();
    if(farmMap())S.explorer.setLayer(S.metric);
    try{
      await loadCommon('S2C_T37TDK_20260921T082016_L2A','S2C_T37TDK_20261014T083251_L2A');
      renderAreaList();journalCounts();
      if(S.detail?.pair)go(2);
    }finally{button.disabled=false;}
  });
  $('toggle-task-context').addEventListener('click',()=>{
    const card=$('toggle-task-context').closest('.task-context'),collapsed=card.classList.toggle('collapsed');
    $('toggle-task-context').setAttribute('aria-expanded',String(!collapsed));$('toggle-task-context').textContent=collapsed?'Показать основание ↓':'Свернуть основание ↑';
  });
  $('task-form').addEventListener('submit',async e=>{
    e.preventDefault();if(S.busy)return;if(S.commonBusy||S.locationPending||!S.detail?.pair||!S.locationConfirmed){$('task-status').textContent='Данные или место изменились. Вернитесь к снимкам и подтвердите место.';return;}if(draftKey!==taskDraftKey()){saveDraft();prepareTask();taskReadiness();$('task-status').textContent='Основание задачи обновилось. Проверьте вопрос и сохраните ещё раз.';return;}const button=e.submitter||$('task-form').querySelector('button[type="submit"]');S.busy=true;button.disabled=true;context();$('task-status').textContent='Сохраняем задачу…';
    try{
      const p=S.detail.pair;const task=await api('/api/scouting/tasks',{request_id:taskRequest,fragment:S.fid,period:S.detail.period,before:p.before.id,after:p.after.id,version:p.version,relative:S.relative,actor:$('task-actor').value,planned_date:$('task-date').value,objective:$('task-objective').value,metric:S.metric});
      S.data=await api('/api/scouting/state');S.task=task;drafts.delete(draftKey);window.ScoutingDrafts.remove(draftKey);draftKey='';taskRequest=uid();S.busy=false;journalCounts();go(4);message('Задача сохранена. После выезда запишите результат здесь. План выезда можно составить отдельно.');
    }catch(error){$('task-status').textContent=error.message;}finally{S.busy=false;button.disabled=false;context();}
  });
  const outcomes={observed_change:'Изменения описаны в заметке',nothing_notable:'Ничего существенного',unclear:'Нужно уточнение',not_checked:'Проверить не удалось'};
  function outcomeLabel(value,disease){
    if(disease&&value==='observed_change')return disease+' · подтвердили';
    if(disease&&value==='nothing_notable')return disease+' · проверили и не нашли';
    return outcomes[value];
  }
  function renderHistory(){
    $('history-area').textContent=S.fid;const tasks=S.data.tasks.filter(t=>t.payload.place.fragment===S.fid).slice().reverse();const target=$('task-list');target.replaceChildren();
    if(!tasks.length){el('p','Задач этой площади пока нет.',target,'muted');S.task=null;}
    if(!S.task||!tasks.some(t=>t.id===S.task.id)){const placeId=S.selectedLocation?.id||S.detail?.default_location?.id;S.task=tasks.find(t=>t.payload.place.id===placeId)||tasks[0]||null;}
    for(const task of tasks){const p=task.payload,visits=S.data.visits.filter(v=>v.payload.task_id===task.id),btn=el('button',undefined,target,'task-item');btn.setAttribute('aria-pressed',String(task.id===S.task?.id));el('span',visits.length?'Есть запись посещения':'Ожидает проверки',btn,'tag');el('strong',p.objective,btn);el('p',`${p.actor}${p.planned_date?' · '+date(p.planned_date+'T12:00:00+03:00'):' · без плановой даты'}`,btn);el('small',`Место ${p.place.id} · записей: ${visits.length}`,btn);btn.addEventListener('click',()=>{S.task=task;renderHistory();writeRoute(true);});}
    $('history-empty').hidden=!!S.task;$('place-history').hidden=!S.task;
    $('repeat-task').textContent=S.task?.payload.place.scope==='field'?'Новый простой осмотр':
      S.task?'+ Новая задача для места':'+ Создать задачу';
    if(S.task)renderPlace();context();
  }
  $('add-task-to-plan').addEventListener('click',()=>{if(!S.task||S.busy)return;const added=S.planner.addTask(S.task.id);go(5);if(!added)message('Место не добавлено: в плане уже три места или это место выбрано через другую задачу. Проверьте список.',true);});
  async function renderPlace(){
    const task=S.task,place=task.payload.place,p=task.payload.evidence,run=++historyRun;
    const issue=task.payload.field20_morning_issue;
    const radar=task.payload.radar_check;
    const visits=S.data.visits.filter(({payload})=>radar?payload.task_id===task.id:
      payload.place.id===place.id&&!payload.moisture_check)
      .sort((a,b)=>Date.parse(b.payload.observed_at_utc)-Date.parse(a.payload.observed_at_utc)||Date.parse(b.recorded_at_utc)-Date.parse(a.recorded_at_utc));
    const wholeField=place.scope==='field';
    const source=issue?issue.zone_name:(p?'спутниковое окно 60 м':'точка ручного назначения на карте');
    $('place-title').textContent=placeLabel(place.fragment)+(wholeField?' · осмотр поля':' · выбранное место');
    $('place-coordinates').textContent=wholeField?'Место наблюдения внутри поля не указано':`${place.latitude.toFixed(5)}, ${place.longitude.toFixed(5)} · ${source}`;
    if(radar)$('place-coordinates').textContent='Замеры в точках A и B';
    $('visit-count').textContent=visits.length?`Посещений: ${visits.length}`:'Осмотр ещё не записан';$('saved-objective').textContent=task.payload.objective;
    const ev=$('saved-evidence');ev.replaceChildren();
    if(p){el('p',`${date(p.before.at)} → ${date(p.after.at)} · ${task.payload.metric.toUpperCase()} ${signed(p.metrics[task.payload.metric].base)} · общее покрытие ${Math.round(p.coverage*100)}%`,ev);el('p',`Задача сохранена ${datetime(task.recorded_at_utc)}. Архивная версия ${p.version.slice(0,12)}. Это исходное основание задачи, не актуальная оценка поля.`,ev);}
    else if(issue){
      const kind=issue.inspection_kind==='signal'?'Осмотр по сигналу узла':'Самостоятельный осмотр';
      el('p',`${kind} · карточка за ${date(issue.signal_date+'T12:00:00+03:00')}`,ev);
      for(const reason of issue.point.reasons||[])el('p',reason,ev);
      for(const gap of new Set([...(issue.point.missing||[]),...issue.card.missing]))el('p',gap,ev);
    }else if(radar){
      el('p',`Съёмки Sentinel‑1 · ${date(radar.beforeDate)} и ${date(radar.afterDate)}`,ev);
      for(const point of radar.points)el('p',radarPointLabel(point),ev);
    }else el('p',`Назначено вручную ${datetime(task.recorded_at_utc)}. Спутниковая пара к задаче не приложена.`,ev);
    if(task.payload.place_evidence){const m=task.payload.place_evidence;el('p',`Отдельно в выбранном окне: ΔNDVI ${signed(m.ndvi)}, ΔNDMI ${signed(m.ndmi)} · общие ячейки ${m.paired_cells}/${m.total_cells}.`,ev);}
    const timeline=$('visit-timeline');timeline.replaceChildren();
    if(!visits.length){const n=el('article',undefined,timeline,'card empty-state');el('span','↗',n,'empty-symbol');el('h3','Посещение ещё не записано',n);el('p','После реального выезда добавьте наблюдения и фото. Тогда здесь появится история и сравнение повторных посещений.',n);}
    visits.forEach((v,index)=>{
      const outer=el('article',undefined,timeline,'timeline-entry'),card=el('div',undefined,outer,'card visit-card'),value=v.payload;
      const linked=linkedVisit?.id===v.id&&linkedVisit.taskId===task.id;
      if(linked)outer.id='selected-journal-visit';
      const heading=el('div',undefined,card,'visit-heading');el('strong',datetime(value.observed_at_utc),heading);el('span',outcomeLabel(value.outcome,value.microzone_disease),heading,'tag');el('p',`Автор: ${value.actor} · введено ${datetime(v.recorded_at_utc)}${value.retrospective_entry?' · запись о прошлом посещении':''}`,card,'muted');if(value.notes)el('p',value.notes,card,'notes');
      if(value.moisture_check){
        const {depth_cm,point_a_pct,point_b_pct}=value.moisture_check;
        el('p',`Влажность почвы на глубине ${measurementFormat.format(depth_cm)} см. Точка A — ${measurementFormat.format(point_a_pct)}%, точка B — ${measurementFormat.format(point_b_pct)}% объёма.`,card,'notes');
      }
      if(value.observed_location)el('p','Точка осмотра: '+visitPointLabel(value.observed_location),card,'muted');
      if(value.follow_up)el('p','Следующий шаг: '+value.follow_up,card,'follow-up');
      if(value.photos.length){const photos=el('div',undefined,card,'visit-photos');for(const photo of value.photos){const link=el('a',undefined,photos);link.href=`/api/scouting/visits/${v.id}/photos/${photo.id}`;link.target='_blank';link.rel='noopener';const img=el('img',undefined,link);img.src=link.href;img.alt=photo.original_name;img.loading=linked?'eager':'lazy';}}
      const prev=visits[index+1];
      if(prev){const n=el('p',undefined,card,'visit-diff');const older=prev.payload;const changed=[];if(value.outcome!==older.outcome)changed.push(`результат: «${outcomes[older.outcome]}» → «${outcomes[value.outcome]}»`);if(value.notes!==older.notes)changed.push('текст наблюдений изменился');else changed.push('текст наблюдений совпадает');const previousIds=new Set(older.photos.map(p=>p.id)),newCount=value.photos.filter(p=>!previousIds.has(p.id)).length;changed.push(`новых файлов относительно прошлого посещения: ${newCount}`);n.textContent=`По сравнению с ${date(older.observed_at_utc)}: ${changed.join('; ')}. Это сравнение записей, а не автоматическая оценка состояния.`;}
    });
    if($('selected-journal-visit'))requestAnimationFrame(()=>$('selected-journal-visit')?.scrollIntoView({block:'start'}));
    $('place-chart').replaceChildren();$('place-chart-note').textContent='';S.series=null;
    if(wholeField){
      el('p','Это запись по полю. История отдельной точки к осмотру не привязана.',$('place-chart'),'muted');
      return;
    }
    if(manualArea(place.fragment)?.boundary){
      el('p','Для этого контура АгроМон нет подготовленного ряда спутниковых индексов. Осмотры и фото доступны ниже.',$('place-chart'),'muted');
      return;
    }
    el('p','Загружаем наблюдения выбранного окна…',$('place-chart'),'muted');
    try{const series=await api('/api/scouting/history?'+new URLSearchParams({place_id:place.id}));if(run!==historyRun)return;S.series=series;renderPlaceChart();}catch(e){if(run!==historyRun)return;$('place-chart').replaceChildren();el('p','История индексов недоступна: '+e.message,$('place-chart'),'muted');}
  }
  function renderPlaceChart(){
    if(!S.series||!S.task)return;const period=S.data.periods.find(v=>v.id===$('history-period').value),visits=S.data.visits.filter(v=>v.payload.place.id===S.task.payload.place.id);
    const visibleVisits=visits.filter(v=>Date.parse(v.payload.observed_at_utc)>=Date.parse(period.start)&&Date.parse(v.payload.observed_at_utc)<=Date.parse(period.end));
    chart($('place-chart'),S.series.rows.filter(v=>v.period===period.id),period,visibleVisits);
    const outside=visits.filter(v=>Date.parse(v.payload.observed_at_utc)<Date.parse(period.start)||Date.parse(v.payload.observed_at_utc)>Date.parse(period.end)).length;
    $('place-chart-note').textContent=`В окне ${S.series.total_cells} полностью внутренних ячеек 20 м. Для точки нужны ≥5 пригодных ячеек и покрытие ≥80%; пропуски не заполняются.${outside?` Посещений за пределами этого архивного периода: ${outside}. Они остаются в журнале ниже.`:''}`;
  }
  $('history-period').addEventListener('change',renderPlaceChart);
  const visitStorage=window.ScoutingVisitDrafts;
  const visitFields=['actor','time','outcome','notes','follow-up'];
  const moistureFields={depth_cm:'visit-moisture-depth',point_a_pct:'visit-moisture-a',point_b_pct:'visit-moisture-b'};
  const measurementFormat=new Intl.NumberFormat('ru-RU',{maximumFractionDigits:10});
  let visitEditor=null,visitWrites=Promise.resolve(),openingVisit=false;
  let visitShape=null,visitPointRequest=0;
  let offlineReady=false,offlineCached=false,offlineTasksSaved=false,syncing=false,syncNote='',draftListRun=0,syncRetry;
  let pendingVisitSync=null;
  async function saveOfflineWorkspace(state){
    try{await visitStorage.saveWorkspace(state);offlineTasksSaved=true;}
    catch{offlineTasksSaved=false;}
  }
  function setVisitLocked(locked){
    for(const input of $('visit-form').querySelectorAll('input, textarea, select'))input.disabled=locked;
    for(const id of ['visit-now','visit-save-local','visit-submit','visit-camera-button','visit-album-button','visit-device-point',
      'visit-scheme','visit-apply-coordinates','visit-remove-point'])$(id).disabled=locked;
    for(const button of $('photo-preview').querySelectorAll('button'))button.disabled=locked;
  }
  async function renderFieldDrafts(){
    if(!S.data)return;
    const run=++draftListRun,container=$('field-draft-list'),button=$('sync-visits');
    $('repeat-task').hidden=offlineCached||!navigator.onLine;
    const returnLink=$('desk-outing-return');
    if(returnLink)returnLink.hidden=offlineCached||!navigator.onLine;
    const history=$('field-offline-history'),fid=fieldFilter||S.fid;
    history.hidden=!inspectionsOnly||!navigator.onLine||offlineCached||!/^R\d{2}$/.test(fid);
    if(!history.hidden)history.href='/workstation/desk/?'+new URLSearchParams({fid})+'#istoriya';
    let drafts;
    try{drafts=await visitStorage.list();}
    catch{
      if(run===draftListRun){
        $('field-offline-status').textContent='Хранилище черновиков на этом устройстве недоступно.';
        renderTodayInspections([]);
      }
      return;
    }
    if(run!==draftListRun)return;
    renderTodayInspections(drafts);
    const queued=drafts.filter(draft=>draft.queued).length;
    $('field-offline').hidden=![4,6].includes(S.step)&&!drafts.length&&navigator.onLine&&!offlineCached;
    const offlineStatus=queued?'Осмотр сохранён на устройстве и будет отправлен, когда появится связь.':
      'Связи нет. Черновики сохраняются на этом устройстве.';
    $('field-offline-status').textContent=(!navigator.onLine?offlineStatus:syncNote)||(offlineCached?'Открыта копия заданий с устройства.':
      !offlineTasksSaved?'Не удалось сохранить задания для открытия без связи.':
      offlineReady?'Задания доступны без связи на этом устройстве.':'Офлайн-режим готовится.');
    button.hidden=!queued;button.disabled=syncing||!navigator.onLine;
    button.textContent=`Отправить в журнал (${queued})`;
    container.replaceChildren();
    for(const draft of drafts){
      const task=S.data?.tasks.find(item=>item.id===draft.taskId);
      if(S.step===6&&task)continue;
      const row=el('div',undefined,container,'field-draft-row');
      const title=task?`${task.payload.place.fragment} · ${task.payload.objective}`:'Задание отсутствует в текущем журнале';
      const state=draft.queued?'Ожидает отправки':draft.error?'Нужно исправить':'Черновик';
      const open=el('button',`${state} · ${title}`,row,'text-button');
      open.type='button';open.disabled=!task;
      open.addEventListener('click',()=>{openSavedTask(task);openVisit();});
    }
    if(offlineCached||!navigator.onLine){
      const ids=new Set(drafts.map(draft=>draft.taskId));
      const tasks=S.data.tasks.filter(task=>!ids.has(task.id));
      if(tasks.length){
        const saved=el('details',undefined,container);
        el('summary','Задания на устройстве',saved);
        for(const task of tasks.slice().reverse()){
          const row=el('div',undefined,saved,'field-draft-row');
          const open=el('button',`${task.payload.place.fragment} · ${task.payload.objective}`,row,'text-button');
          open.type='button';
          open.addEventListener('click',()=>{openSavedTask(task);openVisit();});
        }
      }
    }
  }
  function rememberVisit(queued=false,moistureCheck=null){
    const editor=visitEditor;
    if(!editor||editor.queued||S.visitPreview)return Promise.resolve(false);
    const fields=Object.fromEntries(visitFields.map(name=>[name,$('visit-'+name).value]));
    const draft={taskId:editor.taskId,request:editor.request,revision:uid(),fields,
      files:[...editor.files],confirmed:$('visit-confirm').checked,queued};
    if(editor.observedLocation)draft.observedLocation={...editor.observedLocation};
    if(editor.radarCheck)draft.moistureInputs=readMoistureInputs();
    if(moistureCheck)draft.moistureCheck=moistureCheck;
    $('visit-draft-note').textContent='Сохраняем на устройстве…';
    const write=visitWrites.then(async()=>{
      if(!await visitStorage.save(draft,editor.revision))throw Error('Черновик изменился в другой вкладке. Откройте его заново.');
      editor.revision=draft.revision;editor.queued=queued;
      if(visitEditor===editor)$('visit-draft-note').textContent=queued?'Сохранено на устройстве. Ожидает отправки.':'Черновик сохранён на устройстве.';
      renderFieldDrafts();
      if(inspectionsOnly&&window.parent!==window)window.parent.postMessage('scouting-journal-updated',location.origin);
      return true;
    }).catch(error=>{
      if(visitEditor===editor)$('visit-draft-note').textContent='Не удалось сохранить черновик на устройстве. '+error.message;
      return false;
    });
    visitWrites=write;
    return write;
  }

  function visitPointLabel(point){
    const source=point.source==='device'?'GPS устройства':'указана вручную';
    const accuracy=Number.isFinite(point.accuracy_m)?` · точность около ${Math.max(1,Math.round(point.accuracy_m))} м`:'';
    return `широта ${num(point.latitude,5)}, долгота ${num(point.longitude,5)} · ${source}${accuracy}`;
  }

  function radarPointLabel(point){
    return `Точка ${point.id} · широта ${num(point.latitude,6)}, долгота ${num(point.longitude,6)}`;
  }

  function renderVisitPoint(message=''){
    const point=visitEditor?.observedLocation;
    $('visit-point-status').textContent=message||(point?'Точка добавлена: '+visitPointLabel(point):'');
    $('visit-remove-point').hidden=!point;
    if(visitShape){
      const xy=visitEditor?.cursor||(point&&visitShape.project(point.longitude,point.latitude));
      const {marker}=visitShape;
      marker.setAttribute('visibility',xy?'visible':'hidden');
      if(xy){marker.setAttribute('cx',xy[0]);marker.setAttribute('cy',xy[1]);}
    }
  }

  function setObservedPoint(point,persist=true){
    if(!visitEditor||visitEditor.queued||S.busy)return;
    ++visitPointRequest;
    visitEditor.cursor=null;
    visitEditor.observedLocation=point;
    visitEditor.coordinatesEdited=false;
    $('visit-latitude').value=point?String(point.latitude):'';
    $('visit-longitude').value=point?String(point.longitude):'';
    $('visit-latitude').removeAttribute('aria-invalid');
    $('visit-longitude').removeAttribute('aria-invalid');
    renderVisitPoint(point?'':'Точка удалена.');
    if(persist)rememberVisit();
  }

  function schemeForField(fid){
    if(!fid)return null;
    const feature=manualArea(fid)?.boundary||S.public.geometry?.features?.find(item=>item.properties.id===fid);
    const geometry=feature?.geometry;
    const rings=geometry?.type==='Polygon'?geometry.coordinates:geometry?.type==='MultiPolygon'?geometry.coordinates.flat(1):[];
    const positions=rings.flat(1);
    if(!positions.length)return null;
    const eastings=positions.map(p=>p[0]),northings=positions.map(p=>p[1]);
    const minLon=Math.min(...eastings),maxLon=Math.max(...eastings);
    const minLat=Math.min(...northings),maxLat=Math.max(...northings);
    const lon=(minLon+maxLon)/2,lat=(minLat+maxLat)/2,ratio=Math.cos(lat*Math.PI/180);
    const scale=Math.min(266/((maxLon-minLon)*ratio),138/(maxLat-minLat));
    if(!Number.isFinite(scale)||scale<=0||ratio<=0)return null;
    const project=(x,y)=>[160+(x-lon)*scale*ratio,90-(y-lat)*scale];
    const coordinates=([x,y])=>[lon+(x-160)/(scale*ratio),lat-(y-90)/scale];
    const outline=rings.map(ring=>ring.map(([x,y],index)=>
      (index?'L':'M')+project(x,y).map(value=>value.toFixed(2)).join(' ')).join(' ')+' Z').join(' ');
    return {coordinates,project,rings,outline};
  }

  function setVisitScheme(scheme){
    const picture=$('visit-scheme-picture'),toggle=$('visit-scheme-toggle');
    picture.replaceChildren();
    visitShape=null;
    $('visit-scheme-panel').hidden=true;
    toggle.hidden=!scheme;
    toggle.setAttribute('aria-expanded','false');
    if(!scheme)return;
    const {coordinates,project,rings,outline}=scheme;
    svgEl('path',{d:outline,class:'visit-scheme-boundary','fill-rule':'evenodd'},picture);
    const marker=svgEl('circle',{r:6,class:'visit-scheme-point',visibility:'hidden'},picture);
    visitShape={coordinates,project,rings,marker};
  }

  function readMoistureInputs(){
    return Object.fromEntries(Object.entries(moistureFields).map(([key,id])=>[key,$(id).value.trim()]));
  }

  function visitNotesRequirement(){
    const hasMeasurements=visitEditor?.radarCheck&&Object.values(readMoistureInputs()).some(Boolean);
    $('visit-notes').required=!hasMeasurements;
    $('visit-notes-optional').hidden=!hasMeasurements;
  }

  function setVisitMoisture(radar,scheme,inputs){
    $('visit-moisture').hidden=!radar;
    $('visit-moisture-error').textContent='';
    $('visit-radar-details').open=false;
    for(const [key,id] of Object.entries(moistureFields)){
      $(id).value=radar?inputs?.[key]||'':'';
      $(id).removeAttribute('aria-invalid');
    }
    visitNotesRequirement();
    if(!radar)return;
    $('visit-radar-dates').textContent=`Съёмки Sentinel‑1 · ${date(radar.beforeDate)} и ${date(radar.afterDate)}`;
    $('visit-radar-points').replaceChildren();
    const svg=$('visit-radar-scheme');
    svg.replaceChildren();
    svg.toggleAttribute('hidden',!scheme);
    if(scheme)svgEl('path',{d:scheme.outline,class:'visit-scheme-boundary','fill-rule':'evenodd'},svg);
    for(const point of radar.points){
      el('li',radarPointLabel(point),$('visit-radar-points'));
      if(!scheme)continue;
      const [x,y]=scheme.project(point.longitude,point.latitude);
      svgEl('circle',{cx:x,cy:y,r:11,class:'visit-radar-pin'},svg);
      svgEl('text',{x,y,class:'visit-radar-pin-label','text-anchor':'middle','dominant-baseline':'central'},svg,point.id);
    }
  }

  function validateVisitMoisture(){
    if(!visitEditor.radarCheck)return null;
    const inputs=readMoistureInputs();
    if(!Object.values(inputs).some(Boolean))return null;
    const result={};
    for(const [key,value] of Object.entries(inputs)){
      const amount=/^\d+(?:[.,]\d+)?$/.test(value)?Number(value.replace(',','.')):NaN;
      const depth=key==='depth_cm';
      if(amount>=0&&amount<=100&&(!depth||amount>0)){
        result[key]=amount;
        continue;
      }
      const input=$(moistureFields[key]);
      input.setAttribute('aria-invalid','true');
      $('visit-moisture-error').textContent=depth?'Укажите глубину больше 0 и до 100 см включительно.':
        `Введите влажность в точке ${key==='point_a_pct'?'A':'B'} от 0 до 100%.`;
      input.focus();
      return false;
    }
    if($('visit-outcome').value==='not_checked'){
      $('visit-moisture-error').textContent='Выберите результат состоявшегося осмотра или очистите поля замеров.';
      $('visit-outcome').focus();
      return false;
    }
    return result;
  }

  for(const id of Object.values(moistureFields))$(id).addEventListener('input',()=>{
    for(const inputId of Object.values(moistureFields))$(inputId).removeAttribute('aria-invalid');
    $('visit-moisture-error').textContent='';
    visitNotesRequirement();
    rememberVisit();
  });

  function pointInVisitScheme(lon,lat,rings){
    let inside=false;
    for(const ring of rings){
      for(let i=0,previous=ring.length-1;i<ring.length;previous=i++){
        const [x,y]=ring[i],[px,py]=ring[previous];
        if((y>lat)!==(py>lat)&&lon<(px-x)*(lat-y)/(py-y)+x)inside=!inside;
      }
    }
    return inside;
  }

  $('visit-scheme-toggle').addEventListener('click',()=>{
    const panel=$('visit-scheme-panel');
    panel.hidden=!panel.hidden;
    $('visit-scheme-toggle').setAttribute('aria-expanded',String(!panel.hidden));
    if(!panel.hidden)$('visit-scheme').focus();
  });
  $('visit-scheme').addEventListener('keydown',event=>{
    const step={ArrowUp:[0,-5],ArrowDown:[0,5],ArrowLeft:[-5,0],ArrowRight:[5,0]}[event.key];
    if(!step||!visitShape||!visitEditor||visitEditor.queued)return;
    event.preventDefault();
    const point=visitEditor.observedLocation;
    const [x,y]=visitEditor.cursor||(point?visitShape.project(point.longitude,point.latitude):[160,90]);
    visitEditor.cursor=[Math.min(315,Math.max(5,x+step[0])),Math.min(175,Math.max(5,y+step[1]))];
    const [lon,lat]=visitShape.coordinates(visitEditor.cursor);
    const position=pointInVisitScheme(lon,lat,visitShape.rings)?'Метка внутри поля':'Метка за границей поля';
    renderVisitPoint(`${position}: широта ${num(lat,5)}, долгота ${num(lon,5)}.`);
  });
  $('visit-scheme').addEventListener('click',event=>{
    if(!visitShape||!visitEditor||visitEditor.queued)return;
    let position=visitEditor.cursor;
    if(event.detail){
      const matrix=$('visit-scheme-picture').getScreenCTM();
      if(!matrix)return;
      const xy=new DOMPoint(event.clientX,event.clientY).matrixTransform(matrix.inverse());
      position=[xy.x,xy.y];
    }
    if(!position){renderVisitPoint('Сначала переместите метку стрелками.');return;}
    const [lon,lat]=visitShape.coordinates(position);
    if(!pointInVisitScheme(lon,lat,visitShape.rings)){renderVisitPoint('Укажите точку внутри обводки поля.');return;}
    setObservedPoint({latitude:Number(lat.toFixed(6)),longitude:Number(lon.toFixed(6)),source:'manual'});
  });
  function applyVisitCoordinates(persist=true){
    if(!persist&&!$('visit-latitude').value.trim()&&!$('visit-longitude').value.trim()){
      setObservedPoint(null,false);return true;
    }
    const coordinate=(id,limit)=>{
      const value=$(id).value.trim().replace(',','.');
      const n=Number(value);
      return /^[-+]?\d+(?:\.\d+)?$/.test(value)&&Math.abs(n)<=limit?n:null;
    };
    const latitude=coordinate('visit-latitude',90),longitude=coordinate('visit-longitude',180);
    if(latitude===null||longitude===null){
      if(latitude===null)$('visit-latitude').setAttribute('aria-invalid','true');
      else $('visit-latitude').removeAttribute('aria-invalid');
      if(longitude===null)$('visit-longitude').setAttribute('aria-invalid','true');
      else $('visit-longitude').removeAttribute('aria-invalid');
      $('visit-location').open=true;$('visit-coordinates').open=true;
      renderVisitPoint('Укажите широту от −90 до 90° и долготу от −180 до 180°.');
      $(latitude===null?'visit-latitude':'visit-longitude').focus();return false;
    }
    setObservedPoint({latitude,longitude,source:'manual'},persist);
    return true;
  }
  $('visit-apply-coordinates').addEventListener('click',()=>applyVisitCoordinates());
  for(const id of ['visit-latitude','visit-longitude']){
    $(id).addEventListener('input',()=>{
      $(id).removeAttribute('aria-invalid');
      if(visitEditor)visitEditor.coordinatesEdited=true;
    });
    $(id).addEventListener('keydown',event=>{
      if(event.key==='Enter'){event.preventDefault();$('visit-apply-coordinates').click();}
    });
  }
  $('visit-remove-point').addEventListener('click',()=>{
    setObservedPoint(null);
    $('visit-device-point').focus();
  });
  $('visit-device-point').addEventListener('click',()=>{
    const editor=visitEditor;
    if(!editor||editor.queued||S.busy)return;
    if(!navigator.geolocation||!window.isSecureContext){
      renderVisitPoint('GPS недоступен. Укажите точку на схеме или введите координаты.');return;
    }
    const request=++visitPointRequest;
    renderVisitPoint('Определяем местоположение…');
    navigator.geolocation.getCurrentPosition(({coords})=>{
      if(editor!==visitEditor||request!==visitPointRequest)return;
      if(!Number.isFinite(coords.latitude)||!Number.isFinite(coords.longitude)){
        renderVisitPoint('Не удалось определить точку. Укажите её вручную.');return;
      }
      const point={latitude:coords.latitude,longitude:coords.longitude,source:'device'};
      if(Number.isFinite(coords.accuracy)&&coords.accuracy>=0)point.accuracy_m=coords.accuracy;
      setObservedPoint(point);
    },()=>{
      if(editor===visitEditor&&request===visitPointRequest)renderVisitPoint('GPS не определил точку. Укажите её вручную.');
    },{enableHighAccuracy:true,timeout:12000,maximumAge:0});
  });

  function renderVisitIdentity(){
    const actor=$('visit-actor').value.trim(),time=$('visit-time').value;
    const value=time?Date.parse(time+'+03:00'):NaN;
    $('visit-identity-summary').textContent=[actor,Number.isFinite(value)?datetime(value):''].filter(Boolean).join(' · ');
  }
  for(const name of [...visitFields,'confirm'])$('visit-'+name).addEventListener('input',()=>{
    if(name==='actor'||name==='time')renderVisitIdentity();
    if(name==='outcome'&&visitEditor?.radarCheck)$('visit-moisture-error').textContent='';
    rememberVisit();
  });
  async function openVisit(preview=false){
    if(openingVisit||$('visit-dialog').open||(!S.task&&!preview))return;
    const task=S.task;
    openingVisit=true;
    try{
      await visitWrites;
      const draft=preview?null:await visitStorage.get(task.id).catch(()=>null);
      const radar=preview?null:task.payload.radar_check;
      S.visitPreview=preview;
      visitEditor=preview?null:{taskId:task.id,request:draft?.request||uid(),revision:draft?.revision,queued:!!draft?.queued,
        files:draft?.files||[],observedLocation:draft?.observedLocation||null,cursor:null,coordinatesEdited:false,radarCheck:radar};
      $('visit-form').reset();$('visit-status').textContent=draft?.error||'';
      const issue=task?.payload.field20_morning_issue;
      const caseInfo=task?.payload.microzone_trial;
      const decision=$('visit-follow-up');
      $('visit-decision').open=!!issue||!!draft?.fields['follow-up'];
      $('visit-decision').querySelector('summary').hidden=!!issue;
      decision.required=!!issue;
      decision.labels[0].firstChild.textContent=issue?'Решение агронома ':'Следующий шаг ';
      decision.labels[0].querySelector('.optional').hidden=!!issue;
      decision.placeholder=issue?'Что решили сделать после осмотра?':'Что проверить повторно и когда?';
      const time=$('visit-time');
      time.step=issue||caseInfo?'0.001':'60';
      time.min=caseInfo?moscowVisitTime(Date.parse(caseInfo.planned_at)).slice(0,19):
        issue?(issue.inspection_kind==='signal'?moscowVisitTime(Date.parse(task.recorded_at_utc)):issue.signal_date+'T00:00'):
        radar?radar.afterDate+'T00:00':'2000-01-01T00:00';
      for(const option of $('visit-outcome').options){
        if(!option.value)continue;
        option.textContent=issue||caseInfo?outcomeLabel(option.value,caseInfo?.disease_name):{
          observed_change:'Заметил изменения',nothing_notable:'Всё как обычно',unclear:'Пока неясно',not_checked:'Проверить не удалось',
        }[option.value];
      }
      $('visit-actor').value=preview||issue||radar?'':task.payload.actor;
      if(!preview&&!issue&&!caseInfo)time.value=moscowVisitTime(Date.now()).slice(0,16);
      if(draft){
        for(const name of visitFields)$('visit-'+name).value=draft.fields[name]||'';
        $('visit-confirm').checked=draft.confirmed;
      }
      $('visit-identity').open=!preview&&(!$('visit-actor').value||!time.value);
      renderVisitIdentity();
      $('visit-location').open=!!visitEditor?.observedLocation;
      $('visit-coordinates').open=false;
      $('visit-latitude').removeAttribute('aria-invalid');
      $('visit-longitude').removeAttribute('aria-invalid');
      $('visit-photo-status').textContent='';
      const scheme=schemeForField(preview?null:task.payload.place.fragment);
      setVisitScheme(scheme);
      setVisitMoisture(radar,scheme,draft?.moistureInputs);
      if(visitEditor?.observedLocation){
        $('visit-latitude').value=String(visitEditor.observedLocation.latitude);
        $('visit-longitude').value=String(visitEditor.observedLocation.longitude);
      }
      renderVisitPoint();
      renderPhotoPreview();
      $('visit-place-label').textContent=preview?`Площадь ${S.fid} · поля формы заполняются после настоящего посещения`:`${task.payload.place.fragment} · ${task.payload.objective}`;
      if(radar)$('visit-place-label').textContent=`Участок ${task.payload.place.fragment}`;
      $('visit-model-note').hidden=!caseInfo;
      $('visit-dialog-title').textContent=preview?'Форма осмотра · просмотр':'Записать осмотр';
      $('visit-preview-note').hidden=!preview;
      setVisitLocked(preview||!!draft?.queued);
      $('visit-draft-note').textContent=preview?'':draft?.queued?'Осмотр ждёт отправки. Статус можно проверить в списке черновиков.':
        draft?'Черновик восстановлен с устройства.':radar?'Замеры и заметки сохраняются на этом устройстве.':'Результат, фото и точка сохраняются на этом устройстве.';
      $('visit-dialog').showModal();
      if(!preview&&!draft?.queued)$(radar?'visit-moisture-depth':'visit-outcome').focus({preventScroll:true});
      $('visit-dialog').scrollTop=0;
    }finally{openingVisit=false;}
  }
  $('open-visit-form').addEventListener('click',()=>openVisit());$('preview-visit').addEventListener('click',()=>openVisit(true));$('preview-saved-visit').addEventListener('click',()=>openVisit(true));
  function moscowVisitTime(milliseconds){return new Date(milliseconds+3*60*60*1000).toISOString().slice(0,-1);}
  $('visit-now').addEventListener('click',()=>{const now=moscowVisitTime(Date.now());$('visit-time').value=$('visit-time').step==='60'?now.slice(0,16):now;renderVisitIdentity();rememberVisit();});
  $('close-visit').addEventListener('click',()=>{if(!S.busy)$('visit-dialog').close();});
  $('visit-dialog').addEventListener('cancel',e=>{if(S.busy)e.preventDefault();});
  $('visit-dialog').addEventListener('close',()=>{
    if($('visit-dialog').open)return;
    visitEditor=null;visitPointRequest++;clearPhotoPreview();
    if(inspectionsOnly&&document.activeElement===document.body)$('field-offline-status').focus();
  });
  $('visit-form').addEventListener('invalid',event=>{const details=event.target.closest('details');if(details)details.open=true;},true);
  $('visit-save-local').addEventListener('click',()=>{
    if(!visitEditor?.coordinatesEdited||applyVisitCoordinates(false))rememberVisit();
  });
  function compareView(view){
    S.compareView=view;const swipe=view==='swipe';$('image-pair').hidden=swipe;$('swipe-stage').hidden=!swipe;
    for(const b of document.querySelectorAll('[data-compare-view]'))b.setAttribute('aria-pressed',String(b.dataset.compareView===view));
  }
  for(const b of document.querySelectorAll('[data-compare-view]'))b.addEventListener('click',()=>compareView(b.dataset.compareView));
  $('swipe-range').addEventListener('input',()=>{$('swipe-stage').style.setProperty('--reveal',$('swipe-range').value+'%');});
  const divider=$('swipe-stage').querySelector('.swipe-divider');
  const moveDivider=event=>{const rect=divider.parentElement.getBoundingClientRect();const value=Math.max(0,Math.min(100,(event.clientX-rect.left)/rect.width*100));$('swipe-range').value=String(Math.round(value));$('swipe-stage').style.setProperty('--reveal',value+'%');};
  divider.addEventListener('pointerdown',event=>{if(event.button!==0)return;event.preventDefault();divider.setPointerCapture(event.pointerId);moveDivider(event);});
  divider.addEventListener('pointermove',event=>{if(divider.hasPointerCapture(event.pointerId))moveDivider(event);});
  divider.addEventListener('pointerup',event=>{if(divider.hasPointerCapture(event.pointerId))divider.releasePointerCapture(event.pointerId);});

  $('pick-location').addEventListener('click',()=>{compareView('pair');$('before-wrap').scrollIntoView({behavior:'smooth',block:'center'});$('before-image').setAttribute('tabindex','-1');$('before-image').focus({preventScroll:true});message('Нажмите внутри обводки на одном из двух снимков.');});
  $('use-reference').addEventListener('click',()=>{if(!S.detail?.pair||S.locationPending||S.commonBusy)return;S.relative=null;S.selectedLocation=null;S.placeComparison=S.detail.default_place_comparison;S.locationConfirmed=true;renderLocation();context();writeRoute(true);});
  $('close-area-list').addEventListener('click',()=>{document.body.classList.remove('map-list-open');$('toggle-area-list').setAttribute('aria-expanded','false');$('toggle-area-list').focus();});
  document.addEventListener('keydown',e=>{
    if(e.target.closest('input,textarea,select,[contenteditable=true]')||e.metaKey||e.ctrlKey||e.altKey||document.querySelector('dialog[open]'))return;
    if(e.key==='/'&&S.step===1){e.preventDefault();document.body.classList.add('map-list-open');$('toggle-area-list').setAttribute('aria-expanded','true');$('area-search').focus();}
    if(e.key.toLowerCase()==='c'&&S.step===2){e.preventDefault();compareView(S.compareView==='pair'?'swipe':'pair');}
    if(e.key==='Escape'){$('date-picker').open=false;collapseInspector();}
  });
  const previewUrls=[];
  function clearPhotoPreview(){
    for(const url of previewUrls)URL.revokeObjectURL(url);
    previewUrls.length=0;
    $('photo-preview').replaceChildren();
  }
  function renderPhotoPreview(){
    clearPhotoPreview();
    const editor=visitEditor;
    if(!editor)return;
    for(const file of editor.files){
      const item=el('div',undefined,$('photo-preview'),'visit-photo-item');
      const url=URL.createObjectURL(file);previewUrls.push(url);
      const img=el('img',undefined,item);img.src=url;img.alt=file.name;
      const remove=el('button','Убрать',item,'text-button');
      remove.type='button';remove.disabled=editor.queued;
      remove.setAttribute('aria-label','Убрать фото '+file.name);
      remove.addEventListener('click',()=>{
        if(editor!==visitEditor||editor.queued||S.busy)return;
        editor.files=editor.files.filter(item=>item!==file);
        $('visit-photo-status').textContent='Фото удалено.';
        renderPhotoPreview();rememberVisit();$('visit-camera-button').focus();
      });
    }
  }
  function validatePhotos(files){
    if(files.length>3)throw Error('Можно приложить до трёх фотографий.');
    if(files.some(file=>file.size>5_000_000))throw Error('Фото должно быть не больше 5 МБ.');
    if(files.some(file=>!['image/jpeg','image/png','image/webp'].includes(file.type)))throw Error('Нужен файл JPEG, PNG или WebP.');
  }
  function addVisitPhotos(event){
    const input=event.target,added=[...input.files];
    input.value='';
    if(!visitEditor||visitEditor.queued||S.busy||!added.length)return;
    const files=[...visitEditor.files,...added];
    try{
      validatePhotos(files);
      const unique=new Set(files.map(file=>JSON.stringify([file.name,file.lastModified,file.size,file.type])));
      if(unique.size!==files.length)throw Error('Это фото уже добавлено.');
    }catch(error){$('visit-photo-status').textContent=error.message;return;}
    visitEditor.files=files;
    $('visit-photo-status').textContent=`Добавлено фото: ${files.length} из 3.`;
    renderPhotoPreview();rememberVisit();
  }
  $('visit-camera-button').addEventListener('click',()=>$('visit-camera').click());
  $('visit-album-button').addEventListener('click',()=>$('visit-photos').click());
  $('visit-camera').addEventListener('change',addVisitPhotos);
  $('visit-photos').addEventListener('change',addVisitPhotos);
  async function queueBackgroundSync(){
    try{
      const registration=await navigator.serviceWorker?.getRegistration();
      await registration?.sync?.register(visitStorage.syncTag);
    }catch{ /* The page retries on reconnection even when background sync is unavailable. */ }
  }
  async function syncVisits(refresh=false){
    if(!S.data||!navigator.onLine)return;
    if(syncing){pendingVisitSync=refresh||pendingVisitSync===true;return;}
    clearTimeout(syncRetry);
    syncing=true;
    pendingVisitSync=null;
    let changed=false;
    let retrying=false;
    try{
      const queue=(await visitStorage.list()).filter(draft=>draft.queued);
      if(!queue.length&&!offlineCached&&!inspectionsOnly&&!refresh)return;
      if(queue.length){syncNote='Отправляем осмотры в журнал…';renderFieldDrafts();}
      const state=await api('/api/scouting/state');
      S.data=state;offlineCached=false;renderArchiveLinks();
      if(!queue.length){
        if(refresh&&visitEditor?.queued){
          const draft=await visitStorage.get(visitEditor.taskId);
          if(!draft)$('visit-dialog').close();
          else if(!draft.queued){
            visitEditor.queued=false;
            setVisitLocked(false);
            $('visit-status').textContent=draft.error||'';
          }
        }
        syncNote=refresh?'Журнал обновлён.':'';
        return;
      }
      let needsCorrection=false;
      for(const draft of queue){
        try{
          await visitStorage.deliver(draft,state);
        }catch(error){
          if(!visitStorage.needsCorrection(error))throw error;
          changed=await visitStorage.reject(draft,error.message)||changed;
          if(visitEditor?.request===draft.request){
            visitEditor.queued=false;
            setVisitLocked(false);
            $('visit-status').textContent=error.message;
          }
          needsCorrection=true;
          continue;
        }
        changed=await visitStorage.acknowledge(draft)||changed;
        if(visitEditor?.request===draft.request)$('visit-dialog').close();
      }
      syncNote=needsCorrection?'Некоторые осмотры требуют исправления. Откройте их в списке.':'Осмотры отправлены в журнал.';
    }catch(error){
      syncNote='Журнал пока недоступен. Черновики остаются на устройстве.';
      retrying=true;
      void queueBackgroundSync();
      syncRetry=setTimeout(()=>syncVisits(pendingVisitSync===true),15000);
    }finally{
      if(!offlineCached)await saveOfflineWorkspace(S.data);
      syncing=false;
      journalCounts();
      if(S.step===4&&!$('visit-dialog').open)renderHistory();
      renderFieldDrafts();
      if(changed)navigator.serviceWorker?.controller?.postMessage(visitStorage.syncMessage);
      if(inspectionsOnly&&window.parent!==window&&changed)window.parent.postMessage('scouting-journal-updated',location.origin);
      if(!retrying&&pendingVisitSync!==null)void syncVisits(pendingVisitSync);
    }
  }
  $('sync-visits').addEventListener('click',()=>syncVisits());
  window.addEventListener('online',()=>{renderFieldDrafts();syncVisits();});
  window.addEventListener('offline',()=>{offlineCached=true;if(S.data){renderArchiveLinks();renderFieldDrafts();}});
  window.addEventListener('focus',()=>syncVisits());
  window.addEventListener('pageshow',()=>syncVisits());
  navigator.serviceWorker?.addEventListener('message',event=>{
    if(event.data===visitStorage.syncMessage)syncVisits(true);
  });
  $('visit-form').addEventListener('submit',async e=>{
    e.preventDefault();
    if(S.busy||!visitEditor||visitEditor.queued||S.visitPreview)return;
    const moistureCheck=validateVisitMoisture();
    if(moistureCheck===false)return;
    if(visitEditor.coordinatesEdited&&!applyVisitCoordinates(false))return;
    try{validatePhotos(visitEditor.files);}
    catch(error){$('visit-status').textContent=error.message;return;}
    S.busy=true;setVisitLocked(true);
    try{
      if(await rememberVisit(true,moistureCheck)){
        void queueBackgroundSync();
        $('visit-dialog').close();
        $('field-offline-status').focus();
        syncNote='Осмотр сохранён на устройстве и ждёт отправки.';
        renderFieldDrafts();
        syncVisits();
      }else setVisitLocked(false);
    }finally{S.busy=false;context();}
  });
  async function applyRoute(){
    const run=++routeRun;
    const [name,query='']=location.hash.slice(1).split('?'),params=new URLSearchParams(query),fid=params.get('area'),period=params.get('period');
    linkedVisit=null;
    if((name==='sensor'||name==='risk')&&fieldFilter){
      const lat=params.get('lat'),lon=params.get('lon');
      const latitude=Number(lat),longitude=Number(lon);
      go(6,false);writeRoute(true);
      if(lat&&lon&&Number.isFinite(latitude)&&Number.isFinite(longitude)&&Math.abs(latitude)<=90&&Math.abs(longitude)<=180){
        const zone=(params.get('zone')||'').slice(0,80);
        const date=params.get('date');
        const zoneId=params.get('zone_id');
        const first=params.get('from');
        const suffix=/^\d{4}-\d{2}-\d{2}$/.test(date||'')?' Дата расчёта '+date+'.':'';
        const objective=name==='risk'?'Осмотреть микрозону'+(zone?' «'+zone+'»':'')+' по сигналу узла.'+suffix+' Записать фактические признаки на листьях.':
          'Проверить место для установки датчика. Оценить поверхность, доступ, связь и питание.';
        const selection=name==='risk'&&zoneId&&suffix?{date,zone_id:zoneId}:null;
        const today=localDay(new Date());
        const planned=selection&&/^\d{4}-\d{2}-\d{2}$/.test(first||'')&&first>today?first:today;
        openManualTask(fieldFilter,{latitude,longitude},objective,planned,selection);
      }
      return;
    }
    const openSeason=name==='map'&&params.get('card')==='season'&&S.data.items.some(v=>v.id===fid);
    if(!openSeason&&$('field-context-dialog').open)$('field-context-dialog').close();
    if(name==='map'&&S.data.farm_fields?.length&&!openSeason&&(params.get('layer')==='fields'||(!fid&&!params.has('layer')))){
      mapField=S.data.farm_fields.find(field=>field.id===params.get('field'))||null;
      S.explorer.setLayer('fields');
      go(1,false);
      requestAnimationFrame(()=>{if(run===routeRun&&mapField)focusMap();});
      writeRoute(true);
      return;
    }
    if(!name||name==='today'){
      go(6,false);writeRoute(true);
      const kind=params.get('import');
      if(!inspectionsOnly&&params.get('field')==='A20-862'&&['records','sensor'].includes(kind)){
        S.today.openField20Import(kind,params.get('date'));
      }else if(!inspectionsOnly&&kind==='records'){
        window.AgroShell.active('data');
        $('open-records').click();
      }
      return;
    }
    saveDraft();
    if(S.data.items.some(v=>v.id===fid)||(name==='history'&&manualArea(fid)))S.fid=fid;
    if(openSeason)openFieldDialog(fid);
    if(S.data.periods.some(v=>v.id===period))$('period').value=period;
    S.metric=['ndvi','ndmi'].includes(params.get('metric'))?params.get('metric'):'ndmi';S.relative=null;S.selectedLocation=null;S.series=null;
    S.task=S.data.tasks.find(t=>t.id===params.get('task')&&t.payload.place.fragment===S.fid)||null;
    const openPlannedInspection=name==='history'&&S.task&&params.get('action')==='inspect';
    if(openPlannedInspection){
      const actions=document.querySelector('#place-history .history-actions');
      const returnLink=$('desk-outing-return')||el('a','Кабинет агронома',actions,'secondary');
      returnLink.id='desk-outing-return';
      returnLink.href='/workstation/desk/?fid='+encodeURIComponent(S.fid);
      returnLink.hidden=offlineCached||!navigator.onLine;
    }
    const visit=params.get('visit');
    if(name==='history'&&S.task&&S.data.visits.some(item=>item.id===visit&&item.payload.task_id===S.task.id)){
      linkedVisit={id:visit,taskId:S.task.id};
    }
    if(name==='history'&&S.task&&(inspectionsOnly||!S.task.payload.evidence||offlineCached)){
      ++detailRun;++locationRun;S.detail=null;S.locationPending=false;S.locationConfirmed=false;
      go(4,false);writeRoute(true);
      if(openPlannedInspection)await openVisit();
      return;
    }
    highlightMap();renderAreaList();journalCounts();context();const wantedTask=S.task;await loadCommon(params.get('before'),params.get('after'),false);if(run!==routeRun)return;S.task=wantedTask;
    const point=params.get('point');if(S.detail?.pair&&point){if(point==='reference'){S.locationConfirmed=true;renderLocation();}else{try{const value=JSON.parse(point);if(Array.isArray(value)&&value.length===2&&value.every(v=>Number.isFinite(v)&&v>=0&&v<=1))await chooseLocation(value);}catch{message('Место из ссылки не удалось восстановить. Выберите его заново.',true);}}}
    const layer=params.get('layer');
    S.explorer?.setLayer(name==='map'&&['base','terrain','clay','ph','sensors'].includes(layer)?layer:S.metric);
    if(run!==routeRun)return;
    const step=routes.indexOf(name);go(step>0&&(step===6||step===5||step===4||step===1||S.detail?.pair)?step:1,false);writeRoute(true);
    if(openPlannedInspection)await openVisit();
  }
  window.addEventListener('popstate',()=>{if(S.data&&!S.busy){if($('visit-dialog').open)$('visit-dialog').close();applyRoute();}});
  try{
    if(navigator.serviceWorker){
      navigator.serviceWorker.register('/scouting/offline.js',{scope:'/'}).then(()=>navigator.serviceWorker.ready).then(()=>{
        offlineReady=true;
        if(S.data)renderFieldDrafts();
        return visitStorage.list();
      }).then(drafts=>{
        if(drafts.some(draft=>draft.queued))void queueBackgroundSync();
      }).catch(()=>{
        syncNote='Не удалось подготовить страницу для повторного открытия без связи.';
        if(S.data)renderFieldDrafts();
      });
    }
    const state=api('/api/scouting/state').catch(async error=>{
      if(error.status&&error.status<500)throw error;
      const cached=await visitStorage.workspace();
      if(!cached)throw error;
      offlineCached=true;
      return cached;
    });
    const[data,publicData]=await Promise.all([state,api('/scouting/assets/public-context.json')]);S.data=data;S.public=publicData;
    renderArchiveLinks();renderArchivedInspections();
    $('snapshot-date').textContent=date(data.snapshot_at);$('area-count').textContent=String(data.items.length);
    for(const period of data.periods)for(const id of ['period','period-mobile','history-period']){const option=el('option',period.id==='recent2026'?'Июль–октябрь 2026':period.label,$(id));option.value=period.id;}
    for(const item of data.items){const option=el('option','Площадь '+item.id,$('manual-task-area'));option.value=item.id;}
    for(const item of data.farm_fields||[]){const option=el('option','Поле '+item.field+' · '+item.area_ha+' га',$('manual-task-area'));option.value=item.id;}
    $('period').value=data.default_period||'recent2026';$('history-period').value=$('period').value;
    S.today=window.ScoutingToday.create({api,getData:()=>S.data,onNotice:message,onChange:context,weather:publicData.weather,
      onOpenArea:fid=>{go(1);selectArea(fid,true);}});
    S.planner=window.ScoutingPlans.create({api,getData:()=>S.data,onChange:context,onNotice:message,onRefresh:data=>{S.data=data;},onOpenTask:task=>{
      const p=task.payload;
      if(!p.evidence){openSavedTask(task);return;}
      history.pushState(null,'','#history?'+new URLSearchParams({area:p.place.fragment,period:p.period,metric:p.metric,task:task.id,before:p.evidence.before.id,after:p.evidence.after.id}));
      applyRoute();
    }});
    renderMap();$('workspace').hidden=false;$('loading').hidden=true;renderFieldDrafts();await applyRoute();syncVisits();
  }catch(e){$('loading').textContent='Не удалось открыть рабочее пространство. '+e.message;message('Архив или журнал недоступен. Демонстрационные данные не подставлены.',true);}
})();
