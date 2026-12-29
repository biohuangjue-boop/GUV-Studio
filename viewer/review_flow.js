"use strict";

// The desktop server seeds one OS-user + project + result-version snapshot.
// Session URLs, jobs and incomplete inputs never leave this tab. Detached HTML
// retains the browser-only fallback without changing the saved measurements.
window.GUVDrafts=(()=>{
  const seed=window.GUVDraftSeed, desktop=!!seed?.version;
  const study=window.GUV_STUDY;
  const scope=desktop?seed.version:location.pathname.split("/").slice(0,-1).join("/");
  const channel="guv-draft-sync:"+scope;
  const eventKey="guv-event:"+scope+":"+study?.study+":"+study?.simpleAnalysis?.stage;
  const target=document.getElementById("flow-context")||document.getElementById("tuning-version");
  let value=seed?.value||{},revision=seed?.revision||0,localForm=value.draft?{draft:value.draft,qualityVersion:value.qualityVersion}:null;
  let discarding=false,discardFailed=false;
  let timer,busy=false,dirty=false,conflict=false,offlineFailure=false,restored=Object.keys(value).length>0;
  const keys=new Set([eventKey]);
  const box=document.createElement("small"),label=document.createElement("span"),button=document.createElement("button");
  box.id="draft-status";box.className="hint";box.style.marginLeft="0.5rem";
  label.setAttribute("role","status");
  button.type="button";button.className="soft";button.id="discard-draft";
  button.style.cssText="font-size:inherit;padding:2px 6px;margin-left:6px;min-height:0";
  box.append(label,button);
  box.dataset.tip="草稿包括上次有效参数、手动名单、逐帧排除和 Event 设置。不会改写原项目、正式统计或复核批注。"+
    (desktop?"在同一台电脑用同一系统账户重新打开此版结果可继续。":"仅当前浏览器可用，建议从桌面程序打开。");
  if(study?.simpleAnalysis)target?.after(box);
  function show(){
    const has=Object.keys(value).length>0;
    box.hidden=!has&&!busy&&!dirty&&!conflict&&!seed?.unavailable&&!offlineFailure;
    label.textContent=discardFailed&&!conflict?"放弃失败，保留原草稿":conflict?"草稿已在别处更新，本页未保存":seed?.unavailable?"本机草稿不可用":offlineFailure?"草稿仅在本页":busy||timer?"正在保存草稿…":dirty?"草稿未保存":!has?"":
      (restored?"已恢复":"已保存")+(desktop?"本机草稿":"浏览器草稿");
    button.textContent=conflict?"刷新":dirty&&!busy&&!timer?"重试保存":"放弃全部草稿";
    button.hidden=!has&&!dirty&&!conflict;
    button.disabled=busy||!!timer;
  }
  function publish(){
    // Send one storage event to sibling tabs. The on-disk private snapshot
    // is authoritative and contains no transient browser addresses.
    try{
      localStorage.setItem(channel,JSON.stringify({revision,value}));
      localStorage.removeItem(channel);
    }catch{}
  }
  async function persist(){
    clearTimeout(timer);timer=null;
    if(busy||!dirty||conflict)return;
    dirty=false;busy=true;show();
    const body=JSON.stringify({value:discarding?{}:value,revision,version:seed.version});
    try{
      const response=await fetch("review-api/draft",{method:"POST",headers:{"Content-Type":"application/json"},body,
        keepalive:new Blob([body]).size<60000});
      if(response.status===409)conflict=true;
      if(!response.ok)throw Error();
      const result=await response.json();
      if(!Number.isSafeInteger(result.revision)||result.revision<=revision)throw Error();
      revision=result.revision;
      if(discarding&&!dirty){value={};localForm=null;}
      if(!dirty)publish();
    }catch{
      dirty=!discarding||dirty;discardFailed=discarding;discarding=false;busy=false;show();return;
    }
    busy=false;
    if(dirty){discarding=false;return persist();}
    if(discarding){discarding=false;location.reload();}
    show();
  }
  function change(type,item){
    if(JSON.stringify(value[type])===JSON.stringify(item))return;
    if(item===undefined)delete value[type];else value[type]=JSON.parse(JSON.stringify(item));
    if(type==="draft"){
      if(item===undefined)delete value.qualityVersion;
      else value.qualityVersion=GUVQuality.version;
    }
    restored=false;discardFailed=false;
    if(desktop&&!conflict){
      dirty=true;clearTimeout(timer);
      if(!busy)timer=setTimeout(persist,110);
    }
    show();
  }
  function read(type,key){
    keys.add(key);
    if(desktop)return type==="draft"?localForm:value[type];
    const raw=JSON.parse(localStorage.getItem(key));
    if(raw!=null||type==="event"&&localStorage.getItem(key)==="null"){
      if(type!=="draft"||raw?.draft){
        if(!Object.hasOwn(value,type))restored=true;
        value[type]=type==="draft"?raw.draft:raw;
      }
    }else delete value[type];
    show();
    return raw;
  }
  function write(type,key,raw){
    if(type==="draft"){
      localForm=raw?JSON.parse(JSON.stringify(raw)):null;
      if(desktop&&(raw?.next||raw?.incomplete))return;
    }
    try{
      if(!desktop){
        if(raw===undefined||type!=="event"&&raw===null)localStorage.removeItem(key);
        else localStorage.setItem(key,JSON.stringify(raw));
      }
    }catch(e){offlineFailure=true;throw e;}
    finally{change(type,type==="draft"?raw?.draft:raw);}
  }
  button.onclick=async()=>{
    if(conflict){location.reload();return;}
    if(dirty){await persist();return;}
    if(document.getElementById("flow-use-saved")?.disabled||document.getElementById("trial-reset")?.disabled)return;
    if(!confirm(window.GUVLocale?.translate("放弃这版的全部草稿？将恢复本版已保存的参数、入选名单和 Event 设置。已生成的统计与批注不受影响。")??"放弃这版的全部草稿？将恢复本版已保存的参数、入选名单和 Event 设置。已生成的统计与批注不受影响。"))return;
    if(desktop){
      discarding=true;discardFailed=false;dirty=true;await persist();
      return;
    }else{
      try{for(const k of keys)localStorage.removeItem(k);}catch{offlineFailure=true;show();return;}
    }
    location.reload();
  };
  if(desktop){
    addEventListener("pagehide",()=>{if(timer)persist();});
    document.addEventListener("visibilitychange",()=>{if(document.hidden&&timer)persist();});
    addEventListener("storage",e=>{
      if(e.key!==channel||!e.newValue)return;
      let next;try{next=JSON.parse(e.newValue);}catch{return;}
      if(!Number.isSafeInteger(next.revision)||next.revision<=revision||!next.value)return;
      if(dirty||busy||JSON.stringify(value.event)!==JSON.stringify(next.value.event)){
        conflict=true;clearTimeout(timer);timer=null;show();return;
      }
      ({revision,value}=next);
      localForm=value.draft?{draft:value.draft,qualityVersion:value.qualityVersion}:null;
      restored=true;show();dispatchEvent(new Event("guv-draft-sync"));
    });
  }else{
    try{read("event",eventKey);}catch{}
  }
  show();
  return {read,write,scope,get event(){return value.event;},setEvent(settings){
    try{write("event",eventKey,settings);}catch{}
  }};
})();

// Drafts belong to one saved analysis, including its confirmed exclusion set.
window.GUVManual=(()=>{
  const study=window.GUV_STUDY;
  const config=study?.simpleAnalysis||{};
  const saved={excludedIds:config.excludedIds||{},includedIds:config.includedIds||{},excludedObservations:config.excludedObservations||{}};
  const identity=[study?.study,config.stage,config.confirmedFrom?.sha256,saved.excludedIds];
  if(Object.keys(saved.excludedObservations).length)identity.push(saved.excludedObservations);
  if(Object.keys(saved.includedIds).length)identity.push(saved.includedIds);
  if(config.reviewSelection)identity.push(config.reviewSelection);
  const key="guv-manual:"+GUVDrafts.scope+":"+JSON.stringify(identity);
  const valid=value=>value&&typeof value==="object"&&!Array.isArray(value)&&
    Object.values(value).every(ids=>Array.isArray(ids)&&ids.every(id=>typeof id==="string"));
  let draft=null;
  function read(){
    try{
      const value=GUVDrafts.read("manual",key);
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
      GUVDrafts.write("manual",key,value===saved?undefined:value);
      draft=null;
    }catch{draft=value;}
  }
  function refresh(){
    if(!draft)current=read();
  }
  addEventListener("storage",event=>{if(!event.key||event.key===key)refresh();});
  addEventListener("pageshow",refresh);
  addEventListener("guv-draft-sync",refresh);
  return {key,saved,write,refresh,get current(){return current;}};
})();

// The project's saved measurements are immutable. Local drafts are shared by
// its tuning and review pages, including tabs opened from the desktop app.
window.GUVReviewFlow=function(study){
  const cfg=study.simpleAnalysis||{},smart=study.smartAnalysis||{},cache=new WeakMap();
  const flags=["drift_tracking","split_detection"];
  function normalizeStrategy(value){
    const s={...value};
    for(const k of flags)if(s[k]!==true)delete s[k];
    return s;
  }
  const stage=cfg.stage||(study.previewOnly?"trial":"legacy");
  const online=location.protocol==="http:"&&location.hostname==="127.0.0.1";
  const key="guv-review-settings:"+GUVDrafts.scope+":"+stage+":"+study.study+(cfg.reviewSelection?":"+JSON.stringify(cfg.reviewSelection):""), def={regionWidths:GUVBands.valid(cfg.regionWidths)?cfg.regionWidths:GUVBands.defaults,stability:GUVStability.valid(cfg.stability)?cfg.stability:"off",clearOnly:!!smart.clearOnly,clearStrictness:GUVStrict.normalize(smart.clearStrictness||cfg.clearStrictness),trackingFit:cfg.trackingFit||"recommended",
    ranges:smart.ranges||{},cohort:cfg.cohort||{mode:"all",frames:{}},strategy:normalizeStrategy(cfg.strategy),
    regionPolicy:cfg.regionPolicy||{channelName:"",adaptive:false},
    relink:window.GUVRelink.normalize(cfg.relink),topN:GUVReliable.value(cfg.topN),quality:GUVQuality.fromConfig(cfg)};
  let topN=def.topN,quality=def.quality,clearOnly=def.clearOnly,level=def.clearStrictness,stability=def.stability,relink=def.relink,ranges={...def.ranges};
  let strategy=def.strategy,cohort=def.cohort,trackingFit=def.trackingFit,regionWidths=def.regionWidths;
  let regionPolicy=def.regionPolicy;
  const namePolicy=p=>(p?.channelName?"逐视野 · "+p.channelName:"统一宽度")+(p?.adaptive?" · 小球自适应":" · 固定间隔");
  const savedIds=new WeakMap();
  const tracking={recommended:"自动推荐",conservative:"严格匹配",adaptive:"允许更大变化",legacy:"传统基线"};
  const policyNames={detection_policy:"检测偏好",candidate_mode:"分析对象",area_boundary:"面积边界",segmentation_strategy:"描边",core:"核心比例",
    center_method:"圆心",sensitivity:"灵敏度",keyframes:"校准帧",smart_bridge:"原追踪双侧核对",drift_tracking:"漂移追踪",split_detection:"分裂检测"};
  const policyValues={quality:"高质量",quantity:"尽可能多",free_outline:"按实际轮廓",multiscale:"多尺度",edge_circle:"边缘约束圆",hybrid:"霍夫＋阈值",hough:"霍夫圆",contour:"阈值轮廓",
    follow:"跟随轮廓",disk:"外侧梯度",rim:"膜峰",inner_rim:"膜内缘",best_circle:"最佳拟合圆",profile:"时序核对膜峰",temporal:"时序边缘",
    auto:"自适应原图",legacy:"初始轮廓",circle:"稳健圆拟合",centroid:"轮廓质心",true:"启用",false:"关闭"};
  function policyValue(k,v){
    if(flags.includes(k))return v===true?"启用":"关闭";
    if(v==null)return ({candidate_mode:"圆球为主（自动）",area_boundary:"跟随描边",detection_policy:"均衡"})[k]||"自动";
    if(v==="free_outline")return k==="candidate_mode"?"含杆状或异形":"原图闭合轮廓";
    return Array.isArray(v)?v.join("、"):policyValues[v]??String(v);
  }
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
    if(record(d.strategy)){
      if(flags.some(k=>Object.hasOwn(d.strategy,k)&&typeof d.strategy[k]!=="boolean"))return null;
      d.strategy=normalizeStrategy(d.strategy);
    }
    const validRange=r=>Array.isArray(r)&&r.length===2&&r.every(n=>Number.isFinite(n)&&n>=0)&&(!r[1]||r[0]<=r[1]);
    if(!GUVBands.valid(d.regionWidths)||typeof d.regionPolicy?.channelName!=="string"||typeof d.regionPolicy?.adaptive!=="boolean"||
       !GUVStability.valid(d.stability)||!GUVStrict.valid(d.clearStrictness)||
       typeof d.clearOnly!=="boolean"||!GUVRelink.valid(d.relink)||!Object.hasOwn(tracking,d.trackingFit)||
       !record(d.ranges)||!Object.values(d.ranges).every(validRange)||!record(d.strategy)||
       !["all","reference","since","anchor","forward"].includes(d.cohort?.mode)||!record(d.cohort.frames)||
       !GUVQuality.valid(d.quality)||(d.topN!==null&&!GUVReliable.valid(d.topN)))return null;
    return {...d,ranges:{...def.ranges,...d.ranges}};
  }
  function read(){
    let old;try{old=storageWritable?GUVDrafts.read("draft",key):local;}catch{old=local;}
    if(!record(old))return null;
    if(old.draft){
      const draft=restoreDraft(old.draft);
      if(draft&&old.qualityVersion!==GUVQuality.version&&cfg.qualityVersion!==GUVQuality.version)draft.quality=GUVQuality.fromConfig(draft);
      if(!draft)return null;
      old={...old,draft};
    }
    if(old?.draft&&!old.next&&!old.incomplete&&same(old.draft,def))return null;
    return old.next||old.draft||old.incomplete?old:null;
  }
  function put(v){
    if(v?.draft)v={...v,qualityVersion:GUVQuality.version};
    local=v;
    try{GUVDrafts.write("draft",key,v);storageWritable=true;}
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
    const overrides=Object.entries(s.strategy||{}).map(([k,v])=>(policyNames[k]||k)+" "+policyValue(k,v));
    const strength=GUVStability.strengthNumber(s.relink||def.relink);
    return ["接回力度 "+GUVStability.strengthText(strength),"时间入选条件 · "+GUVStability.hint(s.stability||"off"),s.clearOnly?"只要清晰单球（"+GUVStrict.names[GUVStrict.normalize(s.clearStrictness)]+"）":"全部形态",limits.join(" / "),"追踪 "+(tracking[s.trackingFit]||s.trackingFit),refs,
      namePolicy(s.regionPolicy)+(s.regionPolicy?.channelName?" · 备用":" · ")+"内宽、外宽、间隔 "+(s.regionWidths||def.regionWidths).join(" / ")+" px",
      overrides.length?overrides.join("，"):"自动检测与测量",GUVRelink.summary(s.relink||def.relink),
      s.topN?GUVReliable.ruleLabel(s.topN)+" · "+GUVQuality.description(s.quality):"不优选"].join(" · ");
  }
  // Compare the displayed draft with the immutable version, independently of
  // the planner. A new preview value need not imply any new image processing.
  function differences(s){
    const rows=[];
    const add=(label,prior,next,format=String)=>{
      if(!same(prior,next))rows.push(label+"　"+format(prior)+" → "+format(next));
    };
    const range=pair=>(pair?.[0]||0)+"–"+(pair?.[1]||"不限");
    for(const [unit,pair] of Object.entries(s.ranges))
      add("等效直径（"+unit+"）",def.ranges[unit],pair,range);
    add("只选清晰单球",def.clearOnly,s.clearOnly,v=>v?"开启":"关闭");
    add("严格度",def.clearStrictness,s.clearStrictness,k=>GUVStrict.names[k]||k);
    add("稳定性",def.stability,s.stability,GUVStability.hint);
    add("质量优选",def.topN,s.topN,GUVReliable.ruleLabel);
    add("质量标准",def.quality,s.quality,GUVQuality.description);
    add("统计范围",def.cohort,s.cohort,c=>{
      const title={all:"逐帧选球",since:"逐帧统计起点",anchor:"入组向后",reference:"入组全段",forward:"从指定帧重新追踪"};
      return (title[c.mode]||"入组全段")+(c.mode==="all"?"":" "+Object.entries(c.frames||{}).map(([f,t])=>f+" 第 "+t+" 帧").join("、"));
    });
    add("追踪匹配",def.trackingFit,s.trackingFit,k=>tracking[k]||k);
    add("接回",def.relink,s.relink,v=>GUVStability.strengthText(GUVStability.strengthNumber(v))+"（"+GUVRelink.summary(v)+"）");
    add("膜区内宽 / 外宽 / 间隔（px）",def.regionWidths,s.regionWidths,v=>v.join(" / "));
    add("分界方式",def.regionPolicy,s.regionPolicy,namePolicy);
    for(const k of new Set([...Object.keys(def.strategy),...Object.keys(s.strategy)]))
      add(policyNames[k]||k,def.strategy[k],s.strategy[k],v=>policyValue(k,v));
    return rows;
  }
  let previousImpact;
  // Use the same work estimate for the button and its explanation until the
  // desktop planner has checked whether each field can reuse its measurements.
  function workKind(s){
    impact(s);
    return previousImpact.kind;
  }
  function impact(s,action="full",trialFrames=null){
    const signature=JSON.stringify([s,action,trialFrames]);
    if(previousImpact?.signature===signature)return previousImpact.text;
    const changed=k=>!same(s[k],def[k]);
    const edits=[];
    if(changed("relink"))edits.push("接回 "+GUVStability.strengthText(GUVStability.strengthNumber(s.relink))+"（"+GUVRelink.summary(s.relink)+"）");
    if(changed("stability"))edits.push("入选需"+GUVStability.hint(s.stability));
    if(changed("clearOnly")||changed("clearStrictness"))edits.push(s.clearOnly?"清晰单球 · "+GUVStrict.names[s.clearStrictness]:"全部形态");
    if(changed("ranges"))edits.push("等效直径 "+Object.entries(s.ranges).map(([u,[lo,hi]])=>(lo||0)+"–"+(hi||"不限")+" "+u).join(" / "));
    if(changed("quality")&&s.topN)edits.push(GUVQuality.description(s.quality));
    if(changed("topN"))edits.push(GUVReliable.ruleLabel(s.topN));
    if(changed("regionWidths"))edits.push((s.regionPolicy?.channelName?"备用":"膜区")+"内宽 / 外宽 / 间隔 "+s.regionWidths.join(" / ")+" px");
    if(changed("regionPolicy"))edits.push(namePolicy(s.regionPolicy));
    if(changed("trackingFit"))edits.push("匹配 "+tracking[s.trackingFit]);
    if(changed("cohort")){
      const scope=s.cohort;
      const frames=Object.entries(scope.frames).filter(([k,t])=>scope.mode!==def.cohort.mode||def.cohort.frames[k]!==t);
      edits.push((scope.mode==="all"?"逐帧全场":scope.mode==="since"?"逐帧统计起点":scope.mode==="anchor"?"固定编号向后":scope.mode==="forward"?"原图起始帧":"对照帧")+
        (frames.length?" "+frames.map(([k,t])=>k+" 第 "+t+" 帧").join("、"):""));
    }
    const strategyKeys=[...new Set([...Object.keys(def.strategy),...Object.keys(s.strategy)])].filter(k=>!same(s.strategy[k],def.strategy[k]));
    for(const k of strategyKeys)edits.push((policyNames[k]||k)+" "+policyValue(k,s.strategy[k]));
    const scopeRebuild=rebuildScope(s.cohort);
    const trialChange=action==="trial"&&(stage!=="trial"||trialFrames!==cfg.trialFrames||changed("ranges")||changed("cohort"));
    let work="",kind="filter";
    if(stage==="trial"&&action==="full"){
      kind="extend";work="扩展到全段，核查试跑校准，再追踪和测量。";
    }else if(trialChange){
      kind="extend";work="按所选范围试跑，核查适用的校准。";
    }else if(strategyKeys.some(k=>["detection_policy","candidate_mode","sensitivity","keyframes"].includes(k))){
      kind="detect";work="核查校准并更新候选，再分割、追踪和测量。";
    }else if(strategyKeys.includes("segmentation_strategy")){
      kind="segment";work="核对找球校准，重新分割、追踪并测量。";
    }else if(scopeRebuild){
      kind="rebuild";work="从原图重新建立编号并测量。";
    }else if(strategyKeys.includes("drift_tracking")){
      kind="track";work="复用已保存的检测结果，重新追踪和测量。编号可能变化。";
    }else if(strategyKeys.some(k=>["area_boundary","core","center_method"].includes(k))){
      kind="measure";work="尽量沿用检测校准与候选，核对关联并更新尺寸与荧光。";
    }else if(strategyKeys.some(k=>k!=="split_detection")){
      kind="track";work="核对追踪与缺口，更新编号及实测。";
    }else{
      const bracket=GUVStability.strengthNumber(s.relink)>=10;
      const dirty=study.fields.filter(f=>{
        const fit=s.trackingFit==="recommended"?(f.trackingProfile?.recommended||f.trackingProfile?.selected):s.trackingFit;
        if(GUVRelink.keepSaved(f,def.strategy))return changed("relink")||changed("trackingFit");
        if(fit!==f.trackingProfile?.selected)return true;
        if(!changed("relink"))return false;
        if(GUVStability.ringChange(f,s.relink))return true;
        if(f.candidateMode!=="free_outline"&&Boolean(f.bracketRecovery?.enabled)!==bracket)return true;
        const a=f.relinkAudit;
        return !a||![1,2].includes(a.version)||!same(a.settings,def.relink)||!Array.isArray(a.proposals)||a.proposals.some(p=>(GUVRelink.decide(p,s.relink)==="")!==p.accepted);
      }).length;
      if(dirty){
        kind="track";
        const partial=stage!=="trial"&&!changed("cohort")&&!changed("regionWidths")&&!changed("regionPolicy")&&dirty<study.fields.length;
        work=(partial?"预计 "+dirty+"/"+study.fields.length+" 个视野需重新追踪和实测，其余沿用。":"从原图重新追踪和实测。")+"沿用可用的检测校准。";
      }else if(changed("regionWidths")||changed("regionPolicy")){
        kind="regions";work="保留追踪，仅更新膜区与内部荧光。";
      }else if(strategyKeys.includes("split_detection")){
        kind="split";work=s.strategy.split_detection?
          "用已保存的实测轮廓查找 1→2 变化。有膜通道原图时核对两峰间信号。":
          "新版本不再列出疑似分裂，保留原有追踪和测量。";
      }else{
        if(changed("trackingFit")||changed("relink"))kind="reuse";
        work="沿用编号和逐球实测，更新设置与筛选。";
      }
    }
    const text=(edits.length?"本次修改 · "+edits.join("，")+"。 ":"")+work;
    previousImpact={signature,text,kind};return text;
  }
  function selection(field){
    const range=ranges[field.spatialUnit]||field.smartSizeRange||[0,0];
    const rebuilding=rebuildScope(cohort);
    const scope=rebuilding?def.cohort:cohort;
    const t=scope.mode!=="all"?(scope.frames[field.key]??field.frames[0].sourceFrame):null;
    const {excludedIds,includedIds,excludedObservations={}}=GUVManual.current;
    const hold=GUVRelink.keepSaved(field,def.strategy)||strategy.drift_tracking===true;
    const signature=JSON.stringify([topN,quality,clearOnly,level,stability,relink,range,t,scope.mode,trackingFit,hold,excludedIds[field.key],includedIds[field.key],excludedObservations[field.key]]);
    const old=cache.get(field);
    if(old?.signature===signature)return old;
    if(!savedIds.has(field))savedIds.set(field,GUVReliable.idsFrom(field));
    const fits=field.simpleFits||{},current=field.trackingProfile?.selected,actual=trackingFit==="recommended"?(fits.recommended||current):trackingFit;
    // A manually inserted observation has no identity in precomputed alternate fits.
    const mapped=!hold&&actual!==current&&!field.manualGapCount?fits.profiles?.[actual]:null,missingProfile=actual!==current&&!mapped;
    const linkKey=JSON.stringify([relink,actual,hold]);
    const replay=old?.linkKey===linkKey?old.replay:GUVRelink.evaluate(field,mapped||savedIds.get(field),relink,hold?trackingFit!==def.trackingFit:!!mapped,def.relink,actual,hold);
    const result=GUVStability.select(field,replay.ids,range,clearOnly,level,stability,t,topN,
      mapped||replay.changed ? [] : excludedIds[field.key],mapped||replay.changed ? [] : includedIds[field.key],scope.mode,excludedObservations[field.key],quality);
    Object.assign(result,{signature,linkKey,replay,missingProfile,identityPreview:!!mapped||replay.changed});cache.set(field,result);return result;
  }
  const filterKeys=["cohort","clearOnly","clearStrictness","stability","topN","quality","ranges"];
  const decisionCache=new Map();
  function identicalLinks(settings){
    const key=JSON.stringify(settings);
    if(!decisionCache.has(key)){
      const bracket=GUVStability.strengthNumber(settings)>=10;
      decisionCache.set(key,study.fields.every(f=>{
        if(GUVRelink.keepSaved(f,def.strategy))return false;
        const a=f.relinkAudit;
        if(!same(settings,def.relink)&&GUVStability.ringChange(f,settings))return false;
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
  return {stage,online,confirmed:stage==="confirmed"||stage==="legacy",def,read,liveFilters,storeDraft,consumeInputs,incomplete,move,same,summary,impact,workKind,differences,selection,run,
    rebuildScope,setTop(n,p){topN=GUVReliable.value(n);if(p)quality=GUVQuality.normalize(p);},getTop:()=>topN,
    setShape(only,l){clearOnly=!!only;level=GUVStrict.normalize(l);},getShape:()=>({clearOnly,clearStrictness:level}),
    setTracking(mode,settings){stability=GUVStability.valid(mode)?mode:"off";relink=GUVRelink.normalize(settings);},
    setStrategy(value){strategy=normalizeStrategy(value);},
    setScope(value,fit){cohort=value;trackingFit=fit;},
    setRegions(w,p){regionWidths=w;if(p)regionPolicy=p;},
    setRanges(v){ranges={...v};},
    previewSettings:()=>({...def,strategy,regionWidths,regionPolicy,clearOnly,clearStrictness:level,topN,quality,stability,relink,ranges,cohort,trackingFit}),
    clear:()=>put(null),watch(fn){addEventListener("guv-draft-sync",fn);addEventListener("pageshow",fn);addEventListener("focus",fn);addEventListener("storage",e=>{if(!e.key||e.key===key||e.key===GUVManual.key)fn();});}};
};

window.GUVBands=(()=>{
  const defaults=[1.5,1.5,1.5];
  const valid=w=>Array.isArray(w)&&w.length===3&&w.every(x=>Number.isFinite(x)&&x>=0&&x<=20&&Number.isInteger(2*x))&&w[0]+w[1]>0;
  function panel(before,initial,change,repaint,inline=false){
    const box=document.createElement("details");
    box.id="region-settings";box.className="top-ranking";
    box.innerHTML='<summary>膜与内部取样 <span class="hint"></span></summary>'+
      '<div class="chart-toolbar toolRow"><label data-tip="所有视野标定相同时，可按微米设定宽度。取样会换算到最近的半个原图像素。">宽度单位 <select id="band-unit"><option value="px">px</option><option value="µm">µm</option></select></label> '+["向内","向外","与内部间隔"].map((label,i)=>'<label data-tip="'+[
        "从实测边界向球内取多宽的膜带。调大会扩大膜区，同时缩小内部取样范围。",
        "从实测边界向球外取多宽的膜带。调大会包含更多外侧像素，全轮廓内读数保持不变。",
        "在膜带内缘与内部之间留空，减少膜亮光对内部均值的影响。这段空隙仍计入全轮廓内平均荧光。"
      ][i]+'">'+label+' <input id="band-'+i+'" type="number" required min="0" max="20" step="0.5" style="width:78px"></label>').join(" ")+
      ' <button type="button" class="soft">恢复默认</button></div>'+
      '<p class="hint" aria-live="polite"></p><div class="hint" title="核对亮峰是否落在膜区。偏向外侧时可增加外宽。这两区均剔除邻球重叠。">在图上查看 <b style="color:#a04a00">橙色膜区</b> · <b style="color:#00767a">青色内部</b></div>';
    if(inline){
      box.classList.add("inline-bands");
      box.querySelector("summary").firstChild.textContent="膜与内部取样 ";
    }
    before.before(box);
    const fields=Array.from(box.querySelectorAll("input")),reset=box.querySelector("button");
    const saved=window.GUV_STUDY.simpleAnalysis||{},prior=saved.previousRegions?.widths;
    const blank=()=>({channelName:"",adaptive:false});
    let policy=saved.regionPolicy||blank(),proposal=null,override=null,locked=false;
    const rule=document.createElement("section");
    rule.className="mp-rule";
    rule.innerHTML='<div class="mp-active" role="status"></div><button type="button" id="region-uniform" class="soft" hidden>改用统一宽度</button>'+
      '<label data-tip="什么时候会调整间隔？&#10;内部可用像素少于 9 个时，逐球缩短间隔，最短 1 px。仍不足时读数留空。膜宽不变，靠近膜的信号可能影响内部均值。"><input type="checkbox" id="region-adaptive"> 小球自适应</label>'+
      '<span title="按每个球的实测轮廓计算。膜带和全轮廓均不变。保留至少 1 px 的间隔，仍不足 9 像素时留空。">仅在内部不足 9 像素时缩短间隔，可能混入膜信号。</span>';
    const adaptive=rule.querySelector("input"),uniform=rule.querySelector("button"),active=rule.querySelector(".mp-active");
    const toolbar=box.querySelector(".chart-toolbar"),fallback=document.createElement("details");
    fallback.className="mp-fallback";
    fallback.innerHTML='<summary title="仅用于没有可靠膜峰或找不到同名通道的视野。">备用宽度</summary>';
    fallback.hidden=true;
    if(inline)toolbar.before(rule,fallback);
    adaptive.onchange=()=>{policy={...policy,adaptive:adaptive.checked};update();};
    uniform.onclick=()=>{policy={...policy,channelName:""};update();};
    const previous=document.createElement("button");
    if(valid(prior)){
      previous.className="soft";previous.type="button";previous.id="band-previous";
      previous.textContent="上一组";previous.dataset.tip="内 "+prior[0]+" · 外 "+prior[1]+" · 间隔 "+prior[2]+" px。应用时优先恢复已保存读数。";
      const earlier=saved.previousRegions?.regionPolicy||blank();
      if(earlier.channelName||earlier.adaptive)previous.dataset.tip=(earlier.channelName?"逐视野 · "+earlier.channelName:"统一宽度")+(earlier.adaptive?" · 小球自适应":"")+"。应用后恢复上一组读数。";
      previous.onclick=()=>{policy=earlier;set(prior);update();};
      if(inline)uniform.after(previous);else reset.after(previous);
    }
    // Keep the server contract in native half-pixels. Never use the preview
    // magnification or raw file metadata in place of the applied calibration.
    const studies=window.GUV_STUDY.fields,selector=document.getElementById("field");
    const unit=box.querySelector("#band-unit"),note=box.querySelector("p");
    function scale(field){
      const n=field?.pixelUm??field?.pixelScale;
      return field?.spatialUnit==="µm"&&Number.isFinite(n)&&n>0?n:null;
    }
    const scales=new Map(studies.map(field=>[field.key,scale(field)]));
    const unique=new Set(scales.values()),common=unique.size===1?scale(studies[0]):null;
    const format=n=>Number(n.toPrecision(7));
    const small=n=>Number(n.toPrecision(4));
    const labels=(w,factor)=>"内 "+small(w[0]*factor)+" · 外 "+small(w[1]*factor)+" · 间隔 "+small(w[2]*factor);
    let widths=initial,shownField;
    function reference(field){
      if(!policy.channelName||!field)return null;
      const here=field.regionFluorescence?.calibration;
      const older=saved.previousRegions?.regions?.[field.key]?.calibration;
      const requested=proposal?.fields?.[field.key];
      return [requested,here,older].find(p=>p?.channelName===policy.channelName)||null;
    }
    function base(field){
      if(!policy.channelName)return widths;
      const ref=reference(field);
      return ref?(ref.ok?ref.widths:widths):null;
    }
    const preference="guv-band-unit:"+GUVDrafts.scope;
    unit.disabled=!common;
    if(common){
      unit.value="µm";
      try{if(localStorage.getItem(preference)==="px")unit.value="px";}catch{}
    }
    const physical=()=>!!common&&unit.value==="µm";
    const factor=()=>physical()?common:1;
    function values(){
      return fields.map(e=>{
        const n=e.valueAsNumber;
        if(!Number.isFinite(n)||n<0||n>format(20*factor()))return NaN;
        return physical()?Math.round(2*n/common+1e-10)/2:n;
      });
    }
    function describe(){
      const [a,b,g]=widths;
      shownField=selector?.value;
      const applied=scales.get(shownField)??(scales.has(shownField)?null:scale(studies[0]));
      const field=studies.find(f=>f.key===shownField)||studies[0],ref=reference(field),current=base(field);
      const perField=!!policy.channelName;
      uniform.hidden=!perField;adaptive.checked=policy.adaptive;
      const source={frame:"多球共识",reference:"单球参考 "+(ref?.representative?.split("_").at(-1)||""),fixed:"备用宽度"}[ref?.scope]||"待校准";
      active.textContent=perField?"逐视野 · "+policy.channelName+" · "+source+(current?" · "+labels(current,1)+" px":""):"";
      active.title=ref?.reason||"";
      box.querySelector("summary span").textContent=(perField?"逐视野 · ":"")+(current?labels(current,factor())+" "+unit.value:"待校准")+(policy.adaptive?" · 自适应":"");
      box.classList.toggle("mp-fields",perField);
      const ok=valid(values());
      if(inline){
        if(perField&&toolbar.parentElement!==fallback){
          fallback.append(toolbar,note);
          fallback.open=false;
        }else if(!perField&&toolbar.parentElement===fallback){
          fallback.after(toolbar,note);
        }
        fallback.hidden=!perField;
        fallback.querySelector("summary").textContent="备用宽度 · "+labels(widths,1)+" px";
        if(perField&&!ok)fallback.open=true;
        reset.textContent=perField?"重置备用宽度":"恢复默认";
      }
      note.style.color=ok?"":"#a02222";
      const reason=common?"":unique.size>1?"视野标定不一致，只能统一设为 px。":"未标定，只能按原图 px 设置。";
      if(!ok){
        note.textContent="各项填 0–"+format(20*factor())+" "+unit.value+"，"+(physical()?"换算至最近 0.5 px 后":"步长 0.5 px，")+"内外宽不能同时为 0。";
        return;
      }
      note.textContent=perField?"仅用于无可靠膜峰或缺少同名通道的视野。":
        reason+(physical()?"按 0.5 px 就近取整。":"")+(policy.adaptive?"基础宽度 ":"实际取样 ")+labels(widths,1)+" px。"+
        (applied?(common?"":"当前视野 ")+format(applied)+" µm/px，"+labels(widths,applied)+" µm。":unique.size>1?"当前视野未标定。":"")+
        "膜区总宽 "+(a+b)+" px，"+(policy.adaptive?"常规":"")+"内部距轮廓超过 "+(a+g)+" px。";
    }
    function set(w,force=false,p=null){
      if(p)policy=p;
      widths=valid(w)?w:defaults;
      const current=values();
      fields.forEach((e,i)=>{
        e.step=physical()?"any":"0.5";e.max=format(20*factor());
        e.setAttribute("aria-label",["向内","向外","与内部间隔"][i]+" ("+unit.value+")");
        const n=format(widths[i]*factor());
        if(e.valueAsNumber!==n&&(force||e!==document.activeElement||current[i]!==widths[i]))e.value=n;
      });
      describe();
    }
    unit.onchange=()=>{
      if(!common)unit.value="px";
      try{localStorage.setItem(preference,unit.value);}catch{}
      set(widths,true);update();
    };
    selector?.addEventListener("change",describe);
    function update(){
      if(valid(values()))widths=values();
      describe();change(widths,valid(values()),policy);repaint();
    }
    for(const el of fields){
      el.oninput=update;
      el.onblur=()=>{if(physical()&&valid(values()))set(widths,true);};
    }
    reset.onclick=()=>{if(!policy.channelName)policy=blank();set(defaults,true);update();};
    set(initial);
    box.ontoggle=()=>{describe();repaint();};
    const draw=overlay((o,t)=>valid(values())?(override?override(o,t):widths):null,repaint);
    return {set,draw,base,reference,policy:()=>policy,proposal:()=>proposal,useOverlay(fn){override=fn;},
      suggest(w,reply,p){
        if(!valid(w)||locked)return;
        if(reply?.scope==="fields")proposal=reply;
        policy=p||reply?.regionPolicy||{...policy,channelName:""};
        set(w,true);update();
      },get(){if(selector?.value!==shownField)describe();return widths;},
      valid:()=>valid(values()),focus(){box.open=true;if(!fallback.hidden)fallback.open=true;(fields.find(e=>!e.checkValidity())||fields[0]).focus();},
      lock(v){locked=v;unit.disabled=v||!common;for(const e of [...fields,reset,previous,adaptive,uniform])e.disabled=v;}};
  }
  function overlay(current,repaint){
    let canvas,last;
    const membrane=document.getElementById("show-membrane"), interior=document.getElementById("show-interior");
    const whole=document.getElementById("show-whole");
    for(const control of [membrane,interior,whole].filter(Boolean)){
      try{control.checked=localStorage.getItem("guv-display-"+control.id)==="1";}catch{}
      control.onchange=()=>{
        try{localStorage.setItem("guv-display-"+control.id,control.checked?"1":"0");}catch{}
        last=null;repaint();
      };
    }
    return function draw(ctx,o,ratio,size,t){
      if(!membrane.checked&&!interior.checked&&!whole?.checked)return;
      const widths=current(o,t);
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
        if(whole?.checked){
          c.save();
          c.globalCompositeOperation="destination-over";
          c.fillStyle="rgba(174,129,255,.38)";
          c.fill(path);
          c.restore();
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
