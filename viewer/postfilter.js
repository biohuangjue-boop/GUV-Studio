"use strict";
(() => {
  const $=id=>document.getElementById(id);
  const study=window.GUV_STUDY;
  const fields=(study?.fields||[]).filter(f=>f.cohortMode==="all_frames");
  const beforeConfirmation=study?.simpleAnalysis&&(study.previewOnly||study.simpleAnalysis.stage==="review");
  if(beforeConfirmation){
    $("summary").hidden=true;
    const hint=$("summary").closest(".actions")?.nextElementSibling;
    if(hint)hint.textContent="这里可导出当前视野的逐球原始记录。全段汇总图表在完整复核页确认本版参数后生成。";
  }
  if (!fields.length) {
    $("layout").hidden=true; $("failure").hidden=false;
    $("failure").textContent="请打开逐帧全场结果，或在桌面程序中先运行一次全量分析。";
    return;
  }
  const svgNS="http://www.w3.org/2000/svg";
  const finite=v=>typeof v==="number" && Number.isFinite(v);
  const reason={selected:"保留",unmeasured:"筛选所需直径缺测",out_of_range:"直径超出范围",uncertain:"身份待定",not_reference:"对照帧未观测",missing:"所选编号当帧缺测"};
  Object.assign(reason,{shape_excluded:"形态排除",shape_blocked:"入组编号当帧形态排除",reference_shape:"对照帧形态排除"});
  let field,frames,provisional,first,highlight=null;
  let clearPreference=study.smartAnalysis?.clearOnly===true;
  const strictBox=$("clear-strictness");strictBox.value=GUVStrict.normalize(study.smartAnalysis?.clearStrictness||study.simpleAnalysis?.clearStrictness);
  function shapeReasons(o) {
    const decision=GUVStrict.evaluate(o?.[24],strictBox.value);
    if (typeof o?.[24]?.keep!=="boolean") return ["missing_evidence"];
    if (decision.keep) return [];
    return Array.isArray(decision.reasons)&&decision.reasons.length?[...new Set(decision.reasons.map(String))]:["shape_rejected"];
  }
  function shapeText(codes) {
    const defaults={missing_evidence:"该观测未保存形态证据",shape_rejected:"未通过单球形态判定"};
    return codes.map(k=>field.shapeQuality?.reasons?.[k]??defaults[k]??k).join("、");
  }
  const option=(v,t)=>new Option(t,String(v));
  const diameter=(o,m)=>finite(o?.[m]) && o[m]>0 ? o[m] : null;
  function settings() {
    if ($("low").validity.badInput || $("high").validity.badInput) throw new Error("请输入有效的直径数值。");
    const lo=Number($("low").value||0),hi=Number($("high").value||0);
    if (!finite(lo)||!finite(hi)||lo<0||hi<0||(hi>0 && hi<lo)) throw new Error("直径须非负，最大值应大于或等于最小值，或留空。");
    return {lo,hi,m:$("metric").value==="detected"?23:20,ref:Number($("ref").value),fixed:$("mode").value==="reference",keepUnknown:$("tentative").checked,level:strictBox.value,clear:$("clearOnly").checked};
  }
  function classify(o,s) {
    const uncertain=!s.keepUnknown && (o[8]==="身份待定" || provisional.has(o[0]));
    if (!s.clear && uncertain) return "uncertain";
    const d=diameter(o,s.m);
    if ((s.lo||s.hi) && d===null) return "unmeasured";
    if ((s.lo && d<s.lo)||(s.hi && d>s.hi)) return "out_of_range";
    if (uncertain) return "uncertain";
    if (s.clear && shapeReasons(o).length) return "shape_excluded";
    return "selected";
  }
  function prepare(s) {
    const anchor=new Map(),selected=new Set();
    if (s.fixed) for (const o of frames[s.ref].objects) {
      const status=classify(o,s); anchor.set(o[0],{o,status});
      if (status==="selected") selected.add(o[0]);
    }
    return {s,anchor,selected,valid:new Map()};
  }
  function current(t,p) {
    const seen=new Set(),observations=[],kept=[];
    let unmeasured=0,accepted=0,rejected=0,blocked=0,referenceShape=0,missing=0;
    for (const o of frames[t].objects) {
      const id=o[0],base=p.anchor.get(id);
      let status=p.s.fixed ? (base?.status||"not_reference") : classify(o,p.s);
      let codes=p.s.clear?shapeReasons(o):[];
      if (p.s.clear && p.s.fixed) {
        if (status==="selected" && codes.length) status="shape_blocked";
        else if (status==="shape_excluded" && t!==p.s.ref) {status="reference_shape";codes=shapeReasons(base.o);}
      }
      const row={id,o,status,codes};observations.push(row);seen.add(id);
      if (status==="selected" || status==="shape_blocked") kept.push(row);
      if (status==="selected") accepted++;
      if (status==="unmeasured") unmeasured++;
      if (status==="shape_blocked" || status==="shape_excluded") rejected++;
      if (status==="shape_blocked") blocked++;
      if (status==="reference_shape") referenceShape++;
    }
    const located=kept.length;
    if (p.s.fixed) for (const id of p.selected) if (!seen.has(id)) {kept.push({id,o:null,status:"missing",codes:[]});missing++;}
    return {observations,kept,located,unmeasured,accepted,rejected,blocked,referenceShape,missing};
  }
  function info(row,s) {
    if (!row) return "点击轮廓可核对编号、直径和筛选原因。";
    const d=diameter(row.o,s.m), explanation=row.codes?.length?" · "+shapeText(row.codes):"";
    return row.id+" · "+reason[row.status]+explanation+" · 当帧"+(s.m===23?"检测":"实测轮廓")+"直径 "+(d===null?"缺测":d.toFixed(2)+" "+field.spatialUnit);
  }
  function render() {
    $("ref").disabled=$("mode").value!=="reference";
    let s;
    try { s=settings(); }
    catch (e) {
      $("error").textContent=e.message; $("values").disabled=$("summary").disabled=$("shapeCsv").disabled=true;
      $("shapeCounts").textContent="";$("outlines").replaceChildren(); $("counts").textContent="请修正筛选条件";$("detail").textContent="";return;
    }
    $("error").textContent="";strictBox.disabled=!s.clear||$("clearOnly").disabled;$("values").disabled=$("summary").disabled=$("shapeCsv").disabled=false; $("shapeCsv").hidden=!s.clear;
    const t=Number($("frame").value),fr=frames[t],r=current(t,prepare(s));
    const query=new URLSearchParams({field:field.key,frame:fr.sourceFrame,clear:s.clear?'1':'0',clearStrictness:s.level,mode:s.fixed?'reference':'per_frame',ref:frames[s.ref].sourceFrame});
    if (s.m===23) {query.set('lo',s.lo);query.set('hi',s.hi);}
    if (highlight) query.set('guv',highlight);
    $('compareLink').href='参数与追踪复核.html?'+query;
    $("slider").value=String(t);
    $("counts").textContent="当帧已观测 "+r.observations.length+" 颗 · 选中且有定位 "+r.located+" 颗"+
      (s.fixed?" · 对照入组 "+r.kept.length+" 颗 · 当帧缺测 "+(r.kept.length-r.located):"")+
      (r.unmeasured?" · 因缺少筛选直径而排除 "+r.unmeasured:"");
    let explanation="";
    if (s.clear) {
      explanation="大小入围 "+(r.accepted+r.rejected)+" · "+GUVStrict.names[s.level]+"档合格 "+r.accepted+" · 形态排除 "+r.rejected;
      if (s.fixed) explanation+=" · 入组当帧形态排除 "+r.blocked+" · 因对照帧形态未入组的当帧观测 "+r.referenceShape;
      const reasons=new Map();
      for (const row of r.observations) if (row.status==="shape_blocked" || row.status==="shape_excluded")
        for (const code of row.codes) reasons.set(code,(reasons.get(code)||0)+1);
      if (reasons.size) explanation+="。"+[...reasons].map(([k,n])=>shapeText([k])+" "+n).join("、");
    }
    $("shapeCounts").textContent=explanation;
    const ratio=study.preview/field.native,side=study.preview;
    $("scene").setAttribute("viewBox","0 0 "+Math.round(field.width*ratio)+" "+Math.round(field.height*ratio));
    const image=$("image"); image.setAttribute("width",side);image.setAttribute("height",side);
    if (fr.images.includes(field.locator)) image.setAttribute("href","frames/"+field.key+"/"+String(t+1).padStart(2,"0")+"_c"+field.locator+".webp");
    else image.removeAttribute("href");
    const nodes=document.createDocumentFragment();
    for (const row of r.observations) {
      if (row.status!=="selected" && !$("showRejected").checked) continue;
      const o=row.o,poly=o[21]||o[10],shape=document.createElementNS(svgNS, poly?.length?"polygon":"circle");
      if (poly?.length) {
        const points=[];
        for(let i=0;i+1<poly.length;i+=2) points.push(poly[i]+","+poly[i+1]);
        shape.setAttribute("points",points.join(" "));
      } else {
        shape.setAttribute("cx",(o[1]+.5)*ratio-.5);shape.setAttribute("cy",(o[2]+.5)*ratio-.5);
        shape.setAttribute("r",2);
      }
      const color=row.status==="selected"?"#4df4ae":row.status==="unmeasured"?"#ef95f0":row.status.includes("shape")?"#ff79c6":"#ff9e62";
      shape.setAttribute("fill",poly?.length?"transparent":color);shape.setAttribute("stroke",color);shape.setAttribute("stroke-width",highlight===row.id?3:1.55);
      if (poly?.length && diameter(o,20)===null) shape.setAttribute("stroke-dasharray","4 3");
      shape.setAttribute("vector-effect","non-scaling-stroke");shape.dataset.id=row.id;
      const title=document.createElementNS(svgNS,"title");title.textContent=info(row,s);shape.append(title);nodes.append(shape);
    }
    $("outlines").replaceChildren(nodes);
    $("detail").textContent=info(r.observations.find(row=>row.id===highlight),s);
  }
  function changeField() {
    field=fields[Number($("field").value)];frames=field.frames;highlight=null;
    provisional=new Set((field.openIdentity||[]).filter(x=>x.provisional).map(x=>x.id));
    first=new Map();
    for (const frame of frames) for (const o of frame.objects) if (!first.has(o[0])) first.set(o[0],{o,frame:frame.sourceFrame});
    for (const id of ["ref","frame"]) $(id).replaceChildren(...frames.map((f,i)=>option(i,f.sourceFrame)));
    $("slider").max=String(frames.length-1);
    if (study.smartAnalysis && field.smartSizeRange) {
      $("metric").value="detected";
      $("low").value=field.smartSizeRange[0]||"";
      $("high").value=field.smartSizeRange[1]||"";
    }
    const versioned=field.shapeQuality?.version===1 && (!frames.some(fr=>fr.objects.length) ||
      frames.some(fr=>fr.objects.some(o=>typeof o[24]?.keep==="boolean")));
    $("clearOnly").disabled=!versioned;$("clearOnly").checked=versioned && clearPreference;
    $("showRejected").checked=!$("clearOnly").checked;
    $("shapeNote").textContent=versioned?"形态排除只影响本次统计。可显示未选轮廓，点击查看原因。":"此视野缺少单球形态证据。重新分析原始图像可启用此项。";
    for (const unit of document.querySelectorAll(".unit")) unit.textContent="("+field.spatialUnit+")";
    const cached=Boolean(study.postselectionVersion)||frames.some(fr=>fr.objects.some(o=>o.length>23));
    $("metric").options[0].disabled=!cached;
    if (!cached) $("metric").value="measured";
    $("scope").textContent=(study.fullProject?"全量项目。":"已保存的逐帧全场结果。")+
      "当前视野 "+frames.length+" 帧。空白或 0 表示该端不限。未设大小范围时，缺尺寸的观测也保留。"+
      (cached?"":"此历史项目没有缓存精修前检测直径。");
    render();
  }
  function validReference(o,c) {
    const v=o?.[13]?.[String(c)];
    return window.GUVSignalColumns.coreValid(v,o?.[3]) && v[0]>0;
  }
  function baseline(row,c,p,t) {
    const validNow=row.status==="selected";
    if (p.s.clear && (!validNow || field.relative===false)) return {a:null,at:null,f0:null};
    let a,at;
    if (!p.s.clear || p.s.fixed) {
      a=p.s.fixed?p.anchor.get(row.id)?.o:first.get(row.id)?.o;
      at=p.s.fixed?frames[p.s.ref].sourceFrame:first.get(row.id)?.frame;
    } else {
      let channels=p.valid.get(row.id);
      if (!channels) {channels=new Map();p.valid.set(row.id,channels);}
      if (!channels.has(c) && validReference(row.o,c)) channels.set(c,{a:row.o,at:frames[t].sourceFrame});
      ({a,at}=channels.get(c)||{});
    }
    const v=a?.[13]?.[String(c)];
    const f0=field.relative!==false && validReference(a,c)?v[0]:null;
    return {a,at:p.s.clear && f0===null?null:at,f0};
  }
  function relative(row,c,p,b) {
    const v=row.o?.[13]?.[String(c)];
    if (!window.GUVSignalColumns.coreValid(v,row.o?.[3]) || field.relative===false) return null;
    if (!p.s.fixed && !p.s.clear) return v[4]??null;
    if (b.f0===null || Math.abs(b.a[3]-row.o[3])>1e-4) return null;
    const ratio=v[0]/b.f0;
    return p.s.clear?Math.floor(ratio*1e6+.5)/1e6:Number(ratio.toFixed(6));
  }
  function download(kind) {
    const s=settings(),p=prepare(s),cols=window.GUVSignalColumns;
    const hasRegions=!!field.regionFluorescence;
    const common=["母项目","视野编号","原始帧","筛选方式","原始对照帧","筛选直径口径","下限","上限","尺寸单位","包含身份待定"];
    const h=kind==="shape"?["GUV编号","判定依据原始帧","严格统计状态","形态原因代码","形态原因","当帧筛选口径直径"]:kind==="summary"?["原全场实测数","选中样本数","当帧选中有定位数","当帧选中缺测数","主通道固定核心有效数"]:
      ["GUV编号","选择状态","身份状态","X(px)","Y(px)","检测直径","实测轮廓等效直径","实测轮廓面积","通道编号","通道名",
        cols.name("core","mean"),"背景P20",cols.name("core","net"),"固定核心F/F₀","固定核心F₀","固定核心F₀原始帧",
        "固定核心半径","固定核心像素数","强度单位","固定核心定量状态"];
    if (hasRegions && kind==="values") h.push(...cols.regionHeaders,cols.delta,...cols.widthHeaders);
    if (s.clear && kind==="summary") h.push("大小入围数","严格合格数","形态排除数","入组当帧形态排除数","对照帧形态未入组当帧有定位数");
    if (s.clear && kind==="values") h.push("严格统计状态","形态原因代码","形态原因");
    const cell=v=>'"'+String(v??"").replaceAll('"','""')+'"';
    const parts=["\uFEFF",common.concat(h,"清晰单球严格度").map(cell).join(",")+"\r\n"];
    for (let t=0;t<frames.length;t++) {
      const r=current(t,p);
      const meta=[study.study,field.key,frames[t].sourceFrame,s.fixed?"对照帧固定编号":"逐帧",s.fixed?frames[s.ref].sourceFrame:null,s.m===23?"检测等效直径":"实测轮廓等效直径",s.lo||null,s.hi||null,field.spatialUnit,s.keepUnknown?"是":"否"];
      const append=row=>parts.push(meta.concat(row,s.clear?GUVStrict.names[s.level]:"关闭").map(cell).join(",")+"\r\n");
      if (kind==="shape") {
        for (const row of r.observations) if (["shape_excluded","shape_blocked","reference_shape"].includes(row.status))
          append([row.id,row.status==="reference_shape"?frames[s.ref].sourceFrame:frames[t].sourceFrame,reason[row.status],
                  row.codes.join("|"),shapeText(row.codes),diameter(row.o,s.m)]);
      } else if (kind==="summary") {
        const extra=s.clear?[r.accepted+r.rejected,r.accepted,r.rejected,r.blocked,r.referenceShape]:[];
        append([r.observations.length,r.kept.length,r.located,r.missing,
          r.kept.filter(row=>row.status==="selected" && cols.coreValid(row.o?.[13]?.[String(field.primary)],row.o?.[3])).length,...extra]);
      } else for (const row of r.kept) for (const channel of field.channels) {
        const original=row.o,o=row.status==="shape_blocked"?null:original;
        const v=o?.[13]?.[String(channel.id)],b=baseline(row,channel.id,p,t);
        const strictStatus=row.status==="selected"?"入选":row.status==="missing"?"追踪缺测":reason[row.status];
        const extra=s.clear?[strictStatus,row.codes.join("|"),shapeText(row.codes)]:[];
        const status=v?.[7]||(row.status==="shape_blocked"?"形态排除":o?"通道缺测":s.clear?"当帧未检出":"追踪缺测");
        const saved=o?.[25]?.[String(channel.id)];
        const regions=hasRegions?[...cols.regionValues(saved,o?undefined:status),cols.difference(saved),...cols.widths(field)]:[];
        append([row.id,reason[row.status],(provisional.has(row.id)||original?.[8]==="身份待定")?"身份待定":"",original?.[1],original?.[2],
          diameter(o,23),diameter(o,20),o?.[19],channel.id+1,channel.name,v?.[0],v?.[2],v?.[3],relative(row,channel.id,p,b),b.f0,b.at,
          o?.[3],v?.[6],field.signalUnit,status,...regions,...extra]);
      }
    }
    const url=URL.createObjectURL(new Blob(parts,{type:"text/csv;charset=utf-8"})),a=document.createElement("a");
    a.href=url;a.download=field.key+"_"+(s.fixed?"对照"+frames[s.ref].sourceFrame:"逐帧")+"_"+(kind==="summary"?"逐帧汇总":kind==="shape"?"形态排除明细":"逐球多通道")+".csv";a.click();setTimeout(()=>URL.revokeObjectURL(url),60000);
  }
  $("field").replaceChildren(...fields.map((f,i)=>option(i,f.file+" · "+f.source+" · "+f.label)));
  const query=new URLSearchParams(location.search),requested=query.get("field");
  if(requested && fields.some(f=>f.key===requested)) $("field").value=String(fields.findIndex(f=>f.key===requested));
  $("field").addEventListener("change",()=>{ $("low").value=$("high").value="";changeField(); });
  for (const k of ["ref","frame","metric","mode","showRejected","tentative"]) $(k).addEventListener("change",render);
  for (const k of ["low","high"]) $(k).addEventListener("input",render);
  strictBox.onchange=render;
  $("clearOnly").addEventListener("change",()=>{clearPreference=$("clearOnly").checked;$("showRejected").checked=!clearPreference;render();});
  $("shapeCsv").addEventListener("click",()=>download("shape"));
  $("slider").addEventListener("input",()=>{$("frame").value=$("slider").value;render();});
  $("outlines").addEventListener("click",e=>{if(e.target.dataset.id){highlight=e.target.dataset.id;render();}});
  $("summary").addEventListener("click",()=>download("summary"));$("values").addEventListener("click",()=>download("values"));
  changeField();
  if(query.has("mode")&&["reference","per_frame"].includes(query.get("mode")))$("mode").value=query.get("mode");
  for(const id of ["ref","frame"]){
    const i=frames.findIndex(f=>f.sourceFrame===Number(query.get(id)));
    if(i>=0)$(id).value=String(i);
  }
  for(const [id,key] of [["low","lo"],["high","hi"]]){
    const v=Number(query.get(key));if(query.has(key)&&finite(v)&&v>=0)$(id).value=v||"";
  }
  if(! $("clearOnly").disabled&&["0","1"].includes(query.get("clear"))){
    clearPreference=query.get("clear")==="1";$("clearOnly").checked=clearPreference;$("showRejected").checked=!clearPreference;
  }
  if(GUVStrict.valid(query.get("clearStrictness")))strictBox.value=query.get("clearStrictness");
  if(query.has("guv")&&first.has(query.get("guv")))highlight=query.get("guv");
  render();
})();
