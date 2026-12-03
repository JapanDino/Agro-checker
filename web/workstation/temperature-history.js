(() => {
  'use strict';
  const series = [
    {key:'observed_c', label:'Факт', color:'#254765', dash:[]},
    {key:'predicted_c', label:'Модель', color:'#12804c', dash:[9, 3]},
    {key:'previous_day_c', label:'Завтра как сегодня', color:'#ac5717', dash:[2, 4]}
  ];
  const number = new Intl.NumberFormat('ru-RU', {maximumFractionDigits:2});
  const percent = new Intl.NumberFormat('ru-RU', {maximumFractionDigits:1});
  const degrees = v => v == null ? '—' : number.format(v) + ' °C';
  const dateLabel = iso => iso.split('-').reverse().join('.');
  const offset = (iso, days) => new Date(Date.parse(iso+'T00:00:00Z') + days*86400000).toISOString().slice(0, 10);
  const openingParams = new URLSearchParams(location.hash.split('?')[1] || '');
  let openAtChart = location.hash.startsWith('#today?') && openingParams.has('from') && openingParams.has('to');

  function comparison(days) {
    let count = 0, modelSum = 0, ruleSum = 0;
    for (const d of days) {
      if (!series.every(s => Number.isFinite(d[s.key]))) continue;
      count++;
      modelSum += Math.abs(d.predicted_c - d.observed_c);
      ruleSum += Math.abs(d.previous_day_c - d.observed_c);
    }
    if (!count) return 'Сопоставимых дней: 0 из '+days.length+'.';
    const model = modelSum/count, rule = ruleSum/count, diff = rule-model;
    const numbers = 'MAE модели '+degrees(model)+' · MAE правила '+degrees(rule)+'.';
    const relative = rule > 0 ? ' ('+percent.format(Math.abs(diff)*100/rule)+' %)' : '';
    const difference = Math.abs(diff) < 1e-10 ? 'Ошибки равны.' :
      'Ошибка модели '+(diff > 0 ? 'меньше' : 'больше')+' на '+degrees(Math.abs(diff))+relative+'.';
    return numbers+' '+difference+' Сопоставимых дней: '+count+' из '+days.length+'.';
  }

  function draw(canvas, days, selected) {
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width*scale);
    canvas.height = Math.round(height*scale);
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    const left = 37, right = width-23, top = 16, bottom = height-32;
    const values = days.flatMap(d => series.map(s => d[s.key])).filter(Number.isFinite);
    if (!values.length) return;
    const low = Math.min(...values), high = Math.max(...values);
    const rough = Math.max((high-low)/4, 0.25);
    const magnitude = 10**Math.floor(Math.log10(rough));
    const step = [1, 2, 5, 10].find(v => v*magnitude >= rough)*magnitude;
    const min = Math.floor(low/step)*step, max = Math.max(min+step, Math.ceil(high/step)*step);
    const x = i => days.length === 1 ? (left+right)/2 : left+(right-left)*i/(days.length-1);
    const y = v => bottom-(bottom-top)*(v-min)/(max-min);
    ctx.font = '12px system-ui';
    ctx.fillStyle = '#44574b';
    ctx.textAlign = 'right';
    for (let tick = min; tick <= max+step*0.01; tick += step) {
      ctx.strokeStyle = '#d6ded6';
      ctx.beginPath(); ctx.moveTo(left,y(tick)); ctx.lineTo(right,y(tick)); ctx.stroke();
      ctx.fillText(number.format(tick)+'°',left-6,y(tick)+4);
    }
    ctx.textAlign = 'center';
    const ticks = Math.min(days.length, Math.max(2,Math.floor((right-left)/85)));
    for (let j=0; j<ticks; j++) {
      const i = ticks === 1 ? 0 : Math.round(j*(days.length-1)/(ticks-1));
      const dateText=dateLabel(days[i].date);
      const sameYear=days[0].date.slice(0,4)===days.at(-1).date.slice(0,4);
      ctx.fillText(sameYear ? dateText.slice(0,5) : dateText.slice(0,6)+dateText.slice(-2),x(i),height-10);
    }
    ctx.strokeStyle='#a4b1a7';
    ctx.beginPath(); ctx.moveTo(x(selected),top); ctx.lineTo(x(selected),bottom); ctx.stroke();
    for (const s of series) {
      ctx.strokeStyle=ctx.fillStyle=s.color;
      ctx.lineWidth=2.5; ctx.setLineDash(s.dash);
      ctx.beginPath();
      let connected=false;
      days.forEach((d,i) => {
        const v=d[s.key];
        if (v == null) { connected=false; return; }
        if (connected) ctx.lineTo(x(i),y(v)); else ctx.moveTo(x(i),y(v));
        connected=true;
      });
      ctx.stroke(); ctx.setLineDash([]);
      days.forEach((d,i) => {
        const v=d[s.key];
        if (v == null) return;
        const isolated=days[i-1]?.[s.key]==null && days[i+1]?.[s.key]==null;
        if (days.length<=14 || i===selected || isolated) {
          ctx.beginPath(); ctx.arc(x(i),y(v),i===selected?4:2.5,0,Math.PI*2); ctx.fill();
        }
      });
    }
    return {left, right};
  }

  class TemperatureHistory extends HTMLElement {
    async connectedCallback() {
      this.innerHTML='<h2>Минимальная температура по дням</h2><p class="th-status" role="status">Загружаем архив прогнозов…</p>';
      this.request=new AbortController();
      try {
        const response=await fetch('/api/workstation/temperature-history',{signal:this.request.signal});
        if (!response.ok) throw new Error('unavailable');
        const archive=await response.json();
        if (!this.isConnected) return;
        if (!archive.days.length) {
          this.querySelector('.th-status').textContent='В архиве пока нет дней для сравнения после обучения.';
          return;
        }
        this.days=archive.days;
        this.build(archive.source);
      } catch (error) {
        if (error.name!=='AbortError' && this.isConnected)
          this.querySelector('.th-status').textContent='Не удалось загрузить график. Обновите «Сегодня».';
      }
    }
    disconnectedCallback() {
      this.request?.abort();
      this.observer?.disconnect();
    }
    build(source) {
      const first=this.days[0].date, last=this.days.at(-1).date;
      this.querySelector('.th-status').textContent=(source==='demo'?'Демонстрационная неделя':'Суточная выгрузка АгроМон')+
        ' · даты, на которые дан прогноз: '+dateLabel(first)+' — '+dateLabel(last)+'.';
      this.insertAdjacentHTML('beforeend',
        '<form class="th-controls"><label>С <input type="date" name="from" required></label>'+
        '<label>По <input type="date" name="to" required></label>'+
        '<button class="btn btn-sm btn-primary" type="submit">Показать период</button>'+
        '<button class="btn btn-sm btn-secondary" type="button">Весь архив</button></form>'+
        '<p class="th-metrics" aria-live="polite"></p>'+
        '<ul class="th-legend">'+series.map(s=>'<li class="th-'+s.key+'">'+s.label+'</li>').join('')+'</ul>'+
        '<canvas tabindex="0" role="img" aria-label="Температура воздуха по датам, °C. Стрелки влево и вправо выбирают день."></canvas>'+
        '<p class="th-reading" aria-live="polite"></p><details><summary>Значения по дням</summary>'+
        '<div class="th-table"><table><thead><tr><th scope="col">Прогноз на</th>'+
        series.map(s=>'<th scope="col">'+s.label+', °C</th>').join('')+
        '</tr></thead><tbody></tbody></table></div></details>');
      const form=this.querySelector('form'), from=form.elements.from, to=form.elements.to;
      for (const input of [from,to]) { input.min=first; input.max=last; }
      const params=new URLSearchParams(location.hash.split('?')[1] || '');
      const start=params.get('from'), end=params.get('to');
      if (start>=first && end<=last && start<=end && this.days.some(d=>d.date===start) && this.days.some(d=>d.date===end)) {
        from.value=start; to.value=end;
      } else {
        const anchor=this.dataset.target;
        to.value=anchor>last ? last : anchor<first ? first : anchor;
        from.value=offset(to.value,-6)<first ? first : offset(to.value,-6);
        if (from.value===first) to.value=offset(first,6)>last ? last : offset(first,6);
      }
      form.oninput=()=>to.setCustomValidity('');
      form.onsubmit=event=>{
        event.preventDefault();
        if (from.value>to.value) {
          to.setCustomValidity('Конец периода должен быть не раньше начала.'); to.reportValidity(); return;
        }
        this.show(from.value,to.value,true);
      };
      form.querySelector('[type="button"]').onclick=()=>{
        from.value=first; to.value=last; to.setCustomValidity(''); this.show(first,last,true);
      };
      this.canvas=this.querySelector('canvas');
      const pick=event=>{
        if (!this.plot) return;
        const px=event.clientX-this.canvas.getBoundingClientRect().left;
        this.select(Math.round((px-this.plot.left)/(this.plot.right-this.plot.left)*(this.period.length-1)));
      };
      this.canvas.onpointerdown=pick;
      this.canvas.onpointermove=event=>{if(event.pointerType==='mouse')pick(event);};
      this.canvas.onkeydown=event=>{
        if (event.key==='ArrowLeft' || event.key==='ArrowRight') {
          event.preventDefault(); this.select(this.selected+(event.key==='ArrowRight'?1:-1));
        }
      };
      this.querySelector('details').ontoggle=()=>this.table();
      this.show(from.value,to.value,false);
      this.observer=new ResizeObserver(()=>this.redraw());
      this.observer.observe(this.canvas);
      if (openAtChart) {
        openAtChart=false;
        this.scrollIntoView({block:'start'});
      }
    }
    show(from,to,remember) {
      this.period=this.days.filter(d=>d.date>=from && d.date<=to);
      if (remember) {
        const params=new URLSearchParams(location.hash.split('?')[1] || '');
        params.set('from',from); params.set('to',to);
        history.replaceState(null,'','#today?'+params);
      }
      this.querySelector('.th-metrics').textContent=comparison(this.period);
      const anchor=this.period.findIndex(d=>d.date===this.dataset.target);
      this.selected=-1;
      this.select(anchor>=0?anchor:this.period.length-1);
      this.table();
    }
    select(index) {
      index=Math.max(0,Math.min(index,this.period.length-1));
      if (index===this.selected) return;
      this.selected=index;
      const day=this.period[index];
      this.querySelector('.th-reading').textContent=dateLabel(day.date)+' · '+
        series.map(s=>s.label+': '+degrees(day[s.key])).join(' · ');
      this.redraw();
    }
    redraw() { this.plot=draw(this.canvas,this.period,this.selected); }
    table() {
      if (!this.querySelector('details').open) return;
      const body=this.querySelector('tbody'); body.replaceChildren();
      for (const day of this.period) {
        const row=body.insertRow();
        row.insertCell().textContent=dateLabel(day.date);
        for (const s of series) row.insertCell().textContent=day[s.key]==null?'—':number.format(day[s.key]);
      }
    }
  }
  customElements.define('temperature-history',TemperatureHistory);
})();
