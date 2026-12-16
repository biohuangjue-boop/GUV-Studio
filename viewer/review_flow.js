"use strict";

// Drafts belong to one saved analysis, including its confirmed exclusion set.
window.GUVManual=(()=>{
  const study=window.GUV_STUDY;
  const config=study?.simpleAnalysis||{};
  const saved={excludedIds:config.excludedIds||{},includedIds:config.includedIds||{},excludedObservations:config.excludedObservations||{}};
  const identity=[study?.study,config.stage,config.confirmedFrom?.sha256,saved.excludedIds];
  if(Object.keys(saved.excludedObservations).length)identity.push(saved.excludedObservations);
  if(Object.keys(saved.includedIds).length)identity.push(saved.includedIds);
  if(config.reviewSelection)identity.push(config.reviewSelection);
  const key="guv-manual:"+JSON.stringify(identity);
  const valid=value=>value&&typeof value==="object"&&!Array.isArray(value)&&
    Object.values(value).every(ids=>Array.isArray(ids)&&ids.every(id=>typeof id==="string"));
  let draft=null;
  function read(){
    try{
      const value=JSON.parse(localStorage.getItem(key));
      if(valid(value?.excludedIds)&&valid(value?.includedIds)){
        return {excludedIds:value.excludedIds,includedIds:value.includedIds,
          excludedObservations:valid(value.excludedObservations)?value.excludedObservations:saved.excludedObservations};
      }
      if(valid(value))return {excludedIds:value,includedIds:{},excludedObservations:saved.excludedObservations};
    }catch{}
    return saved;
  }
  let current=read();
  function write(value){
    current=value;
    try{
      if(value===saved)localStorage.removeItem(key);
      else localStorage.setItem(key,JSON.stringify(value));
      draft=null;
    }catch{draft=value;}
  }
  function refresh(){
    if(!draft)current=read();
  }
  addEventListener("storage",event=>{if(!event.key||event.key===key)refresh();});
  addEventListener("pageshow",refresh);
  return {key,saved,write,refresh,get current(){return current;}};
})();

// The project's saved measurements are immutable. Local drafts are shared by
// its tuning and review pages, including tabs opened from the desktop app.
window.GUVReviewFlow=function(study){
  const cfg=study.simpleAnalysis||{},smart=study.smartAnalysis||{},cache=new WeakMap();
  const stage=cfg.stage||(study.previewOnly?"trial":"legacy");
  const online=location.protocol==="http:"&&location.hostname==="127.0.0.1";
  const key="guv-review-settings:"+stage+":"+study.study+(cfg.reviewSelection?":"+JSON.stringify(cfg.reviewSelection):""), def={regionWidths:GUVBands.valid(cfg.regionWidths)?cfg.regionWidths:GUVBands.defaults,stability:GUVStability.valid(cfg.stability)?cfg.stability:"off",clearOnly:!!smart.clearOnly,clearStrictness:GUVStrict.normalize(smart.clearStrictness||cfg.clearStrictness),trackingFit:cfg.trackingFit||"recommended",
    ranges:smart.ranges||{},cohort:cfg.cohort||{mode:"all",frames:{}},strategy:cfg.strategy||{},
    relink:window.GUVRelink.normalize(cfg.relink),topN:GUVReliable.value(cfg.topN)};
  let topN=def.topN,clearOnly=def.clearOnly,level=def.clearStrictness,stability=def.stability,relink=def.relink,ranges={...def.ranges};
  let strategy=def.strategy,cohort=def.cohort,trackingFit=def.trackingFit,regionWidths=def.regionWidths;
  const savedIds=new WeakMap();
  const tracking={recommended:"自动推荐",conservative:"严格匹配",adaptive:"允许更大变化",legacy:"传统基线"};
  const policyNames={detection_policy:"找球策略",candidate_mode:"找球",area_boundary:"面积边界",segmentation_strategy:"轮廓",core:"核心比例",
    center_method:"圆心",sensitivity:"灵敏度",keyframes:"校准帧",smart_bridge:"原追踪双侧核对"};
  const policyValues={quality:"高质量",quantity:"尽可能多",free_outline:"按实际轮廓",multiscale:"多尺度",edge_circle:"边缘约束圆",hybrid:"霍夫＋阈值",hough:"霍夫圆",contour:"阈值轮廓",
    follow:"跟随轮廓",disk:"外侧梯度",rim:"膜峰",inner_rim:"膜内缘",best_circle:"最佳拟合圆",profile:"时序核对膜峰",temporal:"时序边缘",
    auto:"自适应原图",legacy:"初始轮廓",circle:"稳健圆拟合",centroid:"轮廓质心",true:"启用",false:"关闭"};
  function canonical(v){return Array.isArray(v)?v.map(canonical):v&&typeof v==="object"?
    Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])])):v;}
  function same(a,b){return JSON.stringify(canonical(a))===JSON.stringify(canonical(b));}
  const rebuildScope=scope=>!same(scope,def.cohort)&&[scope.mode,def.cohort.mode].includes("forward");
  let local=null,storageWritable=true;
  // Some existing analyses predate membrane widths, scope and stability.
  // Fill only missing options. Reject corrupt state before it reaches the UI.
  const record=v=>v&&typeof v==="object"&&!Array.isArray(v);
  function restoreDraft(raw){
    if(!record(raw))return null;
    const d={...def,clearStrictness:"standard",...raw};
    const validRange=r=>Array.isArray(r)&&r.length===2&&r.every(n=>Number.isFinite(n)&&n>=0)&&(!r[1]||r[0]<=r[1]);
    if(!GUVBands.valid(d.regionWidths)||!GUVStability.valid(d.stability)||!GUVStrict.valid(d.clearStrictness)||
       typeof d.clearOnly!=="boolean"||!GUVRelink.valid(d.relink)||!Object.hasOwn(tracking,d.trackingFit)||
       !record(d.ranges)||!Object.values(d.ranges).every(validRange)||!record(d.strategy)||
       !["all","reference","since","anchor","forward"].includes(d.cohort?.mode)||!record(d.cohort.frames)||
       (d.topN!==null&&!GUVReliable.valid(d.topN)))return null;
    return {...d,ranges:{...def.ranges,...d.ranges}};
  }
  function read(){
    let old;try{old=storageWritable?JSON.parse(localStorage.getItem(key)):local;}catch{old=local;}
    if(!record(old))return null;
    if(old.draft){
      const draft=restoreDraft(old.draft);
      if(!draft)return null;
      old={...old,draft};
    }
    if(old?.draft&&!old.next&&!old.incomplete&&same(old.draft,def))return null;
    return old.next||old.draft||old.incomplete?old:null;
  }
  function put(v){
    local=v;
    try{if(v)localStorage.setItem(key,JSON.stringify(v));else localStorage.removeItem(key);storageWritable=true;}
    catch{storageWritable=false;}
  }
  function storeDraft(settings){
    const old=read();
    if(old?.next)return;
    if(same(settings,def)){if(old)put(null);return;}
    if(old?.incomplete||!same(old?.draft,settings))put({draft:settings});
  }
  function consumeInputs(names){
    const url=new URL(location.href);
    if(!names.some(name=>url.searchParams.has(name)))return;
    for(const name of names)url.searchParams.delete(name);
    // Keep the original link when an offline browser cannot persist its draft.
    try{
      const probe=key+":storage-check";
      localStorage.setItem(probe,"1");localStorage.removeItem(probe);
      history.replaceState(history.state,"",url);
    }catch{}
  }
  function move(url,action){
    const parsed=new URL(url,location.href);
    if(parsed.origin===location.origin)put({next:parsed.href,action});
  }
  function summary(s=def){
    const limits=Object.entries(s.ranges||{}).map(([u,[lo,hi]])=>(hi?(lo||0)+"–"+hi:lo?"≥"+lo:"不限")+" "+u);
    const refs=s.cohort&&s.cohort.mode!=="all"?(s.cohort.mode==="since"?"逐帧统计起点 ":s.cohort.mode==="anchor"?"固定编号向后 ":s.cohort.mode==="forward"?"原图起始帧 ":"对照帧 ")+Object.entries(s.cohort.frames).map(([k,t])=>k+" 第"+t+"帧").join("、"):"逐帧全场";
    const overrides=Object.entries(s.strategy||{}).map(([k,v])=>(policyNames[k]||k)+" "+(Array.isArray(v)?v.join("、"):policyValues[v]??v));
    const strength=GUVStability.strengthNumber(s.relink||def.relink);
    return ["接回力度 "+GUVStability.strengthText(strength),"时间入选条件 · "+GUVStability.hint(s.stability||"off"),s.clearOnly?"只要清晰单球（"+GUVStrict.names[GUVStrict.normalize(s.clearStrictness)]+"）":"全部形态",limits.join(" / "),"追踪 "+(tracking[s.trackingFit]||s.trackingFit),refs,
      "膜区内宽、外宽、间隔 "+(s.regionWidths||def.regionWidths).join(" / ")+" px",
      overrides.length?overrides.join("，"):"自动检测与测量",GUVRelink.summary(s.relink||def.relink),
      s.topN?"每视野固定最多 "+s.topN+" 颗可靠轨迹":"数量不限"].join(" · ");
  }
  let previousImpact;
  function impact(s,action="full",trialFrames=null){
    const signature=JSON.stringify([s,action,trialFrames]);
    if(previousImpact?.signature===signature)return previousImpact.text;
    const changed=k=>!same(s[k],def[k]);
    const edits=[];
    if(changed("relink"))edits.push("接回 "+GUVStability.strengthText(GUVStability.strengthNumber(s.relink))+"（"+GUVRelink.summary(s.relink)+"）");
    if(changed("stability"))edits.push("入选需"+GUVStability.hint(s.stability));
    if(changed("clearOnly")||changed("clearStrictness"))edits.push(s.clearOnly?"清晰单球 · "+GUVStrict.names[s.clearStrictness]:"全部形态");
    if(changed("ranges"))edits.push("直径 "+Object.entries(s.ranges).map(([u,[lo,hi]])=>(lo||0)+"–"+(hi||"不限")+" "+u).join(" / "));
    if(changed("topN"))edits.push(s.topN?"每视野最多 "+s.topN+" 颗":"数量不限");
    if(changed("regionWidths"))edits.push("膜区内宽 / 外宽 / 间隔 "+s.regionWidths.join(" / ")+" px");
    if(changed("trackingFit"))edits.push("匹配 "+tracking[s.trackingFit]);
    if(changed("cohort")){
      const scope=s.cohort;
      const frames=Object.entries(scope.frames).filter(([k,t])=>scope.mode!==def.cohort.mode||def.cohort.frames[k]!==t);
      edits.push((scope.mode==="all"?"逐帧全场":scope.mode==="since"?"逐帧统计起点":scope.mode==="anchor"?"固定编号向后":scope.mode==="forward"?"原图起始帧":"对照帧")+
        (frames.length?" "+frames.map(([k,t])=>k+" 第 "+t+" 帧").join("、"):""));
    }
    const strategyKeys=[...new Set([...Object.keys(def.strategy),...Object.keys(s.strategy)])].filter(k=>!same(s.strategy[k],def.strategy[k]));
    for(const k of strategyKeys)edits.push((policyNames[k]||k)+" "+(s.strategy[k]===undefined?"自动":policyValues[s.strategy[k]]??String(s.strategy[k])));
    const scopeRebuild=rebuildScope(s.cohort);
    const trialChange=action==="trial"&&(stage!=="trial"||trialFrames!==cfg.trialFrames||changed("ranges")||changed("cohort"));
    let work="";
    if(stage==="trial"&&action==="full")work="扩展到全段，核查试跑校准，再追踪和测量。";
    else if(scopeRebuild||trialChange)work="按所选帧范围从原图重建，核查适用的校准。";
    else if(strategyKeys.length)work=strategyKeys.some(k=>["detection_policy","candidate_mode","segmentation_strategy","sensitivity","keyframes"].includes(k))?
      "按检测设置核查校准，再从原图追踪和测量。":"沿用可用的检测校准，从原图重新追踪和测量。";
    else{
      const bracket=GUVStability.strengthNumber(s.relink)===10;
      const dirty=study.fields.filter(f=>{
        const fit=s.trackingFit==="recommended"?(f.trackingProfile?.recommended||f.trackingProfile?.selected):s.trackingFit;
        if(fit!==f.trackingProfile?.selected)return true;
        if(!changed("relink"))return false;
        if(f.candidateMode!=="free_outline"&&Boolean(f.bracketRecovery?.enabled)!==bracket)return true;
        const a=f.relinkAudit;
        return !a||![1,2].includes(a.version)||!same(a.settings,def.relink)||!Array.isArray(a.proposals)||a.proposals.some(p=>(GUVRelink.decide(p,s.relink)==="")!==p.accepted);
      }).length;
      if(dirty){
        const partial=stage!=="trial"&&!changed("cohort")&&!changed("regionWidths")&&dirty<study.fields.length;
        work=(partial?"预计 "+dirty+"/"+study.fields.length+" 个视野需重新追踪和实测，其余沿用。":"从原图重新追踪和实测。")+"沿用可用的检测校准。";
      }else if(changed("regionWidths"))work="保留追踪，仅更新膜区与内部荧光。";
      else work="沿用编号和逐球实测，仅更新筛选、接回记录与汇总。";
    }
    const text=(edits.length?"本次修改 · "+edits.join("，")+"。 ":"")+work;
    previousImpact={signature,text};return text;
  }
  function selection(field){
    const range=ranges[field.spatialUnit]||field.smartSizeRange||[0,0];
    const rebuilding=rebuildScope(cohort);
    const scope=rebuilding?def.cohort:cohort;
    const t=scope.mode!=="all"?(scope.frames[field.key]??field.frames[0].sourceFrame):null;
    const {excludedIds,includedIds,excludedObservations={}}=GUVManual.current;
    const signature=JSON.stringify([topN,clearOnly,level,stability,relink,range,t,scope.mode,trackingFit,excludedIds[field.key],includedIds[field.key],excludedObservations[field.key]]);
    const old=cache.get(field);
    if(old?.signature===signature)return old;
    if(!savedIds.has(field))savedIds.set(field,GUVReliable.idsFrom(field));
    const fits=field.simpleFits||{},current=field.trackingProfile?.selected,actual=trackingFit==="recommended"?(fits.recommended||current):trackingFit;
    const mapped=actual!==current?fits.profiles?.[actual]:null,missingProfile=actual!==current&&!mapped;
    const linkKey=JSON.stringify([relink,actual]);
    const replay=old?.linkKey===linkKey?old.replay:GUVRelink.evaluate(field,mapped||savedIds.get(field),relink,!!mapped,def.relink,actual);
    const result=GUVStability.select(field,replay.ids,range,clearOnly,level,stability,t,topN,
      mapped||replay.changed ? [] : excludedIds[field.key],mapped||replay.changed ? [] : includedIds[field.key],scope.mode,excludedObservations[field.key]);
    Object.assign(result,{signature,linkKey,replay,missingProfile,identityPreview:!!mapped||replay.changed});cache.set(field,result);return result;
  }
  const filterKeys=["cohort","clearOnly","clearStrictness","stability","topN","ranges"];
  const decisionCache=new Map();
  function identicalLinks(settings){
    const key=JSON.stringify(settings);
    if(!decisionCache.has(key)){
      const bracket=GUVStability.strengthNumber(settings)===10;
      decisionCache.set(key,study.fields.every(f=>{
        const a=f.relinkAudit;
        return (f.candidateMode==="free_outline"||Boolean(f.bracketRecovery?.enabled)===bracket) && a && [1,2].includes(a.version)
          && same(a.settings,def.relink) && Array.isArray(a.proposals)
          && a.proposals.every(p=>(GUVRelink.decide(p,settings)==="")===p.accepted);
      }));
    }
    return decisionCache.get(key);
  }
  function liveFilters(p){
    if(!p?.draft||p.next||p.incomplete||stage==="trial")return null;
    const s=p.draft;
    if(rebuildScope(s.cohort))return null;
    const linksChanged=!same(s.relink,def.relink);
    if(linksChanged&&!identicalLinks(s.relink))return null;
    if(Object.keys(def).some(k=>k!=="relink"&&!filterKeys.includes(k)&&!same(s[k],def[k])))return null;
    const filters=Object.fromEntries(filterKeys.map(k=>[k,s[k]]));
    if(linksChanged)filters.relink=s.relink;
    return filters;
  }
  async function run(body,callback){
    if(["confirm","full"].includes(body.action)){
      body={...GUVManual.current,...body};
    }
    async function json(response){const v=await response.json();if(!response.ok)throw Error(v.message||v.error||"未能读取任务");return v;}
    const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
    const indicator=window.GUVWorkspace?.progress();
    try{
      let v=await json(await fetch("review-api/apply",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}));
      const job=v.job;
      while(v.status==="running"){
        const counted=v.total>0&&(!Object.hasOwn(v,"countLabel")||v.countLabel);
        indicator?.update(v,counted);
        callback?.((v.message||"正在处理")+(counted?" · "+(v.countLabel?v.countLabel+" ":"")+v.completed+"/"+v.total:""));
        await wait(650);
        for(let attempt=1;;attempt++){
          try{
            v=await json(await fetch("review-api/status",{cache:"no-store"}));
            break;
          }catch(e){
            if(attempt>=4)throw Error("暂时无法读取进度，请到桌面程序查看任务。已保留当前设置。");
            callback?.("正在重新连接桌面程序…");
            await wait(500*attempt);
          }
        }
        if(Number.isSafeInteger(job)&&Number.isSafeInteger(v.job)&&v.job!==job)
          throw Error("桌面程序已切换任务，请在桌面查看上次结果。");
      }
      if(v.status==="cancelled")throw Error("任务已取消。已保留当前设置，可继续调整。");
      if(v.status!=="done"||!v.url)throw Error(v.message||"未能完成此操作");
      return v.url;
    }catch(e){
      if(e instanceof TypeError)throw Error("无法连接桌面程序。请在 GUV Studio 中重新打开项目。");
      throw window.GUVWorkspace?Error(GUVWorkspace.failure(e)):e;
    }finally{indicator?.finish();}
  }
  function incomplete(issue="tuning",settings){
    const old=read();
    if(old?.next)return;
    const entry={...old,incomplete:true,issue};
    if(settings)entry.draft=settings;
    if(!same(entry,old))put(entry);
  }
  return {stage,online,confirmed:stage==="confirmed"||stage==="legacy",def,read,liveFilters,storeDraft,consumeInputs,incomplete,move,same,summary,impact,selection,run,
    rebuildScope,setTop(n){topN=GUVReliable.value(n);},getTop:()=>topN,
    setShape(only,l){clearOnly=!!only;level=GUVStrict.normalize(l);},getShape:()=>({clearOnly,clearStrictness:level}),
    setTracking(mode,settings){stability=GUVStability.valid(mode)?mode:"off";relink=GUVRelink.normalize(settings);},
    setStrategy(value){strategy=value;},
    setScope(value,fit){cohort=value;trackingFit=fit;},
    setRegions(w){regionWidths=w;},
    setRanges(v){ranges={...v};},
    previewSettings:()=>({...def,strategy,regionWidths,clearOnly,clearStrictness:level,topN,stability,relink,ranges,cohort,trackingFit}),
    clear:()=>put(null),watch(fn){addEventListener("pageshow",fn);addEventListener("focus",fn);addEventListener("storage",e=>{if(!e.key||e.key===key||e.key===GUVManual.key)fn();});}};
};

window.GUVBands=(()=>{
  const defaults=[1.5,1.5,1.5];
  const valid=w=>Array.isArray(w)&&w.length===3&&w.every(x=>Number.isFinite(x)&&x>=0&&x<=20&&Number.isInteger(2*x))&&w[0]+w[1]>0;
  function panel(before,initial,change,repaint,inline=false){
    const box=document.createElement("details");
    box.id="region-settings";box.className="top-ranking";
    box.innerHTML='<summary>膜区设置 <span class="hint"></span></summary>'+
      '<div class="chart-toolbar toolRow">'+["向内","向外","与内部间隔"].map((label,i)=>'<label>'+label+' <input id="band-'+i+'" type="number" required min="0" max="20" step="0.5" style="width:64px"> px</label>').join(" ")+
      ' <button type="button" class="soft">恢复默认</button></div>'+
      '<p class="hint" aria-live="polite"></p><div class="hint">核对亮峰是否落在膜区，偏向外侧时可增加外宽。工具栏可显示 <b style="color:#a04a00">橙色膜区</b> · <b style="color:#00767a">青色内部</b> · 实测时剔除邻球重叠。</div>';
    if(inline){
      box.classList.add("inline-bands");
      box.querySelector("summary").firstChild.textContent="膜区检测参数 ";
    }
    before.before(box);
    const fields=Array.from(box.querySelectorAll("input")),reset=box.querySelector("button");
    const prior=window.GUV_STUDY.simpleAnalysis?.previousRegions?.widths;
    const previous=document.createElement("button");
    if(valid(prior)){
      previous.className="soft";previous.type="button";previous.id="band-previous";
      previous.textContent="上一组";previous.dataset.tip="内 "+prior[0]+" · 外 "+prior[1]+" · 间隔 "+prior[2]+" px。应用时优先恢复已保存读数。";
      previous.onclick=()=>{set(prior);update();};
      reset.after(previous);
    }
    let widths=initial;
    const values=()=>fields.map(e=>e.valueAsNumber);
    function describe(){
      const [a,b,g]=widths;
      box.querySelector("summary span").textContent="内 "+a+" · 外 "+b+" · 间隔 "+g+" px";
      const note=box.querySelector("p"),ok=valid(values());
      note.style.color=ok?"":"#a02222";
      note.textContent=ok?"膜区总宽 "+(a+b)+" px，内部距轮廓超过 "+(a+g)+" px。单位为原图像素。":"各项填 0–20，步长 0.5，内外宽不能同时为 0。";
    }
    function set(w){
      widths=valid(w)?w:defaults;
      fields.forEach((e,i)=>{if(e.valueAsNumber!==widths[i])e.value=widths[i];});
      describe();
    }
    function update(){
      if(valid(values()))widths=values();
      describe();change(widths,valid(values()));repaint();
    }
    for(const el of fields)el.oninput=update;
    reset.onclick=()=>{set(defaults);update();};
    set(initial);
    box.ontoggle=repaint;
    const draw=overlay(()=>valid(values())?widths:null,repaint);
    return {set,draw,get:()=>widths,valid:()=>valid(values()),focus(){box.open=true;(fields.find(e=>!e.checkValidity())||fields[0]).focus();},
      lock(v){for(const e of [...fields,reset,previous])e.disabled=v;}};
  }
  function overlay(current,repaint){
    let canvas,last;
    const membrane=document.getElementById("show-membrane"), interior=document.getElementById("show-interior");
    for(const control of [membrane,interior]){
      try{control.checked=localStorage.getItem("guv-display-"+control.id)==="1";}catch{}
      control.onchange=()=>{
        try{localStorage.setItem("guv-display-"+control.id,control.checked?"1":"0");}catch{}
        last=null;repaint();
      };
    }
    return function draw(ctx,o,ratio,size){
      if(!membrane.checked&&!interior.checked)return;
      const widths=current();
      const poly=o?.[19]!=null&&(o[21]||o[10]);
      if(!valid(widths)||!poly||poly.length<6)return;
      const [a,b,g]=widths;
      if(last?.poly!==poly||!widths.every((v,i)=>last.widths[i]===v)||last.size!==size||last.ratio!==ratio){
        canvas??=document.createElement("canvas");
        canvas.width=canvas.height=size;
        const c=canvas.getContext("2d"),path=new Path2D();
        path.moveTo(poly[0],poly[1]);
        for(let i=2;i<poly.length;i+=2)path.lineTo(poly[i],poly[i+1]);
        path.closePath();
        c.lineJoin="round";
        if(interior.checked){c.fillStyle="rgba(28,210,218,.35)";c.fill(path);}
        if(interior.checked&&a+g>0){
          c.globalCompositeOperation="destination-out";c.lineWidth=2*(a+g)*ratio;c.stroke(path);
          c.globalCompositeOperation="source-over";
        }
        c.strokeStyle="rgba(255,155,35,.88)";
        for(const [outside,width] of [[false,a],[true,b]]){
          if(!membrane.checked||!width)continue;
          c.save();
          const clip=new Path2D(path);
          if(outside)clip.rect(0,0,size,size);
          c.clip(clip,"evenodd");c.lineWidth=2*width*ratio;c.stroke(path);c.restore();
        }
        last={poly,widths,ratio,size};
      }
      ctx.drawImage(canvas,0,0);
    }
  }
  return {panel,defaults,valid,overlay};
})();
