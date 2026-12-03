'use strict';
function scoutingBasemap(map,bundle){
  map.createPane('baseImages');map.getPane('baseImages').style.zIndex='200';map.createPane('thematicImages');map.getPane('thematicImages').style.zIndex='300';
  map.createPane('wideImages');map.getPane('wideImages').style.zIndex='190';
  if(bundle.wide_basemap)L.imageOverlay('/scouting/assets/wide-basemap.jpg',bundle.wide_basemap.bounds,{pane:'wideImages'}).addTo(map);
  L.imageOverlay('/scouting/assets/basemap.jpg',bundle.basemap.bounds,{pane:'baseImages',attribution:'Esri, Vantor, Earthstar Geographics, GIS User Community. Дата мозаики неизвестна.'}).addTo(map);
}

function showWetLeafHours(chart,days){
  chart.replaceChildren();
  chart.hidden=!days?.some(day=>day.observed_hours>0);
  if(chart.hidden)return;
  const heading=document.createElement('h4');
  heading.textContent='Часы влажного листа';
  const axis=document.createElement('p');
  axis.className='field-map-axis';
  axis.textContent='Данные узла · шкала 0–24 ч';
  const bars=document.createElement('div');
  bars.className='field-map-bars';
  bars.setAttribute('role','group');
  bars.setAttribute('aria-label','Выбрать сутки наблюдения');
  const output=document.createElement('p');
  output.className='field-map-chart-value';
  output.setAttribute('aria-live','polite');
  chart.append(heading,axis,bars,output);
  const formatDay=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',timeZone:'UTC'});
  const formatNumber=new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1});
  const labels=days.map(day=>{
    const date=formatDay.format(new Date(day.date+'T12:00:00Z'));
    if(!day.observed_hours)return date+' · нет измерений';
    const temp=day.wet_temperature_c;
    const warmth=Number.isFinite(temp)?' · '+(temp>0?'+':'')+formatNumber.format(temp)+' °C в среднем за влажные часы':'';
    return date+' · влажный лист '+day.wet_hours+' ч'+warmth+' · измерено '+day.observed_hours+' из 24 ч';
  });
  function select(index){
    Array.from(bars.children).forEach((button,i)=>{
      button.setAttribute('aria-pressed',String(i===index));
      button.tabIndex=i===index?0:-1;
    });
    output.textContent=labels[index];
  }
  let peak=-1;
  days.forEach((day,index)=>{
    const button=document.createElement('button');
    button.type='button';
    button.title=labels[index];
    button.setAttribute('aria-label',labels[index]);
    button.classList.toggle('no-readings',!day.observed_hours);
    const track=document.createElement('span');
    track.className='field-hour-track';
    const fill=document.createElement('i');
    fill.style.height=((day.wet_hours||0)/24*100)+'%';
    track.append(fill);
    const tick=document.createElement('span');
    tick.textContent=day.date.slice(-2);
    button.append(track,tick);
    button.addEventListener('click',()=>select(index));
    button.addEventListener('keydown',event=>{
      if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
      event.preventDefault();
      const next=event.key==='Home'?0:event.key==='End'?days.length-1:
        (index+(event.key==='ArrowRight'?1:-1)+days.length)%days.length;
      select(next);bars.children[next].focus();
    });
    bars.append(button);
    if(day.observed_hours&&(peak<0||day.wet_hours>=days[peak].wet_hours))peak=index;
  });
  select(peak);
}

function expandedFieldMap(container,map,outline,candidates,title){
  const dialog=document.createElement('dialog');
  dialog.className='field-map-dialog';
  dialog.setAttribute('aria-label',title);
  dialog.innerHTML='<header class="field-map-bar"><div><span>Карта осмотра</span><h2></h2></div><button type="button" data-close aria-label="Закрыть карту">Закрыть <b aria-hidden="true">×</b></button></header>'+
    '<div class="field-map-layout"><div class="field-map-stage"></div><section class="field-map-readout" aria-live="polite" aria-label="Выбранная точка">'+
    '<span class="field-map-label">Выбранная точка</span><h3></h3><p class="field-map-coordinates"></p><p class="field-map-window"></p>'+
    '<div class="field-map-actions"><button type="button" data-start-point hidden></button><button type="button" data-point-card>К карточке точки <span aria-hidden="true">→</span></button></div>'+
    '<div class="field-map-chart" hidden></div><ul></ul></section></div>';
  dialog.querySelector('h2').textContent=title;
  const route=container.closest('.morning')?.querySelector('.morning-route');
  const readout=dialog.querySelector('.field-map-readout');
  const action=L.control({position:'topright'});
  const opener=document.createElement('button');
  opener.type='button';
  opener.className='field-map-expand';
  opener.setAttribute('aria-label','Развернуть карту');
  opener.setAttribute('aria-haspopup','dialog');
  opener.innerHTML='<span aria-hidden="true">⛶</span> Развернуть';
  action.onAdd=()=>opener;
  action.addTo(map);
  L.DomEvent.disableClickPropagation(opener);
  let place=null,camera=null,goToPoint=false,startPoint=false,plottedPoint=null;
  function resize(expanded){
    map.invalidateSize({pan:false,animate:false});
    if(expanded)map.fitBounds(outline.getBounds(),{padding:[44,44],maxZoom:17,animate:false});
    else if(camera)map.setView(camera.center,camera.zoom,{animate:false});
  }
  opener.addEventListener('click',()=>{
    if(dialog.open)return;
    camera={center:map.getCenter(),zoom:map.getZoom()};
    place=document.createComment('field map');
    container.before(place);
    document.body.append(dialog);
    dialog.querySelector('.field-map-stage').append(container);
    dialog.showModal();
    resize(true);
  });
  dialog.querySelector('[data-close]').addEventListener('click',()=>dialog.close());
  dialog.querySelector('[data-point-card]').addEventListener('click',()=>{goToPoint=true;dialog.close();});
  dialog.querySelector('[data-start-point]').addEventListener('click',()=>{startPoint=true;dialog.close();});
  function restore(){
    if(!place)return;
    place.replaceWith(container);
    place=null;
    dialog.remove();
    if(container.isConnected){
      resize(false);
      const destination=goToPoint&&route ? route.querySelector('[data-morning="start"],select,button') : opener;
      (destination||opener).focus({preventScroll:!goToPoint});
      if(startPoint)route?.querySelector('[data-morning="start"]:not(:disabled)')?.click();
    }
    goToPoint=false;startPoint=false;
  }
  dialog.addEventListener('close',restore);
  const dateLabel=iso=>new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',timeZone:'UTC'}).format(new Date(iso+'T12:00:00Z'));
  return {
    update(id){
      const point=candidates.find(site=>site.id===id);
      readout.hidden=!point;
      if(!point)return;
      if(plottedPoint!==id){
        showWetLeafHours(readout.querySelector('.field-map-chart'),point.leaf_wet_days);
        plottedPoint=id;
      }
      const start=route?.querySelector('[data-morning="start"]:not(:disabled)');
      const startButton=readout.querySelector('[data-start-point]');
      startButton.hidden=!start;
      startButton.textContent=start?.textContent.trim()||'';
      readout.querySelector('h3').textContent=point.name;
      readout.querySelector('.field-map-coordinates').textContent=point.latitude.toFixed(5)+'° с. ш. · '+point.longitude.toFixed(5)+'° в. д.';
      const windowText=readout.querySelector('.field-map-window');
      windowText.hidden=!point.inspect_by;
      if(point.inspect_by)windowText.textContent='Срок осмотра '+(point.inspect_from?'с '+dateLabel(point.inspect_from)+' ':'')+'по '+dateLabel(point.inspect_by);
      const reasons=point.reasons?.length ? point.reasons : point.missing?.length ? point.missing : ['Ориентир для самостоятельного осмотра.'];
      readout.querySelector('ul').replaceChildren(...reasons.map(value=>{
        const item=document.createElement('li');item.textContent=value;return item;
      }));
    },
    remove(){if(dialog.open)dialog.close();restore();dialog.remove();}
  };
}

window.ScoutingMap={sensorMap({container,bundle,fid,boundary,candidates,onSelect,presentation=false,mapTitle='Карта поля'}){
  const map=L.map(container,{minZoom:10,maxZoom:18,scrollWheelZoom:false});
  map.attributionControl.setPrefix(false);
  scoutingBasemap(map,bundle);
  const outline=L.geoJSON(boundary||bundle.geometry,{
    filter:feature=>feature.properties.id===fid,
    style:presentation ? {color:'#ffdb80',weight:3,fillColor:'#c1ee79',fillOpacity:.12} : {color:'#ffe18a',weight:3,fillOpacity:.12}
  });
  map.fitBounds(outline.getBounds(),{padding:[30,30],maxZoom:16});
  if(presentation&&boundary){
    const geom=boundary.geometry;
    const rings=geom.type==='Polygon'?geom.coordinates:geom.type==='MultiPolygon'?geom.coordinates.flat():[];
    if(rings.length)L.geoJSON({type:'Polygon',coordinates:[
      [[-179,-85],[179,-85],[179,85],[-179,85],[-179,-85]],...rings
    ]},{interactive:false,style:{stroke:false,fillColor:'#122821',fillRule:'evenodd',fillOpacity:.44}}).addTo(map);
    L.control.scale({imperial:false,position:'bottomleft',maxWidth:96}).addTo(map);
  }
  outline.addTo(map);
  const markers=new Map();
  for(const site of candidates){
    const marker=L.circleMarker([site.latitude,site.longitude],{radius:9,color:'#fff',weight:2,dashArray:site.mapDash,
      fillColor:site.mapColor||'#145c3d',fillOpacity:1}).addTo(map);
    const label=document.createElement('span');
    label.textContent=site.mapLabel||site.rank+' · '+site.inspectionLabel;
    marker.bindTooltip(label,{permanent:true,interactive:true,direction:'top',className:'sensor-marker-label'});
    marker.on('click',()=>onSelect(site.id));
    const control=marker.getElement();
    if(control){
      control.setAttribute('role','button');
      control.setAttribute('tabindex','0');
      control.setAttribute('aria-label',label.textContent);
      control.addEventListener('keydown',event=>{
        if(event.key==='Enter'||event.key===' '){
          event.preventDefault();
          event.stopPropagation();
          onSelect(site.id);
        }
      });
    }
    markers.set(site.id,marker);
  }
  const siteColors=new Map(candidates.map(site=>[site.id,site.mapColor]));
  const full=presentation ? expandedFieldMap(container,map,outline,candidates,mapTitle) : null;
  return {
    highlight(id){
      for(const [key,marker] of markers){
        const current=key===id;
        if(presentation){
          marker.setRadius(current?10:7);
          marker.setStyle({fillColor:current?'#e8a431':'#236e55',color:'#fff8df',weight:current?3:2});
          marker.getTooltip()?.getElement()?.classList.toggle('field-map-current',current);
        }else marker.setStyle({fillColor:siteColors.get(key)||(current?'#9c581d':'#145c3d'),
          radius:current?11:9,weight:current?3:2});
        marker.getElement()?.setAttribute('aria-pressed',String(key===id));
      }
      full?.update(id);
    },
    remove(){full?.remove();map.remove();}
  };
},create({bundle,farmFields,onSelect,onField,onSite,onLayer}){
  const map=L.map('geo-map',{center:L.latLngBounds(bundle.basemap.bounds).getCenter(),zoom:10,
    zoomControl:false,attributionControl:true,minZoom:10,maxZoom:18,zoomSnap:.25});
  map.attributionControl.setPrefix(false);
  scoutingBasemap(map,bundle);
  L.control.scale({imperial:false,position:'topright',maxWidth:110}).addTo(map);
  const shapes=new Map(),sites=L.layerGroup().addTo(map);let selected='R11',period='recent2026',layer='ndmi',raster=null,pin=null,focused=false,comparison={rows:[]},initialized=false,viewportWidth=window.innerWidth;
  const geo=L.geoJSON(bundle.geometry,{style:()=>({color:'#fff',weight:1.2,fillOpacity:.08}),onEachFeature(feature,node){
    const id=feature.properties.id;shapes.set(id,node);node.bindTooltip(id,{permanent:true,direction:'center',className:'area-label',interactive:false});
    node.on('click',()=>onSelect(id));node.on('mouseover',()=>{if(id!==selected)node.setStyle({weight:2,color:'#f2f2df'});});node.on('mouseout',paint);
  }}).addTo(map);
  const fieldShapes=new Map();
  let selectedField=null;
  const farmGeo=L.geoJSON(farmFields.map(field=>field.boundary),{smoothFactor:0,onEachFeature(feature,node){
    const id=feature.properties.id;
    const field=farmFields.find(item=>item.id===id);
    fieldShapes.set(id,node);
    const label=document.createElement('span');
    label.textContent='Поле № '+field.field;
    node.bindTooltip(label,{permanent:true,direction:'center',className:'area-label'});
    node.on('click',()=>onField(id));
  }});
  function padding(){
    const mobile=matchMedia('(max-width:1000px)').matches;
    const dock=document.querySelector('.map-control-dock'),card=document.querySelector('.selection-card:not([hidden])');
    const top=(dock?.getBoundingClientRect().height||160)+32;
    const listOpen=document.body.classList.contains('map-list-open');
    const covered=card?Math.max(0,document.getElementById('geo-map').getBoundingClientRect().bottom-card.getBoundingClientRect().top):156;
    const a=mobile?[20,top]:[listOpen?290:24,top],b=mobile?[20,covered+18]:[(card?.getBoundingClientRect().width||0)+44,108];
    const size=map.getSize(),budgets=[Math.max(0,size.x-120),Math.max(0,size.y-140)];
    for(let axis=0;axis<2;axis++){const total=a[axis]+b[axis];if(total>budgets[axis]&&total>0){const scale=budgets[axis]/total;a[axis]*=scale;b[axis]*=scale;}}
    return {paddingTopLeft:a,paddingBottomRight:b};
  }
  function fitAll(){document.body.classList.remove('map-focused');focused=false;map.invalidateSize({pan:false});if(map.getSize().x<1||map.getSize().y<1)return;initialized=true;map.fitBounds((layer==='fields'?farmGeo:geo).getBounds(),{...padding(),animate:false});}
  function focus(id){
    const node=(layer==='fields'?fieldShapes:shapes).get(id);
    if(!node)return;
    document.body.classList.add('map-focused');focused=true;map.invalidateSize({pan:false});
    map.fitBounds(node.getBounds(),{...padding(),maxZoom:16,animate:false});
  }
  function paintFields(){
    for(const [id,node] of fieldShapes){
      const active=id===selectedField;
      node.setStyle({color:active?'#ffe18a':'#e7f2d7',weight:active?3:1.3,fillColor:active?'#ffe18a':'#a6ce91',fillOpacity:active?.27:.16});
      const tooltip=node.getTooltip().getElement();
      if(tooltip){
        tooltip.classList.toggle('active',active);
        tooltip.style.opacity=active||map.getZoom()>=13?'1':'0';
      }
    }
    fieldShapes.get(selectedField)?.bringToFront();
  }
  function paint(){
    if(layer==='fields'){paintFields();return;}
    for(const[id,node]of shapes){
      const p=comparison.rows.find(r=>r.id===id),value=p?.[layer]?.base;
      let fill='#e8eee2',opacity=.05;
      if(['ndvi','ndmi'].includes(layer)){
        fill=typeof value!=='number'?'#8a9390':value<-.05?'#c58d69':value>.05?'#8cbb8a':'#c7c8a5';opacity=typeof value==='number'?.38:.18;
      }
      node.setStyle({color:id===selected?'#f5e6a4':'#e8eee1',weight:id===selected?3:1.1,fillColor:fill,fillOpacity:opacity});
      const tooltip=node.getTooltip();if(tooltip?.getElement()){
        tooltip.getElement().classList.toggle('active',id===selected);
        tooltip.getElement().style.opacity=id===selected||map.getZoom()>=12.5||node.feature.properties.traced_area_ha>180?'1':'0';
      }
    }
    shapes.get(selected)?.bringToFront();
  }
  function drawSites(){sites.clearLayers();if(layer!=='sensors')return;
    for(const site of bundle.features[selected]?.candidate_sites||[]){
      const text=site.kind==='low'?'Нижняя часть DSM':'Верхняя часть DSM';
      L.circleMarker([site.latitude,site.longitude],{radius:8,color:'#fff',weight:2,fillColor:site.kind==='low'?'#eac17e':'#b9d9b4',fillOpacity:1}).addTo(sites)
        .bindTooltip(text,{permanent:true,direction:'top',className:'site-label'}).on('click',()=>onSite(site));
    }
  }
  function setLayer(value){
    const changed=(layer==='fields')!==(value==='fields');
    layer=value;if(raster){map.removeLayer(raster);raster=null;}
    if(changed){
      if(layer==='fields'){geo.remove();farmGeo.addTo(map);}
      else{farmGeo.remove();geo.addTo(map);}
    }
    if(bundle.layers[layer]){const spec=bundle.layers[layer];raster=L.imageOverlay('/scouting/assets/'+layer+'.png',spec.bounds,{pane:'thematicImages',opacity:.8}).addTo(map);}
    paint();drawSites();
    const note=document.getElementById('layer-note');note.replaceChildren();
    const descriptions={
      fields:'Участки карты АгроМон за 2025 год. Привязка контуров приблизительная. Дата съёмки подложки неизвестна.',
      ndmi:'ΔNDMI по всей архивной обводке: <−0,05 / ±0,05 / >+0,05. Серый — нет пригодной пары снимков.',
      ndvi:'ΔNDVI по всей архивной обводке: <−0,05 / ±0,05 / >+0,05. Серый — нет пригодной пары снимков.',
      terrain:'Copernicus DSM · 0–100 м · исходная сетка около 30 м. Поверхность с деревьями и зданиями.',
      clay:'Глина · 15–55% · SoilGrids, 0–5 см, сетка 250 м. Внешняя модель, не анализ почвы.',
      ph:'pH · 5,5–8,5 · SoilGrids, 0–5 см, сетка 250 м. Внешняя модель, не анализ почвы.',
      sensors:'Места для предварительного осмотра по контрасту DSM. Не подтверждённые точки монтажа.',
      base:'Архивные обводки со скриншота. Одна обводка может охватывать несколько полей.'
    };
    if(['ndmi','ndvi'].includes(layer)){for(const color of ['#c58d69','#c7c8a5','#8cbb8a']){const dot=document.createElement('i');dot.style.background=color;note.append(dot);}}
    else if(bundle.layers[layer]){const ramp=document.createElement('i');ramp.className='layer-ramp '+layer;note.append(ramp);}
    const span=document.createElement('span');span.textContent=descriptions[layer];note.append(span);onLayer?.(layer);
    if(changed)fitAll();
  }
  map.on('zoomend',paint);
  const observer=new ResizeObserver(()=>{if(document.body.dataset.stage==='1')map.invalidateSize({pan:false});});observer.observe(document.getElementById('geo-map'));
  requestAnimationFrame(()=>{fitAll();});
  return {setComparison(value){comparison=value;paint();},select(id,p){selected=id;period=p||period;paint();drawSites();},focus,fitAll,zoom(direction){map.zoomIn(direction);},
    selectField(id){selectedField=id;if(layer==='fields')paintFields();},
    resize(){requestAnimationFrame(()=>{const changed=viewportWidth!==window.innerWidth;viewportWidth=window.innerWidth;map.invalidateSize({pan:false});if(!initialized||changed){if(focused)focus(layer==='fields'?selectedField:selected);else fitAll();}});},
    clearSite(){if(pin){map.removeLayer(pin);pin=null;}},
    showSite(site){if(pin)map.removeLayer(pin);pin=L.circleMarker([site.latitude,site.longitude],{radius:10,color:'#fff',weight:3,fillColor:'#1e5140',fillOpacity:1}).addTo(map);},
    setLayer(value){document.getElementById('map-layer').value=value;setLayer(value);},
    showAll(){fitAll();}};
},pointPicker({container,bundle,onPick,onOutside}){
  const map=L.map(container,{minZoom:10,maxZoom:18,zoomSnap:.25,scrollWheelZoom:false});
  map.attributionControl.setPrefix(false);
  scoutingBasemap(map,bundle);
  const outline=L.geoJSON(null,{style:{color:'#ffe18a',weight:3,fillColor:'#ffe18a',fillOpacity:.12},
    bubblingMouseEvents:false}).addTo(map);
  const pin=L.circleMarker([0,0],{radius:7,color:'#fff',weight:2,fillColor:'#176b47',fillOpacity:1,
    interactive:false});
  outline.on('click',event=>onPick(event.latlng));
  map.on('click',onOutside);
  return {
    showArea(id,boundary){
      outline.clearLayers();
      outline.addData(boundary||bundle.geometry.features.find(feature=>feature.properties.id===id));
      map.invalidateSize({pan:false});
      map.fitBounds(outline.getBounds(),{padding:[24,24],maxZoom:17,animate:false});
    },
    showPoint(latitude,longitude){pin.setLatLng([latitude,longitude]).addTo(map);}
  };
}};
