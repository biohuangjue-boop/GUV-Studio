"use strict";

// Use saved identities and original measurements. Manual removals are applied
// after ranking, so that removing a track cannot promote a substitute.
window.GUVSelectionModel=function(study,flow){
  const manual=GUVManual;
  const cache=new WeakMap();
  const history=[];
  const fields=study.fields;
  const hasRegions=fields.some(f=>f.regionFluorescence);
  const widthHeaders=hasRegions?["膜区内宽(px)","膜区外宽(px)","内部间隔(px)"]:[];
  function widths(field){
    if(!hasRegions)return [];
    const info=field.regionFluorescence;
    if(!info)return [null,null,null];
    const half=info.membraneHalfWidthPx??1.5,inner=info.inwardPx??half;
    return [inner,info.outwardPx??half,info.gapPx??((info.interiorInsetPx??3)-inner)];
  }
  const extraHeaders=hasRegions?["膜区","内部"].flatMap(zone=>["原始均值","扣背景均值","像素数","达到编码上限(%)","定量状态"].map(key=>zone+key)):[];
  const extraMetrics=hasRegions?["膜区原始荧光","膜区扣背景荧光","内部原始荧光","内部扣背景荧光"]:[];
  const spatialScale=field=>study.preview/field.native;

  function normalize(mapping){
    const result={};
    for(const field of fields){
      const ids=mapping[field.key]||[];
      if(ids.length)result[field.key]=[...new Set(ids)].sort();
    }
    return result;
  }
  function lists(raw){
    return {includedIds:normalize(raw.includedIds),excludedIds:normalize(raw.excludedIds),excludedObservations:normalize(raw.excludedObservations||{})};
  }
  const saved=lists(manual.saved);
  let current=lists(manual.current);
  function commit(field,next){
    current=next;
    manual.write(flow.same(current,saved)?manual.saved:current);
    base(field).view=null;
  }
  function edit(field,id,action){
    const track=view(field).byId.get(id);
    if(!track)return;
    const added=new Set(current.includedIds[field.key]);
    const removed=new Set(current.excludedIds[field.key]);
    if(action==="include"&&track.candidate&&!track.addBlock)added.add(id);
    else if(action==="restore"&&track.removed)removed.delete(id);
    else if(action==="remove"&&track.removable&&!track.candidate&&!track.removed){
      added.delete(id);
      if(track.automatic)removed.add(id);
    }else return;
    history.push({fieldKey:field.key,id,previous:current});
    commit(field,lists({...current,
      includedIds:{...current.includedIds,[field.key]:[...added]},
      excludedIds:{...current.excludedIds,[field.key]:[...removed]}
    }));
  }
  function frameMask(field,t,id){
    const fr=field.frames[t],i=fr?.objects.findIndex(o=>o[0]===id)??-1;
    return i<0?null:fr.sourceFrame+":"+(fr.candidateKeys?.[i]||id);
  }
  function excludedFrame(field,t,id){
    const code=frameMask(field,t,id);
    return !!code&&!!current.excludedObservations[field.key]?.includes(code);
  }
  function toggleFrame(field,t,id){
    const code=frameMask(field,t,id);
    if(!code)return;
    const items=new Set(current.excludedObservations[field.key]);
    if(items.has(code))items.delete(code);else items.add(code);
    history.push({fieldKey:field.key,id,previous:current});
    commit(field,lists({...current,excludedObservations:{...current.excludedObservations,[field.key]:[...items]}}));
  }
  function undo(){
    const action=history.pop();
    if(!action)return null;
    const field=fields.find(f=>f.key===action.fieldKey);
    commit(field,action.previous);
    return action;
  }
  function signal(o,id){
    const raw=o[13]?.[id];
    const regions=o[25]?.[id];
    const zone=i=>({mean:regions?.[i],net:regions?.[i+1],pixels:regions?.[i+2],status:regions?.[i+4]||"未保存分区读数"});
    const mem=zone(0),inner=zone(5);
    const delta=mem.status==="实测"&&inner.status==="实测"&&Number.isFinite(mem.mean)&&Number.isFinite(inner.mean)?mem.mean-inner.mean:null;
    const extra={regions,bg:raw?.[2],mem,inner,delta};
    const usable=raw?.[7]==="实测"&&Number.isFinite(raw[0])&&raw[6]>0&&raw[5]===0&&o[3]>0;
    if(usable)return {...extra,mean:raw[0],net:raw[3],status:"实测"};
    const status=raw?.[7]==="实测"?"饱和或取样信息不足":raw?.[7]||"未保存该通道";
    return {...extra,mean:null,net:null,status};
  }
  class SignalData {
    constructor(field,row){this.field=field;this.raw=row;this.channels=null;}
    get signals(){
      if(!this.channels){
        this.channels={};
        for(const ch of this.field.channels)this.channels[ch.id]=signal(this.raw,ch.id);
      }
      return this.channels;
    }
  }
  function observation(field,o,provisional){
    const ratio=spatialScale(field);
    const circle=field.circleSize&&o[14]?.startsWith("原图");
    const diameter=field.circleSize?(circle?o[4]:null):o[20];
    const area=field.circleSize?(circle?o[11]:null):o[19];
    const valid=diameter>0&&area>0;
    const fit=circle&&o[18]?.[2]>0?o[18]:null;
    const point=value=>(value+.5)*ratio-.5;
    // Defer the channel readouts for uninspected tracks until they are exported.
    return Object.assign(new SignalData(field,o),{id:o[0],nativeX:o[1],nativeY:o[2],x:point(fit?fit[0]:o[1]),y:point(fit?fit[1]:o[2]),
      r:fit?fit[2]*ratio:(o[23]||diameter||0)*ratio/(2*field.pixelScale),
      poly:valid&&!fit?(o[21]||o[10]):null,d:valid?diameter:null,area:valid?area:null,
      provisional,source:o[9],detectedDiameter:o[23]});
  }
  const observationCache=new WeakMap();
  const originalIds=new WeakMap();
  const collator=new Intl.Collator("en",{numeric:true});
  function orderTracks(byId,pick){
    const tracks=[...byId.values()];
    for(const track of tracks){
      const number=Number(track.id.split("_G").at(-1));
      track.qualityRank=pick.ranking?.records.get(number)?.rank??null;
    }
    return tracks.sort((a,b)=>(a.qualityRank??Infinity)-(b.qualityRank??Infinity)||collator.compare(a.id,b.id));
  }
  function base(field){
    const draft=flow.read(),live=flow.liveFilters(draft),cfg=live||flow.def;
    const signature=JSON.stringify([cfg.cohort,cfg.ranges,cfg.clearOnly,cfg.clearStrictness,cfg.stability,cfg.topN]);
    if(cache.get(field)?.signature===signature)return cache.get(field);
    const ref=cfg.cohort.mode!=="all"?(cfg.cohort.frames[field.key]??field.frames[0].sourceFrame):null;
    const range=cfg.ranges[field.spatialUnit]||field.smartSizeRange||[0,0];
    if(!originalIds.has(field))originalIds.set(field,GUVReliable.idsFrom(field));
    const ids=originalIds.get(field);
    // The roster needs the pre-edit selection to support restoring tracks.
    // When there are no edits it can reuse the exact decision drawn on the canvas.
    const visible=flow.previewSettings();
    const edits=Object.values(current).some(m=>m[field.key]?.length);
    const shared=!edits&&(!draft||live)&&["cohort","ranges","clearOnly","clearStrictness","stability","topN"]
      .every(k=>flow.same(cfg[k],visible[k]))?flow.selection(field):null;
    const pick=shared&&!shared.identityPreview?shared:
      GUVStability.select(field,ids,range,cfg.clearOnly,cfg.clearStrictness,cfg.stability,ref,cfg.topN,[],[],cfg.cohort.mode);
    const byId=new Map();
    const pending=new Set((field.openIdentity||[]).filter(e=>e.provisional).map(e=>e.id));
    const ratio=spatialScale(field);
    const frames=field.frames.map((frame,t)=>{
      const objects=[];
      frame.objects.forEach((o,i)=>{
        if(ids[t][i]<=0)pending.add(o[0]);
        const obs=observationCache.get(o)||observation(field,o,ids[t][i]<=0);
        obs.observationKey=frame.sourceFrame+":"+(frame.candidateKeys?.[i]||o[0]);
        observationCache.set(o,obs);
        let track=byId.get(obs.id);
        if(!track){
          track={id:obs.id,all:new Map(),autoRows:new Map(),explanation:""};
          byId.set(obs.id,track);
        }
        track.all.set(t,obs);
        if(pick.keep.has(o))track.autoRows.set(t,obs);
        else if(!track.explanation)track.explanation=pick.reason(o);
        objects.push(obs);
      });
      const channel=frame.images.includes(field.locator)?field.locator:frame.images[0];
      const name=String(t+1).padStart(2,"0");
      const image=channel==null?null:"frames/"+encodeURIComponent(field.key)+"/"+name+"_c"+channel+".webp";
      return {n:frame.sourceFrame,minute:frame.minute,image,objects,
        width:Math.round(field.width*ratio),height:Math.round(field.height*ratio)};
    });
    const tracks=orderTracks(byId,pick);
    const refIndex=ref===null?null:frames.findIndex(fr=>fr.n===ref);
    for(const track of tracks){
      track.automatic=track.autoRows.size>0;
      track.removable=!pending.has(track.id);
      track.addBlock=!track.removable?"身份待定，暂不能整条加入":
        cfg.cohort.mode==="since"?(track.all.size&&[...track.all.keys()].some(i=>i>=refIndex)?"":"统计时间窗内没有实测"):
        refIndex!==null&&!track.all.has(refIndex)?"对照第 "+ref+" 帧没有该编号":"";
    }
    const result={signature,tracks,frames,pick,first:["since","anchor"].includes(cfg.cohort.mode)?refIndex:0,view:null};
    cache.set(field,result);
    return result;
  }
  function summarize(frame,t,byId){
    const objects=[],candidates=[];
    for(const o of frame.objects){
      const track=byId.get(o.id);
      if(track.candidate)candidates.push(o);
      else if(!track.removed&&track.rows.get(t)===o)objects.push(o);
    }
    const measured=objects.reduce((n,o)=>n+Number.isFinite(o.d),0);
    return {...frame,objects,candidates,count:objects.length,measured};
  }
  function view(field){
    const data=base(field);
    if(!data.view){
      const excluded=new Set(current.excludedIds[field.key]);
      const included=new Set(current.includedIds[field.key]);
      const skipped=new Set(current.excludedObservations[field.key]);
      const tracks=data.tracks.map(tr=>{
        const added=included.has(tr.id)&&!tr.addBlock;
        const removed=excluded.has(tr.id);
        const candidate=!removed&&!added&&!tr.automatic;
        let rows=added&&data.first>0?new Map([...tr.all].filter(([t])=>t>=data.first)):added||!tr.automatic?tr.all:tr.autoRows;
        if(skipped.size&&!candidate)rows=new Map([...rows].filter(([t,o])=>!skipped.has(o.observationKey)));
        return {...tr,rows,removed,added,candidate,count:rows.size};
      });
      const byId=new Map(tracks.map(tr=>[tr.id,tr]));
      data.view={tracks,byId,frames:data.frames.map((fr,t)=>{const row=summarize(fr,t,byId);if(t<data.first)row.count=null;return row;})};
    }
    return data.view;
  }
  // Reuse the original measurements when the live filters or replayed IDs change.
  let lastPreview;
  function preview(field,pick){
    if(lastPreview?.pick===pick)return lastPreview;
    const data=base(field),byId=new Map();
    const frames=field.frames.map((fr,t)=>{
      const objects=[];
      fr.objects.forEach((o,i)=>{
        const id=pick.label.get(o)||o[0];
        if(!byId.has(id))byId.set(id,{id,all:new Map(),rows:new Map(),explanation:""});
        const track=byId.get(id),obs=data.frames[t].objects[i];
        track.all.set(t,obs);
        if(pick.keep.has(o)){
          track.rows.set(t,obs);
          objects.push(obs);
        }else if(!track.explanation)track.explanation=pick.reason(o);
      });
      return {n:fr.sourceFrame,count:pick.sizes[t].outside?null:objects.length};
    });
    const tracks=orderTracks(byId,pick);
    for(const track of tracks){
      track.candidate=!track.rows.size;
      if(track.candidate)track.rows=track.all;
      track.count=track.rows.size;
      track.removable=true;
    }
    lastPreview={pick,frames,byId,tracks};
    return lastPreview;
  }
  function reason(field,t,id){
    const o=field.frames[t]?.objects.find(item=>item[0]===id);
    if(!o)return "本帧缺测";
    if(excludedFrame(field,t,id))return "已排除本帧观测";
    return base(field).pick.reason(o)||"";
  }
  function csvFile(name){
    const records=[];
    function write(row){
      const quote=v=>{
        let text=String(v??"");
        if(typeof v==="string"&&/^\s*[=+@\-\t\r]/.test(text))text="'"+text;
        return '"'+text.replaceAll('"','""')+'"';
      };
      records.push(row.map(quote).join(",")+"\r\n");
    }
    function save(){
      const a=document.createElement("a");
      a.href=URL.createObjectURL(new Blob(["\ufeff",...records],{type:"text/csv;charset=utf-8"}));
      a.download=name;
      a.click();
      setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }
    return {write,save};
  }
  function download(){
    const {write,save}=csvFile("入选明细_所有视野逐球逐帧各通道.csv");
    write(["视野编号","视野","原始帧","时间(min)","GUV编号","编号状态","实测等效直径","截面积","长度单位","通道序号","通道","原始均值","扣背景均值","强度单位","定量状态",...extraHeaders,...(hasRegions?["分区背景P20","膜区减内部",...widthHeaders]:[])]);
    for(const field of fields){
      for(const frame of view(field).frames){
        for(const o of frame.objects){
          for(const channel of field.channels){
            const v=o.signals[channel.id];
            write([field.key,field.label,frame.n,frame.minute,o.id,o.provisional?"身份待定":"明确",
              o.d,o.area,field.spatialUnit,channel.id+1,channel.name,v.mean,v.net,field.signalUnit,v.status,...(hasRegions?[...(v.regions||Array(10).fill(null)),v.bg,v.delta,...widths(field)]:[])]);
          }
        }
      }
    }
    save();
  }
  function downloadSingle(field,id){
    if(pending())return;
    const track=view(field).byId.get(id);
    if(!track)return;
    const {write,save}=csvFile(id+"_逐帧实测.csv");
    write(["视野编号","视野","原始帧","时间(min)","GUV编号","本帧入选","说明","编号状态","检测直径",
      "实测等效直径","截面积","长度单位","通道序号","通道","原始均值","扣背景均值","强度单位","定量状态",
      ...extraHeaders,...(hasRegions?["分区背景P20","膜区减内部",...widthHeaders]:[])]);
    field.frames.forEach((fr,t)=>{
      const o=track.all.get(t),kept=o&&!track.candidate&&!track.removed&&track.rows.has(t);
      const note=!o?"本帧缺测":track.removed?"已移除":kept?(track.added?"手动加入":"入选"):
        flow.selection(field).reason(o.raw)||"未入选";
      for(const channel of field.channels){
        const v=o?.signals[channel.id];
        write([field.key,field.label,fr.sourceFrame,fr.minute,id,kept?"是":"否",note,
          !o?"缺测":o.provisional?"身份待定":"明确",o?.detectedDiameter,o?.d,o?.area,field.spatialUnit,
          channel.id+1,channel.name,v?.mean,v?.net,field.signalUnit,v?.status??"缺测",
          ...(hasRegions?[...(v?.regions||Array(10).fill(null)),v?.bg,v?.delta,...widths(field)]:[])]);
      }
    });
    save();
  }
  // The same per-object sample statistics as selected_group.py, for file:// projects.
  function groupValues(objects,read){
    let n=0,mean=0,m2=0;
    for(const o of objects){
      const v=read(o);
      if(!Number.isFinite(v))continue;
      const delta=v-mean;
      n++;
      mean+=delta/n;
      m2+=delta*(v-mean);
    }
    return [n,n?mean:null,n>1?Math.sqrt(Math.max(0,m2)/(n-1)):null];
  }
  function downloadGroup(){
    const {write,save}=csvFile("入选组逐帧汇总.csv");
    const headers=["视野编号","视野","原始帧","时间(min)","通道编号","通道名","入选数","长度单位","面积单位","强度单位"];
    for(const name of ["等效直径","截面积","原始荧光","扣背景荧光",...extraMetrics]){
      headers.push(name+"有效数",name+"均值",name+"样本标准差");
    }
    if(hasRegions)headers.push("膜区减内部有效数","膜区减内部均值","膜区减内部样本标准差",...widthHeaders);
    write(headers);
    for(const field of fields){
      for(const {n,minute,objects} of view(field).frames.slice(base(field).first)){
        const d=groupValues(objects,o=>o.d),area=groupValues(objects,o=>o.area);
        for(const ch of field.channels){
          const raw=groupValues(objects,o=>o.signals[ch.id].mean);
          const net=groupValues(objects,o=>o.signals[ch.id].net);
          const extra=hasRegions?[0,1,5,6].flatMap(i=>groupValues(objects,o=>o.signals[ch.id].regions?.[i])):[];
          write([field.key,field.label,n,minute,ch.id+1,ch.name,objects.length,field.spatialUnit,
            field.spatialUnit+"²",field.signalUnit,...d,...area,...raw,...net,...extra,...(hasRegions?[...groupValues(objects,o=>o.signals[ch.id].delta),...widths(field)]:[])]);
        }
      }
    }
    save();
  }
  function sync(){
    manual.refresh();
    const next=lists(manual.current);
    if(flow.same(next,current))return;
    current=next;
    history.length=0;
    for(const field of fields)cache.delete(field);
  }
  function pending(){
    const state=flow.read();
    return !!(state&&!state.next&&(state.draft||state.incomplete)&&!flow.liveFilters(state));
  }
  async function confirm(progress,eventDetection){
    if(pending())throw Error("请先完成参数调整，再确认名单。");
    manual.refresh();
    if(!flow.same(lists(manual.current),current))throw Error("名单已在其他窗口修改，请刷新复核。");
    const selection=flow.liveFilters(flow.read());
    return flow.run({action:"confirm",...current,eventDetection,...(selection?{selection}:{})},progress);
  }
  return {fields,view,preview,sync,reason,toggleFrame,excludedFrame,download,downloadSingle,downloadGroup,csvFile,confirm,undo,online:flow.online,confirmed:flow.confirmed,trial:flow.stage==="trial",
    hasGroup:study.simpleAnalysis?.groupSummaryVersion>=1,
    needsPaired:hasRegions&&!(study.simpleAnalysis?.groupSummaryVersion>=2),
    remove:(field,id)=>edit(field,id,"remove"),restore:(field,id)=>edit(field,id,"restore"),
    include:(field,id)=>edit(field,id,"include"),
    get canUndo(){return !!history.length;},get dirty(){return !flow.same(current,saved);},
    get pending(){return pending();},get filtersEdited(){return !!flow.read();},
    get addedCount(){return Object.values(current.includedIds).reduce((n,ids)=>n+ids.length,0);},
    get removedCount(){return Object.values(current.excludedIds).reduce((n,ids)=>n+ids.length,0);}};
};
