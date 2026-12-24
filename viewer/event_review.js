"use strict";

window.GUVEventReview=function(study,model,state,{jump,changed,paint}){
  const $=id=>document.getElementById(id);
  const engine=GUVSizeEvents;
  const saved=study.simpleAnalysis.eventDetection||null;
  const draft=window.GUVDrafts?.event;
  const seed=draft===undefined?saved:draft;
  const toggle=$("event-enabled"),change=$("event-change"),gap=$("event-gap");
  const frames=$("event-frames"),overlap=$("event-overlap");
  const choice=$("event-choice"),filter=$("event-filter");
  const request=new URLSearchParams(location.search);
  const cache=new WeakMap();
  let records=[],active=null,previousView=null,signature="",busy=false,paused=false;
  $("event-toggle").hidden=false;
  toggle.checked=request.has("events")?request.get("events")==="1":!!seed;
  change.value=request.get("eventChange")??seed?.change??10;
  gap.value=request.get("eventGap")??seed?.gap??15;

  frames.value=request.get("eventFrames")??seed?.minFrames??2;
  overlap.value=request.get("eventOverlap")??seed?.overlap??25;

  function valid(){
    return !toggle.checked||[change,gap,frames,overlap].every(el=>el.validity.valid);
  }
  function config(){
    return toggle.checked?{change:change.valueAsNumber,gap:gap.valueAsNumber,minFrames:frames.valueAsNumber,overlap:overlap.valueAsNumber}:null;
  }
  function changedFromSaved(){
    const value=config();
    return value?.change!==saved?.change||value?.gap!==saved?.gap||
      !!value&&(value.minFrames!==(saved?.minFrames??2)||value.overlap!==(saved?.overlap??25));
  }
  function saveDraft(){
    if(valid())window.GUVDrafts?.setEvent(changedFromSaved()?config():undefined);
  }
  const eventParams=["events","eventChange","eventGap","eventFrames","eventOverlap"];
  if(window.GUVDrafts&&valid()&&eventParams.some(key=>request.has(key))){
    saveDraft();
    const clean=new URL(location.href);
    for(const key of eventParams)clean.searchParams.delete(key);
    try{history.replaceState(history.state,"",clean.href);}catch{/* Offline file URL may be immutable. */}
  }
  function projectURL(url){
    const target=new URL(url,location.href);
    target.searchParams.set("events",toggle.checked?"1":"0");
    if(toggle.checked&&valid()){
      target.searchParams.set("eventChange",change.value);
      target.searchParams.set("eventGap",gap.value);
      target.searchParams.set("eventFrames",frames.value);
      target.searchParams.set("eventOverlap",overlap.value);
    }
    return target.href;
  }
  function eventsFor(field,view){
    const settings=config(),key=JSON.stringify(settings);
    const old=cache.get(view);
    if(old?.key===key)return old.events;
    const events=engine.detect(field,view,settings);
    cache.set(view,{key,events});
    return events;
  }
  function sideText(event,side){
    const delta=engine.metrics(side,event.start,event.end)[3];
    return side.id.split("_").at(-1)+" "+(delta>0?"+":"")+delta.toFixed(1)+"%";
  }
  function caption(e){
    return "第 "+e.start+"–"+e.end+" 帧 · "+e.kind+" · "+sideText(e,e.a)+(e.b?" / "+sideText(e,e.b):"");
  }
  function describe(){
    const index=Number(choice.value);
    $("event-next").disabled=!records.length||index>=records.length-1;
    $("event-prev").disabled=index<=0;
    $("event-inspect").disabled=index<0;
    $("event-focus").hidden=!active;
    if(!active)return;
    for(const key of ["a","b"]){
      const button=$("event-"+key),side=active[key];
      button.hidden=!side;
      if(!side)continue;
      const [,from,to,delta]=engine.metrics(side,active.start,active.end);
      button.textContent=sideText(active,side)+" · "+from.toFixed(2)+" → "+to.toFixed(2)+" "+state.field.spatialUnit;
      button.className=delta>0?"growth":"shrink";
      button.setAttribute("aria-pressed",String(state.id===side.id));
    }
    $("event-contact").textContent=active.b?"间距 "+active.small.toFixed(2)+" 至 "+active.large.toFixed(2)+" "+state.field.spatialUnit+
      (active.overlap==null?" · 重合无法判定，每球至少需要两个沿变化方向的帧间变化":
        " · 变化重合 "+active.overlap.toFixed(0)+"%"):"";
  }
  function update(pending){
    paused=pending;
    $("event-panel").hidden=!toggle.checked;
    if(!toggle.checked){
      active=null;previousView=null;
      return;
    }
    const ready=valid()&&!pending;
    $("event-download").disabled=busy||!ready;
    $("event-controls").hidden=!ready;
    const summary=$("event-summary");
    if(!ready){
      summary.textContent=pending?"应用或撤销待处理的修改后，事件列表会自动刷新":"变化 1–100%，间距和重合 0–100%，持续 2–10000 帧，均为整数";
      active=null;previousView=null;
      describe();
      return;
    }
    const view=model.view(state.field);
    const key=[change.value,gap.value,frames.value,overlap.value,filter.value].join(":");
    if(view!==previousView||key!==signature){
      const events=eventsFor(state.field,view);
      const pairs=events.filter(e=>e.b&&e.overlap!=null).length;
      const uncertain=events.filter(e=>e.b&&e.overlap==null).length;
      const growing=events.filter(e=>e.kind==="变大").length;
      summary.textContent="本视野 · 变大 "+growing+" · 变小 "+(events.length-pairs-uncertain-growing)+
        " · 协同候选 "+pairs+(uncertain?" · 邻近变化待核 "+uncertain:"");
      records=events.filter(e=>filter.value==="all"||filter.value==="pairs"&&e.b&&e.overlap!=null||
        filter.value==="pending"&&e.b&&e.overlap==null||filter.value===e.kind);
      choice.replaceChildren(new Option(records.length?"选择事件（"+records.length+"）":"没有符合条件的事件","-1"),
        ...records.map((e,i)=>new Option(caption(e),String(i))));
      choice.disabled=!records.length;
      active=null;
      previousView=view;
      signature=key;
    }
    if(active&&state.id!==active.a.id&&state.id!==active.b?.id)active=null;
    describe();
  }
  function inspect(index,side="a"){
    const record=records[index];
    if(!record||!record[side])return;
    active=record;
    choice.value=String(index);
    jump(record.start,record.end,record[side].id);
  }
  function settingsChanged(){
    saveDraft();
    update(paused);
    changed();
    paint();
  }
  toggle.onchange=settingsChanged;
  for(const el of [change,gap,frames,overlap])el.oninput=settingsChanged;
  filter.onchange=()=>{update(paused);paint();};
  choice.onchange=()=>{
    if(choice.value==="-1"){active=null;describe();paint();return;}
    inspect(Number(choice.value));
  };
  $("event-prev").onclick=()=>inspect(Number(choice.value)-1);
  $("event-next").onclick=()=>inspect(Number(choice.value)+1);
  $("event-inspect").onclick=()=>inspect(Number(choice.value));
  for(const side of ["a","b"])$("event-"+side).onclick=()=>inspect(Number(choice.value),side);
  $("event-download").onclick=()=>{
    if(!valid()||paused||busy)return;
    const csv=model.csvFile("GUV大小事件.csv"),settings=config();
    csv.write(engine.headers);
    for(const field of model.fields){
      for(const event of eventsFor(field,model.view(field)))csv.write(engine.row(field,event,settings));
    }
    csv.save();
  };
  function targets(t){
    if(!active)return [];
    const n=state.field.frames[t].sourceFrame;
    if(n<active.start||n>active.end)return [];
    const ratio=study.preview/state.field.native,scale=state.field.pixelScale;
    return [active.a,active.b].filter(Boolean).map(side=>{
      const point=side.track.get(n);
      return {x:(point.x/scale+.5)*ratio-.5,y:(point.y/scale+.5)*ratio-.5,r:point.d*ratio/(2*scale),
        id:side.id.split("_").at(-1),growing:side.direction>0};
    });
  }
  function focus(t){
    const points=targets(t);
    if(!points.length)return null;
    const other=points[1]||points[0];
    const center=[(points[0].x+other.x)/2,(points[0].y+other.y)/2];
    const span=Math.hypot(points[0].x-other.x,points[0].y-other.y)+2*Math.max(points[0].r,other.r);
    return {center,zoom:Math.max(1,Math.min(7,study.preview/(span*1.8)))};
  }
  function draw(ctx,t,zoom){
    ctx.save();
    for(const p of targets(t)){
      const color=p.growing?"#62f4ca":"#ffac56";
      ctx.lineWidth=2.4/zoom;
      ctx.strokeStyle=color;
      ctx.beginPath();
      ctx.arc(p.x,p.y,p.r+4/zoom,0,Math.PI*2);
      ctx.stroke();
      const label=p.id+(p.growing?" ↑":" ↓");
      ctx.font="bold "+(19/zoom)+"px system-ui";
      ctx.textAlign="center";
      ctx.textBaseline="middle";
      ctx.strokeStyle="#081318";
      ctx.lineWidth=4/zoom;
      ctx.strokeText(label,p.x,p.y);
      ctx.fillStyle=color;
      ctx.fillText(label,p.x,p.y);
    }
    ctx.restore();
  }
  return {update,config,valid,projectURL,focus,draw,
    highlighted:(id,t)=>active&&(active.a.id===id||active.b?.id===id)&&
      state.field.frames[t].sourceFrame>=active.start&&state.field.frames[t].sourceFrame<=active.end,
    get dirty(){return changedFromSaved();},
    lock(value){
      busy=value;
      for(const el of [toggle,change,gap,frames,overlap])el.disabled=value;
      $("event-download").disabled=value||paused||!valid();
    }
  };
};
