"use strict";

// One vocabulary for the review, single- and multi-object sheets, and custom exports.
window.GUVSignalColumns=(()=>{
  const zones={core:"固定核心",mem:"膜区",inner:"内部",whole:"全轮廓内"};
  // Channel zero is a valid brightfield index. A brightfield locator in
  // a multichannel study does not change its fluorescence measurements.
  const brightfieldOnly=field=>Number.isInteger(field?.brightfield)&&field.primary===field.brightfield;
  function labelFor(fields){
    const gray=fields.filter(brightfieldOnly).length;
    const kind=gray===0?"荧光":gray===fields.length?"灰度":"信号强度";
    return title=>title.replaceAll("荧光",kind);
  }
  const name=(zone,reading,field)=>zones[zone]+(brightfieldOnly(field)?"平均灰度":"平均荧光")+
    (reading==="net"?"（扣背景）":reading==="mean"?"（原始）":"");
  const names=zone=>[name(zone,"mean"),name(zone,"net")];
  const regions=["mem","inner","whole"]; // Same 5-value slots as measurement.region_signal.
  const regionHeaders=regions.flatMap(zone=>[...names(zone),...["像素数","达到编码上限(%)","定量状态"].map(k=>zones[zone]+k)]);
  const delta="膜区减内部平均荧光差（原始）";
  const widthHeaders=["膜区内宽(px)","膜区外宽(px)","内部间隔(px)"];
  function widths(field,frame,id){
    const info=field.regionFluorescence;
    if(!info)return [null,null,null];
    const half=info.membraneHalfWidthPx??1.5,inner=info.inwardPx??half;
    return [inner,info.outwardPx??half,frame?.regionGaps?.[id]??info.gapPx??((info.interiorInsetPx??3)-inner)];
  }
  const unavailable=(saved,offset)=>offset===10&&saved?.length===10?"未保存全轮廓读数":"未保存分区读数";
  const validReading=(raw,n,clipped,status)=>status==="实测"&&Number.isFinite(raw)&&
    Number.isFinite(n)&&n>0&&clipped===0;
  const coreValid=(v,r)=>Number.isFinite(r)&&r>0&&!!v&&validReading(v[0],v[6],v[5],v[7]);
  const regionValid=(saved,i)=>!!saved&&validReading(saved[i],saved[i+2],saved[i+3],saved[i+4]);
  function regionValues(saved,missing){
    // Older projects have zero or two regions. Never shift background, paired
    // difference or width columns into the missing whole-contour measurements.
    return regions.flatMap((_,index)=>{
      const i=index*5;
      if(!(saved?.length>=i+5))return [null,null,null,null,missing??unavailable(saved,i)];
      if(regionValid(saved,i))return saved.slice(i,i+5);
      return [null,null,saved[i+2],saved[i+3],saved[i+4]==="实测"?"饱和或取样信息不足":saved[i+4]];
    });
  }
  function difference(saved){
    return regionValid(saved,0)&&regionValid(saved,5)?saved[0]-saved[5]:null;
  }
  function outlineSource(frame,id){
    const method=frame?.manualContours?.[id]?.method;
    if(!method)return "自动识别";
    const labels={circle:"手动画圆",free:"自由勾画",previous:"沿用上一帧",snap:"智能贴边",propagate:"局部追踪"};
    return labels[method]||"人工修正";
  }
  return {name,names,brightfieldOnly,labelFor,zones,regions,regionHeaders,regionValues,coreValid,regionValid,delta,difference,unavailable,widthHeaders,widths,outlineSource};
})();

// Use saved identities and original measurements. Manual removals are applied
// after ranking, so that removing a track cannot promote a substitute.
window.GUVSelectionModel=function(study,flow,{savedOnly=false}={}){
  // Published sheets are immutable. A draft from another tab must never leak
  // into a confirmed export, including single-frame exclusions.
  const manual=savedOnly?{saved:GUVManual.saved,current:GUVManual.saved,refresh(){}}:GUVManual;
  const cache=new WeakMap();
  const history=[],future=[];
  const fields=study.fields;
  const hasRegions=fields.some(f=>f.regionFluorescence);
  const columns=window.GUVSignalColumns;
  const {widths,widthHeaders}=columns;
  const signalHeaders=[...columns.names("core"),"强度单位","固定核心定量状态","固定核心像素数","背景P20",
    ...(hasRegions?[...columns.regionHeaders,columns.delta,...widthHeaders]:[])];
  function signalValues(field,v,frame,id){
    return [v?.mean,v?.net,field.signalUnit,v?.status??"缺测",v?.pixels,v?.bg,
      ...(hasRegions?[...columns.regionValues(v?.regions,v?undefined:"缺测"),v?.delta,...widths(field,frame,id)]:[])];
  }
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
  function record(field,id,next,frame=null){
    // Keep immutable list snapshots, never images or measurements.
    history.push({fieldKey:field.key,id,frame,previous:current,next});
    if(history.length>100)history.shift();
    future.length=0;
    commit(field,next);
    return true;
  }
  function edit(field,id,action){
    const track=view(field).byId.get(id);
    if(!track)return;
    const added=new Set(current.includedIds[field.key]);
    const removed=new Set(current.excludedIds[field.key]);
    if(action==="include"&&track.extra>0&&!track.addBlock)added.add(id);
    else if(action==="restore"&&track.removed){
      removed.delete(id);
      // A manually included track must not disappear into Candidates on restore.
      if(!track.automatic){
        if(track.addBlock)return;
        added.add(id);
      }
    }
    else if(action==="remove"&&track.removable&&!track.candidate&&!track.removed){
      added.delete(id);
      removed.add(id);
    }else return;
    return record(field,id,lists({...current,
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
    return record(field,id,lists({...current,excludedObservations:{...current.excludedObservations,[field.key]:[...items]}}),t);
  }
  function replay(from,to,value){
    const action=from.pop();
    if(!action)return null;
    commit(fields.find(f=>f.key===action.fieldKey),action[value]);
    to.push(action);
    return action;
  }
  function signal(o,id){
    const raw=o[13]?.[id];
    const regions=o[25]?.[id];
    const zone=i=>{
      const valid=columns.regionValid(regions,i),status=regions?.[i+4]||columns.unavailable(regions,i);
      return {mean:valid?regions[i]:null,net:valid?regions[i+1]:null,pixels:regions?.[i+2],
        status:!valid&&status==="实测"?"饱和或取样信息不足":status};
    };
    const extra={regions,bg:raw?.[2],pixels:raw?.[6],mem:zone(0),inner:zone(5),whole:zone(10),delta:columns.difference(regions)};
    const usable=columns.coreValid(raw,o[3]);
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
    const circle=field.circleSize&&o[14]?.startsWith("原图")&&o[14]!=="原图人工自由轮廓";
    const diameter=GUVReliable.diameter(o,field.circleSize);
    const area=GUVReliable.area(o,field.circleSize);
    const fit=circle&&o[18]?.[2]>0?o[18]:null;
    const point=value=>(value+.5)*ratio-.5;
    // Defer the channel readouts for uninspected tracks until they are exported.
    return Object.assign(new SignalData(field,o),{id:o[0],nativeX:o[1],nativeY:o[2],x:point(fit?fit[0]:o[1]),y:point(fit?fit[1]:o[2]),
      r:fit?fit[2]*ratio:(o[23]||diameter||0)*ratio/(2*field.pixelScale),
      poly:diameter!==null&&!fit?(o[21]||o[10]):null,d:diameter,area,
      provisional,source:o[9],detectedDiameter:o[23]});
  }
  const observationCache=new WeakMap();
  const originalIds=new WeakMap();
  const collator=new Intl.Collator("en",{numeric:true});
  function orderTracks(byId,pick){
    const tracks=[...byId.values()];
    for(const track of tracks){
      const number=Number(track.id.split("_G").at(-1));
      const score=pick.ranking?.records.get(number);
      track.qualityRank=score?.rank??null;
      track.qualityScore=score?.score??null;
    }
    return tracks.sort((a,b)=>(a.qualityRank??Infinity)-(b.qualityRank??Infinity)||collator.compare(a.id,b.id));
  }
  function base(field){
    const draft=savedOnly?null:flow.read(),live=flow.liveFilters(draft),cfg=live||flow.def;
    const signature=JSON.stringify([cfg.cohort,cfg.ranges,cfg.clearOnly,cfg.clearStrictness,cfg.stability,cfg.topN,cfg.quality]);
    if(cache.get(field)?.signature===signature)return cache.get(field);
    const ref=cfg.cohort.mode!=="all"?(cfg.cohort.frames[field.key]??field.frames[0].sourceFrame):null;
    const range=cfg.ranges[field.spatialUnit]||field.smartSizeRange||[0,0];
    if(!originalIds.has(field))originalIds.set(field,GUVReliable.idsFrom(field));
    const ids=originalIds.get(field);
    // The roster needs the pre-edit selection to support restoring tracks.
    // When there are no edits it can reuse the exact decision drawn on the canvas.
    const visible=flow.previewSettings();
    const edits=Object.values(current).some(m=>m[field.key]?.length);
    const shared=!savedOnly&&!edits&&(!draft||live)&&["cohort","ranges","clearOnly","clearStrictness","stability","topN","quality"]
      .every(k=>flow.same(cfg[k],visible[k]))?flow.selection(field):null;
    const pick=shared&&!shared.identityPreview?shared:
      GUVStability.select(field,ids,range,cfg.clearOnly,cfg.clearStrictness,cfg.stability,ref,cfg.topN,[],[],cfg.cohort.mode,[],cfg.quality);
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
    const result={signature,scope:cfg.cohort.mode+":"+ref,tracks,frames,pick,first:["since","anchor"].includes(cfg.cohort.mode)?refIndex:0,view:null};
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
        // Manual inclusion can fill gaps in the automatic selection. Respect
        // the analysis window and explicit observation exclusions in both cases.
        let extra=0;
        if(!removed&&!added&&!tr.addBlock&&tr.autoRows.size<tr.all.size){
          for(const [t,obs] of tr.all){
            if(t>=data.first&&!tr.autoRows.has(t)&&!skipped.has(obs.observationKey))extra++;
          }
        }
        const addBlock=tr.addBlock||((candidate&&!extra||removed&&!tr.automatic&&!rows.size)?"统计范围内的实测帧已全部排除，请先恢复需要的帧。":"");
        return {...tr,rows,removed,added,candidate,count:rows.size,extra,addBlock};
      });
      const byId=new Map(tracks.map(tr=>[tr.id,tr]));
      data.view={scope:data.scope,tracks,byId,frames:data.frames.map((fr,t)=>{const row=summarize(fr,t,byId);if(t<data.first)row.count=null;return row;})};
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
  const shapeHeaders=["实测轮廓面积","实测轮廓周长","外接矩形长边","外接矩形短边","长宽比","圆度","凸实度"];
  const shapeValues=o=>o?.raw?.[27]?[o.raw[19],...o.raw[27]]:Array(7).fill(null);
  function download(){
    const {write,save}=csvFile("入选明细_所有视野逐球逐帧各通道.csv");
    write(["视野编号","视野","原始帧","时间(min)","GUV编号","编号状态","实测等效直径","截面积","长度单位","通道编号","通道名",...signalHeaders.map(columns.labelFor(fields)),...shapeHeaders,"轮廓来源"]);
    const source=sheetForExport();
    for(const field of fields){
      for(const {frame,index:t} of source.selectedFrames(field)){
        for(const o of frame.objects){
          for(const channel of field.channels){
            const v=o.signals[channel.id];
            write([field.key,field.label,frame.n,frame.minute,o.id,o.provisional?"身份待定":"明确",
              o.d,o.area,field.spatialUnit,channel.id+1,channel.name,...signalValues(field,v,field.frames[t],o.raw?.[0]??o.id),...shapeValues(o),columns.outlineSource(field.frames[t],o.id)]);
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
    // Keep all original observations. Only the membership column and note
    // depend on the selection, including frames outside the published window.
    const published=hasRoster&&confirmedExport()?validatedRoster(field):null;
    const {write,save}=csvFile(id+"_逐帧实测.csv");
    write(["视野编号","视野","原始帧","时间(min)","GUV编号","本帧入选","说明","编号状态","检测直径",
      "实测等效直径","截面积","长度单位","通道编号","通道名",...signalHeaders.map(columns.labelFor([field])),...shapeHeaders,"轮廓来源"]);
    field.frames.forEach((fr,t)=>{
      const o=track.all.get(t);
      const kept=o&&(published?published[t]?.[3].some(i=>fr.objects[i]===o.raw):
        !track.candidate&&!track.removed&&track.rows.has(t));
      const note=!o?"本帧缺测":published&&published[t]===null?"确认时统计范围外":
        kept?(track.added?"手动加入":"入选"):track.removed?"已移除":
        published?"确认时未入选":flow.selection(field).reason(o.raw)||"未入选";
      for(const channel of field.channels){
        const v=o?.signals[channel.id];
        write([field.key,field.label,fr.sourceFrame,fr.minute,id,kept?"是":"否",note,
          !o?"缺测":o.provisional?"身份待定":"明确",o?.detectedDiameter,o?.d,o?.area,field.spatialUnit,
          channel.id+1,channel.name,...signalValues(field,v,fr,o?.raw?.[0]??id),...shapeValues(o),o?columns.outlineSource(fr,id):"缺测"]);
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
  const hasRoster=study.simpleAnalysis?.stage==="confirmed"&&study.confirmedRoster!=null;
  const frozenViews=new WeakMap();
  function validatedRoster(field){
    const roster=study.confirmedRoster,rows=roster?.fields?.[field.key];
    const invalid=()=>{throw Error("确认记录与原图观测不匹配，请核对本版完整 CSV。")};
    if(roster?.version!==1||!Array.isArray(rows)||rows.length!==field.frames.length)invalid();
    for(let i=0;i<rows.length;i++){
      const saved=rows[i];
      if(saved===null)continue;
      const fr=field.frames[i];
      if(!Array.isArray(saved)||saved.length!==4)invalid();
      const [n,detected,clear,selected]=saved;
      if(n!==fr.sourceFrame||detected!==fr.objects.length||!Number.isInteger(clear)||clear<0||
         clear>detected||!Array.isArray(selected)||new Set(selected).size!==selected.length)invalid();
      for(const pos of selected)if(!Number.isInteger(pos)||pos<0||pos>=detected)invalid();
    }
    return rows;
  }
  function frozenView(field){
    if(frozenViews.has(field))return frozenViews.get(field);
    const rows=validatedRoster(field);
    const ids=GUVReliable.idsFrom(field),list=[];
    for(let i=0;i<rows.length;i++){
      if(rows[i]===null)continue;
      const [n,detected,clear,selected]=rows[i],fr=field.frames[i];
      const objects=selected.map(pos=>observation(field,fr.objects[pos],ids[i][pos]<=0));
      list.push({frame:{n,minute:fr.minute,count:objects.length,objects},index:i,clear,detected});
    }
    frozenViews.set(field,list);
    return list;
  }
  function* selectedFrames(field){
    if(savedOnly&&hasRoster){
      yield* frozenView(field);return;
    }
    const data=base(field),frames=view(field).frames;
    for(let i=Math.max(0,data.first);i<frames.length;i++){
      const frame=frames[i],size=data.pick.sizes[i];
      if(!size||size.outside||frame.count==null)continue;
      yield {frame,index:i,clear:size.clearCount,detected:field.frames[i].objects.length};
    }
  }
  function downloadGroup(){
    const {write,save}=csvFile("入选组逐帧汇总.csv");
    const headers=["视野编号","视野","原始帧","时间(min)","通道编号","通道名","入选数","长度单位","面积单位","强度单位"];
    const extraMetrics=hasRegions?[...columns.regions.flatMap(columns.names),columns.delta]:[];
    for(const name of ["等效直径","截面积",...columns.names("core"),...extraMetrics]){
      headers.push(name+"有效数",name+"均值",name+"样本标准差");
    }
    const adaptive=fields.some(f=>f.regionFluorescence?.adaptive);
    if(hasRegions)headers.push(...widthHeaders);
    if(adaptive)headers.splice(-1,1,"基础内部间隔(px)","最小实际间隔(px)","缩短间隔球数");
    write(headers.map(columns.labelFor(fields)));
    const source=sheetForExport();
    for(const field of fields){
      for(const {frame:{n,minute,objects},index} of source.selectedFrames(field)){
        const d=groupValues(objects,o=>o.d),area=groupValues(objects,o=>o.area);
        const base=widths(field),extraWidths=[];
        if(adaptive){
          const gaps=objects.map(o=>widths(field,field.frames[index],o.raw?.[0]??o.id)[2]).filter(Number.isFinite);
          extraWidths.push(gaps.length?gaps.reduce((a,b)=>Math.min(a,b)):null,gaps.filter(g=>g<base[2]).length);
        }
        for(const ch of field.channels){
          const raw=groupValues(objects,o=>o.signals[ch.id].mean);
          const net=groupValues(objects,o=>o.signals[ch.id].net);
          const extra=hasRegions?columns.regions.flatMap(zone=>["mean","net"].flatMap(k=>groupValues(objects,o=>o.signals[ch.id][zone][k]))):[];
          write([field.key,field.label,n,minute,ch.id+1,ch.name,objects.length,field.spatialUnit,
            field.spatialUnit+"²",field.signalUnit,...d,...area,...raw,...net,...extra,...(hasRegions?[...groupValues(objects,o=>o.signals[ch.id].delta),...base,...extraWidths]:[])]);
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
    history.length=future.length=0;
    for(const field of fields)cache.delete(field);
  }
  function pending(){
    if(savedOnly)return false;
    const state=flow.read();
    return !!(state&&!state.next&&(state.draft||state.incomplete)&&!flow.liveFilters(state));
  }
  async function confirm(progress,eventDetection,shapeMode,contour=null){
    if(pending())throw Error("请先完成参数调整，再确认名单。");
    manual.refresh();
    if(!flow.same(lists(manual.current),current))throw Error("名单已在其他窗口修改，请刷新复核。");
    const selection=flow.liveFilters(flow.read());
    const request=contour?{action:"contour",contour}:{action:"confirm"};
    return flow.run({...request,...current,eventDetection,...(shapeMode?{shapeMode}:{}),...(selection?{selection}:{})},progress);
  }
  const sheet={fields,view,selectedFrames,groupValues,csvFile,sync,hasRegions,savedOnly,get pending(){return pending();}};
  if(savedOnly)return Object.freeze(sheet);
  let frozenSheet;
  function confirmedExport(){
    return flow.confirmed&&!flow.read()&&flow.same(current,saved);
  }
  // The editable preview can use newer ranking rules than an old published
  // roster. Compare indices, not counts, without materializing a second view.
  const notices=new WeakMap();
  function rosterNotice(field){
    if(!hasRoster||!confirmedExport())return "";
    const live=view(field);
    if(!notices.has(live)){
      let changed;
      try{
        changed=validatedRoster(field).some((row,i)=>{
          const frame=live.frames[i];
          if(row===null)return frame.count!==null;
          if(frame.count!==row[3].length)return true;
          const raw=new Set(frame.objects.map(o=>o.raw));
          return row[3].some(pos=>!raw.has(field.frames[i].objects[pos]));
        });
      }catch{
        notices.set(live,"invalid");
        return "invalid";
      }
      notices.set(live,changed?"changed":"");
    }
    return notices.get(live);
  }
  function sheetForExport(confirmed=confirmedExport()){
    if(!confirmed)return sheet;
    frozenSheet??=GUVSelectionModel(study,flow,{savedOnly:true});
    return frozenSheet;
  }
  return {fields,view,preview,sync,reason,toggleFrame,excludedFrame,download,downloadSingle,downloadGroup,csvFile,sheetForExport,rosterNotice,confirm,
    undo:()=>replay(history,future,"previous"),redo:()=>replay(future,history,"next"),
    get canRedo(){return !!future.length;},online:flow.online,confirmed:flow.confirmed,trial:flow.stage==="trial",
    hasGroup:study.simpleAnalysis?.groupSummaryVersion>=1,
    hasTrackSummary:study.simpleAnalysis?.trackSummaryVersion>=1,groupValues,
    needsPaired:hasRegions&&!(study.simpleAnalysis?.groupSummaryVersion>=2),
    remove:(field,id)=>edit(field,id,"remove"),restore:(field,id)=>edit(field,id,"restore"),
    include:(field,id)=>edit(field,id,"include"),
    get canUndo(){return !!history.length;},get dirty(){return !flow.same(current,saved);},
    get pending(){return pending();},get filtersEdited(){return !!flow.read();},
    get addedCount(){return Object.values(current.includedIds).reduce((n,ids)=>n+ids.length,0);},
    get removedCount(){return Object.values(current.excludedIds).reduce((n,ids)=>n+ids.length,0);}};
};
