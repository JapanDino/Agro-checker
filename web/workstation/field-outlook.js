(() => {
  'use strict';
  const api='/api/workstation/field-outlook';
  const fixedExample='2026-03-04';
  const demo=document.getElementById('outlook-example');
  const number=new Intl.NumberFormat('ru-RU',{maximumFractionDigits:2});
  const formatDate=iso=>iso.split('-').reverse().join('.');
  const temp=value=>number.format(value)+' °C';
  const hour=value=>String(value).padStart(2,'0')+':00';
  const moscow=new Intl.DateTimeFormat('ru-RU',{dateStyle:'short',timeStyle:'short',timeZone:'Europe/Moscow'});
  const dateValue=value=>/^\d{4}-\d{2}-\d{2}$/.test(value||'');
  const percent=v=>v<0.1?'менее 0,1 %':v>99.9?'более 99,9 %':number.format(v)+' %';
  const score=new Intl.NumberFormat('ru-RU',{minimumFractionDigits:3,maximumFractionDigits:3});
  let scrollToPlan=new URLSearchParams(location.hash.split('?')[1]||'').has('outlook');

  function calendar(plan,days) {
    const stamp=date=>date.toISOString().replace(/[-:]/g,'').replace(/\.\d{3}/,'');
    const lines=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//AgroPulse//Field outlook//RU','CALSCALE:GREGORIAN'];
    for(const d of days) {
      const utc=h=>stamp(new Date(d.target+'T'+hour(h)+':00+03:00'));
      lines.push('BEGIN:VEVENT','UID:outlook-'+plan.run+'-'+d.target+'@agropulse.local',
        'DTSTAMP:'+stamp(new Date()),'DTSTART:'+utc(d.visit.start_hour),'DTEND:'+utc(d.visit.end_hour),
        'SUMMARY:Объезд полей (погодное окно)','END:VEVENT');
    }
    lines.push('END:VCALENDAR','');
    const url=URL.createObjectURL(new Blob([lines.join('\r\n')],{type:'text/calendar;charset=utf-8'}));
    const a=document.createElement('a'); a.href=url; a.download='agropulse-'+plan.run+'.ics'; a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }

  class FieldOutlook extends HTMLElement {
    connectedCallback(){
      this.innerHTML='<h2>План полевых проверок на двое суток</h2>'+
        '<div class="fo-controls"><button class="btn btn-sm btn-primary fo-live" type="button" disabled>Обновить из интернета</button>'+
        '<form><label>Дата архивного выпуска <input required type="date" name="issue"></label>'+
        '<button type="submit" class="btn btn-sm btn-secondary">Показать архив</button></form></div>'+
        '<p class="fo-status" role="status"></p><div class="fo-output"></div>';
      this.form=this.querySelector('form'); this.live=this.querySelector('.fo-live');
      this.output=this.querySelector('.fo-output'); this.status=this.querySelector('.fo-status');
      const requested=new URLSearchParams(location.hash.split('?')[1]||'').get('outlook');
      this.form.elements.issue.value=dateValue(requested)?requested:fixedExample;
      this.form.onsubmit=e=>{e.preventDefault(); this.load(this.form.elements.issue.value);};
      this.live.onclick=()=>this.load('live',Boolean(this.token));
      if(demo){
        const data=JSON.parse(demo.textContent);
        this.querySelector('.fo-controls').hidden=true;
        this.show(data);
      }else{
        this.load(dateValue(requested)?requested:'live');
      }
    }
    disconnectedCallback(){this.request?.abort();}
    async load(issue,refresh=false){
      this.request?.abort();
      const request=new AbortController(); this.request=request;
      this.live.disabled=true;
      this.status.textContent=refresh?'Получаем выпуск ECMWF для сектора хозяйства…':'Загружаем план…';
      try {
        const options={signal:request.signal};
        if(refresh)Object.assign(options,{method:'POST',headers:{'Content-Type':'application/json','X-Field-Token':this.token},body:'{}'});
        const url=refresh?api+'/refresh':issue==='live'?api:api+'?issue='+encodeURIComponent(issue);
        const response=await fetch(url,options), data=await response.json();
        if(!this.isConnected || request!==this.request)return;
        if(!response.ok)throw new Error(data.error||'Не удалось получить план.');
        if(data.token)this.token=data.token;
        this.form.elements.issue.min=data.archive_first||''; this.form.elements.issue.max=data.archive_last||'';
        if(issue!=='live')this.form.elements.issue.value=issue;
        if(!this.form.elements.issue.checkValidity())this.form.elements.issue.value=data.archive_first;
        const params=new URLSearchParams(location.hash.split('?')[1]||'');
        if(refresh || issue!=='live'){
          params.set('outlook',issue);
          history.replaceState(null,'','#today?'+params);
        }
        this.show(data);
        if(scrollToPlan){scrollToPlan=false; this.scrollIntoView({block:'start'});}
      } catch(error){
        if(error.name==='AbortError' || !this.isConnected || request!==this.request)return;
        this.output.replaceChildren();
        this.status.textContent=error.message||'Ошибка загрузки. Попробуйте открыть архив.';
        if(!this.token && issue!=='live'){
          // Obtain a refresh token even when a shared archive date is unavailable.
          const base=await fetch(api,{signal:request.signal}).then(r=>r.ok?r.json():null).catch(()=>null);
          if(base && this.request===request)this.token=base.token;
        }
      } finally {
        if(this.request===request){
          this.live.disabled=false;
          this.live.textContent=this.token?'Обновить из интернета':'Повторить загрузку';
        }
      }
    }
    show(data){
      const plan=data.plan, archived=data.mode==='archive', stale=data.mode==='stale';
      const state={archive:plan?.received_at?'Ранее сохранённый выпуск':'Расчёт по архивному выпуску',current:'Актуальный выпуск',stale:'Сохранённый устаревший выпуск',empty:'Свежий выпуск ещё не сохранён'};
      this.status.textContent=[data.warning,state[data.mode]+(plan?' · '+formatDate(plan.run)+' 03:00 МСК':'')+
        (plan?.received_at?' · получен '+moscow.format(new Date(plan.received_at))+' МСК':'')+
        (stale?' · ожидается '+formatDate(data.expected_run):'')].filter(Boolean).join(' ');
      this.output.replaceChildren();
      if(!plan){
        const p=document.createElement('p');p.textContent='Для показа без сети откройте архивный выпуск.';this.output.append(p);
      } else {
        this.output.innerHTML='<div class="fo-settings"><label class="fo-threshold">Температура ниже <input aria-label="Порог температуры в градусах Цельсия" type="number" step="0.5" min="-15" max="15" required> °C</label>'+
          '<label class="fo-threshold">Назначить проверку при вероятности от <select aria-label="Порог вероятности для проверки"><option value="20">20 %</option><option value="50" selected>50 %</option><option value="80">80 %</option></select></label></div>'+
          '<div class="fo-days"></div><button class="btn btn-sm btn-secondary fo-export" type="button">Скачать '+(archived?'архивный ':'')+'план объезда (.ics)</button>';
        const field=this.output.querySelector('input');
        let threshold=0;
        try{const v=Number(localStorage.getItem('agropulse-field-outlook-threshold')); if(Number.isFinite(v)&&v>=-15&&v<=15)threshold=v;}catch{}
        field.value=threshold;
        const cutoff=this.output.querySelector('select');
        try{const saved=localStorage.getItem('agropulse-field-outlook-cutoff');if(['20','50','80'].includes(saved))cutoff.value=saved;}catch{}
        const days=this.output.querySelector('.fo-days');
        const plannedStart=d=>Date.parse(d.target+'T'+hour(d.visit.start_hour)+':00+03:00');
        const upcoming=d=>archived || plannedStart(d)>Date.now();
        const renderDays=()=>{
          const valid=field.checkValidity(), limit=field.valueAsNumber;
          days.replaceChildren();
          for(const d of plan.days){
            const card=document.createElement('article'), v=d.visit, risk=data.risk_quality[d.lead];
            const probability=d.risk_percent?.[limit];
            const shouldCheck=valid && probability!=null && probability>=Number(cutoff.value);
            const action=!valid?'Укажите порог от −15 до +15 °C с шагом 0,5.':shouldCheck?
              'Запланируйте проверку термометра.':'Плановый контроль по расписанию.';
            const started=!archived && !stale && Date.parse(d.target+'T00:00:00+03:00')<=Date.now();
            card.innerHTML='<h3>'+formatDate(d.target)+'</h3>'+(started?'<p class="hint">Целевые сутки уже начались.</p>':'')+'<p class="fo-min">'+temp(d.minimum_c)+'</p>'+
              '<p>Минимум воздуха '+(d.method==='raw'?'ECMWF':'с поправкой')+' · диапазон '+number.format(d.low_c)+'…'+temp(d.high_c)+'</p>'+
              (probability!=null&&valid?'<p class="fo-risk">Вероятность ниже '+temp(limit)+' <strong>'+percent(probability)+'</strong></p>':'')+
              '<p class="fo-band"></p><p class="fo-visit"><strong>Объезд '+hour(v.start_hour)+'–'+hour(v.end_hour)+' МСК</strong><br>'+
              (upcoming(d)?'':'Начало окна уже прошло. ')+
              'За 3 часа '+number.format(v.rain_mm)+' мм осадков, ветер до '+number.format(v.max_wind_ms)+' м/с.</p>'+
              (d.method!=='raw'?'<p class="hint">Исходный минимум ECMWF '+temp(d.raw_c)+'</p>':'')+
              (d.observed_c!=null?'<p class="hint">Суточный факт АгроМон '+temp(d.observed_c)+'</p>':'');
            card.querySelector('.fo-band').textContent=stale?'Срок этого плана истёк.':action;
            if(!stale && shouldCheck)card.classList.add('fo-cold');
            if(valid && risk.scores[String(limit)]){
              const s=risk.scores[String(limit)], total=risk.decisions[String(limit)].events;
              const [hit,falseAlarm]=risk.decisions[String(limit)][cutoff.value];
              const denominator=total+hit+falseAlarm;
              const details=document.createElement('details'), title=document.createElement('summary'), text=document.createElement('p');
              title.textContent='Проверка порога '+temp(limit);
              text.textContent='За '+risk.days+' дней правило назначило бы '+(hit+falseAlarm)+' проверок. Похолоданий замечено '+hit+' из '+total+', пропущено '+(total-hit)+', ложных сигналов '+falseAlarm+'. '+(denominator?'F1 сигнала '+score.format(2*hit/denominator)+'. ':'')+'Brier score вероятности '+score.format(s[risk.method])+', у ответа «да/нет» по ECMWF '+score.format(s.point)+'. Меньшее значение Brier лучше.';
              details.append(title,text);card.append(details);
            }
            days.append(card);
          }
        };
        field.oninput=()=>{if(field.checkValidity()){try{localStorage.setItem('agropulse-field-outlook-threshold',field.value);}catch{}}renderDays();};
        cutoff.onchange=()=>{try{localStorage.setItem('agropulse-field-outlook-cutoff',cutoff.value);}catch{}renderDays();};
        renderDays();
        const exp=this.output.querySelector('.fo-export');
        exp.hidden=stale || !plan.days.some(upcoming);
        exp.onclick=()=>{const remaining=plan.days.filter(upcoming);if(remaining.length)calendar(plan,remaining);else exp.hidden=true;};
      }
      const detail=document.createElement('details');
      detail.innerHTML='<summary>Как выбран план и какова точность</summary><p>Минимум воздуха на высоте 2 м берётся из ECMWF для сектора хозяйства. Логистическая регрессия обучена на выгрузке АгроМон и оценивает вероятность снижения температуры ниже вашего порога. Диапазон построен по историческим ошибкам. До 15:00 МСК используется вчерашний выпуск, с 15:00 — сегодняшний.</p><p>Объезд занимает три часа с наименьшей прогнозной суммой осадков. При равенстве выбирается окно со слабейшим ветром. Проходимость дороги агроном проверяет на месте.</p>';
      for(const h of ['1','2']){
        const q=data.quality[h], r=data.risk_quality[h], v=data.visit_check[h], p=document.createElement('p');
        p.textContent=h+'-е сутки · '+q.days+' дней проверки. Средняя абсолютная ошибка '+temp(q.served.mae_c)+
          ', у правила по последнему завершившемуся дню '+temp(q.persistence.mae_c)+
          '. В диапазон попало '+number.format(q.interval_coverage*100)+' % минимумов АгроМон. Средний Brier score для 0, +3 и +5 °C — '+score.format(r.average[r.method])+', у ответа «да/нет» — '+score.format(r.average.point)+
          '. В сетке ERA5 осадки от 1 мм совпали с '+v.scheduled.at_least_1mm+' из '+v.days+' выбранных окон, при объезде всегда с 08:00 — с '+v.fixed_08.at_least_1mm+'.';
        detail.append(p);
      }
      const source=document.createElement('a');source.href='https://open-meteo.com/en/docs/single-runs-api';
      source.textContent='Данные ECMWF через Open-Meteo';detail.append(source);
      this.output.append(detail);
      if(!demo){
        const audit=document.createElement('details'), title=document.createElement('summary');
        title.textContent='Проверка прогнозов, сохранённых на этом компьютере';audit.append(title);
        for(const h of ['1','2']){
          const a=data.recorded_quality[h], p=document.createElement('p');
          p.textContent=h+'-е сутки · проверено по новым минимумам АгроМон '+a.evaluated+
            (a.evaluated?' · MAE '+temp(a.mae_c)+' · Brier для 0 °C '+score.format(a.brier_zero):'')+
            '. Ждут завершённого дня и выгрузки '+a.pending+'. Сохранены после начала целевых суток '+a.late+'.';
          audit.append(p);
        }
        this.output.append(audit);
      }
    }
  }
  customElements.define('field-outlook',FieldOutlook);
})();
