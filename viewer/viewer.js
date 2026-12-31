"use strict";

const $ = id => document.getElementById(id);
const study = window.GUV_STUDY;
if (!study?.fields?.length) {
  $("viewer").hidden = true;
  $("start-error").hidden = false;
} else {
  start(study);
  window.GUVReviewReady?.();
}

function start(study) {
  const size = study.preview;
  const flow=study.simpleAnalysis?window.GUVReviewFlow(study):null;
  const model=flow&&flow.stage!=="trial"&&window.self===window.top?GUVSelectionModel(study,flow):null;
  const outputParams=new URLSearchParams(location.search);
  const draftOutput=outputParams.get("shapeOutput");
  const priorShapeChoice=flow?.online&&["off","basic","cluster"].includes(draftOutput)?draftOutput:null;
  function syncShapeChoice(){
    if(!flow?.online||!model)return;
    const target=new URL(location.href),output=$("shape-mode").value;
    if(output===(study.simpleAnalysis.shapeMode||"basic"))target.searchParams.delete("shapeOutput");
    else target.searchParams.set("shapeOutput",output);
    if(target.href!==location.href)history.replaceState(history.state,"",target.href);
  }
  // Both trial and full runs defer output settings until final confirmation.
  function carryOutput(url){
    const target=new URL(eventReview?.projectURL(url)||url,location.href);
    // The trial's detail view has no Event controls. Relay its incoming choices.
    if(!eventReview&&flow?.stage==="trial"){
      for(const key of ["events","eventChange","eventGap","eventFrames","eventOverlap"])
        if(outputParams.has(key))target.searchParams.set(key,outputParams.get(key));
    }
    const output=model?$("shape-mode").value:priorShapeChoice;
    if(output)target.searchParams.set("shapeOutput",output);
    return target;
  }
  GUVWorkspace.menus();
  const bars=flow?GUVWorkspace.diameterBars(["flow-low","flow-high"],["flow-low-bar","flow-high-bar"]):null;
  const filters=$("main-filters");
  const caption=s=>window.GUVLocale?.translate(s)??s;
  function filterSummary(){
    const chip=$("filter-summary");
    if(!chip)return;
    const active=id=>$(id).checked, value=id=>$(id).value, en=window.GUVLocale?.language==="en";
    const lo=Number(value("flow-low")),hi=Number(value("flow-high"));
    const saved=state.field.smartTuning?.selected?.sensitivity;
    const labels=[
      Number.isFinite(saved)?(en?"Saved sensitivity ":"已用灵敏度 ")+saved:"",
      lo||hi?(lo||0)+"–"+(hi||"∞")+" "+state.field.spatialUnit:(en?"All sizes":"不限大小"),
      active("flow-clear")?(en?"Clear only":"仅清晰单球"):(en?"All shapes":"不限形状"),
      value("flow-admission")!=="off"?$("flow-admission").selectedOptions[0]?.textContent:"",
      (en?"Linking ":"断轨接回 ")+value("tracking-strength")+"/12",
      active("top-enabled")?caption(GUVReliable.ruleLabel(flow.getTop())):""
    ];
    chip.textContent=labels.filter(Boolean).join("   ·   ");
  }
  function expandFilters(show){
    // Embedded reports keep their inline filters. In desktop review both
    // links lead to a single panel and preserve the same live settings.
    if(filters.closest("#review-expert")){
      if($("review-expert").hidden===show)$("flow-tune").click();
      return;
    }
    filters.hidden=!show;
    $("toggle-filters").setAttribute("aria-expanded",String(show));
    $("toggle-filters").textContent=show?"收起筛选":"筛选与追踪 ▾";
    $("filter-summary").hidden=show;
    $("filter-summary").setAttribute("aria-expanded",String(show));
  }
  $("toggle-filters").onclick=()=>expandFilters(filters.hidden);
  $("filter-summary").onclick=()=>expandFilters(true);
  expandFilters(false);
  window.addEventListener("guv-language",()=>{
    if(!state.field)return;
    if(flow)filterSummary();
    paintAll();
    if($("profile").open)drawTrace();
    if(!$("figures").hidden && flow)renderTrend();
  });
  if(model)$("profile").open=location.hash==="#profile";
  let roster=null,eventReview=null,motionReview=null,contourEditor=null;
  const onlySelected=()=>!!flow&&$("open-filter").value==="selected";
  if(!flow)$("open-filter").querySelector('[value="selected"]').remove();
  let preferredTrack=null;
  let previewPerNative = 1;
  let previewPerUnit = 1;
  const fields = new Map();
  const index = new Map();
  for (const field of study.fields) {
    field.hasCenterMeasurements = Boolean(field.centerLabel);
    field.series = GUVReviewData.trackIndex(field.frames, item => {
      if (item[17]) field.hasCenterMeasurements = true;
      index.set(item[0], field);
      return item[0];
    });
    field.fixed = field.cohort ?? Array.from(field.series.keys()).filter(id => /_G\d+$/.test(id)).sort();
    field.identities = new Map((field.openIdentity || []).map(item => [item.id,item]));
    fields.set(field.key, field);
  }

  const state = {
    field: study.fields[0], time: Math.min(17,study.fields[0].frames.length-1), ref: 0, id: study.fields[0].fixed[0],
    channel: "mix", compare: !model, page: "viewer", timer: null,
    draft: null, pick: false,
  };
  let updateRegionSample=()=>{},applyRegionSettings=()=>{},regionBlocked=false;
  let windowPreview,expert,bands,topTable,topControls,showStrength,unfinishedRange=null,updateFlow=()=>{};
  let poolButton=()=>{},poolLocked=false;
  let regionEvidence=null;
  const activeIdentities=new WeakMap(),originalTracks=new WeakMap();let activeSelection=null;
  let bracketRows=[],measureRows=[],rimRows=[];
  const identityReview=window.GUVIdentityCheck?.mount((i,o)=>{
    stopPlayback();setFrame(i);selectTrack(publicId(o),true);
  });
  const tailLabels={
    visible:"原位仍有相似结构，可能漏检",
    other_id:"相似位置出现其他编号，需核对是否换号",
    crowded:"邻近目标干扰，身份难确认",
    edge:"靠近视野边缘，可能移出",
    quiet:"原位多帧未见信号，无法区分消失、移开或变暗",
    field_loss:"后续画面缺少有效参照，请检查通道或对焦",
    uncertain:"证据不足，无法判断"
  };
  const tailOrder=Object.keys(tailLabels);
  let tailRows=[];
  function prepareTails(field){
    const frames=new Map(field.frames.map((f,i)=>[f.sourceFrame,i]));
    const audit=field.tailAudit;
    tailRows=Object.entries(audit?.version===1?audit.tracks:{}).map(([id,row])=>
      ({...row,id,a:frames.get(row.last),b:frames.get(row.frame)}))
      .filter(r=>r.a<r.b&&Object.hasOwn(tailLabels,r.status)&&(originalTracks.get(field)?.series||field.series).has(r.id))
      .sort((a,b)=>tailOrder.indexOf(a.status)-tailOrder.indexOf(b.status)||(b.observed||0)-(a.observed||0)||a.a-b.a||a.id.localeCompare(b.id));
  }
  function updateTails(pending){
    const ready=tailRows.length>0&&!pending&&!activeSelection?.identityPreview;
    $("inspect-tail").hidden=!ready;
    $("tail-download").hidden=!ready||!model;
    const row=ready&&tailRows.find(r=>r.id===state.id);
    $("tail-note").hidden=!row;
    if(!ready)return;
    $("inspect-tail").textContent="检查提前消失的轨迹（"+tailRows.length+" 条）";
    if(row){
      const hint=row.candidateId?" · "+row.candidateId:"";
      const tag={visible:"疑似漏检",other_id:"疑似换号",crowded:"邻球干扰",edge:"可能移出视野",
        quiet:"原位未见信号",field_loss:"需检查画面",uncertain:"证据不足"};
      const note=$("tail-text");
      note.textContent=(tag[row.status]||tailLabels[row.status])+hint;
      note.tabIndex=0;
      note.dataset.tip="最后实测第 "+row.last+" 帧 · "+tailLabels[row.status]+hint+
        (row.checked.length?"\n"+(row.native?"按原图局部":"按定位预览图")+"核查后续 "+row.checked.length+" 帧，外观相似 "+row.similar+" 帧。":
          "。缺少可比较的图像证据，请对照原图。");
      $("tail-jump").textContent="对照第 "+row.last+" 和 "+row.frame+" 帧";
    }
  }
  function inspectTail(row){
    if(!row||$("inspect-tail").hidden)return;
    stopPlayback();
    $("open-filter").value=roster?"roster":"all";
    $("follow").checked=true;
    state.ref=row.a;
    state.compare=true;
    state.time=row.b;
    sizePage=Math.floor(state.time/PAGE_SIZE);
    selectTrack(row.id,true);
  }
  $("inspect-tail").onclick=()=>{
    const i=tailRows.findIndex(r=>r.id===state.id&&state.compare&&state.time===r.b&&state.ref===r.a);
    inspectTail(tailRows[i<0?0:(i+1)%tailRows.length]);
  };
  $("tail-jump").onclick=()=>inspectTail(tailRows.find(r=>r.id===state.id));
  $("tail-download").onclick=()=>{
    if(!model||$("tail-download").hidden)return;
    const {write,save}=model.csvFile(state.field.key+"_轨迹末端核查.csv");
    write(["视野","原始编号","最后实测帧","对照帧","定位通道核查提示（非消失判定）","候选编号","核查帧号","外观相似帧数","结束前实测帧数","核查图像"]);
    for(const r of tailRows)write([state.field.key,r.id,r.last,r.frame,tailLabels[r.status],r.candidateId,r.checked.join(" "),r.similar,r.observed,r.checked.length?(r.native?"原分辨率局部":"定位预览图"):"未核查"]);
    save();
  };

  const publicId=o=>activeSelection?.label.get(o)||o[0];
  function refreshIdentityView(){
    const f=state.field,pick=activeSelection=flow.selection(f),ids=pick.replay.ids,previous=activeIdentities.get(f);
    if(previous===ids)return;
    activeIdentities.set(f,ids);
    if(!previous&&!pick.identityPreview)return;
    const old=f.frames[state.time]?.lookup?.get(state.id),identities=new Map();
    if(!originalTracks.has(f))originalTracks.set(f,{series:f.series,fixed:f.fixed,identities:f.identities});
    for(const id of f.series.keys())if(index.get(id)===f)index.delete(id);
    if(!pick.identityPreview){
      const saved=originalTracks.get(f);
      f.series=saved.series;f.fixed=saved.fixed;f.identities=saved.identities;
      f.series.activate();
      for(const id of f.series.keys())index.set(id,f);
      state.id=old?.[0]||state.id;
      updateSuggestions();return;
    }
    const series = GUVReviewData.trackIndex(f.frames, (o,t,i) => {
      const id = pick.label.get(o);
      index.set(id, f);
      if (!identities.has(id)) identities.set(id, {
        id, number:Math.abs(ids[t][i]), provisional:true, possibleNumbers:[], first:t, last:t, frames:0
      });
      const record = identities.get(id);
      record.last = t;
      record.frames++;
      record.provisional &&= ids[t][i]<0;
      return id;
    });
    f.series=series;f.fixed=[...series.keys()].sort();f.identities=identities;
    state.id=(old&&pick.label.get(old))||state.id;
    updateSuggestions();
  }
  const views = [
    {canvas: $("reference-canvas"), reference: true, zoom: 1, center: [size/2, size/2]},
    {canvas: $("main-canvas"), reference: false, zoom: 1, center: [size/2, size/2]},
  ];
  const assets = new Map();
  const blends = new Map();
  const storageKey = `guv-review:${study.study}:v1`;
  const reviewerKey = storageKey + ":name";
  const types = Array.from($("review-type").options, o => o.value);
  let notes = [];
  let persistence = true;
  let noteStore=null,bookmarkStore=null;

  const make = (tag, text, className) => {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const option = (value, text) => new Option(text, value);
  const numberFormats = [0,1,2].map(places => new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: places, maximumFractionDigits: places,
  }));
  const format = (value, places = 1) => value == null ? "—" :
    typeof value === "number" ? numberFormats[places].format(value) : value.toLocaleString("zh-CN");
  const byFrame = field => field.frames[0].minute == null;
  const timeAxis = field => {
    const last = field.frames.at(-1).minute;
    if (last == null) return {factor: 1, unit: "帧"};
    if (last < 2) return {factor: 60, unit: "s"};
    if (last < 60) return {factor: 1, unit: "min"};
    return {factor: 1/60, unit: "h"};
  };
  const timeline = field => {
    const factor = timeAxis(field).factor;
    return field.frames.map((f,i) => f.minute == null ? i : f.minute*factor);
  };
  const label = frame => `第 ${frame + 1} 帧`;
  const sourceLabel = (field, t) => `${!field.format || field.format === "CZI" ? "CZI " : "原始"}第 ${field.frames[t].sourceFrame ?? t+1} 帧`;
  const sourceDetail = (field, t) => [sourceLabel(field,t),field.frames[t].sourceFile].filter(Boolean).join(" · ");
  const sizeUnit = field => field.spatialUnit ?? "µm";
  const outlineDiameter = o => o?.[4] ?? o?.[16] ?? 0;
  const hasCoordinates = center => Number.isFinite(center?.x) && Number.isFinite(center?.y);
  const intensityUnit = field => field.signalUnit ?? "ADU";
  const pixelScale = field => field.pixelScale ?? field.pixelUm ?? 1;
  const maxDiameter = field => Math.max(290,Math.max(field.width,field.height)*pixelScale(field));
  const short = id => id.includes("_G") ? id.split("_").at(-1) : id.split("_").slice(2).join("");
  const toPreview = x => (x + .5) * previewPerNative - .5;
  const toNative = x => (x + .5) / previewPerNative - .5;
  const clamp = (x, minimum, maximum) => Math.min(maximum, Math.max(minimum, x));
  const frameFor = view => view.reference ? state.ref : state.time;
  const present = t => state.field.frames[t].lookup.get(state.id);
  function nearestObservation(id,t) {
    return state.field.series.nearest(id,t);
  }
  function updateSuggestions() {
    const input = $("lookup");
    if (document.activeElement !== input) return;
    const ids = GUVReviewData.suggestions(index, state.field, input.value);
    $("ids").replaceChildren(...ids.map(id => option(id,id)));
  }
  function missingLabel(id,t) {
    const at=nearestObservation(id,t);
    const detail=!activeSelection?.identityPreview&&flow&&flow.same(flow.previewSettings().relink,flow.def.relink)
      ?GUVStability.missingReason(state.field,id,state.field.frames[t].sourceFrame):"";
    return "本帧没有该编号的实测记录"+(detail?" · "+detail:"")+(at<0?"":"，最近实测在第 "+state.field.frames[at].sourceFrame+" 帧");
  }
  function offerInspection(id) {
    const button=$("inspect-missing");
    button.hidden=!id;
    button.dataset.track=id||"";
    if(id){
      const t=nearestObservation(id,state.time);
      button.textContent=t>=0&&t!==state.time?"对照第 "+state.field.frames[t].sourceFrame+" 帧的 "+short(id):"对照原图查看 "+short(id);
    }
  }
  const isCompare = () => state.compare && state.field.frames.length > 1;
  const channels = field => field.channels ?? [{id:0,name:field.egfpLabel || "EGFP"}];
  function coreSignal(object,index,legacy){
    if(!object?.[13])return object?.[12]>0?null:object?.[legacy];
    const values=object[13][$("trace-channel").value];
    return GUVSignalColumns.coreValid(values,object[3])?values[index]:null;
  }
  const rawSignal = object => coreSignal(object,0,5);
  const ratioSignal = object => coreSignal(object,4,7);
  function regionalSignal(object,index){
    const values=object?.[25]?.[$("trace-channel").value];
    return GUVSignalColumns.regionValid(values,index)?values[index]:null;
  }
  const PAGE_SIZE = 25;
  let sizePage = 0;
  let renderedSizePage = null;
  let trendPage = 0;
  function contourValue(o, area) {
    // Old circle exports contain a tracking outline, which may be provisional.
    if (!o || (state.field.circleSize && o.length<=20)) return null;
    return area?GUVReliable.area(o,false):GUVReliable.diameter(o,false);
  }
  function measuredDiameter(o){return GUVReliable.diameter(o,state.field.circleSize);}
  function measuredArea(o){return GUVReliable.area(o,state.field.circleSize);}
  function circleValue(o, area) {
    if (state.field.circleSize&&o?.[14]!=="原图人工自由轮廓") return area?measuredArea(o):measuredDiameter(o);
    const r = o?.[18]?.[2];
    if (!Number.isFinite(r) || !o[14]?.startsWith("原图")) return null;
    const radius = r*pixelScale(state.field);
    return area ? Math.PI*radius*radius : 2*radius;
  }
  function metricValue(o) {
    if(o&&onlySelected()&&!activeSelection?.keep.has(o))return null;
    switch ($("metric").value) {
      case "5": return rawSignal(o);
      case "whole": return regionalSignal(o,10);
      case "mem": return regionalSignal(o,0);
      case "inner": return regionalSignal(o,5);
      case "7": return ratioSignal(o);
      case "4": return measuredDiameter(o);
      case "11": return measuredArea(o);
      case "contourD": return contourValue(o,false);
      case "contourA": return contourValue(o,true);
      case "circleD": return circleValue(o,false);
      case "circleA": return circleValue(o,true);
    }
    return null;
  }
  function shapeStatus(o) {
    const quality=o?.[24], labels=state.field.shapeQuality?.reasons;
    if (!labels || !quality) return '';
    const mode=flow?.getShape(),decision=GUVStrict.evaluate(quality,mode?.clearOnly?mode.clearStrictness:"standard");
    if (decision.keep) return '形态合格';
    return '形态排除 · '+ (decision.reasons.map(code=>labels[code] || GUVStrict.reasonNames[code] || code).join('、')||'缺少清晰单球证据');
  }

  function sizeStatus(o) {
    if (!o) return "未定位";
    if (measuredDiameter(o)===null && contourValue(o,false) != null)
      return "轮廓已测 · " + (o[14] || "当前策略尺寸缺测");
    return measuredDiameter(o)===null ? "实测尺寸缺测" : o[14] || "已测";
  }

  function membraneChannel(field) {
    if(!field.hasMembrane)return null;
    if(Number.isInteger(field.membraneChannel)){
      return field.membraneChannel===field.brightfield||field.membraneChannel===field.primary?null:field.membraneChannel;
    }
    // Older studies stored only a label and the tracking locator. A locator
    // explicitly set to brightfield must never be tinted as a membrane.
    const named=(field.channels||[]).filter(c=>field.membraneLabel&&c.name===field.membraneLabel&&
      c.id!==field.brightfield&&c.id!==field.primary);
    if(named.length===1)return named[0].id;
    if(Number.isInteger(field.brightfield))return null;
    return field.locator;
  }

  function imagePath(field, t, channel) {
    if (field.channels) {
      if (channel==="egfp") channel=`c${field.primary}`;
      if (channel==="at647") channel=`c${membraneChannel(field)}`;
      if (!field.frames[t].images.includes(Number(channel.slice(1)))) return null;
    }
    return `frames/${field.key}/${String(t + 1).padStart(2, "0")}_${channel}.webp`;
  }

  function asset(path) {
    if (!path) return {status:"unavailable"};
    let entry = assets.get(path);
    if (entry) assets.delete(path);
    else {
      const image = new Image();
      entry = {image, status: "loading"};
      image.onload = () => { entry.status = "ready"; paintAll(); };
      image.onerror = () => { entry.status = "error"; paintAll(); };
      image.src = path;
    }
    assets.set(path, entry);
    if (assets.size > 14) assets.delete(assets.keys().next().value);
    return entry;
  }

  function frameAsset(field, t, channel=state.channel) {
    const bfMix=channel==="bright-mix";
    if (channel !== "mix"&&!bfMix) return asset(imagePath(field,t,channel));
    const key = `${field.key}:${t}:${channel}`;
    if (blends.has(key)) {
      const result = blends.get(key);
      blends.delete(key);
      blends.set(key,result);
      return result;
    }
    const a = asset(imagePath(field,t,bfMix?"c"+field.brightfield:"at647")), g = asset(imagePath(field,t,"egfp"));
    if (a.status === "unavailable" || g.status === "unavailable") return {status:"unavailable"};
    if (a.status === "error" || g.status === "error") return {status: "error"};
    if (a.status !== "ready" || g.status !== "ready") return {status: "loading"};
    const tint = (source, color) => {
      const buffer = document.createElement("canvas");
      buffer.width = buffer.height = size;
      const context = buffer.getContext("2d");
      context.drawImage(source,0,0);
      context.globalCompositeOperation = "multiply";
      context.fillStyle = color;
      context.fillRect(0,0,size,size);
      context.globalCompositeOperation = "source-over";
      return buffer;
    };
    const image = tint(a.image,bfMix?"#dfdfdf":"#ff00ff");
    const context = image.getContext("2d");
    const green=tint(g.image,"#00ff00");
    if(bfMix){
      // Compress midtones only in the overlay. Canvas compositing also
      // works on local file URLs where reading image pixels is restricted.
      const signal=green.getContext("2d");
      signal.globalCompositeOperation="multiply";
      for(let n=0;n<3;n++)signal.drawImage(g.image,0,0);
      context.globalCompositeOperation="screen";
    }else context.globalCompositeOperation="lighter";
    context.drawImage(green,0,0);
    context.globalCompositeOperation = "source-over";
    const entry = {image, status: "ready"};
    blends.set(key,entry);
    if (blends.size > 8) blends.delete(blends.keys().next().value);
    return entry;
  }

  const experimentPage=flow&&window.GUVExperimentReview?.(study,flow);
  if(flow?.confirmed&&study.simpleAnalysis?.topN&&study.simpleAnalysis.rankingVersion!==GUVQuality.version
      &&$("legacy-ranking-notice"))$("legacy-ranking-notice").hidden=false;
  function showPage(page) {
    state.page = page;
    if(experimentPage)experimentPage.switchPage(page);
    for (const value of ["viewer", "figures", "reviews"]) $(value).hidden = value !== page;
    document.querySelectorAll("[data-page]").forEach(btn => {
      if (btn.dataset.page === page) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    if (page === "reviews") renderReviews();
    if (flow&&page==="figures"){trendPage=Math.floor(state.time/50);renderTrend();}
    if (page !== "viewer") stopPlayback();
    window.scrollTo(0, 0);
  }

  function resetViews() {
    for (const view of views) {
      view.zoom = 1;
      view.center = [size/2, size/2];
    }
  }

  // Only the initial display is density-aware. An explicit preference
  // always wins and the checkbox reflects what is actually drawn.
  let labelPreference=null;
  $("labels").addEventListener("change",()=>{labelPreference=$("labels").checked;});
  function setField(key, time) {
    stopPlayback();
    state.field = fields.get(key);
    previewPerNative = size / state.field.native;
    previewPerUnit = previewPerNative / pixelScale(state.field);
    state.ref = state.field.referenceIndex ?? 0;
    state.time = clamp(time ?? state.ref, 0, state.field.frames.length - 1);
    $("labels").checked=labelPreference??(state.field.frames[state.time].objects.length<=120);
    state.id = state.field.fixed[0];
    if(roster){
      const pick=flow.selection(state.field);
      const firstInFrame=frame=>frame.objects.find(o=>pick.keep.has(o));
      const first=firstInFrame(state.field.frames[state.time])||firstInFrame(state.field.frames.find(firstInFrame)||{objects:[]});
      state.id=first?pick.label.get(first)||first[0]:state.id;
    }
    preferredTrack=null;
    const membrane=membraneChannel(state.field);
    const hasMix=state.field.hasMembrane&&(!state.field.channels||Number.isInteger(membrane));
    const locateBF=Number.isInteger(state.field.brightfield)&&state.field.locator===state.field.brightfield;
    state.channel = hasMix ? "mix" : "egfp";
    if (locateBF || state.field.smartLocator && !hasMix && state.field.locator!==state.field.primary)
      state.channel=`c${state.field.locator}`;
    const available=state.field.imageChannels||channels(state.field);
    const images=available.map(c=>option(state.field.channels?`c${c.id}`:"egfp",c.name));
    if (Number.isInteger(state.field.brightfield)&&state.field.brightfield!==state.field.primary) {
      const bf=state.field.brightfield;
      if(!available.some(c=>c.id===bf))images.push(option("c"+bf,state.field.brightfieldLabel||"明场"));
      images.push(option("bright-mix","明场与主通道叠加"));
    }
    if (hasMix) {
      images.unshift(option("mix","主通道与膜通道叠加"));
      if (!available.some(c=>c.id===membrane))
        images.push(option("at647",state.field.membraneLabel || "膜通道"));
    }
    if (state.field.channels && state.channel==="egfp") state.channel=`c${state.field.primary}`;
    $("image-channel").replaceChildren(...images);
    $("image-channel").value=state.channel;
    const gray=GUVSignalColumns.brightfieldOnly(state.field);
    const mixedBF=Number.isInteger(state.field.brightfield)&&!gray;
    $("brightfield-note").hidden=!gray;
    $("acquisition-tip").textContent=gray?"本视野仅记录了明场。":
      mixedBF?"点击明场只切换图像，定量曲线保留荧光通道。":"点击通道名，同步切换定量曲线";
    if(mixedBF)$("image-channel").dataset.tip="切换图像不会改变定量通道。叠加时用绿色显示主通道，淡化较弱的背景。比较强度请查看单通道和原始读数。";
    else delete $("image-channel").dataset.tip;
    $("trace-channel").replaceChildren(...channels(state.field).map(c=>option(c.id,c.name)));
    $("trace-channel").value=state.field.primary ?? 0;
    $("edit-x").max = state.field.width-1;
    $("edit-y").max = state.field.height-1;
    $("edit-d").max = maxDiameter(state.field);
    const sizes = sizeUnit(state.field);
    $("fit-circle").checked = Boolean(state.field.circleSize);
    $("auto-review-link").hidden = !state.field.autoReview;
    const openField=state.field.cohortMode==="all_frames";
    prepareTails(state.field);
    bracketRows=[];
    measureRows=[];
    rimRows=[];
    for(const [t,frame] of state.field.frames.entries()){
      for(const o of frame.objects)if(o[24]?.competingRims||o[24]?.crossingEdge)rimRows.push({t,o});
    }
    $("inspect-rims").hidden=!rimRows.length;
    $("inspect-rims").textContent="核对可疑轮廓（"+rimRows.length+" 处）";
    if(state.field.bracketRecovery?.added||state.field.localRecovery?.ringGap?.added||state.field.localRecovery?.boundaryRetry?.measured){
      state.field.frames.forEach((fr,t)=>fr.objects.forEach(o=>{
        if(o[9]?.includes("双端实测"))bracketRows.push({t,o});
        else if(o[9]?.includes("外缘复测"))measureRows.push({t,o});
      }));
    }
    $("inspect-measure").hidden=!measureRows.length;
    $("inspect-measure").textContent="查看外缘复测（"+measureRows.length+" 处）";
    $("inspect-bracket").hidden=!bracketRows.length;
    $("inspect-bracket").textContent="查看补回的帧（"+bracketRows.length+" 处）";
    $("open-filter-label").hidden=!openField&&!flow;
    $("open-filter").querySelector('[value="uncertain"]').hidden=!openField;
    if(!openField&&$("open-filter").value==="uncertain")$("open-filter").value="visible";
    $("cohort-map-link").hidden = openField || (!state.field.enrollAll && state.field.candidateMode !== "multiscale");
    for (const [id,file] of [["open-count-link","逐帧全场计数.csv"],["open-event-link","逐帧身份事件.csv"]]) {
      const a=$(id);
      a.hidden=!openField||(id==="open-count-link"&&flow&&!flow.confirmed);
      if (!a.hidden) a.href="results/"+file;
      else a.removeAttribute("href");
    }
    const signal = intensityUnit(state.field);
    const calibrated=sizes!=="px"&&state.field.pixelScale>0;
    const scaleNote=calibrated?"本视野标定为 "+Number(state.field.pixelScale.toPrecision(6))+" µm/px，直径以 µm 表示，面积以 µm² 表示。":
      "本次分析未采用物理标定。直径用原图像素 px，面积用 px²。重新导入时，双击数据源打开「通道与空间标定」，检查自动值或填写已知的 µm/px。";
    for(const [id,limit] of [["flow-low","下限"],["flow-high","上限"]]){
      const tip=scaleNote+"\n按正式统计的实测等效直径筛选。固定编号只看入组帧，逐帧模式逐帧判断。设定范围时，缺测不通过。填 0 不限"+limit+"，画面缩放不影响数值。";
      $(id).dataset.tip=$(id+"-bar").dataset.tip=tip;
    }
    $("flow-unit").dataset.tip=scaleNote;
    $("measured-diameter").dataset.tip=scaleNote+"\n等效直径 = 2 × √(实测截面积 ÷ π)。按所选面积边界计算，与大小筛选使用同一数值。";
    $("edit-size-label").textContent = `建议等效直径（${sizes}）`;
    const onlyCircle=state.field.circleSize&&!state.field.frames.some(fr=>Object.values(fr.manualContours||{}).some(m=>!m.circle));
    const diameterName=onlyCircle ? "拟合圆直径" : "等效直径";
    const areaName=onlyCircle ? "拟合圆面积" : "面积";
    $("trace-diameter-label").textContent = `${diameterName}（${sizes}）`;
    $("trace-area-label").textContent = `${areaName}（${sizes}²）`;
    $("alt-diameter-label").textContent = `${state.field.circleSize ? "轮廓等效直径":"拟合圆直径"}（${sizes}）`;
    $("alt-area-label").textContent = `${state.field.circleSize ? "轮廓面积":"拟合圆面积"}（${sizes}²）`;
    $("trace-radius-label").textContent = `固定核心半径（${sizes}）`;
    const {segmentationLabel, centerLabel, hasCenterMeasurements} = state.field;
    const methods = [state.field.areaBoundaryLabel && `计算面积的边界 · ${state.field.areaBoundaryLabel}`,
      segmentationLabel && `分割策略 · ${segmentationLabel}`, centerLabel && `圆心方法 · ${centerLabel}`].filter(Boolean);
    const calibration=state.field.smartTuning?.reuse;
    const calibrationFlag=$("calibration-flag");
    calibrationFlag.hidden=!["reused","recalibrated"].includes(calibration?.decision);
    calibrationFlag.textContent=calibration?.decision==="reused"?"已沿用校准":"已重新校准";
    calibrationFlag.dataset.tip=calibration?.reason||"当前视野使用代表帧核对定位方法。";
    if(calibration?.decision==="reused") methods.push("校准 · 已核查并沿用"+(calibration.source||"已有参数"));
    if(calibration?.decision==="recalibrated") methods.push("校准 · 已重新校准");
    if(state.field.localRecovery?.positionSearch?.added)methods.push("按已知位置补找 · "+state.field.localRecovery.positionSearch.added+" 条候选");
    if(state.field.localRecovery?.added)methods.push("原图局部补找 · 全段新增 "+state.field.localRecovery.added+" 条实测");
    if(state.field.localRecovery?.ringGap?.added)methods.push("其中环边双端补测 "+state.field.localRecovery.ringGap.added+" 条实测");
    if(state.field.bracketRecovery?.enabled)methods.push("双端原图补测 · "+(state.field.bracketRecovery.added||0)+" 个球帧");
    $("strategy-info").textContent = methods.join("　");
    $("strategy-info").title=calibration?.reason||"";
    $("strategy-info").hidden = methods.length === 0;
    const summary = state.field.trackingSummary;
    const sequence = $("sequence-summary");
    sequence.hidden = !summary?.enabled || state.field.frames.length < 2;
    sequence.textContent = sequence.hidden ? "" :
      `整段追踪共定位 ${summary.located} / ${summary.possible} 个编号帧，其中补回 ${summary.idsRecovered} 个编号的 ${summary.added} 个位置。仍缺测 ${summary.possible-summary.located} 个位置。`;
    const reasons=$("strategy-reasons");
    reasons.replaceChildren();
    const decisions=state.field.selectionReport || {};
    for (const [key,title] of [["candidate","入组候选检测"],["outline","轮廓分割"]]) {
      const report=decisions[key];
      if (!report) continue;
      const row=document.createElement("p");
      row.textContent=title+" · "+report.selected_label+" · "+format(report.total_seconds,2)+" 秒。"+report.reason;
      reasons.appendChild(row);
    }
    $("strategy-decision").hidden=!reasons.childElementCount;
    $("center-toggle").hidden = !hasCenterMeasurements;
    $("center-table").hidden = !hasCenterMeasurements;
    const metric = $("metric");
    const selectedMetric=metric.value;
    const metrics=[
      ["5", GUVSignalColumns.name("core","mean",state.field)+" · "+signal],
      ...(state.field.regionFluorescence ? (state.field.regionFluorescence.version>=3?["whole","mem","inner"]:["mem","inner"])
        .map(key=>[key,GUVSignalColumns.name(key,"mean",state.field)+" · "+signal]):[]),
      ["4", `${diameterName}（${sizes}）`], ["11", `${areaName}（${sizes}²）`],
      ...(state.field.circleSize ?
        [["contourD",`轮廓等效直径（${sizes}）`],["contourA",`轮廓面积（${sizes}²）`]] :
        [["circleD",`拟合圆直径（${sizes}）`],["circleA",`拟合圆面积（${sizes}²）`]]),
    ];
    if (state.field.relative !== false) metrics.push(["7",GUVSignalColumns.brightfieldOnly(state.field)?"固定核心灰度比 I/I₀":"固定核心 F/F₀"]);
    metric.replaceChildren(...metrics.map(([value,title])=>option(value,title)));
    if (metrics.some(([value])=>value===selectedMetric)) metric.value=selectedMetric;
    sizePage=Math.floor(state.time/PAGE_SIZE);
    const headers=["源帧",`轮廓面积（${sizes}²）`,`轮廓等效直径（${sizes}）`,
      `拟合圆面积（${sizes}²）`,`拟合圆直径（${sizes}）`,`待复核估计直径（${sizes}）`,"测量状态"];
    const sizeHead=make("tr");
    sizeHead.append(...headers.map(title=>make("th",title)));
    $("size-head").replaceChildren(sizeHead);
    $("signal-note").hidden = signal === "ADU" || !state.field.signalNote;
    $("signal-note").textContent = state.field.signalNote ?? "";
    $("field").value = key;
    $("lookup").value = "";
    $("search-status").textContent = "";
    $("reference-frame").replaceChildren(...state.field.frames.map((f, t) => option(t, sourceDetail(state.field,t))));
    resetViews();
    renderGallery();
    refresh();
  }

  function setFrame(t) {
    if (!Number.isFinite(t)) { refresh(); return; }
    state.time = clamp(Math.round(t), 0, state.field.frames.length - 1);
    if(onlySelected())$("search-status").textContent="";
    sizePage=Math.floor(state.time/PAGE_SIZE);
    refresh();
  }

  // View-only warning for a local pair that temporarily resolves as one outline.
  // Evaluate once per selected trajectory, outside the scoring and measurement paths.
  let lastContact=null;
  function showContactCheck(field,id){
    const button=$("contact-check");
    if(!button)return;
    if(lastContact?.field===field&&lastContact.id===id&&lastContact.labels===activeSelection.label)return;
    lastContact={field,id,labels:activeSelection.label};
    button.hidden=true;
    const scale=field.pixelScale||(field.spatialUnit==="px"?1:null),frames=field.frames;
    if(!id||!(scale>0))return;
    for(let t=0;t+2<frames.length;t++){
      const a=frames[t].lookup.get(id);
      if(!a||!(a[23]>0))continue;
      for(const b of frames[t].objects){
        if(b===a||!(b[23]>.55*a[23]&&b[23]<1.8*a[23]))continue;
        const r=(a[23]+b[23])/(4*scale);
        if(Math.abs(a[1]-b[1])>2.5*r||Math.hypot(a[1]-b[1],a[2]-b[2])>2.5*r)continue;
        const x=(a[1]+b[1])/2,y=(a[2]+b[2])/2;
        const near=f=>f.objects.filter(o=>(o[1]-x)**2+(o[2]-y)**2<3.24*r*r);
        if(near(frames[t]).length!==2)continue;
        for(let k=t+1;k<frames.length&&k<=t+9;k++){
          if(frames[k].sourceFrame!==frames[t].sourceFrame+k-t)break;
          const group=near(frames[k]);
          if(group.length===1&&Math.hypot(group[0][1]-x,group[0][2]-y)<.9*r)continue;
          if(group.length===2&&k>t+1){
            button.textContent="疑似重叠 · 回看第 "+frames[t].sourceFrame+"–"+frames[k].sourceFrame+" 帧";
            button.hidden=false;
            button.onclick=()=>{stopPlayback();setFrame(t);selectTrack(id,true);};
            return;
          }
          break;
        }
      }
    }
  }

  function selectTrack(id, reveal=false) {
    if(onlySelected()){
      const row=state.field.frames[state.time].lookup.get(id);
      if(!activeSelection.keep.has(row)){
        if(!reveal){
          $("search-status").textContent=id+" 本帧未入选（"+(row?"已定位，"+activeSelection.reason(row):missingLabel(id,state.time))+"）。";
          offerInspection(id);
          return;
        }
        $("open-filter").value="all";
      }
    }
    preferredTrack=onlySelected()?id:null;
    roster?.followPick();
    state.id = id;
    $("lookup").value = id;
    $("search-status").textContent = "";
    refresh();
  }

  function timeStamp(t) {
    const minute = state.field.frames[t].minute;
    if (minute == null) return `帧 ${state.field.frames[t].sourceFrame}`;
    const {factor,unit} = timeAxis(state.field);
    return `${state.field.timeSource?.includes("估算") ? "约 " : ""}${format(minute*factor, 2)} ${unit}`;
  }

  function admittedIds(frame) {
    return [...new Set(frame.objects.filter(o=>activeSelection.keep.has(o)).map(publicId))];
  }

  function highlightTrack() {
    const frame = state.field.frames[state.time];
    const mode=$("open-filter").value;
    const missing=state.id&&!frame.lookup.has(state.id)&&state.field.series.has(state.id)?state.id:null;
    if(roster&&(mode==="roster"||mode==="roster-frame")){
      $("track-list-status").hidden=true;
      offerInspection(missing);
      return;
    }
    let fixed = state.field.fixed;
    if(onlySelected())fixed=admittedIds(frame);
    else if ((state.field.cohortMode==="all_frames"||flow) && mode!=="all") {
      fixed=frame.objects.filter(o=>mode==="visible" || (activeSelection?activeSelection.signed.get(o)<0:o[8]==="身份待定")).map(publicId);
    }
    const frameExtras = frame.objects.filter(it => it[8] === "补样").map(publicId);
    const extras = !onlySelected()&&$("include-supp").checked ? frameExtras : [];
    const visibleIds=[...new Set([...fixed,...extras])];
    const status=$("track-list-status");
    status.hidden=!onlySelected();
    const skipped=onlySelected()&&preferredTrack&&preferredTrack!==state.id?preferredTrack:null;
    offerInspection(onlySelected()?skipped:missing);
    if(onlySelected()){
      const previous=skipped&&frame.lookup.get(skipped);
      const why=skipped?(previous?"已定位，本帧未入选（"+activeSelection.reason(previous)+"）":missingLabel(skipped,state.time)):"";
      status.textContent=activeSelection.pending?"对照帧尚未载入，入选名单待计算":(visibleIds.length?"本帧入选 "+visibleIds.length+" 颗":"本帧没有入选的 GUV")+
        (skipped?"。"+short(skipped)+" "+why+(state.id?"。当前显示 "+short(state.id):""):"");
    }
    if(roster&&(mode==="roster"||mode==="roster-frame"||onlySelected()))return;
    const trackBtns = visibleIds.map(id => {
      const hit = frame.lookup.get(id);
      const button = make("button", short(id),
        hit?.[8] === "补样" ? "supplement" : hit ? "present" : "missing");
      button.dataset.id = id;
      button.title = `${id} · ${rawSignal(hit)!=null ? `${format(rawSignal(hit))} ${intensityUnit(state.field)}` : "当前帧缺测"}`;
      button.setAttribute("aria-pressed", String(id === state.id));
      return button;
    });
    $("track-list").replaceChildren(...trackBtns);
  }

  function renderGallery() {
    if ($("gallery").hidden) return;
    const buttons = state.field.frames.map((frame, t) => {
      const button = make("button");
      button.dataset.frame = t;
      const thumb = make("img");
      thumb.alt = "";
      thumb.loading = "lazy";
      const path=imagePath(state.field,t,["mix","bright-mix"].includes(state.channel)?"egfp":state.channel);
      if (path) thumb.src=path;
      button.append(thumb, make("span", sourceLabel(state.field,t)));
      return button;
    });
    $("gallery").replaceChildren(...buttons);
  }

  function imageOnlyChannel() {
    if(!/^c\d+$/.test(state.channel))return null;
    const id=Number(state.channel.slice(1));
    return channels(state.field).some(c=>c.id===id)?null:id;
  }

  function selectAcquisitionChannel(id) {
    const quantitative=channels(state.field).some(c=>c.id===+id);
    if(!quantitative||imageOnlyChannel()!==null){
      state.channel=$("image-channel").value="c"+id;
      renderGallery();
      if(!quantitative){refresh();return;}
    }
    const input=$("trace-channel");
    input.value=String(id);
    input.dispatchEvent(new Event("change",{bubbles:true}));
  }

  function refresh() {
    const frame = state.field.frames[state.time];
    window.GUVAcquisition?.update(state.field,frame,imageOnlyChannel()??$("trace-channel").value,selectAcquisitionChannel);
    if ($("acquisition-download")) $("acquisition-download").hidden=!state.field.acquisition;
    const preferredRow=onlySelected()?frame.lookup.get(preferredTrack):null;
    const lastSelection=activeSelection;
    if(flow)refreshIdentityView();
    if(onlySelected()){
      if(activeSelection!==lastSelection)$("search-status").textContent="";
      if(preferredRow)preferredTrack=publicId(preferredRow);
      const prior=state.id;
      const canRestore=preferredTrack===prior&&model?.excludedFrame(state.field,state.time,preferredTrack);
      if(preferredTrack&&(activeSelection.keep.has(frame.lookup.get(preferredTrack))||canRestore))state.id=preferredTrack;
      else if(!activeSelection.keep.has(frame.lookup.get(prior)))state.id=admittedIds(frame)[0]||null;
      if(!preferredTrack&&state.id)preferredTrack=state.id;
      const lookup=$("lookup");
      if(document.activeElement!==lookup&&(!lookup.value||lookup.value===prior))lookup.value=state.id||"";
    }
    // The roster can move focus to a retained ID. Resolve it before the canvas,
    // comparison link, status line and signal panels read the active ID.
    const priorId=state.id;
    const draft=flow?.read(),pending=!!draft&&!flow.liveFilters(draft);
    roster?.update(activeSelection,pending);
    contourEditor?.refresh();
    updateTails(pending);
    identityReview?.show(state.field,!!activeSelection?.identityPreview);
    $("inspect-measure").hidden=!measureRows.length||!!activeSelection?.identityPreview;
    $("inspect-bracket").hidden=!bracketRows.length||!!activeSelection?.identityPreview;
    $("inspect-rims").hidden=!rimRows.length||!!activeSelection?.identityPreview;
    if(priorId!==state.id&&$("lookup").value===priorId)$("lookup").value=state.id||"";
    const compareArgs=new URLSearchParams({field:state.field.key,frame:frame.sourceFrame});
    if (state.id) compareArgs.set('guv',state.id);
    if(flow){
      const pick=activeSelection,line=pick.sizes[state.time],why=pick.reason(frame.lookup.get(state.id));
      const preview=!flow.same(flow.previewSettings(),flow.def),ranking=pick.ranking,mode=pick.stable.mode;
      const [lo,hi]=flow.previewSettings().ranges[state.field.spatialUnit]||[0,0];
      if(unfinishedRange?.field!==state.field.key){
        for(const [id,n] of [["flow-low",lo],["flow-high",hi]])if($(id).value===""||$(id).valueAsNumber!==n)$(id).value=n;
      }
      $("flow-unit").textContent=state.field.spatialUnit+" · 0 不限";
      bars.sync(state.field);
      const settings=flow.previewSettings().relink;
      const gapChange=!flow.same(settings,flow.def.relink)&&GUVStability.ringChange(state.field,settings);
      const revisit=pick.identityPreview&&state.field.localRecovery?.ringGap?.relinkAnchors;
      const bracket=revisit?"编号预览已变化。图中补测点仍属原方案，保存新版本后才会按新编号核对原图。":gapChange?"环边双端补测范围有变化。应用后将核对原图，当前显示已有实测。":GUVStability.bracketHint(state.field,mode,settings);
      $("stability-guide").textContent=pick.missingProfile?"此视野没有保存所选匹配档的编号，原图上显示已保存的匹配结果。需在桌面重新试跑。":
        pick.replay.pending?"本视野缺少可重放的接回证据，当前编号沿用已保存的设置。需在桌面重新分析。":
        (mode!=="off"&&!pick.stable.assessable?"单帧仅作形态计数，无法评估跨帧稳定性":GUVStability.hint(mode))+
        (bracket?"。"+bracket:!flow.same(flow.previewSettings().relink,flow.def.relink)||flow.previewSettings().trackingFit!==flow.def.trackingFit?"。匹配或接回参数已修改，预览沿用本版实测。应用时核对各视野的编号变化。":"。");
      $("stability-guide").hidden=!(pick.missingProfile||pick.replay.pending||mode==="trajectory"||bracket);
      $("selection-count").textContent=line.outside?"当帧清晰 "+line.clearCount+" 颗 · 本帧早于第 "+pick.windowStart+" 帧，不参与本组统计":pick.pending?"入选数待计算":(preview?"预览 · ":"")+"第 "+frame.sourceFrame+" 帧 · 入选 "+line.count+" 颗 · 当帧清晰 "+(line.clearCount??"—")+" 颗 · 检出 "+frame.objects.length+" 颗"+(mode!=="off"?" · 稳定性不足 "+line.waiting+" 颗":"")+
        (pick.windowStart&&pick.t===null?" · 从第 "+pick.windowStart+" 帧起逐帧统计":"")+
        (ranking?" · "+GUVReliable.caption(ranking)+(pick.t!==null?"（对照第 "+pick.t+" 帧）":""):
          pick.t!==null?" · 第 "+pick.t+" 帧入组 "+pick.members+" 个编号":
          state.field.frames.length>1?(pick.windowStart?" · 窗口内入选 ":" · 本视野全段入选 ")+pick.selectedIdCount+" 个编号":"");
      const recovered=frame.objects.filter(o=>o[9]?.includes("弱边缘补检")).length;
      $("frame-found").textContent=frame.objects.length;
      filterSummary();
      $("frame-clear-caption").textContent=flow.previewSettings().clearOnly?"清晰单球":"清晰单球（参考）";
      $("frame-clear").textContent=line.clearCount??"—";
      $("frame-in").textContent=line.outside?"统计前":pick.pending?"待算":line.count;
      $("frame-extra").textContent=line.outside?"第 "+pick.windowStart+" 帧开始":pick.pending?"缺少对照帧":"";
      if(mode==="trajectory"){
        const supported=frame.objects.filter(o=>pick.keep.has(o)&&pick.stable.code(o)==="track_support").length;
        $("selection-count").textContent+=" · 其中同号支持 "+supported+" 颗";
      }
      if(recovered)$("selection-count").textContent+=" · 弱边缘补检 "+recovered+" 颗";
      const row=state.id?ranking?.records.get(Number(state.id.split("_G").at(-1))):null;
      const contact=frame.lookup.get(state.id)?.[24]?.contact;
      const currentRow=frame.lookup.get(state.id),source=currentRow?.[9]||"";
      const rimRisk=currentRow?.[24]?.competingRims;
      const missingInfo=!currentRow&&!pick.identityPreview&&!gapChange
        ?GUVStability.missingReason(state.field,state.id,frame.sourceFrame):"";
      const checks=["亮膜定位","膜边有小亮点","邻球分界已核对","长缺口补测"].filter(word=>source.includes(word));
      const recoveryLabel=(rimRisk?"轮廓拟合有分歧 · ":currentRow?.[24]?.crossingEdge?(currentRow[24].crossingEdge.corroborated?"疑似重叠 · ":"球内边缘待核对 · "):"")+(source.includes("分区圆弧")?["分区圆弧补测",...checks,""].join(" · "):source.includes("环边双端实测")?"环边双端补测 · ":
        source.includes("双端实测")?"双端原图补测 · ":source.includes("弱边缘补检")?"弱边缘补检 · ":"")+
        (pick.stable.code(currentRow)==="track_support"?"同号两侧支持 · 原图弱边缘实测 · ":"");
      $("selection-object").textContent=state.id?state.id+" · "+(contact?contact+" · ":"")+recoveryLabel+(why?why==="这一帧缺测"?why:"本帧未入选 · "+why:"本帧入选")+
        (missingInfo?" · "+missingInfo:"")+
        (row?.rank&&!$("rank-insight")?" · 第 "+row.rank+" 名 · "+row.score+" 分":""):"尚未选中编号";
      // Keep exceptions in view. The ordinary ID and state already appear in the roster and signal panel.
      $("selection-object").classList.toggle("sr-only",!!(state.id&&!contact&&!recoveryLabel&&!why&&!missingInfo));
      showContactCheck(state.field,state.id);
      $("top-review").hidden=!ranking;
      topTable?.update(ranking,state.field.key,preview?"当前显示调整后的预览。":flow.stage==="trial"?"试跑只按已计算的帧排名。":"",row,line.count,frame,pick);
      poolButton(flow.previewSettings(),ranking,poolLocked);
      $("trend-field").value=state.field.key;
    }
    $('compare-link').href='参数与追踪复核.html?'+compareArgs;
    $("sync-review").href=$("compare-link").href;
    $("sync-review").hidden=state.field.cohortMode!=="all_frames";
    $('confirmation-compare').href=$('compare-link').href;
    const count = state.field.frames.length;
    $("current-title").textContent = study.fields[0].file===study.fields.at(-1).file ? state.field.label : `文件 ${state.field.file} / ${state.field.label}`;
    const n=frame.objects.filter(o=>o[8]!=="补样" && rawSignal(o)!=null).length;
    const cohortLabel = state.field.enrollAll ? `全部入组 ${state.field.fixed.length} 颗` : `已入组 ${state.field.fixed.length} / 目标 ${study.target}`;
    const counts=state.field.openFrameCounts?.[state.time];
    $("coverage").textContent = counts ?
      (state.field.trackingStartFrame?"起始第 "+state.field.trackingStartFrame+" 帧 · 固定编号":"逐帧全场")+` · 本帧实测 ${counts.observed} 颗`+(counts.localRecovered?"（含原图局部补找 "+counts.localRecovered+" 颗）":"")+
      ` · 首次观测 ${counts.new} · 重现 ${counts.reappeared} · 身份待定 ${counts.provisional} · 当前通道核心有效 ${n}` :
      `${state.field.cohortMode==="reference" ? "双向追踪对照帧" : "入组帧"} ${state.field.seedFrame ?? 1} · ${cohortLabel} · 当前通道核心有效 ${n}`;
    $("include-supp").closest("label").hidden=!!state.field.cohort||onlySelected();
    $("frame-slider").min = "1";
    $("frame-slider").max = String(count);
    $("frame-slider").value = String(state.time + 1);
    const frames=state.field.frames;
    $("frame-number").min=String(frames[0].sourceFrame);
    $("frame-number").max=String(frames.at(-1).sourceFrame);
    $("frame-number").value=String(frame.sourceFrame);
    $("frame-total").textContent="/ "+frames.at(-1).sourceFrame;
    $("elapsed").textContent = byFrame(state.field)?"":timeStamp(state.time);
    $("back").disabled = state.time === 0;
    $("next").disabled = state.time + 1 === count;
    $("play").disabled = count === 1;
    $("frame-slider").disabled = count === 1;
    $("compare").disabled = count === 1;
    $("compare").textContent=isCompare()?"单帧查看":"并排对照";
    $("compare").setAttribute("aria-pressed", String(isCompare()));
    $("canvases").classList.toggle("single", !isCompare());
    $("reference-panel").hidden = !isCompare();
    $("reference-frame").value = String(state.ref);
    $("pin").disabled = count === 1;
    $("canvases").classList.toggle("track-missing",!!state.id&&!present(state.time));
    $("main-frame-label").textContent = `${sourceDetail(state.field,state.time)} · ${timeStamp(state.time)}`;
    const noTrack=state.id?"选中编号缺测":"尚未选中编号";
    $("reference-status").textContent = `${timeStamp(state.ref)} · ${present(state.ref) ? "可定位" : noTrack}`;
    $("main-status").textContent = present(state.time) ? short(state.id)+(present(state.time)[9]?.includes("双端实测")?" · 双端原图补测":present(state.time)[9]?.includes("原图局部补找")?" · 原图局部补找":"") :
      state.id?short(state.id)+" · "+missingLabel(state.id,state.time):noTrack;
    const green=channels(state.field).find(c=>c.id===state.field.primary)?.name || state.field.egfpLabel || "EGFP";
    const membrane=state.field.membraneLabel || "膜通道";
    $("channel-key").textContent = ({
      "bright-mix": `灰度 明场 · 绿色 ${green} · 仅叠加显示，弱信号已淡化`,
      mix: `绿色 ${green} · 洋红 ${membrane}`,
      egfp: `${green} · 灰度`,
      at647: `${membrane} · 灰度`,
    })[state.channel] ?? `${$("image-channel").selectedOptions[0]?.textContent ?? ""} · 灰度`;
    $("gallery").querySelectorAll("button").forEach(button =>
      button.setAttribute("aria-pressed", String(+button.dataset.frame === state.time)));
    $("show-excluded").disabled=onlySelected();
    highlightTrack();
    if(flow){
      const c=flow.previewSettings().cohort, t=c.frames[state.field.key]??state.field.frames[0].sourceFrame;
      $("scope-menu").dataset.limited=String(c.mode!=="all");
      $("flow-scope-label").textContent=c.mode==="all"?"逐帧选球":
        c.mode==="since"?"第 "+t+" 帧起":c.mode==="forward"?"第 "+t+" 帧起重新建号":"第 "+t+" 帧入组 · "+(c.mode==="reference"?"全段":"向后");
      $("scope-context").textContent="当前视野第 "+frame.sourceFrame+" 帧。"+(study.fields.length>1?"统计模式对所有视野生效，其他视野沿用各自帧号，未设时使用第一帧。":"仅改变入选范围，保留原始实测。");
    }
    expert?.refresh();windowPreview?.update();motionReview?.update();
    updateRegionSample();
    eventReview?.update(pending);
    if($("profile").open){drawTrace();observations();}
    paintAll();
  }

  function transform(view) {
    const t=frameFor(view);
    if ($("follow").checked && state.id) {
      const focus=eventReview?.focus(t);
      if(focus)return focus;
      const detection = present(t)||state.field.series.get(state.id)?.[nearestObservation(state.id,t)];
      if(!detection)return view;
      const span = Math.max(outlineDiameter(detection),isCompare() ? outlineDiameter(present(view.reference ? state.time : state.ref)) : 0);
      return {
        zoom: clamp(size / Math.max(138, span*previewPerUnit*4.5), 1.3, 6.8),
        center: [toPreview(detection[1]), toPreview(detection[2])],
      };
    }
    return view;
  }

  function paintAll() {
    motionReview?.paint();
    if (state.page !== "viewer") return;
    for (const view of views) {
      if (!view.reference || isCompare()) paint(view);
    }
  }

  function visibleObjects(objects){
    if(!onlySelected()&&(!roster||$("show-excluded").checked))return objects;
    return objects.filter(o=>activeSelection.keep.has(o));
  }

  function paint(view) {
    const t = frameFor(view);
    const ctx = view.canvas.getContext("2d");
    ctx.fillStyle = "#0b131a";
    ctx.fillRect(0, 0, size, size);
    const entry = frameAsset(state.field,t);
    view.canvas.dataset.status = entry.status;
    view.canvas.setAttribute("aria-busy", String(entry.status === "loading"));
    if (entry.status !== "ready") {
      ctx.fillStyle = "#b2c5cf";
      ctx.font = "22px system-ui";
      ctx.textAlign = "center";
      const message={error:"图像文件无法读取",unavailable:"所选通道缺帧、未对齐或格式不支持"};
      ctx.fillText(caption(message[entry.status] ?? "载入图像…"), size/2, size/2);
      return;
    }
    const {zoom, center} = transform(view);
    ctx.save();
    ctx.translate(size/2, size/2);
    ctx.scale(zoom, zoom);
    ctx.translate(-center[0], -center[1]);
    ctx.drawImage(entry.image, 0, 0, size, size);
    const original=state.field.frames[t].objects;
    const objects=visibleObjects(original);
    for (const o of objects) if (publicId(o) !== state.id) mark(ctx, o, zoom, false, t);
    const selected = present(t);
    if (selected&&(!onlySelected()||flow.selection(state.field).keep.has(selected))) mark(ctx, selected, zoom, true, t);
    eventReview?.draw(ctx,t,zoom);
    if ($("suggestions").checked) {
      for (const msg of notes) {
        if (msg.field === state.field.key && msg.frame === t+1) manualMark(ctx, msg, zoom, false);
      }
    }
    if (state.draft && state.draft.field === state.field.key && state.draft.frame === t+1) {
      manualMark(ctx, draftGeometry(), zoom, true);
    }
    ctx.restore();
    const limit = size / (5 * previewPerUnit * zoom);
    const decade = 10 ** Math.floor(Math.log10(limit));
    const step = ([5, 2].find(v => v * decade <= limit) ?? 1) * decade;
    const pixels = previewPerUnit * step * zoom;
    ctx.fillStyle = "rgba(9,16,22,.82)";
    ctx.fillRect(13, size-56, Math.max(pixels+25,90), 43);
    ctx.fillStyle = "white";
    ctx.font = "16px system-ui";
    ctx.textAlign = "left";
    ctx.fillText(`${Number(step.toPrecision(2))} ${sizeUnit(state.field)}`, 25, size-36);
    ctx.fillRect(25, size-29, pixels, 4);
  }

  function mark(ctx, o, zoom, selected, t) {
    const x = toPreview(o[1]), y = toPreview(o[2]);
    const pick=activeSelection;
    const color=selected?"#a8fffa":pick?.held.has(o)?"#f5b65a":pick&&!pick.keep.has(o)?"#e88085":o[8]==="补样"?"#ffb649":"#5be5f2";
    ctx.save();
    ctx.globalAlpha = selected ? 1 : .60;
    ctx.strokeStyle = color;
    if ($("outline").checked) {
      ctx.lineWidth = (selected ? 2.8 : 1.1) / zoom;
      if (o[19]==null && o[14] && !o[14].startsWith("原图")) {
        ctx.strokeStyle="#ffb649";
        ctx.setLineDash([5/zoom,4/zoom]);
      }
      ctx.beginPath();
      const poly=o[19]!=null ? (o[21] ?? o[10]) : o[10];
      if (poly) {
        ctx.moveTo(poly[0], poly[1]);
        for (let i = 2; i < poly.length; i += 2) ctx.lineTo(poly[i], poly[i+1]);
        ctx.closePath();
      } else {
        ctx.setLineDash([5/zoom, 4/zoom]);
        ctx.arc(x, y, outlineDiameter(o)*previewPerUnit/2, 0, 2*Math.PI);
      }
      ctx.stroke();
      ctx.setLineDash([]);
    }
    if(selected&&$("outline").checked&&o[24]?.competingRims?.alternate){
      const [ax,ay,ar]=o[24].competingRims.alternate;
      if([ax,ay,ar].every(Number.isFinite)&&ar>0){
        ctx.save();
        ctx.strokeStyle="#ffa728";ctx.lineWidth=1.8/zoom;
        ctx.setLineDash([4/zoom,4/zoom]);ctx.beginPath();
        ctx.arc(toPreview(ax),toPreview(ay),ar*previewPerNative,0,2*Math.PI);ctx.stroke();
        ctx.restore();
      }
    }
    if(selected&&$("outline").checked&&o[24]?.crossingEdge){
      const points=o[24].crossingEdge.points;
      if(Array.isArray(points)){
        ctx.save();ctx.fillStyle="#ffaf30";ctx.beginPath();
        const size=Math.max(1.2/zoom,.48*previewPerNative);
        for(let i=0;i+1<points.length;i+=2){
          const px=toPreview(points[i]),py=toPreview(points[i+1]);
          if(Number.isFinite(px)&&Number.isFinite(py)){
            ctx.moveTo(px+size,py);ctx.arc(px,py,size,0,2*Math.PI);
          }
        }
        ctx.fill();ctx.restore();
      }
    }
    if(selected)bands?.draw(ctx,o,previewPerNative,size,t);
    if ($("fit-circle").checked && o[18] && circleValue(o,false)!=null) {
      const [cx,cy,r] = o[18];
      ctx.strokeStyle="#df7bff";
      ctx.lineWidth=(selected ? 2.6 : 1.45)/zoom;
      ctx.beginPath();
      ctx.arc(toPreview(cx),toPreview(cy),r*previewPerNative,0,2*Math.PI);
      ctx.stroke();
    }
    if ($("core").checked) {
      ctx.strokeStyle=color;
      ctx.lineWidth = (selected ? 3.0 : 1.35) / zoom;
      ctx.beginPath();
      ctx.arc(x, y, o[3]*previewPerUnit, 0, 2*Math.PI);
      ctx.stroke();
    }
    const center = o[17];
    const showCenter = $("centers").checked && hasCoordinates(center);
    if (showCenter) {
      const cx = toPreview(center.x), cy = toPreview(center.y);
      const arm = (selected ? 7 : 5)/zoom;
      ctx.globalAlpha = selected ? 1 : .88;
      ctx.beginPath();
      ctx.moveTo(cx-arm,cy); ctx.lineTo(cx+arm,cy);
      ctx.moveTo(cx,cy-arm); ctx.lineTo(cx,cy+arm);
      ctx.lineWidth = 3.5/zoom;
      ctx.strokeStyle = "#172027";
      ctx.stroke();
      ctx.lineWidth = 1.6/zoom;
      ctx.strokeStyle = "#ffdf67";
      ctx.stroke();
    }
    if ($("labels").checked&&!eventReview?.highlighted(publicId(o),t)) {
      const text = short(publicId(o));
      const labelY = showCenter ? Math.min(y,toPreview(center.y)) - 15/zoom : y;
      ctx.font = `${selected ? "bold " : ""}${(selected ? 21 : 15)/zoom}px system-ui`;
      ctx.textBaseline = "middle";
      ctx.textAlign = "center";
      ctx.strokeStyle = "#081318";
      ctx.lineWidth = 3/zoom;
      ctx.strokeText(text, x, labelY);
      ctx.fillStyle = color;
      ctx.fillText(text, x, labelY);
    }
    ctx.restore();
  }

  function manualMark(ctx, note, zoom, draft) {
    if (note.x == null || note.y == null) return;
    const x = toPreview(note.x), y = toPreview(note.y), span = 8/zoom;
    ctx.save();
    ctx.strokeStyle = draft ? "#f9e77b" : "#f493fa";
    ctx.lineWidth = 2.8/zoom;
    ctx.beginPath();
    ctx.moveTo(x-span,y); ctx.lineTo(x+span,y); ctx.moveTo(x,y-span); ctx.lineTo(x,y+span);
    ctx.stroke();
    if (note.diameter != null) {
      ctx.setLineDash([7/zoom,5/zoom]);
      ctx.beginPath();
      ctx.arc(x, y, note.diameter*previewPerUnit/2, 0, 2*Math.PI);
      ctx.stroke();
    }
    ctx.restore();
  }

  function pixel(event, view) {
    const box = view.canvas.getBoundingClientRect();
    return [(event.clientX-box.left)*size/box.width, (event.clientY-box.top)*size/box.height];
  }

  function imagePoint(point, tr) {
    return point.map((v, i) => tr.center[i] + (v-size/2)/tr.zoom);
  }

  for (const view of views) {
    let drag = null;
    view.canvas.addEventListener("wheel", e => {
      e.preventDefault();
      const mouse = pixel(e, view);
      const tr = transform(view);
      const image = imagePoint(mouse, tr);
      $("follow").checked = false;
      view.zoom = clamp(tr.zoom*Math.exp(-e.deltaY*.0014), 1, 10);
      view.center = image.map((v, i) => clamp(v-(mouse[i]-size/2)/view.zoom, 0, size));
      if (view.zoom === 1) view.center = [size/2, size/2];
      paintAll();
    }, {passive: false});
    view.canvas.addEventListener("pointerdown", e => {
      if (e.button !== 0) return;
      view.canvas.setPointerCapture(e.pointerId);
      const tr = transform(view);
      drag = {origin: pixel(e, view), center: [...tr.center], zoom: tr.zoom, moved: false};
    });
    view.canvas.addEventListener("pointermove", e => {
      if (!drag) return;
      const p = pixel(e, view);
      const delta = p.map((v, i) => (v-drag.origin[i]));
      if (Math.hypot(...delta) > 9 && drag.zoom > 1) {
        drag.moved = true;
        $("follow").checked = false;
        view.zoom = drag.zoom;
        view.center = drag.center.map((v, i) => clamp(v-delta[i]/drag.zoom, 0, size));
        paintAll();
      }
    });
    view.canvas.addEventListener("pointercancel", () => { drag = null; });
    view.canvas.addEventListener("pointerup", e => {
      const isClick = drag && !drag.moved;
      drag = null;
      if (!isClick) return;
      const [x, y] = imagePoint(pixel(e, view), transform(view));
      if (state.pick && !view.reference && state.draft?.field === state.field.key && state.draft.frame === state.time+1) {
        [[$("edit-x"), x], [$("edit-y"), y]].forEach(([input, v]) => {
          input.value = clamp(toNative(v), 0, (input.id==="edit-x" ? state.field.width : state.field.height)-1).toFixed(2);
        });
        state.pick = false;
        $("draft-info").textContent = "已记录建议中心。填写建议直径可在图上预览圆形轮廓。";
        paintAll();
        $("review-form").scrollIntoView({block: "nearest"});
        return;
      }
      const objects=state.field.frames[frameFor(view)].objects;
      const nearest=GUVWorkspace.hit(visibleObjects(objects),x,y,o=>{
        const circle=state.field.circleSize&&$("fit-circle").checked&&o[18]&&circleValue(o,false)!=null?o[18]:null;
        return circle?{x:toPreview(circle[0]),y:toPreview(circle[1]),r:circle[2]*previewPerNative}:
          {x:toPreview(o[1]),y:toPreview(o[2]),r:outlineDiameter(o)*previewPerUnit/2,
           poly:o[19]!=null?(o[21]??o[10]):o[10]};
      },Math.min(12,6*size/Math.max(1,view.canvas.getBoundingClientRect().width)/transform(view).zoom));
      if (nearest) {stopPlayback();selectTrack(publicId(nearest));}
    });
  }

  function renderSizePage() {
    const frames = state.field.frames;
    const series = state.field.series.get(state.id);
    const pages = Math.ceil(frames.length/PAGE_SIZE);
    sizePage = clamp(sizePage,0,pages-1);
    const start = sizePage*PAGE_SIZE;
    const body = $("size-rows");
    if (renderedSizePage?.field === state.field && renderedSizePage.series === series && renderedSizePage.page === sizePage) {
      if (renderedSizePage.time !== state.time) {
        body.rows[renderedSizePage.time-start]?.removeAttribute("aria-current");
        body.rows[state.time-start]?.setAttribute("aria-current","true");
        renderedSizePage.time = state.time;
      }
      return;
    }
    const end = Math.min(start+PAGE_SIZE,frames.length);
    const rows = [];
    for (let t=start; t<end; t++) {
      const o=series?.[t], tr=make("tr"), frameCell=make("td");
      const link=make("button",String(frames[t].sourceFrame ?? t+1),"soft");
      link.type="button";
      link.dataset.frame=t;
      link.title=`查看${sourceDetail(state.field,t)}`;
      if (t===state.time) tr.setAttribute("aria-current","true");
      frameCell.append(link);
      const values=[contourValue(o,true),contourValue(o,false),circleValue(o,true),circleValue(o,false),o?.[16]];
      tr.append(frameCell,...values.map(value=>make("td",format(value,2))),
        make("td",[sizeStatus(o),o?.[22]].filter(Boolean).join(" · ")));
      rows.push(tr);
    }
    body.replaceChildren(...rows);
    renderedSizePage = {field:state.field, series, page:sizePage, time:state.time};
    $("size-page").textContent=`第 ${sizePage+1} / ${pages} 页，共 ${frames.length} 帧`;
    $("size-prev").disabled=sizePage===0;
    $("size-next").disabled=sizePage+1===pages;
  }

  function observations() {
    const series = state.field.series.get(state.id) || Array(state.field.frames.length).fill(null);
    const n = series.filter(Boolean).length;
    const contourCount=series.filter(o=>contourValue(o,true)!=null).length;
    const circleCount=series.filter(o=>circleValue(o,true)!=null).length;
    const missingSize=series.filter(o=>o && measuredDiameter(o)===null).length;
    const historic=state.field.circleSize && series.some(o=>o && o.length<=20);
    $("size-coverage").textContent=`面积为二维截面积。共 ${series.length} 帧，未定位 ${series.length-n} 帧，已定位但所选策略尺寸缺测 ${missingSize} 帧。拟合圆有实测 ${circleCount} 帧。`+
      (historic ? "这份历史报告未单独记录轮廓实测尺寸。" : `轮廓有实测 ${contourCount} 帧。`)+
      "估计直径仅供复核。点击源帧可查看对应图像。";
    const supplement = series.find(Boolean)?.[8] === "补样";
    $("track-title").textContent = state.id ? state.id+" · 原始实测" : "请选择编号";
    $("track-status").textContent = supplement ?
      `单帧补样编号 · ${n} 帧有记录` : `已定位 ${n} / ${series.length} 帧 · ${present(state.time) ? "当前帧可定位" : "当前帧未定位"}`;
    const identity=state.field.identities.get(state.id);
    if (identity) {
      const possible=(identity.possibleNumbers||[]).map(v=>"G"+String(v).padStart(2,"0")).join("、");
      const visibility=state.time<identity.first ? "尚未首次观测" : present(state.time) ? "当前帧有定位" : missingLabel(state.id,state.time);
      $("track-status").textContent=`首次观测于${sourceLabel(state.field,identity.first)} · 共 ${identity.frames} 帧有定位 · ${visibility}`+
        (identity.provisional ? ` · 身份待定${possible ? "，可能对应 "+possible : ""}` : "");
    }
    if(flow)$("track-status").textContent+=" · 当前筛选入选 "+series.filter(o=>o&&activeSelection?.keep.has(o)).length+" 帧";
    if(!state.id&&onlySelected())$("track-status").textContent=$("track-list-status").textContent;
    $("prev-hit").disabled = !series.slice(0,state.time).some(o=>metricValue(o)!=null);
    $("next-hit").disabled = !series.slice(state.time+1).some(o=>metricValue(o)!=null);
    document.querySelectorAll(".region-col").forEach((h,i)=>{
      h.hidden=!state.field.regionFluorescence;
      h.textContent=GUVSignalColumns.name(["whole","mem","inner"][i],"mean",state.field);
    });
    $("trace-intensity-label").textContent=GUVSignalColumns.name("core","mean",state.field)+` · ${$("trace-channel").selectedOptions[0]?.textContent ?? ""}（${intensityUnit(state.field)}）`;
    const alt=state.field.circleSize ? contourValue : circleValue;
    const geometry=o=>[measuredDiameter(o),measuredArea(o),alt(o,false),alt(o,true)];
    const row = (t, caption) => {
      const o = series[t];
      const core=o?.[13]?.[$("trace-channel").value];
      const status=core?.[7]==="实测"&&!GUVSignalColumns.coreValid(core,o[3])?"饱和或取样信息不足":core?.[7] ?? o?.[9] ?? "追踪缺测";
      const extra=state.field.regionFluorescence?[10,0,5].map(i=>format(regionalSignal(o,i))):[];
      const cells = [`${caption} ${sourceLabel(state.field,t)}`, format(rawSignal(o)), ...extra, ...geometry(o).map(v=>format(v,2)), format(o?.[3], 2),
        o ? `${format(o[1])}, ${format(o[2])}` : "—", status, [o?.[9],sizeStatus(o),o?.[22],shapeStatus(o),o&&activeSelection?(activeSelection.reason(o)||"当前筛选入选"):""].filter(Boolean).join(" · ")];
      const tr = make("tr");
      tr.append(...cells.map(value => make("td", value)));
      return tr;
    };
    const rows = [row(state.time, "当前")];
    if (isCompare()) {
      rows.unshift(row(state.ref, "参考"));
      const before = series[state.ref], after = series[state.time];
      if (before && after) {
        const diff = make("tr");
        const a=rawSignal(after), b=rawSignal(before);
        const delta=GUVWorkspace.geometryDelta(after,before,state.field.regionFluorescence,
          $("trace-channel").value,geometry).map(v=>format(v,2));
        diff.append(...["当前减参考", format(a==null || b==null ? null : a-b), ...delta, "—", "—", "—", "—"]
          .map(value => make("td", value)));
        rows.push(diff);
      }
    }
    $("observations").replaceChildren(...rows);
    renderSizePage();
    if (state.field.hasCenterMeasurements) {
      const centerRow = (t,caption) => {
        const o = series[t];
        const c = o?.[17];
        const point = hasCoordinates(c) ? `${format(c.x,2)}, ${format(c.y,2)}` : "—";
        const status = c ? [c.method,c.status].filter(Boolean).join(" · ") : o ? "缺少圆心记录" : "追踪缺测";
        const tr = make("tr");
        tr.append(...[`${caption} ${sourceLabel(state.field,t)}`,point,status,format(c?.residualPx,2)].map(v=>make("td",v)));
        return tr;
      };
      const centerRows = [centerRow(state.time,"当前")];
      if (isCompare()) centerRows.unshift(centerRow(state.ref,"参考"));
      $("center-rows").replaceChildren(...centerRows);
    }
  }

  function drawTrace() {
    const canvas = $("trace");
    const ctx = canvas.getContext("2d");
    const W = canvas.width, H = canvas.height;
    const left = 85, right = W-25, top = 22, bottom = H-47;
    const frames = state.field.frames;
    const run = (state.field.series.get(state.id) || frames.map(()=>null)).map(metricValue);
    const values = run.filter(value => value != null);
    const elapsed=timeline(state.field);
    const extent=elapsed.at(-1) || 1;
    const x=t=>left+(right-left)*elapsed[t]/extent;
    const upper = values.reduce((max,value) => Math.max(max,value*1.12),1);
    const y = value => bottom - (bottom-top)*value/upper;
    ctx.clearRect(0,0,W,H);
    ctx.font = "17px system-ui";
    ctx.fillStyle = "#52707c";
    ctx.strokeStyle = "#dbe8eb";
    ctx.lineWidth = 1;
    for (let j = 0; j <= 4; j++) {
      const val = upper*j/4;
      ctx.beginPath(); ctx.moveTo(left, y(val)); ctx.lineTo(right, y(val)); ctx.stroke();
      ctx.textAlign = "right";
      ctx.fillText(format(val, upper >= 100 ? 0 : 1), left-10, y(val)+5);
    }
    ctx.textAlign = "center";
    const ticks=[...new Set([0,.25,.5,.75,1].map(f=>Math.round(f*(frames.length-1))))];
    const unit = timeAxis(state.field).unit;
    for (const t of ticks) {
      ctx.fillText(byFrame(state.field) ? sourceLabel(state.field,t) : `${format(elapsed[t],2)} ${unit}`, x(t), bottom+28);
    }
    const cursor = (t, color) => {
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(x(t), top); ctx.lineTo(x(t), bottom); ctx.stroke();
    };
    if (isCompare()) cursor(state.ref, "#b88a42");
    cursor(state.time, "#2a9ba3");
    if (!values.length) {
      ctx.fillText(caption("此编号在当前指标上无数据"), W/2, H/2);
      return;
    }
    ctx.strokeStyle = "#006c72";
    ctx.fillStyle = "#006c72";
    ctx.lineWidth = 3;
    ctx.beginPath();
    run.forEach((val,t) => {
      if (val == null) return;
      if (t === 0 || run[t-1] == null || (frames[t].sourceFrame??t)-(frames[t-1].sourceFrame??t-1)!==1) ctx.moveTo(x(t),y(val));
      else ctx.lineTo(x(t),y(val));
    });
    ctx.stroke();
    run.forEach((val,t) => {
      if (val == null) return;
      ctx.beginPath();
      ctx.arc(x(t), y(val), t === state.time || (isCompare() && t === state.ref) ? 5.6 : 3.1, 0, 2*Math.PI);
      ctx.fill();
    });
  }

  function stopPlayback() {
    clearInterval(state.timer);
    state.timer = null;
    $("play").textContent = "▶";
    $("play").setAttribute("aria-label", "播放");
  }

  function openReview(existing) {
    stopPlayback();
    state.draft = existing ? {...existing} : {
      id: null, field: state.field.key, frame: state.time+1, object: present(state.time)?.[0] || state.id || "",
      reviewer: $("reviewer").value || rememberedName(), type: "身份错配", replacement: "",
      x: null, y: null, diameter: null, text: "",
    };
    const d = state.draft;
    $("reviewer").value = d.reviewer;
    $("review-type").value = d.type;
    $("review-scope").value = d.object ? "object" : "frame";
    $("review-scope").options[0].disabled = !d.object;
    $("replacement").value = d.replacement;
    $("edit-x").value = d.x ?? "";
    $("edit-y").value = d.y ?? "";
    $("edit-d").value = d.diameter ?? "";
    $("review-text").value = d.text;
    $("draft-info").textContent = "";
    $("review-title").textContent = existing ? "编辑复核意见" : "记录复核意见";
    reviewTarget();
    $("review-form").hidden = false;
    $("review-form").scrollIntoView({block: "nearest", behavior: "smooth"});
  }

  function reviewTarget() {
    const d = state.draft;
    const field = fields.get(d.field);
    const target = $("review-scope").value === "object" ? d.object : null;
    $("review-target").textContent = `文件 ${field.file} / ${field.label} · ${sourceLabel(field,d.frame-1)} · ${target || "整张帧"}`;
  }

  function closeReview() {
    state.draft = null;
    state.pick = false;
    $("review-form").hidden = true;
    paintAll();
  }

  function draftGeometry() {
    const input = name => Number.isFinite($(name).valueAsNumber) ? $(name).valueAsNumber : null;
    return {x: input("edit-x"), y: input("edit-y"), diameter: input("edit-d")};
  }

  function rememberedName() {
    try { return localStorage.getItem(reviewerKey) || ""; }
    catch { return ""; }
  }

  function parseNote(n) {
    if (!n || typeof n !== "object") return null;
    const field = fields.get(n.field);
    const str = (v,max) => typeof v === "string" ? v.trim().slice(0,max) : "";
    if (!field || !Number.isInteger(n.frame) || n.frame<1 || n.frame>field.frames.length ||
        !types.includes(n.type) || !str(n.id,100) || !str(n.reviewer,80)) return null;
    const object = str(n.object, 100);
    if (object && !field.series.has(object)) return null;
    const sourceFrame=field.frames[n.frame-1].sourceFrame;
    if(n.sourceFrame!=null&&n.sourceFrame!==sourceFrame)return null;
    const number = (v, lo, hi) => Number.isFinite(v) && v>=lo && v<=hi ? v : null;
    return {
      id: str(n.id,100), field: n.field, frame: n.frame, sourceFrame, object,
      ...(Array.isArray(n.sketch)&&n.sketch.length>=6&&n.sketch.length<=1024&&!(n.sketch.length%2)&&
        n.sketch.every((v,i)=>number(v,0,(i%2?field.height:field.width)-1)!==null)?{sketch:n.sketch}:{}),
      reviewer: str(n.reviewer,80), type: n.type, replacement: str(n.replacement,50),
      x: number(n.x,0,field.width-1), y: number(n.y,0,field.height-1),
      diameter: number(n.diameter,.1,maxDiameter(field)), text: str(n.text,2000),
      created: str(n.created,50), updated: str(n.updated,50),
    };
  }

  function persist() {
    if(noteStore)noteStore.save(notes).catch(()=>{});
    else {
      try { localStorage.setItem(storageKey, JSON.stringify(notes)); }
      catch { persistence = false; }
    }
    $("note-count").textContent = notes.length ? `(${notes.length})` : "";
  }

  function goToNote(n, edit) {
    if (state.field.key !== n.field) setField(n.field, n.frame-1);
    else setFrame(n.frame-1);
    if (n.object){const row=state.field.frames[n.frame-1]?.objects.find(o=>o[0]===n.object);selectTrack(row?publicId(row):n.object,true);}
    showPage("viewer");
    refresh();
    if (edit) openReview(n);
  }

  function renderReviews() {
    const rows = [...notes].sort((a,b) =>
      a.field.localeCompare(b.field) || a.frame-b.frame || a.reviewer.localeCompare(b.reviewer))
      .map(n => {
        const f = fields.get(n.field);
        const parts = [n.text, n.replacement ? `建议关联 ${n.replacement}` : "",
          n.x == null || n.y == null ? "" : `中心 (${format(n.x,2)}, ${format(n.y,2)}) px`,
          n.diameter == null ? "" : `直径 ${format(n.diameter,2)} ${sizeUnit(f)}`].filter(Boolean);
        const tr = make("tr");
        tr.append(...[`${f.file} / ${f.label} / ${sourceLabel(f,n.frame-1)}`, n.object || "整张帧",
          n.reviewer, n.type, parts.join(" · ") || "—"].map(value => make("td", value)));
        const actions = make("td");
        const buttons = make("div", null, "row-actions");
        for (const [title, op] of [["查看", "view"], ["编辑", "edit"], ["删除", "delete"]]) {
          const btn = make("button", title);
          btn.dataset.note = n.id;
          btn.dataset.action = op;
          buttons.append(btn);
        }
        actions.append(buttons);
        tr.append(actions);
        return tr;
      });
    if (!rows.length) {
      const row = make("tr");
      const cell = make("td", "暂无复核意见。");
      cell.colSpan = 6;
      row.append(cell);
      rows.push(row);
    }
    $("review-rows").replaceChildren(...rows);
    $("export-json").disabled = !notes.length && !bookmarkStore?.values().length;
    $("export-csv").disabled = !notes.length;
    if (!persistence) $("review-feedback").textContent = "浏览器当前无法保存到本地存储。请在关闭页面前导出 JSON。";
  }

  function download(text, extension, mime) {
    const a = make("a");
    a.href = URL.createObjectURL(new Blob([text], {type: mime}));
    a.download = `GUV复核记录-${new Date().toISOString().slice(0,10)}.${extension}`;
    document.body.append(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
  }

  try {
    const saved = JSON.parse(localStorage.getItem(storageKey) || "[]");
    if (Array.isArray(saved)) notes = saved.map(parseNote).filter(Boolean);
  } catch { persistence = false; }
  if(window.GUVReviewMarks){
    const warn=()=>{$("search-status").textContent="本机同步暂未完成，请导出复核 JSON 保留意见和关键帧。";};
    noteStore=GUVReviewMarks.open("notes",notes,rows=>{
      notes=rows.map(parseNote).filter(Boolean);
      $("note-count").textContent=notes.length?"("+notes.length+")":"";
      renderReviews();if(state.field)paintAll();
    },warn);
    bookmarkStore=GUVReviewMarks.open("bookmarks",[],()=>renderReviews(),warn);
  } else persist();

  $("study-name").textContent=study.study;
  $("postselect-link").hidden=!study.fields.some(field=>field.cohortMode==="all_frames");
  $("smart-link").hidden=!study.smartAnalysis;
  $("compare-link").hidden=!study.fields.some(f=>f.cohortMode==='all_frames');
  const preliminary=!flow&&study.smartAnalysis?.awaitingConfirmation===true;
  const simple=Boolean(study.simpleAnalysis);
  $("shape-scope").hidden=preliminary || simple || !study.smartAnalysis?.clearOnly;
  $("confirmation-scope").hidden=!preliminary;
  $("preliminary-file").hidden=!(preliminary||simple);
  $("preliminary-explanation").hidden=!preliminary;
  for (const link of document.querySelectorAll("[data-summary-export]")) link.hidden=preliminary||simple;
  if(!simple){
    const hasBands=study.fields.some(f=>f.regionFluorescence);
    for(const id of ["show-membrane","show-interior","show-whole"])$(id).parentElement.hidden=!hasBands;
    if(hasBands)bands={draw:GUVBands.overlay((o,t)=>{
      const f=state.field?.regionFluorescence;
      if(!f)return null;
      return GUVSignalColumns.widths(state.field,state.field.frames[t],o[0]);
    },paintAll)};
  }
  if (simple) {
    $("postselect-link").hidden=true;
    $("compare-link").hidden=true;
    $("smart-link").hidden=true;
    $("tables-tab").textContent="图表与数据";
    $("tables-heading").textContent="图表与逐球实测";
    $("preliminary-explanation").hidden=false;
    $("preliminary-explanation").textContent="下方逐帧预览按本版参数计算。原始实测文件保留全场观测和逐球通道值。"+
      (flow.confirmed?"正式汇总表与发布图可从本版正式统计打开。":"确认本版后，软件会另存正式汇总图表。");
    $("selection-review").hidden=false;$("selection-trend").hidden=false;
    $("top-review").hidden=false;
    bands=GUVBands.panel(model?$("measurement"):$("top-review"),flow.def.regionWidths,(w,ok,p)=>{
      if(!ok||!flow.same(w,regionEvidence?.widths)||p.channelName)regionEvidence=null;
      flow.setRegions(w,p);applyControls();
    },paintAll,!!model);
    if(model){
      const previewGaps=new WeakMap();
      const signature=()=>JSON.stringify([bands.get(),bands.policy()]);
      const changedBands=()=>!flow.same(bands.get(),flow.def.regionWidths)||!flow.same(bands.policy(),flow.def.regionPolicy);
      bands.useOverlay((o,t)=>{
        const field=state.field,frame=field?.frames[t];
        if(!frame||!o)return null;
        const base=bands.base(field);
        if(!bands.policy().adaptive)return base;
        if(!changedBands())return GUVSignalColumns.widths(field,frame,o[0]);
        const sample=previewGaps.get(o);
        return sample?.key===signature()?sample.widths:base;
      });
      updateRegionSample=GUVRegionPreview($("region-settings"),{online:flow.online,onApply:()=>applyRegionSettings(),
        onSuggest:(w,reply,policy)=>{
          regionEvidence=reply;
          bands.suggest(w,reply,policy);
          updateRegionSample();
        },context:()=>{
        const field=state.field,frame=field?.frames[state.time];
        if(!frame)return null;
        const widths=bands.get(),missing=!field.regionFluorescence,policy=bands.policy(),row=frame.lookup.get(state.id);
        const changed=changedBands(),key=signature();
        return {widths,policy,base:bands.base(field),evidence:bands.reference(field),proposal:bands.proposal(),
          fields:study.fields,selectField:k=>setField(k,0),referenceFor:bands.reference,
          locateReference:ref=>{
            if(state.field!==field||ref.field!==field.key)return "视野已切换，请重新选择。";
            const t=field.frames.findIndex(fr=>fr.sourceFrame===ref.frame);
            const object=field.frames[t]?.objects.find(o=>o[0]===ref.representative);
            if(!object)return "校准时的参考球在当前版本已无观测，仍可查看原校准记录。";
            stopPlayback();
            const target=publicId(object),wasSelectedOnly=onlySelected();
            const options=Array.from($("image-channel").options,o=>o.value);
            const image=options.includes("c"+ref.channel)?"c"+ref.channel:
              ref.channel===membraneChannel(field)&&options.includes("at647")?"at647":null;
            if(image){state.channel=image;$("image-channel").value=image;}
            setFrame(t);selectTrack(target,true);renderGallery();
            return "已定位 "+target+"。"+(image?"":"未保存参考通道图，保留当前显示通道。")+
              (wasSelectedOnly&&!onlySelected()?"已显示全部编号，入选名单未变。":"");
          },
          actual:!changed&&row?GUVSignalColumns.widths(field,frame,row[0]):null,
          showActual:w=>{if(row&&w&&previewGaps.get(row)?.key!==key){previewGaps.set(row,{key,widths:w});paintAll();}},
          field,frame,row,id:state.id,valid:bands.valid(),
          channel:Number($("trace-channel").value),unit:field.signalUnit,net:$("reading").value==="net",
          changed,missing,otherChanges:!flow.same({...flow.previewSettings(),regionWidths:flow.def.regionWidths,regionPolicy:flow.def.regionPolicy},flow.def),
          locked:regionBlocked,canApply:!flow.read()?.incomplete};
      }});
    }
    motionReview=window.GUVMotionReview?.(study,state,{
      stop:stopPlayback,asset:frameAsset,membrane:membraneChannel,
      jump(t,o){
        stopPlayback();
        if(state.page!=="viewer")showPage("viewer");
        setFrame(t);
        if(o)selectTrack(publicId(o),true);
        $("viewer").scrollIntoView?.({block:"start"});
      }
    });
    topTable=GUVReliable.table(n=>{
      stopPlayback();
      const id=state.field.key+"_G"+String(n).padStart(2,"0");
      const frames=state.field.frames,at=frames[state.time].sourceFrame;
      if(!frames[state.time].lookup.has(id)){
        let best=-1,distance=Infinity;
        frames.forEach((fr,i)=>{
          const gap=Math.abs(fr.sourceFrame-at);
          if(gap<distance&&fr.lookup.has(id)){best=i;distance=gap;}
        });
        if(best>=0)setFrame(best);
      }
      // A ranking link explicitly requests the ID, including a filtered observation.
      selectTrack(id,true);
    });
    const startHere=$("flow-start-here");
    $("scope-menu").hidden=startHere.hidden=$("flow-anchor-here").hidden=$("flow-reference-here").hidden=!model;
    startHere.onclick=()=>freeze("since");
    $("flow-anchor-here").onclick=()=>freeze("anchor");
    $("flow-reference-here").onclick=()=>freeze("reference");
    $("flow-all").onclick=()=>{
      flow.setScope({mode:"all",frames:{}},flow.previewSettings().trackingFit);applyControls();
    };
    function freeze(mode){
      const settings=flow.previewSettings();
      const starts={...settings.cohort.frames};
      for(const f of study.fields)starts[f.key]??=f.frames[0].sourceFrame;
      starts[state.field.key]=state.field.frames[state.time].sourceFrame;
      flow.setScope({mode,frames:starts},settings.trackingFit);
      applyControls();
    };
    function applyControls(){
      const settings=flow.previewSettings();
      if(expert&&!expert.valid())flow.incomplete("expert",settings);
      else if(!bands.valid())flow.incomplete("regions",settings);
      else if($("top-enabled").checked&&!$("top-limit").checkValidity())flow.incomplete("topN",settings);
      else if(unfinishedRange)flow.incomplete("range",settings);
      else flow.storeDraft(settings);
      updateFlow(true);
    }
    $("flow-clear").checked=flow.def.clearOnly;$("clear-strictness").value=flow.def.clearStrictness;
    $("flow-clear").onchange=$("clear-strictness").onchange=()=>{
      flow.setShape($("flow-clear").checked,$("clear-strictness").value);applyControls();
    };
    topControls=GUVReliable.controls(flow.def.topN,(n,quality)=>{
      flow.setTop(n,quality);applyControls();
    },()=>{flow.incomplete("topN",flow.previewSettings());updateFlow();},flow.def.quality);
    const broaden=$("rank-open-pool");
    let previousLimits=null;
    const limitsOn=s=>s.clearOnly||s.stability!=="off"||s.quality.minimumCoverage||s.quality.minimumMeasured;
    poolButton=(s,ranking,locked)=>{
      if(!ranking||limitsOn(s))previousLimits=null;
      broaden.hidden=locked||!ranking||ranking.pending||(!previousLimits&&
        (!limitsOn(s)||ranking.selectionRule.mode!=="count"||ranking.automatic>=ranking.target||
          !ranking.rows.some(x=>["shape","reference_shape","stability","reference_stability","measurement","short"].includes(x.reason))));
      broaden.textContent=previousLimits?"恢复形态和帧数限制":"取消形态和帧数限制";
      broaden.dataset.tip=previousLimits?"恢复刚才的清晰单球、最少实测帧和两项最低比例设置。":
        "在所有视野关闭清晰单球、连续帧和两项最低比例限制，按分数重新排名。保留直径范围、入组帧、评分权重和手动名单。不会重新找球。";
    };
    broaden.onclick=()=>{
      if(broaden.hidden||broaden.disabled)return;
      const s=flow.previewSettings(),prev=previousLimits;
      previousLimits=prev?null:{clearOnly:s.clearOnly,stability:s.stability,
        minimumCoverage:s.quality.minimumCoverage,minimumMeasured:s.quality.minimumMeasured};
      const quality={...s.quality,minimumCoverage:prev?.minimumCoverage||0,minimumMeasured:prev?.minimumMeasured||0};
      flow.setShape(prev?.clearOnly||false,s.clearStrictness);
      flow.setTracking(prev?.stability||"off",s.relink);
      flow.setTop(s.topN,quality);topControls.set(s.topN,quality);
      applyControls();
    };
    $("flow-admission").onchange=()=>{
      flow.setTracking($("flow-admission").value,flow.previewSettings().relink);applyControls();
    };
    showStrength=GUVStability.strengthControl(relink=>{
      flow.setTracking(flow.previewSettings().stability,relink);applyControls();
    });
    showStrength(flow.def.stability,flow.def.relink);
    $("flow-low").oninput=$("flow-high").oninput=()=>{
      const low=$("flow-low"),high=$("flow-high"),lo=Number(low.value),hi=Number(high.value);
      if(low.validity.badInput||high.validity.badInput||lo<0||hi<0||(hi&&lo>hi)){
        unfinishedRange={field:state.field.key,low:low.value,high:high.value};
        flow.incomplete("range",flow.previewSettings());updateFlow();return;
      }
      if(unfinishedRange?.field===state.field.key)unfinishedRange=null;
      flow.setRanges({...flow.previewSettings().ranges,[state.field.spatialUnit]:[lo,hi]});applyControls();
    };
    if(window.self!==window.top){for(const id of ["tracking-strength","flow-admission","flow-low","flow-high"])$(id).disabled=true;topControls.lock(true);$("flow-clear").disabled=$("clear-strictness").disabled=true;}
    $("gap-reasons-file").hidden=!study.fields.some(f=>f.gapDiagnostics?.version===1);
    $("relink-audit-file").hidden=!study.fields.some(f=>[1,2].includes(f.relinkAudit?.version));
    $("top-audit-file").hidden=flow.def.topN===null;
    $("trend-field").replaceChildren(...study.fields.map(f=>option(f.key,f.source+" / "+f.label)));
    $("trend-field").onchange=e=>{setField(e.target.value);trendPage=0;renderTrend();};
    $("trend-prev").onclick=()=>{trendPage--;renderTrend();};$("trend-next").onclick=()=>{trendPage++;renderTrend();};
    $("trend-rows").onclick=e=>{const b=e.target.closest("button[data-t]");if(b){showPage("viewer");setFrame(Number(b.dataset.t));}};
    if(model){
      $("excluded-label").hidden=false;
      $("show-excluded").onchange=paintAll;
      $("shape-mode").value=priorShapeChoice||study.simpleAnalysis.shapeMode||"basic";
      $("shape-option").hidden=!flow.online||flow.stage==="trial";
      $("shape-result").hidden=!flow.confirmed||study.simpleAnalysis.shapeMode!=="cluster";
      $("shape-mode").onchange=()=>{syncShapeChoice();updateFlow();};
      eventReview=GUVEventReview(study,model,state,{
        jump(start,end,id){
          stopPlayback();
          showPage("viewer");
          const at=n=>state.field.frames.findIndex(f=>f.sourceFrame===n);
          $("open-filter").value="roster";
          $("lookup").value="";
          $("lookup").dispatchEvent(new Event("input"));
          state.ref=at(start);
          state.compare=true;
          $("follow").checked=true;
          state.time=at(end);
          sizePage=Math.floor(state.time/PAGE_SIZE);
          selectTrack(id,true);
        },
        changed:()=>updateFlow(),paint:paintAll
      });
      roster=GUVRoster(model,state,{
        go:t=>{stopPlayback();setFrame(t);},select:selectTrack,setField,stop:stopPlayback,
        refresh:()=>updateFlow(true)
      });
    }
    if(window.self===window.top){
      expert=GUVReviewExpert(study,flow,state,applyControls,(t,id)=>{
        const i=state.field.frames.findIndex(fr=>fr.sourceFrame===t);
        if(i>=0)setFrame(i);
        if(id!=null)selectTrack(state.field.key+"_G"+String(Math.abs(id)).padStart(2,"0"),true);
      });
      window.GUVStrategyCompare?.(study,flow,()=>({
        field:state.field,frame:state.field.frames[state.time],workers:$("expert-workers").valueAsNumber,
        settings:flow.previewSettings(),locked:regionBlocked||!expert.valid()
      }),stopPlayback,strategy=>{
        flow.setStrategy(strategy);
        expert.sync(flow.previewSettings(),false,true);
        applyControls();
      });
      windowPreview=GUVWindowPreview(study,flow,()=>({field:state.field,frame:state.field.frames[state.time],original:state.field.frames[state.time].lookup.get(state.id),locked:regionBlocked,regionBase:bands.base(state.field)}));
    }
    setupFlow();
  }
  if (preliminary) {
    $("tables-tab").textContent="母项目实测表";
    $("tables-heading").textContent="母项目实测表";
    $("smart-link").textContent="智能分析初步记录 ↗";
    $("postselect-link").textContent="母项目大小与形态筛选 ↗";
  }
  function renderTrend(){
    const f=state.field,pick=flow.selection(f);
    const c=$("trend-chart"),ctx=c.getContext("2d"),left=80,right=c.width-24,rows=pick.sizes,
      start=rows[0].source,end=rows.at(-1).source;
    const x=t=>end===start?(left+right)/2:left+(t-start)/(end-start)*(right-left);
    ctx.fillStyle="#fff";ctx.fillRect(0,0,c.width,c.height);ctx.font="15px system-ui";
    for(const [i,metric,title,color] of [[0,"count","入选数（颗）","#106d61"],[1,"median","直径中位数（"+sizeUnit(f)+"）","#62538a"]]){
      const top=i*140+33,bottom=top+87;
      let max=1;for(const v of rows)if(v[metric]>max)max=v[metric];
      ctx.fillStyle="#294347";ctx.fillText(caption(title),left,top-12);ctx.fillText(String(Number(max.toFixed(2))),8,top+6);ctx.fillText("0",45,bottom+3);
      ctx.strokeStyle="#d3dde0";ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(left,top);ctx.lineTo(left,bottom);ctx.lineTo(right,bottom);ctx.stroke();
      ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=2.2;ctx.beginPath();let exists=false;
      for(const v of rows){const n=pick.pending?null:v[metric];if(n==null){exists=false;continue;}
        const px=x(v.source),py=bottom-(bottom-top)*n/max;
        if(exists)ctx.lineTo(px,py);else ctx.moveTo(px,py);
        if(rows.length<=120)ctx.fillRect(px-2,py-2,4,4);
        exists=true;
      }ctx.stroke();
    }
    ctx.fillStyle="#294347";ctx.fillText(caption("原始第 "+start+" 帧"),left,c.height-14);
    if(end!==start){ctx.textAlign="right";ctx.fillText(caption("原始第 "+end+" 帧"),right,c.height-14);ctx.textAlign="left";}
    $("trend-size").textContent="直径中位数（"+sizeUnit(f)+"）";
    const fragment=document.createDocumentFragment();
    trendPage=clamp(trendPage,0,Math.max(0,Math.ceil(rows.length/50)-1));
    $("trend-prev").disabled=trendPage===0;$("trend-next").disabled=(trendPage+1)*50>=rows.length;
    $("trend-page").textContent=(trendPage+1)+" / "+Math.ceil(rows.length/50);
    for(let t=trendPage*50;t<Math.min(rows.length,(trendPage+1)*50);t++){
      const v=rows[t];
      const row=make("tr"),a=make("button",v.source,"text-button"),cell=make("td");
      a.type="button";a.dataset.t=t;cell.append(a);row.append(cell);
      for(const val of [v.outside?"未入组":pick.pending?"待算":v.count,v.outside?"—":pick.pending?"待算":v.waiting,v.outside?"—":pick.pending?"待算":v.measured,format(v.median,2),
        v.q1===null?"—":format(v.q1,2)+" – "+format(v.q3,2)])row.append(make("td",val));
      fragment.append(row);
    }
    $("trend-rows").replaceChildren(fragment);
  }
  function setupFlow(){
    // A nested track tool belongs to the tuning page. Only the top-level review
    // can confirm a saved project so editing a draft cannot confirm its parent.
    if(window.self!==window.top)return;
    const input=new URLSearchParams(location.search);
    if(!flow.read()&&input.has("preview")){
      try{const s=JSON.parse(input.get("preview"));
        if(GUVStability.valid(s.stability)&&GUVRelink.valid(s.relink)&&typeof s.clearOnly==="boolean"&&GUVStrict.valid(s.clearStrictness)&&
           s.ranges&&Object.values(s.ranges).every(r=>Array.isArray(r)&&r.length===2&&r.every(n=>Number.isFinite(n)&&n>=0)&&(!r[1]||r[0]<=r[1]))){
          flow.storeDraft({...flow.def,...s});
          flow.consumeInputs(["preview"]);
        }
      }catch{}
    }else if(input.has("preview"))flow.consumeInputs(["preview"]);
    const validRange=r=>Array.isArray(r)&&r.length===2&&r.every(n=>Number.isFinite(n)&&n>=0)&&(!r[1]||r[0]<=r[1]);
    const settingsKeys=["regionWidths","stability","relink","clear","clearStrictness","ranges","lo","hi","fit","topN","quality","cohort","strategy"];
    if(!input.has("preview")&&settingsKeys.some(k=>input.has(k))){
      const s={...flow.def,ranges:{...flow.def.ranges}},field=study.fields.find(f=>f.key===input.get("field"))||study.fields[0];
      const json=(key,test)=>{try{const x=JSON.parse(input.get(key));return test(x)?x:null;}catch{return null;}};
      if(GUVStability.valid(input.get("stability")))s.stability=input.get("stability");
      if(GUVStrict.valid(input.get("clearStrictness")))s.clearStrictness=input.get("clearStrictness");
      if(["0","1"].includes(input.get("clear")))s.clearOnly=input.get("clear")==="1";
      if(["recommended","adaptive","conservative","legacy"].includes(input.get("fit")))s.trackingFit=input.get("fit");
      if(input.has("topN")){const rule=GUVReliable.parse(input.get("topN"));if(rule!==undefined)s.topN=rule;}
      if(input.has("quality"))s.quality=json("quality",GUVQuality.valid)||s.quality;
      if(input.has("relink"))s.relink=json("relink",GUVRelink.valid)||s.relink;
      if(input.has("regionWidths"))s.regionWidths=json("regionWidths",GUVBands.valid)||s.regionWidths;
      if(input.has("strategy"))s.strategy=json("strategy",x=>x&&typeof x==="object"&&!Array.isArray(x))||s.strategy;
      if(input.has("cohort"))s.cohort=json("cohort",x=>x&&["all","reference","forward","anchor","since"].includes(x.mode)&&x.frames&&typeof x.frames==="object")||s.cohort;
      if(input.has("ranges")){const rs=json("ranges",x=>x&&typeof x==="object"&&!Array.isArray(x)&&Object.values(x).every(validRange));if(rs)for(const u of Object.keys(s.ranges))if(rs[u])s.ranges[u]=rs[u];}
      const range=(s.ranges[field.spatialUnit]||[0,0]).slice();
      for(const [i,k] of ["lo","hi"].entries())if(input.has(k))range[i]=Number(input.get(k));
      if(validRange(range))s.ranges[field.spatialUnit]=range;
      flow.storeDraft(s);
      flow.consumeInputs(settingsKeys);
    }
    $("flow-panel").hidden=false;
    const title={trial:"试跑结果",review:"待确认",confirmed:"已确认",legacy:"已保存"};
    $("flow-title").textContent=title[flow.stage]||"全段复核";
    $("flow-version").textContent="本版项目 · "+study.study;
    $("flow-settings").textContent=flow.summary();
    $("contour-audit").hidden=!study.simpleAnalysis.contourRevision;
    const unresolved=study.simpleAnalysis.manualTransfer?.unresolved||0;
    if(unresolved>0){
      $("transfer-audit").hidden=false;
      $("transfer-audit").textContent="有 "+unresolved+" 条手动修改待核对 · 下载手动修改核对 CSV";
    }
    const confirm=$("flow-confirm"),apply=$("flow-apply"),message=$("flow-message");
    const planner=GUVWorkspace.planner($("apply-impact"));
    const previousSizeRule=study.smartAnalysis?.selection!=="per_frame_equivalent_diameter"&&
      Object.values(flow.def.ranges).some(pair=>pair.some(n=>n>0));
    $("size-migration").hidden=!previousSizeRule;
    let saving=false,displayed=null,displayedLists=null;
    if(model&&window.GUVContourEditor){
      contourEditor=GUVContourEditor({
        state,model,stop:stopPlayback,
        viewport:()=>{
          const {zoom,center}=transform(views.find(v=>!v.reference));
          return {zoom,center:center.map(toNative)};
        },
        block:()=>saving?"请等待当前任务结束。":flow.read()?.next?"请先打开新版本或返回本版。":
          model.pending||activeSelection?.identityPreview?"请先保存或撤销需重算的参数，再修改轮廓。":
          !eventReview.valid()?"请先检查事件参数。":"",
        snapshot:()=>JSON.stringify([state.field.key,state.id,state.time,flow.read(),GUVManual.current,
          eventReview.config(),$("shape-mode").value]),
        async save(contour,progress){
          if(!current())throw Error("其他窗口已更新复核参数，请重新核对。");
          begin();
          try{
            const url=await model.confirm(progress,eventReview.config(),$("shape-mode").value,contour);
            const target=new URL(url,location.href);
            const focus={...roster.focusParams(),field:contour.field,guv:contour.id,frame:contour.frame,image:state.channel};
            // A manual-only ID ceases to exist after its last outline is removed.
            if(contour.edits?.[0]?.method==="restore"&&state.field.manualTrackIds?.includes(contour.id)&&
                state.field.frames.filter(fr=>fr.lookup.has(contour.id)).length===1){
              delete focus.guv;
              target.searchParams.delete("guv");
            }
            for(const [k,v] of Object.entries(focus))target.searchParams.set(k,v);
            if(isCompare())target.searchParams.set("ref",state.field.frames[state.ref].sourceFrame);
            if($("region-settings").open)target.searchParams.set("showBands","1");
            flow.move(target.href,"full");location.assign(target.href);
          }catch(e){
            saving=false;roster.lock(false);eventReview.lock(false);redraw(true);throw e;
          }
        }
      });
    }
    const trialResult=$("expert-result");
    let trialURL;
    function redraw(force=false){
      if(saving)return;
      model?.sync();
      const pending=flow.read(),shift=pending?.next;
      const pendingChanged=!!pending!==!!displayed;
      displayed=pending;
      if(!pending?.incomplete)unfinishedRange=null;
      const live=flow.liveFilters(pending);
      const draft=pending?.draft;
      const visible=draft||flow.def,n=GUVReliable.value(visible.topN);
      const changes=draft&&!shift&&!pending?.incomplete?flow.differences(visible):[];
      $("draft-changes").hidden=!changes.length;
      if(!changes.length)$("draft-changes").open=false;
      $("draft-count").textContent="（"+changes.length+"）";
      $("draft-lines").replaceChildren(...changes.map(text=>make("li",text)));
      const changed=!flow.same(flow.previewSettings(),visible)||!flow.same(displayedLists,GUVManual.current);
      displayedLists=GUVManual.current;
      $("flow-clear").checked=visible.clearOnly;$("clear-strictness").value=visible.clearStrictness;
      $("flow-admission").value=visible.stability;
      showStrength(visible.stability,visible.relink);
      const widths=visible.regionWidths||flow.def.regionWidths;
      if(pending?.issue!=="regions")bands.set(widths,false,visible.regionPolicy);
      regionBlocked=!!shift;
      expert.lock(regionBlocked);
      $("flow-start-here").disabled=$("flow-anchor-here").disabled=$("flow-reference-here").disabled=$("flow-all").disabled=regionBlocked;
      $("flow-all").hidden=!model||visible.cohort.mode==="all";
      bands.lock(regionBlocked);
      flow.setRegions(widths,visible.regionPolicy);
      for(const id of ["flow-clear","tracking-strength","flow-admission","flow-low","flow-high"])$(id).disabled=!!shift;
      bars.lock(!!shift);
      $("clear-strictness").disabled=$("flow-clear").disabled||!visible.clearOnly;
      if(changed||pendingChanged||!flow.same(topControls.get(),n)){
        flow.setTop(n,visible.quality);
        if(pending?.issue!=="topN")topControls.set(n,visible.quality);
        flow.setShape(visible.clearOnly,visible.clearStrictness);flow.setTracking(visible.stability,visible.relink);flow.setRanges(visible.ranges);flow.setScope(visible.cohort,visible.trackingFit);flow.setStrategy(visible.strategy);
      }
      if((force===true||changed||pendingChanged)&&$("field").options.length){refresh();if(state.page==="figures")renderTrend();}
      expert.sync(visible,pending?.issue==="expert");windowPreview?.update();
      // Only analysis edits invalidate a trial. Rebuild its link from the clean
      // result URL so later output edits (including switching Event off) survive.
      if(trialURL&&!trialResult.hidden){
        if(eventReview&&!eventReview.valid())trialResult.removeAttribute("href");
        else trialResult.href=carryOutput(trialURL).href;
      }
      apply.hidden=!!live||!flow.online||!!shift||(!pending&&flow.stage!=="trial");
      apply.disabled=false;
      const issue=pending?.incomplete?(pending.issue||"tuning"):null;
      apply.textContent=issue==="expert"||issue==="tuning"?"检查高级设置":issue==="regions"?"检查膜区设置":issue==="range"?"检查直径范围":issue==="topN"?"检查优选数值":
        flow.stage==="trial"?"运行全段并复核":"保存新版本并复核";
      const planNeeded=!shift&&!issue&&draft&&!live;
      const workers=$("expert-workers");
      planner.update(planNeeded&&flow.online&&workers.checkValidity()?
        {...draft,action:"full",trialFrames:null,workers:workers.valueAsNumber}:null,
        planNeeded?flow.impact(draft):"",
        planNeeded?apply:null,planNeeded?flow.workKind(draft):"");
      updateRegionSample();
      const oldMaximum=GUVStability.strengthNumber(flow.def.relink)>=10&&study.fields.some(f=>f.candidateMode!=="free_outline"&&f.frames.length>=3&&!f.bracketRecovery?.enabled);
      const oldLinks=(study.simpleAnalysis?.relinkVersion??2)<4&&study.fields.some(f=>f.frames.length>1&&f.relinkAudit);
      $("candidate-history").hidden=!study.candidateCatalog;
      const unmatched=Object.values(study.simpleAnalysis?.unmatchedObservationExclusions||{}).reduce((n,rows)=>n+rows.length,0);
      if(unmatched)$("candidate-history").textContent="候选与版本 · "+unmatched+" 条旧版单帧排除需复核";
      $("flow-recover").hidden=!flow.online||flow.stage==="trial"||!!pending||!(study.candidateCatalog||oldLinks||oldMaximum||study.fields.some(f=>f.frames.length>1&&!f.localRecovery));
      $("flow-recover").textContent=study.candidateCatalog?"补检并保存新版本":oldLinks?"重新核对断轨与漏检":oldMaximum?"补测单帧缺口":"补找漏检";
      $("flow-recover").disabled=false;
      poolLocked=!!shift||!!pending?.incomplete||window.self!==window.top;
      poolButton(visible,activeSelection?.ranking,poolLocked);
      topControls.lock(!!shift);$("top-apply-link").hidden=!!live||!pending||!!shift;
      const edited=!flow.same(GUVManual.saved,GUVManual.current);
      const shapeEdit=model&&$("shape-mode").value!==(study.simpleAnalysis.shapeMode||"basic");
      $("shape-mode").disabled=saving||!!shift;
      $("extra-menu").hidden=$("shape-option").hidden && $("event-toggle").hidden && $("shape-group").hidden && $("shape-result").hidden;
      $("extra-menu").classList.toggle("extra-active",$("event-enabled").checked || $("shape-mode").value!=="off" || visible.strategy.split_detection===true);
      const eventEdit=eventReview?.dirty||shapeEdit;
      $("flow-title").textContent=(shift?"已有新结果":issue?"参数待检查":live?"筛选预览":pending?"待更新":edited?"名单已调整":shapeEdit?"形状统计已改":eventEdit?"事件设置已改":title[flow.stage]||"全段复核")+(flow.online?"":" · 离线");
      $("flow-title").dataset.stage=!flow.online?"offline":pending||edited||eventEdit?"editing":"saved";
      $("flow-context").textContent=!flow.online?"从桌面程序打开可生成正式统计":shift?"":issue?"修正后可继续":
        live?"名单已更新，沿用原测量":pending?"主图保留本版实测":flow.stage==="trial"?"全段运行后可编辑名单":
        edited?"确认后另存统计":shapeEdit?"确认后另存统计":eventEdit?"确认后更新事件":"";
      $("export-menu").hidden=!model && !document.querySelector("#export-menu :is(a,button):not([hidden])");
      $("flow-title").dataset.tip=flow.online?(live?"仅更新筛选 · 沿用已有编号和实测，无需读取原图。确认后按当前名单另存统计。":"确认后按当前名单另存统计。"):"离线可导出 CSV。生成正式统计和趋势图时，请从 GUV Studio 打开已有结果。";
      $("flow-results").hidden=!flow.confirmed||edited||!!pending;
      $("flow-results").textContent=previousSizeRule?"查看旧版统计":eventEdit?"已保存的统计":"正式统计";
      confirm.hidden=!model||!flow.online||(!!pending&&!live)||(flow.confirmed&&!previousSizeRule&&!live&&!edited&&!eventEdit&&model.hasGroup&&model.hasTrackSummary&&!model.needsPaired);
      confirm.textContent=live?"确认并生成统计":previousSizeRule&&flow.confirmed?"按等效直径重新生成统计":flow.confirmed&&model?.needsPaired&&!edited&&!eventEdit?"更新配对统计":flow.confirmed&&!edited&&!eventEdit&&!model?.hasTrackSummary?"补充单球统计":flow.confirmed&&(edited||eventEdit)?"重新生成正式统计":"生成正式统计";
      confirm.disabled=confirm.hidden||!eventReview?.valid();
      contourEditor?.refresh();
      $("flow-use-saved").hidden=!pending&&!shapeEdit;
      $("flow-use-saved").disabled=false;
      $("flow-use-saved").textContent=shift?"返回本版":!pending&&shapeEdit?"还原形状导出":"撤销参数修改";
      $("flow-next").hidden=!shift;
      if(shift){$("flow-next").href=shift;$("flow-next").textContent=pending.action==="trial"?"打开试跑结果":pending.action==="confirm"?"打开正式统计":"打开新结果";}
      message.textContent=shift?"任务完成，请打开结果。":
        issue==="expert"?"请检查常用参数中的帧号或范围。":
        issue==="regions"?"请检查膜区宽度和间隔。":
        issue==="range"?"请检查直径范围，最大值填 0 表示不限。":
        issue==="topN"?topControls.error():
        issue?"请补全常用参数。":
        draft&&flow.rebuildScope(draft.cohort)?"当前显示已保存的编号和范围。更新后按新范围重读原图并建立编号。":
        draft&&flow.online&&flow.same(widths,study.simpleAnalysis.previousRegions?.widths)&&flow.same(visible.regionPolicy,study.simpleAnalysis.previousRegions?.regionPolicy||{channelName:"",adaptive:false})?"当前显示原读数。应用后优先恢复上一组。":
        draft&&(!flow.same(widths,flow.def.regionWidths)||!flow.same(visible.regionPolicy,flow.def.regionPolicy))?(flow.online?"单球面板预览本帧读数。应用到全段后更新曲线。":"仅预览范围。请从 GUV Studio 打开项目，应用后重测。"):
        !eventReview?.valid()&&model?"请检查直径变化的阈值，修正后即可确认。":
        draft&&!flow.online&&!live?"离线仅预览，无法重新测量原图。":
        draft&&model&&!live?"":
        shapeEdit&&$("shape-mode").value==="cluster"?"将按全项目实测轮廓聚类，分别汇总全部与入选，不改变编号。":"";
    }
    function current(){
      if(saving)return false;
      if(flow.same(displayed,flow.read()))return true;
      redraw();return false;
    }
    $("flow-use-saved").onclick=()=>{
      if(!current())return;
      if(model){$("shape-mode").value=study.simpleAnalysis.shapeMode||"basic";syncShapeChoice();}
      flow.clear();expert.sync(flow.def,false,true);unfinishedRange=null;topControls.set(flow.def.topN,flow.def.quality);
      redraw(true);
    };
    function begin(){
      stopPlayback();bars.lock(true);planner.dispose();
      $("flow-start-here").disabled=$("flow-anchor-here").disabled=$("flow-reference-here").disabled=$("flow-all").disabled=true;
      regionBlocked=true;windowPreview?.update();expert.lock(true);bands.lock(true);updateRegionSample();
      roster?.lock(true);
      eventReview?.lock(true);$("shape-mode").disabled=true;
      saving=true;apply.disabled=confirm.disabled=$("flow-recover").disabled=$("flow-use-saved").disabled=true;
      contourEditor?.refresh();
      for(const id of ["flow-clear","clear-strictness","tracking-strength","flow-admission","flow-low","flow-high"])$(id).disabled=true;
      topControls.lock(true);poolLocked=true;$("rank-open-pool").hidden=true;
    }
    async function applyFull(searchMissing,measureRegions=false){
      if(!current()||!flow.online)return;
      const p=flow.read();
      if(p?.next||p?.incomplete||(searchMissing?!!p:!measureRegions&&!p?.draft&&flow.stage!=="trial"))return;
      if(!$("expert-workers").checkValidity()){expert.open();$("expert-workers").reportValidity();return;}
      const splitOnly=!searchMissing&&p?.draft&&flow.workKind(p.draft)==="split";
      if(!measureRegions&&!splitOnly&&study.fields.some(f=>f.frames.some(fr=>Object.keys(fr.manualContours||{}).length))&&
          !window.confirm(window.GUVLocale?.translate("重新找球或重追将从自动候选开始，不沿用人工轮廓。当前修正版会保留。继续生成新版本？")??"重新找球或重追将从自动候选开始，不沿用人工轮廓。当前修正版会保留。继续生成新版本？"))return;
      const settings=searchMissing?{...flow.def,searchMissing:true}:p?.draft||flow.def;
      const calibrated=!searchMissing&&!settings.regionPolicy?.channelName&&regionEvidence?.token&&flow.same(settings.regionWidths,regionEvidence.widths);
      if(calibrated&&study.fields.length>1&&!window.confirm(caption("这组宽度来自一个视野，应用后全部 "+study.fields.length+" 个视野和所有通道都将使用相同的原图像素距离。"+
          (regionEvidence.differentFields?"其中 "+regionEvidence.differentFields+" 个视野的边界方法或标定不同，可能漏掉亮环。":"请确认各视野的标定和成像条件可比。")+"继续？")))return;
      begin();
      message.textContent=searchMissing?"正在核对原图并另存完整复核…":"正在应用参数并生成完整复核…";
      try{
        const url=await flow.run({...settings,...(measureRegions?{measureRegions:true}:{}),...(calibrated?{regionProfileToken:regionEvidence.token}:{}),action:"full",trialFrames:null,workers:$("expert-workers").valueAsNumber},s=>{message.textContent=s;});
        const target=carryOutput(url);
        if(roster){
          const focus=roster.focusParams();
          for(const [k,v] of Object.entries(focus))target.searchParams.set(k,v);
          target.searchParams.set("fromStudy",study.study);
          target.searchParams.set("image",state.channel);
          if(isCompare())target.searchParams.set("ref",state.field.frames[state.ref].sourceFrame);
          if($("region-settings").open)target.searchParams.set("showBands","1");
        }
        if(!$("review-expert").hidden)target.hash="review-expert";
        flow.move(target.href,"full");location.assign(target.href);
      }catch(e){saving=false;roster?.lock(false);eventReview?.lock(false);$("flow-recover").disabled=false;redraw();message.textContent=e.message;}
    }
    applyRegionSettings=()=>applyFull(false,true);
    apply.onclick=()=>{
      if(!current()||apply.hidden)return;
      if(["expert","tuning"].includes(displayed?.issue)){const issue=displayed.issue;expert.focus();if(issue==="tuning"&&expert.valid())expert.edit();return;}
      if(displayed?.incomplete){
        showPage("viewer");
        if(displayed.issue==="regions"){bands.focus();return;}
        if(displayed.issue==="range"){
          expandFilters(true);
          if(unfinishedRange&&state.field.key!==unfinishedRange.field){
            setField(unfinishedRange.field);
            $("flow-low").value=unfinishedRange.low;$("flow-high").value=unfinishedRange.high;
          }
          $("flow-high").focus();
        }else{
          expandFilters(true);($("top-enabled").checked?$("top-limit"):$("top-enabled")).focus();
        }
        return;
      }
      applyFull(false);
    };
    $("flow-recover").onclick=()=>applyFull(true);
    $("expert-trial").onclick=async()=>{
      const p=flow.read(),frames=$("expert-frames"),workers=$("expert-workers");
      if(!current()||!flow.online||p?.next)return;
      if(p?.incomplete){if(p.issue==="expert")expert.focus();else apply.click();return;}
      if(!frames.reportValidity()||!workers.reportValidity())return;
      const settings=p?.draft||flow.def;
      trialResult.hidden=true;
      begin();message.textContent="正在按当前设置试跑…";
      try{
        const url=await flow.run({...settings,action:"trial",trialFrames:frames.valueAsNumber,workers:workers.valueAsNumber},s=>{message.textContent=s;});
        trialURL=url;trialResult.hidden=false;
        saving=false;roster?.lock(false);eventReview?.lock(false);redraw();
        message.textContent="试跑完成，可打开试跑结果。完整项目保留当前设置。";
      }catch(e){saving=false;roster?.lock(false);eventReview?.lock(false);redraw();message.textContent=e.message;}
    };
    confirm.onclick=async()=>{
      if(!current()||confirm.hidden||(flow.read()&&!flow.liveFilters(flow.read()))||!flow.online||!model)return;
      begin();message.textContent="正在按本版参数生成正式统计…";
      try{
        const url=await model.confirm(s=>{message.textContent=s;},eventReview.config(),$("shape-mode").value);
        location.assign(url);
      }catch(e){saving=false;roster?.lock(false);eventReview?.lock(false);redraw();message.textContent=e.message;}
    };
    updateFlow=redraw;flow.watch(redraw);redraw();
  }
  // Keep transient information panels mutually exclusive. Preserve the user's
  // expanded per-track statistics and sampling controls when switching frames.
  const popovers=["project-info","method-details","acquisition-panel","image-layers"].map($);
  for(const item of popovers)item.addEventListener("toggle",()=>{
    if(item.open)for(const sibling of popovers)if(sibling!==item)sibling.open=false;
  });
  document.addEventListener("click",e=>{
    // A channel change replaces its own button before this event bubbles.
    const path=e.composedPath();
    if(path.includes($("task-guide")))return;
    for(const item of popovers){
      if(!item.open||path.includes(item))continue;
      if(item.id==="acquisition-panel"&&path.some(el=>el.matches?.(".acquisition-body,.timebar,#channel,#image-channel")))continue;
      item.open=false;
    }
  });
  document.addEventListener("keydown",e=>{
    if(e.key!=="Escape"||document.querySelector("dialog[open]"))return;
    for(const item of popovers)if(item.open){
      item.open=false;item.querySelector("summary").focus({preventScroll:true});
    }
  });
  document.addEventListener("keydown",e=>{
    if($("contour-editor")?.open||$("motion-dialog")?.open)return;
    if(state.page!=="viewer"||state.draft||e.defaultPrevented||e.metaKey||e.ctrlKey||e.altKey||e.shiftKey||
       e.target.closest?.("input,select,textarea,button,a,summary,[contenteditable],[role=button]"))return;
    if(e.key===" "&&!e.repeat){e.preventDefault();$("play").click();}
    if(e.key==="ArrowLeft"||e.key==="ArrowRight"){
      e.preventDefault();stopPlayback();setFrame(state.time+(e.key==="ArrowLeft"?-1:1));
    }
  });
  $("profile-link").onclick=()=>{$("profile").open=true;};
  $("profile").ontoggle=()=>{if($("profile").open&&state.page==="viewer"){drawTrace();observations();}};
  $("total-frames").textContent=study.fields.reduce((n,f)=>n+f.frames.length,0).toLocaleString("zh-CN");
  $("total-tracks").textContent=study.fields.reduce((n,f)=>n+f.fixed.length,0).toLocaleString("zh-CN");
  $("field").replaceChildren(...study.fields.map(f => option(f.key, `${f.source} / ${f.label}`)));
  $("lookup").addEventListener("focus", updateSuggestions);
  $("lookup").addEventListener("input", updateSuggestions);
  document.querySelectorAll("[data-page]").forEach(b => b.addEventListener("click", () => {
    showPage(b.dataset.page);
    if (b.dataset.page === "viewer") refresh();
  }));
  $("field").addEventListener("change", e => setField(e.target.value));
  $("include-supp").addEventListener("change", highlightTrack);
  function inspectNext(rows){
    if(!rows.length)return;
    stopPlayback();
    const current=rows.findIndex(x=>x.t===state.time&&publicId(x.o)===state.id);
    const next=current<0?(rows.find(x=>x.t>=state.time)||rows[0]):rows[(current+1)%rows.length];
    setFrame(next.t);
    selectTrack(publicId(next.o),true);
  }
  $("inspect-bracket").onclick=()=>inspectNext(bracketRows);
  $("inspect-measure").onclick=()=>inspectNext(measureRows);
  $("inspect-rims").onclick=()=>{
    $("outline").checked=true;
    inspectNext(rimRows);
  };
  $("open-filter").addEventListener("change", () => {
    if(!onlySelected()&&!state.id)state.id=preferredTrack||state.field.fixed[0];
    preferredTrack=onlySelected()?state.id:null;
    $("search-status").textContent="";
    refresh();
  });
  $("track-list").addEventListener("click", e => {
    const button = e.target.closest("[data-id]");
    if (button) selectTrack(button.dataset.id);
  });
  $("inspect-missing").onclick=()=>{
    const id=$("inspect-missing").dataset.track;
    if(!state.field.series.has(id))return;
    stopPlayback();
    const anchor=nearestObservation(id,state.time);
    if(anchor>=0){state.ref=anchor;state.compare=true;}
    $("follow").checked=true;
    selectTrack(id,true);
  };
  $("search").addEventListener("submit", e => {
    e.preventDefault();
    let q = $("lookup").value.trim().toUpperCase();
    if (/^G?\d+$/.test(q)) q = `${state.field.key}_G${q.replace(/^G/,"").padStart(2,"0")}`;
    if(flow&&!index.has(q)){
      const original=state.field.frames[state.time].objects.find(o=>o[0]===q);
      if(original)q=publicId(original);
    }
    if (!index.has(q)) {
      offerInspection(null);
      $("search-status").textContent = "未找到此编号。短编号在当前视野内查找。";
      return;
    }
    stopPlayback();
    const field = index.get(q);
    if (field.key !== state.field.key) setField(field.key);
    selectTrack(q);
  });
  $("frame-slider").addEventListener("input", e => { stopPlayback(); setFrame(+e.target.value-1); });
  $("frame-number").addEventListener("change", e => { stopPlayback(); const i=state.field.frames.findIndex(f=>f.sourceFrame===e.target.valueAsNumber); setFrame(i>=0?i:state.time); });
  $("back").addEventListener("click", () => { stopPlayback(); setFrame(state.time-1); });
  $("next").addEventListener("click", () => { stopPlayback(); setFrame(state.time+1); });
  $("play").addEventListener("click", () => {
    if (state.timer) { stopPlayback(); return; }
    if (state.time+1 === state.field.frames.length) setFrame(0);
    $("play").textContent = "Ⅱ";
    $("play").setAttribute("aria-label", "暂停");
    state.timer = setInterval(() => {
      if (state.time+1 === state.field.frames.length-1) {
        setFrame(state.time+1);
        stopPlayback();
      } else setFrame(state.time+1);
    }, 430);
  });
  $("compare").addEventListener("click", () => { state.compare = !state.compare; refresh(); });
  $("reference-frame").addEventListener("change", e => { state.ref = +e.target.value; refresh(); });
  $("pin").addEventListener("click", () => { state.ref = state.time; state.compare = true; refresh(); });
  $("show-gallery").addEventListener("click", () => {
    $("gallery").hidden = !$("gallery").hidden;
    $("show-gallery").setAttribute("aria-expanded", String(!$("gallery").hidden));
    renderGallery();
    refresh();
  });
  $("gallery").addEventListener("click", e => {
    const btn = e.target.closest("[data-frame]");
    if (btn) { stopPlayback(); setFrame(+btn.dataset.frame); }
  });
  $("image-channel").addEventListener("change", () => {
    state.channel = $("image-channel").value;
    renderGallery();
    refresh();
  });
  $("trace-channel").addEventListener("change", refresh);
  for (const name of ["outline", "fit-circle", "core", "centers", "labels", "suggestions", "follow"]) $(name).addEventListener("change", paintAll);
  $("reset-zoom").addEventListener("click", () => { $("follow").checked = false; resetViews(); paintAll(); });
  $("metric").addEventListener("change", () => {drawTrace();observations();});
  $("size-rows").addEventListener("click",e=>{
    const button=e.target.closest("button[data-frame]");
    if (button) {stopPlayback();setFrame(+button.dataset.frame);}
  });
  $("size-prev").addEventListener("click",()=>{stopPlayback();sizePage--;renderSizePage();});
  $("size-next").addEventListener("click",()=>{stopPlayback();sizePage++;renderSizePage();});
  for (const [button, direction] of [["prev-hit",-1],["next-hit",1]]) {
    $(button).addEventListener("click", () => {
      stopPlayback();
      const series = state.field.series.get(state.id) || Array(state.field.frames.length).fill(null);
      let t = state.time + direction;
      while (t >= 0 && t < series.length && metricValue(series[t])==null) t += direction;
      if (t >= 0 && t < series.length) setFrame(t);
    });
  }
  $("trace").addEventListener("click", e => {
    stopPlayback();
    const box = $("trace").getBoundingClientRect();
    const x = (e.clientX-box.left)*$("trace").width/box.width;
    const frames = state.field.frames;
    const elapsed=timeline(state.field);
    const cursor=(x-85)/($("trace").width-110)*(elapsed.at(-1) || 1);
    const t=elapsed.reduce((best,time,i)=>Math.abs(time-cursor)<Math.abs(elapsed[best]-cursor)?i:best,0);
    setFrame(t);
  });

  $("add-review").addEventListener("click", () => openReview());
  $("close-review").addEventListener("click", closeReview);
  $("review-scope").addEventListener("change", reviewTarget);
  ["edit-x", "edit-y", "edit-d"].forEach(name => $(name).addEventListener("input", paintAll));
  $("pick-center").addEventListener("click", () => {
    const d = state.draft;
    if (d.field !== state.field.key) setField(d.field,d.frame-1);
    else setFrame(d.frame-1);
    state.pick = true;
    $("draft-info").textContent = "点击当前帧画面以标记建议中心。";
    $("main-canvas").scrollIntoView({block: "nearest", behavior: "smooth"});
  });
  $("review-form").addEventListener("submit", e => {
    e.preventDefault();
    const newId = typeof crypto.randomUUID === "function" ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
    const stamp = new Date().toISOString();
    const d = state.draft;
    const geometry = draftGeometry();
    if ((geometry.x == null) !== (geometry.y == null) || (geometry.diameter != null && geometry.x == null)) {
      $("draft-info").textContent = "请同时填写 X 和 Y。建议直径需要配合建议中心。";
      return;
    }
    const saved = parseNote({...d, ...geometry, id: d.id || newId,
      object: $("review-scope").value === "object" ? d.object : "",
      reviewer: $("reviewer").value, type: $("review-type").value, replacement: $("replacement").value,
      text: $("review-text").value, created: d.created || stamp, updated: stamp,
    });
    if (!saved) { $("draft-info").textContent = "请填写有效的复核人和复核对象。"; return; }
    notes = [...notes.filter(n => n.id !== saved.id), saved];
    try { localStorage.setItem(reviewerKey, saved.reviewer); } catch { persistence = false; }
    persist();
    closeReview();
    $("search-status").textContent = persistence ? "已保存，可在「批注」导出。" : "复核意见已记录，请在关闭页面前导出。";
  });
  $("review-rows").addEventListener("click", e => {
    const button = e.target.closest("[data-note]");
    if (!button) return;
    const note = notes.find(n => n.id === button.dataset.note);
    if (button.dataset.action === "delete") {
      if (window.confirm(window.GUVLocale?.translate("删除这条复核意见？")??"删除这条复核意见？")) {
        notes = notes.filter(n => n.id !== note.id);
        persist();
        renderReviews();
      }
    } else goToNote(note, button.dataset.action === "edit");
  });
  $("export-json").addEventListener("click", async () => {
    if(bookmarkStore)await bookmarkStore.ready.catch(()=>{});
    if(noteStore)await noteStore.ready.catch(()=>{});
    download(JSON.stringify({schema: 1, study: study.study, notes,bookmarks:bookmarkStore?.values()||[]}, null, 2), "json", "application/json");
  });
  $("export-csv").addEventListener("click", () => {
    const calibrated = [...fields.values()].every(field => sizeUnit(field) === "µm");
    const cols = ["记录ID","文件","视野","帧","GUV编号","复核人","类型","建议关联编号",
      "建议中心 X(px)","建议中心 Y(px)",calibrated ? "建议等效直径(µm)" : "建议等效直径","说明","最后更新"];
    if (!calibrated) cols.push("直径单位");
    cols.push("原始帧号");
    const quote = v => {
      const safe = v == null ? "" : typeof v === "string" && /^[\s]*[=+\-@]/.test(v) ? "'" + v : String(v);
      return '"' + safe.replaceAll('"','""') + '"';
    };
    const rows = notes.map(n => {
      const field = fields.get(n.field);
      const row = [n.id, field.file, field.label, n.frame, n.object, n.reviewer, n.type,
        n.replacement, n.x, n.y, n.diameter, n.text, n.updated];
      if (!calibrated) row.push(sizeUnit(field));
      row.push(field.frames[n.frame-1].sourceFrame ?? n.frame);
      return row;
    });
    download("\uFEFF"+[cols, ...rows].map(row => row.map(quote).join(",")).join("\r\n"), "csv", "text/csv;charset=utf-8");
  });
  $("import-notes").addEventListener("click", () => $("notes-file").click());
  $("notes-file").addEventListener("change", async e => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      if (file.size > 10*1024*1024) throw Error("file size");
      const incoming = JSON.parse(await file.text());
      if (incoming.schema !== 1 || incoming.study !== study.study || !Array.isArray(incoming.notes)) throw Error("schema");
      const combined = new Map(notes.map(n => [n.id,n]));
      let changes = 0, invalid = 0;
      for (const object of incoming.notes) {
        const n = parseNote(object);
        if (!n) { invalid++; continue; }
        const previous = combined.get(n.id);
        if (!previous || n.updated > previous.updated) { combined.set(n.id,n); changes++; }
      }
      notes = Array.from(combined.values());
      persist();
      if(bookmarkStore && Array.isArray(incoming.bookmarks)){
        await bookmarkStore.ready.catch(()=>{});
        const merged=new Map(bookmarkStore.values().map(b=>[b.id,b]));
        for(const item of incoming.bookmarks){
          const f=fields.get(item?.field);
          if(!f||typeof item?.id!=="string"||!item.id.trim()||item.id.length>200||
             !f.frames.some(fr=>fr.sourceFrame===item.sourceFrame)||(item.object&&!f.series.has(item.object))){invalid++;continue;}
          const previous=merged.get(item.id);
          if(!previous||String(item.updated||"")>String(previous.updated||"")){
            merged.set(item.id,{id:item.id,field:item.field,object:item.object||"",sourceFrame:item.sourceFrame,updated:String(item.updated||"").slice(0,50)});changes++;
          }
        }
        await bookmarkStore.save([...merged.values()]).catch(()=>{});
      }
      renderReviews();
      $("review-feedback").textContent = `新增或更新 ${changes} 条，跳过无效记录 ${invalid} 条。当前共 ${notes.length} 条。`;
    } catch {
      $("review-feedback").textContent = "导入失败，请选择此分析包导出的复核 JSON。";
    }
    e.target.value = "";
  });

  const templateFields=study.fields.filter(field=>field.referenceCsv);
  $("reference-exports").hidden=!templateFields.length;
  for (const field of templateFields) {
    const link=make("a",`${field.file} / ${field.label}.csv`);
    link.href=field.referenceCsv.split("/").map(encodeURIComponent).join("/");
    link.download=field.referenceCsv.split("/").at(-1);
    $("reference-files").append(link);
  }

  const figures = study.figures;
  for (const [title, filename] of figures) {
    const item = make("figure");
    const img = make("img");
    img.alt = title;
    img.src = "figures/" + filename;
    img.loading = "lazy";
    const caption = make("figcaption", title);
    const link = make("a", "查看高清 ↗");
    link.href = img.src;
    link.target = "_blank";
    link.rel = "noopener";
    caption.append(link);
    item.append(img, caption);
    $("figure-grid").append(item);
  }
  const requested = new URLSearchParams(location.search);
  // A new tracking run may reuse a label for a different object.
  const sameTracks=!requested.has("fromStudy")||requested.get("fromStudy")===study.simpleAnalysis?.reusedFrom;
  const queriedId=sameTracks?requested.get("guv"):null,owner=index.get(queriedId),requestedField=fields.get(requested.get("field"));
  const target=requestedField||owner,tool=requested.get("tool");
  if (target) {
    const findFrame=key=>target.frames.findIndex(f=>f.sourceFrame===Number(requested.get(key)));
    setField(target.key,Math.max(0,findFrame("frame")));
    if(requested.has("channel")&&channels(target).some(c=>c.id+1===Number(requested.get("channel"))))
      $("trace-channel").value=String(Number(requested.get("channel"))-1);
    if(Array.from($("image-channel").options).some(o=>o.value===requested.get("image")))
      state.channel=$("image-channel").value=requested.get("image");
    if(simple&&bands&&requested.get("showBands")==="1")$("region-settings").open=true;
    if(findFrame("ref")>=0){state.ref=findFrame("ref");state.compare=true;}
    if(owner===target){$("follow").checked=true;selectTrack(queriedId,true);}
    else{
      if(tool==="note")state.id=null;
      refresh();
      if(queriedId)$("search-status").textContent="该编号未保存在本视野中。";
    }
  } else {
    setField(state.field.key, state.field.cohortMode==="reference" ? state.field.referenceIndex : state.field.cohortMode==="all_frames" ? 0 : state.time);
  }
  if(tool==="note"&&(!queriedId||owner===target))openReview();
  if(tool==="reviews"||tool==="figures")showPage(tool);
}
