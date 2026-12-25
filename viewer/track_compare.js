"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const finite = x => typeof x === "number" && Number.isFinite(x);
  const positive = x => finite(x) && x > 0;
  const option = (value,label) => new Option(label,String(value));
  const study = window.GUV_STUDY;
  const manifest=window.GUV_REVIEW_VARIANTS||{};
  const previewOnly=manifest.previewOnly===true||study?.previewOnly===true;
  const packs = manifest.fields || {};
  const sides = ["a","b"];
  const profileNames = {legacy:"原有追踪",adaptive:"自适应追踪",conservative:"保守追踪"};
  const detectorNames = {multiscale:"多尺度找球",standard:"常规找球",single:"单尺度找球",classic:"常规找球",legacy:"原有找球"};
  const sideName = s => s==="a" ? "左侧" : "右侧";
  // Position matching and display use the detector geometry. Ranges use quantitative sizes only.
  const detector = o => positive(o?.[3]) ? o[3] : null;
  const measured = o => positive(o?.[7]?.diameter)&&positive(o[7].area)?o[7].diameter:null;
  const shape = o => typeof o?.[4]==="boolean" ? o[4] : null;
  if (!study?.fields?.some(f=>f.frames?.length)) {
    $("failure").hidden=false;
    $("failure").textContent="未找到带逐帧数据的母项目。请从完整项目文件夹内打开本页，并保留 data 和 frames 文件夹。";
    return;
  }
  const projectId=manifest.projectId||study.projectId||study.id||study.studyId||study.study;
  const basketKey="guv-review-selections/equivalent-v1/"+(manifest.projectId||location.pathname+"/"+String(projectId||""));
  let basket=new Map(),storageAvailable=true;
  $("app").hidden=false;
  if(previewOnly){
    $("back").hidden=true;$("basketPanel").hidden=true;
    $("chooseNote").textContent="前三帧小试只重算最多三个原始帧。母项目编号沿用已有完整分析，自选方案缺少后续轨迹证据。请在桌面完成全量重算后选用方案。";
    $("chooseNote").classList.add("previewNotice");
  }
  $("studyName").textContent=String(study.study||"");
  let field, pack, frames, numberList, variants, variantMaps, idIndex, sourceIndex, frameIndex=0;
  let workingRatio, unitsPerPixel, controlMax, view, current, active, geometryImages, selected=null, rebuildTimer=0, drawPending=false;
  let playing=false,playTimer=0,playGeneration=0;
  const src = fr => Number(fr.sourceFrame);
  const fmt = n => finite(n) ? Number(n.toFixed(2)).toString() : "缺测";
  const idSort = (a,b) => a.localeCompare(b, "zh", {numeric:true});
  const mk = (tag,text) => {const el=document.createElement(tag);if (text!==undefined) el.textContent=text;return el;};
  function addControls(s) {
    const card=mk("section");card.className="panel side "+s;
    card.innerHTML='<div class="sideHead"><h2>'+(s==='a'?'A · 左侧':'B · 右侧')+'方案</h2><span class="selectedScheme" id="'+s+'title"></span></div>'+
      '<div class="modeRow"><label>智能选检测与轮廓<select id="'+s+'smart"></select></label><label>追踪策略<select id="'+s+'profile"></select></label><label>已计算方案<select id="'+s+'variant"></select></label></div>'+
      '<div class="twos"><label>大小与入组方式<select id="'+s+'filter"><option value="each">逐帧按大小筛选</option><option value="fixed">按对照帧固定编号</option></select></label><label>入组原始帧<select id="'+s+'ref"></select></label></div>'+
      '<div class="limits"><label>最小等效直径<input id="'+s+'low" type="number" min="0" step="any" value="0"></label><input id="'+s+'lowBar" type="range" min="0" aria-label="'+sideName(s)+'最小等效直径滑杆"><label>最大等效直径<input id="'+s+'high" type="number" min="0" step="any" value="0"></label><input id="'+s+'highBar" type="range" min="0" aria-label="'+sideName(s)+'最大等效直径滑杆"></div>'+
      '<div class="checks"><label><input type="checkbox" id="'+s+'clear"> 只统计清晰近圆的单球（标准档，按本方案已保存判定）</label><span id="'+s+'unit" class="muted"></span></div>'+
      '<div id="'+s+'sub" class="subcounts"></div><div class="decision"><span id="'+s+'short" class="muted"></span><span class="pickActions"><button id="'+s+'remember">记住'+sideName(s)+'方案</button><button id="'+s+'choose" title="下载本视野的单份 JSON">单独下载</button></span></div><details class="settings"><summary>查看该方案的实际参数</summary><p id="'+s+'info"></p></details>';
    $("controls").append(card);
    const panel=mk("div");panel.className="scene";
    panel.innerHTML='<h3><span id="'+s+'caption"></span><small id="'+s+'shown"></small></h3><canvas id="'+s+'canvas" aria-label="'+sideName(s)+'方案的原图和定位轮廓"></canvas>';
    $("images").append(panel);
  }
  sides.forEach(addControls);
  function setSelect(el,entries,value) {
    el.replaceChildren(...entries.map(e=>option(e[0],e[1])));
    if(entries.some(e=>String(e[0])===String(value))) el.value=String(value);
    el.disabled=entries.length<=1;
  }
  function canonical(key,path=new Set()) {
    if(variantMaps.has(key)) return variantMaps.get(key);
    if(path.has(key)) return new Map();
    path=new Set(path);path.add(key);
    const variant=variants.get(key), map=new Map();
    if(!variant) return map;
    if(key==="baseline" && !variant.frames?.length) {
      const tentative=new Set((field.openIdentity||[]).filter(i=>i.provisional).map(i=>i.id));
      for(const f of frames) map.set(src(f),(f.objects||[]).map(o=>[String(o[0]),o[1],o[2],o[23]??null,o[24]?.keep??null,o[8]==="身份待定"||tentative.has(o[0]),o[10]||null,
        {diameter:GUVReliable.diameter(o,field.circleSize),area:GUVReliable.area(o,field.circleSize)}]));
    } else {
      const reference=variant.geometryKey?canonical(variant.geometryKey,path):null;
      for(const f of variant.frames||[]) {
        const n=src(f);
        if(Array.isArray(f.objects)) map.set(n,f.objects);
        else if(reference && Array.isArray(f.assignments)) {
          const geo=reference.get(n);
          if(geo && geo.length===f.assignments.length && f.assignments.every(a=>Array.isArray(a)&&a[0]!=null)) {
            map.set(n,geo.map((g,i)=>[f.assignments[i][0],g[1],g[2],g[3],g[4],f.assignments[i][1],g[6],g[7]]));
          }
        }
      }
    }
    variantMaps.set(key,map);return map;
  }
  function indexed(key) {
    if(idIndex.has(key)) return idIndex.get(key);
    const ids=new Set();let evidence=false;
    for(const obs of canonical(key).values()) for(const o of obs) {
      ids.add(String(o[0]));if(shape(o)!==null) evidence=true;
    }
    const result={ids:[...ids].sort(idSort),evidence};
    idIndex.set(key,result);return result;
  }
  const profile = v => v.profile||v.settings?.tracking_profile||(v.key==="baseline"?"mother":"unspecified");
  const smart = v => typeof v.smart==="boolean" ? String(v.smart) : "unknown";
  function chooseVariant(s,key) {
    let v=variants.get(key)||variants.get("baseline");const all=[...variants.values()];
    setSelect($(s+"smart"),[...new Set(all.map(smart))].map(x=>[x,x==="true"?"开启":x==="false"?"关闭":"母项目未记录"]),smart(v));
    const group=all.filter(z=>smart(z)===smart(v));
    setSelect($(s+"profile"),[...new Set(group.map(profile))].map(x=>[x,profileNames[x]||(x==="mother"?"母项目":"已保存设置")]),profile(v));
    const style=group.filter(z=>profile(z)===profile(v));
    setSelect($(s+"variant"),style.map(z=>[z.key,z.label||z.key]),v.key);
    const evidence=indexed(v.key).evidence || field.shapeQuality?.version===1 && canonical(v.key).size>0 && [...canonical(v.key).values()].every(a=>a.length===0);
    const check=$(s+"clear");
    check.disabled=!evidence;check.checked=evidence && check.dataset.preference==="true";
    $(s+"clear").title=evidence?"按此方案自己保存的形态证据筛选":"该方案未保存形态证据，请使用新版桌面程序重新分析。";
    $(s+"title").textContent=v.key===pack.recommended?"智能推荐":v.key==="baseline"?"母项目":"已保存方案";
    const set=v.settings||{}, params=Object.entries(set.tracking_parameters||{}).map(([k,val])=>k+"="+String(val)).join("，");
    $(s+"info").textContent=[v.description,set.candidate_mode?"找球 "+(detectorNames[set.candidate_mode]||set.candidate_mode):"",
      set.sensitivity!=null?"灵敏度 "+set.sensitivity:"",set.segmentation_strategy?"定位轮廓 "+set.segmentation_strategy:"",
      set.locator?"定位图 "+set.locator:"",params?"追踪参数 "+params:"",set.tracking_reason||""].filter(Boolean).join("。")||"此项目未保存更详细的参数。";
    $(s+"short").textContent=[set.candidate_mode?(detectorNames[set.candidate_mode]||set.candidate_mode):"",set.sensitivity!=null?"灵敏度 "+set.sensitivity:"",set.segmentation_strategy||""].filter(Boolean).join(" · ");
    if(selected?.side===s && selected.key!==v.key) selected=null;
  }
  function changeField() {
    stopPlay();$("chosen").textContent="";
    field=study.fields.find(f=>f.key===$("field").value);frames=field.frames;numberList=frames.map(src);
    sourceIndex=new Map(numberList.map((n,i)=>[n,i]));pack=packs[field.key]||{};
    variants=new Map((pack.variants||[]).map(v=>[v.key,v]));
    if(!variants.has("baseline")) variants.set("baseline",{key:"baseline",label:"母项目",smart:study.smartAnalysis?true:undefined,profile:"mother",settings:{}});
    variantMaps=new Map();idIndex=new Map();geometryImages=new Map();selected=null;frameIndex=0;
    workingRatio=(study.preview||976)/(field.native||Math.max(field.width,field.height));
    unitsPerPixel=positive(field.pixelScale)?field.pixelScale:positive(field.pixelUm)?field.pixelUm:1;
    const bounds=Array.isArray(field.smartSizeRange)?field.smartSizeRange:[0,0];
    let maxD=Math.max(1,Number(bounds[1])||0,Number(bounds[0])||0);
    for(const f of frames) for(const o of f.objects||[]) maxD=Math.max(maxD,GUVReliable.diameter(o,field.circleSize)??0);
    for(const v of variants.values()) for(const f of v.frames||[]) for(const o of f.objects||[]) maxD=Math.max(maxD,measured(o)??0);
    const quantum=maxD>=50?10:maxD>=10?1:.1;controlMax=Math.ceil(maxD/quantum)*quantum;
    setSelect($("frame"),numberList.map(n=>[n,n]),numberList[0]);$("time").max=String(frames.length-1);$("time").disabled=frames.length<2;
    for(const s of sides) {
      $(s+"filter").value="each";setSelect($(s+"ref"),numberList.map(n=>[n,n]),numberList[0]);$(s+"ref").disabled=true;
      $(s+"low").value=String(Number(bounds[0])||0);$(s+"high").value=String(Number(bounds[1])||0);
      for(const k of ["low","high"]) {$(s+k+"Bar").max=String(controlMax);$(s+k+"Bar").step=String(quantum/10);}
      $(s+"clear").dataset.preference=String(study.smartAnalysis?.clearOnly===true);
      const other=[...variants.values()].find(v=>v.key!=="baseline")?.key;
      chooseVariant(s,s==="a"?"baseline":pack.recommended||other||"baseline");
    }
    $("availability").textContent=variants.size>1
      ?"可比较 "+variants.size+" 套已经实际运行的方案。左右使用母项目的同一定位图。大小与形态筛选即时生效。"
      :"此视野仅有母项目。左右仍可比较不同大小、入组方式和已保存的形态结果。其他检测或追踪策略需要在桌面程序中计算后查看。";
    const saved=basket.get(field.key);
    if(!previewOnly&&saved){
      $("blow").value=String(saved.diameterMin||0);$("bhigh").value=String(saved.diameterMax||0);
      $("bfilter").value=saved.mode==="reference"?"fixed":"each";$("bref").value=String(saved.referenceFrame);
      $("bclear").dataset.preference=String(saved.clearOnly);chooseVariant("b",saved.variantKey);
    }
    renderBasket();resetView();rebuild();
  }
  function sideState(s) {
    const l=$(s+"low"),h=$(s+"high");
    const lo=Number(l.value||0),hi=Number(h.value||0),key=$(s+"variant").value;
    if(l.validity.badInput||h.validity.badInput||!finite(lo)||!finite(hi)||lo<0||hi<0||(hi>0&&hi<lo)) throw Error(sideName(s)+"直径范围无效。请填写非负值，最大值 0 表示不限。");
    $(s+"lowBar").value=lo;$(s+"highBar").value=hi||controlMax;
    const map=canonical(key), fixed=$(s+"filter").value==="fixed", ref=Number($(s+"ref").value);
    const clear=$(s+"clear").checked&&!$(s+"clear").disabled;
    $(s+"ref").disabled=!fixed||frames.length<2;
    $(s+"unit").textContent=(field.spatialUnit||"px")+"，最大 0 不限"+($(s+"clear").disabled?" · 无形态证据":"");
    const accept=o=>{const d=measured(o);return (!lo&&!hi||d!==null&&d>=lo&&(!hi||d<=hi)) && (!clear||shape(o)===true);};
    const anchor=fixed&&map.has(ref)?new Set(map.get(ref).filter(accept).map(o=>String(o[0]))):null;
    return {key,map,fixed,ref,lo,hi,clear,anchor,accept};
  }
  function eligible(config,n) {
    const all=config.map.get(n);
    if(!all||config.fixed&&!config.anchor) return null;
    let absent=null;
    const candidates=config.fixed?all.filter(o=>config.anchor.has(String(o[0]))):all;
    if(config.fixed) absent=Math.max(0,config.anchor.size-candidates.length);
    const objects=candidates.filter(config.fixed?o=>!config.clear||shape(o)===true:config.accept);
    return {all,objects,absent};
  }
  function compareFrame(left,right,tol) {
    const result={left,right,links:[],lmap:new Map(),rmap:new Map(),onlyA:[],onlyB:[],ambA:[],ambB:[],changes:[]};
    if(!left||!right) return result;
    const a=left.objects,b=right.objects;
    const cell=tol>0?Math.min(Math.max(tol,4),256):36, bins=new Map(), byA=new Map(), byB=new Map();
    const signature=(x,y)=>x+","+y;
    for(const o of b) {
      if(!finite(o[1])||!finite(o[2])) continue;
      const k=signature(Math.floor(o[1]/cell),Math.floor(o[2]/cell));
      if(!bins.has(k)) bins.set(k,[]);bins.get(k).push(o);
    }
    for(const p of a) {
      if(!finite(p[1])||!finite(p[2])) continue;
      const da=detector(p), limit=tol||Math.max(4,Math.min(36,(da===null?24:da/unitsPerPixel)*.46));
      const loX=Math.floor((p[1]-limit)/cell),hiX=Math.floor((p[1]+limit)/cell),loY=Math.floor((p[2]-limit)/cell),hiY=Math.floor((p[2]+limit)/cell);
      const test=q=>{
        const db=detector(q), d=Math.hypot(p[1]-q[1],p[2]-q[2]);
        const gate=tol||Math.min(limit,Math.max(4,Math.min(36,(db===null?24:db/unitsPerPixel)*.46)));
        const ratio=da!==null&&db!==null?Math.max(da,db)/Math.min(da,db):null;
        if(d>gate||ratio!==null&&ratio>1.95) return;
        const edge={a:p,b:q,d,score:d/gate+(ratio===null?.08:.3*Math.log(ratio))};
        if(!byA.has(p)) byA.set(p,[]);if(!byB.has(q)) byB.set(q,[]);
        byA.get(p).push(edge);byB.get(q).push(edge);
      };
      if((hiX-loX+1)*(hiY-loY+1)>b.length+2) b.forEach(q=>{if(finite(q[1])&&finite(q[2])) test(q);});
      else for(let x=loX;x<=hiX;x++) for(let y=loY;y<=hiY;y++) (bins.get(signature(x,y))||[]).forEach(test);
    }
    for(const edges of [...byA.values(),...byB.values()]) edges.sort((m,n)=>m.score-n.score);
    const decisive=edges=>edges.length===1 || edges[1].score-edges[0].score>=.18;
    for(const p of a) {
      const edges=byA.get(p);
      if(!edges?.length) {result.onlyA.push(p);continue;}
      const e=edges[0], rivals=byB.get(e.b);
      if(rivals[0]===e&&decisive(edges)&&decisive(rivals)) {
        result.links.push(e);result.lmap.set(String(p[0]),e);result.rmap.set(String(e.b[0]),e);
      } else result.ambA.push(p);
    }
    for(const q of b) if(!result.rmap.has(String(q[0]))) (byB.has(q)?result.ambB:result.onlyB).push(q);
    return result;
  }
  function queueRebuild() {
    if(rebuildTimer) clearTimeout(rebuildTimer);
    rebuildTimer=setTimeout(rebuild,85);
  }
  function totals(r) {
    const ok=!!(r.left&&r.right),a=r.left?.objects.length,b=r.right?.objects.length;
    return [a,b,ok?b-a:null,ok?r.links.length:null,ok?r.onlyA.length+" / "+r.onlyB.length:null,ok?r.ambA.length+" / "+r.ambB.length:null,ok?r.changes.length:null];
  }
  function risk(r) {return !r.left||!r.right||r.onlyA.length||r.onlyB.length||r.ambA.length||r.ambB.length||r.changes.length;}
  function buildTable() {
    const fragment=document.createDocumentFragment();
    current.forEach((r,i)=>{
      if($("diffOnly").checked && !risk(r)) return;
      const tr=mk("tr");tr.dataset.index=i;
      [numberList[i],...totals(r)].forEach((v,j)=>{
        const td=mk("td");if(!j) {const bt=mk("button",String(v));bt.setAttribute("aria-label","查看原始第 "+v+" 帧");td.append(bt);} else td.textContent=v??"—";tr.append(td);
      });
      tr.onclick=()=>go(i);fragment.append(tr);
    });
    $("rows").replaceChildren(fragment);
  }
  function updateIDs() {
    const ix=indexed(active[$("trackSide").value].key);const list=$("trackIDs");
    list.replaceChildren(...ix.ids.map(id=>option(id,id)));
  }
  function rebuild() {
    stopPlay();clearTimeout(rebuildTimer);rebuildTimer=0;
    try {
      const tol=Number($("tol").value||0);
      if(!finite(tol)||tol<0||$("tol").validity.badInput) throw Error("匹配容差须为非负的原图像素值。");
      const next={a:sideState("a"),b:sideState("b")};
      const idsChanged=!active||active.a.key!==next.a.key||active.b.key!==next.b.key||active.field!==field.key;
      active={...next,field:field.key,tol};current=[];
      const last=new Map();
      for(const n of numberList) {
        const a=eligible(active.a,n), b=eligible(active.b,n), r=compareFrame(a,b,tol);
        for(const e of r.links) {
          const l=String(e.a[0]), rr=String(e.b[0]), prev=last.get(l);
          if(prev && prev.right!==rr) r.changes.push({left:l,from:prev.right,to:rr,previous:prev.frame});
          last.set(l,{right:rr,frame:n});
        }
        current.push(r);
      }
      if(idsChanged) updateIDs();
      $("error").hidden=true;$("download").disabled=false;for(const s of sides){$(s+"remember").disabled=$(s+"choose").disabled=previewOnly||!projectId;$(s+"choose").title=previewOnly?"请先在桌面完成全量重算":"下载本视野的单份 JSON";}buildTable();go(frameIndex);
    } catch(e) {
      $("error").textContent=e.message;$("error").hidden=false;$("download").disabled=true;$("play").disabled=true;for(const s of sides)$(s+"remember").disabled=$(s+"choose").disabled=true;current=null;
      $("rows").replaceChildren();$("stats").textContent="请先修正筛选条件。";$("changeText").textContent="";$("picked").textContent="";$("strip").replaceChildren();$("stripKey").textContent="";
      for(const s of sides){$(s+"sub").textContent="";$(s+"shown").textContent="条件无效";}requestDraw();
    }
  }
  function obsStatus(s,r) {
    if(!selected||!r) return null;
    const data=s==="a"?r.left:r.right;
    if(!data) return {state:"unknown"};
    const id=selected.id;
    const found=data.all.find(o=>String(o[0])===id);
    if(!found) return {state:"missing"};
    return {o:found,state:data.objects.includes(found)?"ok":"excluded"};
  }
  function getSelection(r) {
    if(!selected||!r) return {};
    const s=selected.side,local=obsStatus(s,r),counter=s==="a"?r.lmap.get(selected.id):r.rmap.get(selected.id);
    return {[s]:local?.o,[s==="a"?"b":"a"]:counter?(s==="a"?counter.b:counter.a):null,local,counter};
  }
  function selectTrack(s,id) {
    selected={side:s,key:active[s].key,id:String(id)};$("trackSide").value=s;updateIDs();$("trackID").value=String(id);
    go(frameIndex);
  }
  function showTrack() {
    if(!selected) {
      $("trackID").value="";
      $("picked").textContent="点击图中的轮廓，或输入该方案保存的编号。翻帧之后，会继续查找所选方案的同一编号。";
      $("strip").replaceChildren();$("stripKey").textContent="";return;
    }
    const r=current[frameIndex],detail=getSelection(r),o=detail.local?.o, s=selected.side,op=s==="a"?"b":"a";
    const statuses={ok:"本侧入选",excluded:"找到该编号，此帧未入选",missing:"本侧本帧未定位",unknown:"本侧未计算此帧或对照帧"};
    const d=detail.counter?.d, other=detail[op];
    const text=sideName(s)+" "+selected.id+" · "+statuses[detail.local.state]+(o?" · 实测等效直径 "+fmt(measured(o))+" "+field.spatialUnit+(o[5]?" · 追踪身份待定":""):"");
    let otherText="";
    if(other) otherText="。"+sideName(op)+"的位置对应为 "+other[0]+"，中心相距 "+fmt(d)+" px"+(other[5]?"；对侧追踪身份待定":"")+"。";
    else if(detail.local.state==="ok"){
      const data=op==="a"?r.left:r.right,amb=s==="a"?r.ambA:r.ambB;
      otherText=!data?"。对侧未计算此帧或对照帧。":amb.includes(o)?"。对侧存在相近候选，位置对应待定。":"。在对侧入选对象中未找到可对应的位置。";
    }
    $("picked").textContent=text+otherText;
    const fr=document.createDocumentFragment();let present=0,accepted=0;
    current.forEach((rt,i)=>{const st=obsStatus(s,rt).state;present+=st==="ok"||st==="excluded"?1:0;accepted+=st==="ok"?1:0;
      const bt=mk("button");bt.type="button";bt.className=st+(i===frameIndex?" now":"");bt.title="第 "+numberList[i]+" 帧 · "+statuses[st];bt.setAttribute("aria-label",bt.title);bt.onclick=()=>go(i);fr.append(bt);});
    $("strip").replaceChildren(fr);
    $("stripKey").textContent="绿为入选，橙为有定位但未入选，灰为未定位，斜纹为缺少计算。定位 "+present+" 帧，入选 "+accepted+" 帧，共 "+frames.length+" 帧。";
  }
  function showSummary(r) {
    for(const s of sides) {
      const v=variants.get(active[s].key), d=s==="a"?r.left:r.right;
      $(s+"caption").textContent=(s==="a"?"A":"B")+" · "+(v.label||v.key);
      $(s+"shown").textContent=d?"入选 "+d.objects.length+" / 定位 "+d.all.length:"缺少该帧或对照帧计算";
      const evidence=d?.objects.reduce((n,o)=>n+(o[5]?1:0),0)||0;
      const cfg=active[s],scope=cfg.fixed?cfg.map.get(cfg.ref):d?.all;
      const missing=(cfg.lo||cfg.hi)&&scope?scope.reduce((n,o)=>n+Number(measured(o)===null),0):0;
      $(s+"sub").textContent=d?(cfg.fixed?"对照入组 "+cfg.anchor.size+" · 本帧缺测 "+d.absent+" · ":"")+"已入选中追踪身份待定 "+evidence+
        (missing?" · "+(cfg.fixed?"对照帧":"本帧")+"等效直径缺测 "+missing+" 颗，不参与大小筛选入组":""):"该方案没有保存所需帧，表中留空。";
    }
    if(!r.left||!r.right){$("stats").textContent="两侧缺少可比较的完整帧记录。";$("changeText").textContent="";return;}
    $("stats").textContent="位置对应 "+r.links.length+" 对 · 仅左 "+r.onlyA.length+" · 仅右 "+r.onlyB.length+" · 待定（左 / 右）"+r.ambA.length+" / "+r.ambB.length+" · 配对编号变化 "+r.changes.length+"。";
    const target=$("changeText");target.replaceChildren();
    if(!$("changes").open)return;
    const list=(title,group,side)=>{
      const line=mk("span");line.className="issueLine";line.append(mk("strong",title+"　"));
      if(!group.length)line.append("无");
      for(const example of group){const bt=mk("button",example.label||String(example[0]));bt.type="button";
        bt.onclick=()=>{selectTrack(side,example.id||String(example[0]));focusObject();};line.append(bt);}
      target.append(line);
    };
    list("仅左",r.onlyA,"a");list("仅右",r.onlyB,"b");list("左侧待定",r.ambA,"a");list("右侧待定",r.ambB,"b");
    list("配对编号变化",r.changes.map(c=>({id:c.left,label:c.left+"　"+c.from+"（第 "+c.previous+" 帧）→ "+c.to})),"a");
  }
  function go(i,fromPlayback=false) {
    if(!fromPlayback)stopPlay();
    frameIndex=Math.max(0,Math.min(frames.length-1,Number(i)||0));
    $("frame").value=String(numberList[frameIndex]);$("time").value=String(frameIndex);
    $("play").disabled=!current||frames.length<2;
    $("prev").disabled=frameIndex===0;$("next").disabled=frameIndex>=frames.length-1;
    $("rows").querySelector(".active")?.classList.remove("active");
    $("rows").querySelector('[data-index="'+frameIndex+'"]')?.classList.add("active");
    if(current) {
      const r=current[frameIndex];showSummary(r);showTrack();
      $("prevRisk").disabled=!current.slice(0,frameIndex).some(risk);$("nextRisk").disabled=!current.slice(frameIndex+1).some(risk);
      $("center").disabled=!getSelection(r).local?.o;
      const sel=getSelection(r);if($("follow").checked&&sel.local?.o){view.x=sel.local.o[1];view.y=sel.local.o[2];}
    }
    loadImage();requestDraw();
  }
  function resetView() {view={x:(field.width-1)/2,y:(field.height-1)/2,zoom:1};}
  function loadImage(i=frameIndex) {
    if(geometryImages.has(i))return geometryImages.get(i).ready;
    const f=frames[i],state={img:null,error:false,ready:null};geometryImages.set(i,state);
    if(!f.images?.includes(field.locator)) {state.error=true;state.ready=Promise.resolve();return state.ready;}
    const img=new Image();
    state.ready=new Promise(resolve=>{
      img.onload=()=>{state.img=img;if(i===frameIndex)requestDraw();resolve();};
      img.onerror=()=>{state.error=true;if(i===frameIndex)requestDraw();resolve();};
    });
    img.src="frames/"+encodeURIComponent(field.key)+"/"+String(i+1).padStart(2,"0")+"_c"+field.locator+".webp";
    if(geometryImages.size>7) geometryImages.delete(geometryImages.keys().next().value);
    return state.ready;
  }
  function stopPlay() {
    clearTimeout(playTimer);playing=false;playGeneration++;
    $("play").textContent="▶ 同步播放";$("play").setAttribute("aria-pressed","false");
    $("play").setAttribute("aria-label","同步播放左右方案");
  }
  function queuePlay(generation) {
    if(!playing||generation!==playGeneration)return;
    if(frameIndex>=frames.length-1){stopPlay();return;}
    const next=frameIndex+1,ready=loadImage(next);
    playTimer=setTimeout(async()=>{
      await ready;
      if(!playing||generation!==playGeneration)return;
      go(next,true);queuePlay(generation);
    },1000/Number($("fps").value));
  }
  function startPlay() {
    if(!current||frames.length<2)return;
    if(frameIndex===frames.length-1)go(0);
    playing=true;const generation=++playGeneration;
    $("play").textContent="Ⅱ 暂停";$("play").setAttribute("aria-pressed","true");
    $("play").setAttribute("aria-label","暂停左右方案播放");queuePlay(generation);
  }
  function transform(canvas) {
    const w=canvas.clientWidth,h=canvas.clientHeight,z=Math.min(w/field.width,h/field.height)*view.zoom;
    return {w,h,z,tx:w/2-view.x*z,ty:h/2-view.y*z};
  }
  const colors={match:"#5cf2ab",only:"#ffab66",amb:"#e7a2ff",focus:"#68d5ff",muted:"#75c4d9"};
  function drawSide(s) {
    const canvas=$(s+"canvas"),{w,h,z,tx,ty}=transform(canvas),dpr=Math.min(window.devicePixelRatio||1,2);
    if(!w||!h)return;
    if(canvas.width!==Math.round(w*dpr)||canvas.height!==Math.round(h*dpr)){canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);}
    const c=canvas.getContext("2d");c.setTransform(dpr,0,0,dpr,0,0);c.clearRect(0,0,w,h);
    const image=geometryImages.get(frameIndex);
    if(image?.img){
      c.save();c.beginPath();c.rect(tx-.5*z,ty-.5*z,field.width*z,field.height*z);c.clip();
      c.drawImage(image.img,tx-.5*z,ty-.5*z,image.img.width*z/workingRatio,image.img.height*z/workingRatio);c.restore();
    }
    const r=current?.[frameIndex],data=s==="a"?r?.left:r?.right,picked=getSelection(r), selectedObject=picked[s];
    if(data && $("outlines").checked){
      const other=s==="a"?r.right:r.left, matched=s==="a"?r.lmap:r.rmap,amb=new Set(s==="a"?r.ambA:r.ambB);
      const contour=(o,highlight=false)=>{
        const x=tx+o[1]*z,y=ty+o[2]*z,dx=detector(o),rad=dx===null?4:Math.max(1,dx/unitsPerPixel*z/2);
        const isAmb=amb.has(o);
        const tint=highlight?colors.focus:!other?colors.muted:matched.has(String(o[0]))?colors.match:isAmb?colors.amb:colors.only;
        c.strokeStyle=tint;c.lineWidth=highlight?3.2:1.3;c.beginPath();
        const poly=o[6];
        if(Array.isArray(poly)&&poly.length>=6){c.setLineDash([]);for(let j=0;j+1<poly.length;j+=2){
          const xx=tx+((poly[j]+.5)/workingRatio-.5)*z,yy=ty+((poly[j+1]+.5)/workingRatio-.5)*z;if(!j)c.moveTo(xx,yy);else c.lineTo(xx,yy);
        }c.closePath();} else if(dx!==null){c.setLineDash([4,3]);c.arc(x,y,rad,0,2*Math.PI);}else{c.setLineDash([]);c.moveTo(x-4,y);c.lineTo(x+4,y);c.moveTo(x,y-4);c.lineTo(x,y+4);}
        c.stroke();c.setLineDash([]);
        if(highlight){const lbl=String(o[0]);c.font='bold 13px "Microsoft YaHei",sans-serif';const tw=c.measureText(lbl).width+9,xx=Math.max(2,Math.min(w-tw-2,x+3)),yy=Math.max(17,Math.min(h-2,y-rad-3));c.fillStyle="#082e40";c.fillRect(xx,yy-15,tw,17);c.fillStyle="#c5f2ff";c.fillText(lbl,xx+4,yy-2);}
      };
      for(const o of data.objects) if(o!==selectedObject) contour(o);
      if(selectedObject) {
        if($("trail").checked){
          const id=String(selectedObject[0]);
          const trail=(start,end,dash)=>{
            let prev=false;c.strokeStyle="#6adbff";c.lineWidth=2.5;c.setLineDash(dash);c.beginPath();
            for(let j=start;j<=end;j++){
              const local=s==="a"?current[j].left:current[j].right;
              const obs=local?.all.find(q=>String(q[0])===id);
              if(!obs){prev=false;continue;}
              const x=tx+obs[1]*z,y=ty+obs[2]*z;
              if(prev&&numberList[j]===numberList[j-1]+1)c.lineTo(x,y);else c.moveTo(x,y);prev=true;
            }
            c.stroke();c.setLineDash([]);
          };
          trail(Math.max(0,frameIndex-3),frameIndex,[]);trail(frameIndex,Math.min(frames.length-1,frameIndex+3),[3,3]);
        }
        contour(selectedObject,true);
      }
    }
    if(!image?.img||!data){
      const msg=!data?"此方案缺少所需帧的计算":image?.error?"定位原图缺失":"定位原图加载中";
      c.font='13px "Microsoft YaHei",sans-serif';const tw=c.measureText(msg).width+12;c.fillStyle="#10242ddf";c.fillRect(4,4,tw,23);c.fillStyle="#f2fbfa";c.fillText(msg,10,20);
    }
  }
  function requestDraw() {
    if(drawPending)return;drawPending=true;
    requestAnimationFrame(()=>{drawPending=false;$("zoom").textContent=fmt(view.zoom)+"×";sides.forEach(drawSide);});
  }
  function focusObject() {
    const o=current&&getSelection(current[frameIndex]).local?.o;if(!o)return;
    const sw=$(selected.side+"canvas").clientWidth,sh=$(selected.side+"canvas").clientHeight;
    const px=detector(o)!==null?detector(o)/unitsPerPixel:24;
    const fit=Math.min(sw/field.width,sh/field.height);
    view.zoom=Math.max(2,Math.min(16,Math.min(sw,sh)*.19/(px*fit)));
    view.x=o[1];view.y=o[2];requestDraw();
  }
  function zoomBy(factor,anchor) {
    const next=Math.max(1,Math.min(24,view.zoom*factor));
    if(anchor){view.x=anchor.x+(view.x-anchor.x)*view.zoom/next;view.y=anchor.y+(view.y-anchor.y)*view.zoom/next;}
    view.zoom=next;if(next===1)resetView();requestDraw();
  }
  function canvasEvents(s) {
    const canvas=$(s+"canvas");let drag=null;
    const point=e=>{const r=canvas.getBoundingClientRect();return {x:e.clientX-r.left,y:e.clientY-r.top};};
    canvas.addEventListener("wheel",e=>{e.preventDefault();const p=point(e),t=transform(canvas);zoomBy(e.deltaY<0?1.3:1/1.3,{x:(p.x-t.tx)/t.z,y:(p.y-t.ty)/t.z});},{passive:false});
    canvas.onpointerdown=e=>{if(e.button!==0)return;const p=point(e);drag={p,x:view.x,y:view.y,id:e.pointerId,moved:false};canvas.setPointerCapture(e.pointerId);};
    canvas.onpointermove=e=>{if(!drag||e.pointerId!==drag.id)return;const p=point(e),d=Math.hypot(p.x-drag.p.x,p.y-drag.p.y);
      if(d>4||drag.moved){drag.moved=true;const t=transform(canvas);view.x=drag.x-(p.x-drag.p.x)/t.z;view.y=drag.y-(p.y-drag.p.y)/t.z;requestDraw();}};
    canvas.onpointercancel=()=>{drag=null;};
    canvas.onpointerup=e=>{if(!drag||e.pointerId!==drag.id)return;const wasDrag=drag.moved;drag=null;
      if(wasDrag||!current||!$("outlines").checked)return;
      const p=point(e),t=transform(canvas), data=s==="a"?current[frameIndex].left:current[frameIndex].right;
      let best=null,score=Infinity;
      for(const o of data?.objects||[]) {const dx=(o[1]*t.z+t.tx)-p.x,dy=(o[2]*t.z+t.ty)-p.y,dist=Math.hypot(dx,dy),radius=Math.max(6,(detector(o)||0)/unitsPerPixel*t.z/2);
        if(dist<=radius+3 && dist/radius<score){score=dist/radius;best=o;}}
      if(best)selectTrack(s,best[0]);};
  }
  function readBasket() {
    if(previewOnly||!projectId||!storageAvailable)return;
    let raw;try{raw=localStorage.getItem(basketKey);}catch{storageAvailable=false;return;}
    const valid=new Map();
    if(raw){
      try{
        const data=JSON.parse(raw);
        if(data.kind==="guv-review-selections"&&data.version===1&&data.projectId===String(projectId)&&Array.isArray(data.selections)){
          for(const item of data.selections){
            const f=study.fields.find(z=>z.key===item?.fieldKey);
            const bounds=[item?.diameterMin,item?.diameterMax];
            if(!f || item.kind!=="guv-review-selection"||item.version!==1||item.projectId!==String(projectId)||
              item.unit!==f.spatialUnit||typeof item.clearOnly!=="boolean"||!["all","reference"].includes(item.mode)||
              !bounds.every(x=>x===null||positive(x))||bounds.every(positive)&&bounds[0]>bounds[1]||
              !f.frames.some(fr=>src(fr)===item.referenceFrame)||
              item.variantKey!=="baseline"&&!(packs[f.key]?.variants||[]).some(v=>v.key===item.variantKey)) continue;
            valid.set(f.key,{...item,clearStrictness:"standard"});
          }
        }
      }catch{/* Invalid local data can be replaced by a new explicit selection. */}
    }
    basket=valid;
  }
  function bundleData(){
    return {kind:"guv-review-selections",version:1,projectId:String(projectId),
      selections:study.fields.filter(f=>basket.has(f.key)).map(f=>basket.get(f.key))};
  }
  function saveBasket(){
    if(storageAvailable){
      try{if(basket.size)localStorage.setItem(basketKey,JSON.stringify(bundleData()));else localStorage.removeItem(basketKey);}
      catch{storageAvailable=false;}
    }
    renderBasket();
  }
  function renderBasket(){
    if(previewOnly)return;
    $("bundle").textContent="打包已选视野（"+basket.size+"）";$("bundle").disabled=$("clearBasket").disabled=!basket.size;
    const currentItem=basket.get(field.key);
    const currentLabel=currentItem?(variants.get(currentItem.variantKey)?.label||currentItem.variantKey):"尚未选用";
    $("basketNote").textContent="当前视野 · "+currentLabel+"。同一视野重新记住会替换已选项，返回该视野时右侧显示已选设置。"+
      (storageAvailable?"":" 浏览器暂时无法保存到本地，关闭页面前请下载已选视野。");
    const items=document.createDocumentFragment();
    for(const choice of bundleData().selections){
      const f=study.fields.find(f=>f.key===choice.fieldKey);
      const label=(packs[f.key]?.variants||[]).find(v=>v.key===choice.variantKey)?.label||choice.variantKey;
      const li=mk("li");li.append(mk("span",f.key+" · "+(f.label||"")+" · "+label+" · "+(choice.diameterMin||0)+" 至 "+(choice.diameterMax||"不限")+" "+choice.unit+(choice.clearOnly?" · 清晰单球（标准档）":"")+(choice.mode==="reference"?" · 对照第 "+choice.referenceFrame+" 帧":" · 逐帧")));
      const remove=mk("button","移除");remove.setAttribute("aria-label","移除 "+choice.fieldKey);remove.onclick=()=>{readBasket();basket.delete(f.key);saveBasket();};li.append(remove);items.append(li);
    }
    $("basketItems").replaceChildren(items);
  }
  function downloadJSON(object,filename) {
    const data=new Blob([JSON.stringify(object,null,2)+"\n"],{type:"application/json;charset=utf-8"});
    const url=URL.createObjectURL(data),link=document.createElement("a");link.href=url;link.download=filename;link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  function chooseSide(s,single=false) {
    if(rebuildTimer)rebuild();if(!current||previewOnly||!projectId)return;
    const config=active[s],variant=variants.get(config.key);
    const selection={kind:"guv-review-selection",version:1,projectId:String(projectId),fieldKey:field.key,variantKey:config.key,
      diameterMin:config.lo||null,diameterMax:config.hi||null,unit:field.spatialUnit||"px",clearOnly:config.clear,clearStrictness:"standard",
      mode:config.fixed?"reference":"all",referenceFrame:config.ref};
    readBasket();basket.set(field.key,selection);saveBasket();
    if(single)downloadJSON(selection,field.key+"_"+config.key+"_方案选择.json");
    $("chosen").textContent=(single?"已保存":"已记住")+sideName(s)+"「"+(variant.label||variant.key)+"」 · "+(field.label||field.key)+" · 实测等效直径 "+(config.lo||0)+" 至 "+(config.hi||"不限")+" "+(field.spatialUnit||"px")+"。";
  }
  function exportCSV() {
    if(!current)return;
    const cols=["视野","空间单位","原始帧","左方案","右方案","左入组方式","左对照原始帧","左最小等效直径","左最大等效直径","左清晰筛选","右入组方式","右对照原始帧","右最小等效直径","右最大等效直径","右清晰筛选","中心距离容差原图px","左入选","右入选","右减左","位置对应对数","仅左数","仅右数","左待定数","右待定数","配对编号变化数","位置对应 左=右","仅左编号","仅右编号","左待定编号","右待定编号","配对编号变化 左=旧右→新右(前次原始帧)"];
    const csvCell=v=>{let str=String(v??"");if(typeof v==="string"&&/^[=+@\-\t\r]/.test(str))str="'"+str;return '"'+str.replaceAll('"','""')+'"';};
    const line=arr=>arr.map(csvCell).join(",");
    const values=[line(cols)],ids=a=>a.map(x=>x[0]).join(" | ");
    const conditions=s=>[s.fixed?"对照帧固定编号":"逐帧按大小",s.fixed?s.ref:"",s.lo,s.hi,s.clear?"是":"否"];
    for(const [i,r] of current.entries()){
      const both=r.left&&r.right,nums=totals(r);
      const details=both?[r.onlyA.length,r.onlyB.length,r.ambA.length,r.ambB.length,r.changes.length,r.links.map(e=>e.a[0]+"="+e.b[0]).join(" | "),ids(r.onlyA),ids(r.onlyB),ids(r.ambA),ids(r.ambB),r.changes.map(c=>c.left+"="+c.from+"→"+c.to+"("+c.previous+")").join(" | ")]:Array(11).fill(null);
      values.push(line([field.key,field.spatialUnit,numberList[i],active.a.key,active.b.key,...conditions(active.a),...conditions(active.b),active.tol||"自动",...nums.slice(0,4),...details]));
    }
    const url=URL.createObjectURL(new Blob(["\ufeff"+values.join("\r\n")],{type:"text/csv;charset=utf-8"}));
    const link=document.createElement("a");link.href=url;link.download=field.key+"_参数与追踪逐帧对比.csv";link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
  for(const s of sides) {
    $(s+"smart").onchange=()=>{
      const group=[...variants.values()].filter(v=>smart(v)===$(s+"smart").value);
      const v=group.find(z=>profile(z)===$(s+"profile").value)||group.find(z=>z.key===pack.recommended)||group[0];
      chooseVariant(s,v.key);rebuild();
    };
    $(s+"profile").onchange=()=>{
      const group=[...variants.values()].filter(v=>smart(v)===$(s+"smart").value&&profile(v)===$(s+"profile").value);
      chooseVariant(s,(group.find(v=>v.key===pack.recommended)||group[0]).key);rebuild();
    };
    $(s+"variant").onchange=()=>{chooseVariant(s,$(s+"variant").value);rebuild();};
    for(const name of ["filter","ref"]) $(s+name).onchange=rebuild;
    $(s+"clear").onchange=()=>{$(s+"clear").dataset.preference=String($(s+"clear").checked);rebuild();};
    for(const k of ["low","high"]) {
      $(s+k).oninput=queueRebuild;
      $(s+k+"Bar").oninput=()=>{const bar=$(s+k+"Bar"),n=+bar.value;$(s+k).value=String(k==="high"&&n>=+bar.max?0:n);queueRebuild();};
    }
    $(s+"remember").onclick=()=>chooseSide(s);$(s+"choose").onclick=()=>chooseSide(s,true);canvasEvents(s);
  }
  $("bundle").onclick=()=>{if(previewOnly)return;readBasket();renderBasket();if(basket.size)downloadJSON(bundleData(),"已选视野_"+basket.size+"_套方案.json");};
  $("clearBasket").onclick=()=>{if(previewOnly)return;readBasket();if(basket.size&&window.confirm("清空此项目已记住的 "+basket.size+" 个视野方案？")){basket.clear();saveBasket();$("chosen").textContent="";}};
  window.addEventListener("storage",e=>{if(!previewOnly&&e.key===basketKey){readBasket();renderBasket();}});
  readBasket();
  $("play").onclick=()=>{if(playing)stopPlay();else startPlay();};
  $("fps").onchange=()=>{if(playing){clearTimeout(playTimer);queuePlay(++playGeneration);}};
  document.addEventListener("visibilitychange",()=>{if(document.hidden&&playing)stopPlay();});
  $("center").onclick=focusObject;
  $("changes").ontoggle=()=>{if(current)showSummary(current[frameIndex]);};
  $("prevRisk").onclick=()=>{if(current) for(let i=frameIndex-1;i>=0;i--)if(risk(current[i])){go(i);break;}};
  $("nextRisk").onclick=()=>{if(current) for(let i=frameIndex+1;i<frames.length;i++)if(risk(current[i])){go(i);break;}};
  $("field").onchange=changeField;$("frame").onchange=()=>go(sourceIndex.get(Number($("frame").value)));
  $("time").oninput=()=>go(+$("time").value);$("prev").onclick=()=>go(frameIndex-1);$("next").onclick=()=>go(frameIndex+1);
  $("resetView").onclick=()=>{resetView();requestDraw();};$("zoomIn").onclick=()=>zoomBy(1.5);$("zoomOut").onclick=()=>zoomBy(1/1.5);
  $("outlines").onchange=requestDraw;$("trail").onchange=requestDraw;$("follow").onchange=()=>go(frameIndex);$("tol").oninput=queueRebuild;
  $("diffOnly").onchange=()=>{if(current){buildTable();go(frameIndex);}};$("download").onclick=exportCSV;
  $("trackSide").onchange=()=>{selected=null;$("trackID").value="";updateIDs();go(frameIndex);};
  $("find").onclick=()=>{
    if(!current)return;
    const s=$("trackSide").value,ids=indexed(active[s].key).ids,word=$("trackID").value.trim().toLowerCase();
    const exact=ids.find(id=>id.toLowerCase()===word);
    const tail=exact?[exact]:ids.filter(id=>word&&id.toLowerCase().split("_").pop()===word);
    if(tail.length===1) selectTrack(s,tail[0]);
    else $("picked").textContent=tail.length>1?"此简称对应多个编号，请选择完整编号。":"在此方案的所有已计算帧中没有找到该编号。";
  };
  $("trackID").onkeydown=e=>{if(e.key==="Enter") $("find").click();};
  window.addEventListener("resize",requestDraw);
  const available=study.fields.filter(f=>f.frames?.length);
  const query=new URLSearchParams(location.search);
  const initial=available.find(f=>f.key===query.get("field"))||available[0];
  setSelect($("field"),available.map(f=>[f.key,(f.source?f.source+" · ":"")+(f.label||f.key)]),initial.key);
  changeField();
  const nonnegative=key=>{const raw=query.get(key);if(raw===null||raw.trim()==="")return null;const x=Number(raw);return finite(x)&&x>=0?x:null;};
  const lo=nonnegative("lo"),hi=nonnegative("hi"), ref=Number(query.get("ref"));
  if(["lo","hi","clear","mode","ref"].some(k=>query.has(k))){
    for(const s of sides){
      if(lo!==null)$(s+"low").value=String(lo);if(hi!==null)$(s+"high").value=String(hi);
      if(["1","0"].includes(query.get("clear"))){const pref=query.get("clear")==="1";$(s+"clear").dataset.preference=String(pref);$(s+"clear").checked=pref&&!$(s+"clear").disabled;}
      if(["reference","per_frame"].includes(query.get("mode")))$(s+"filter").value=query.get("mode")==="reference"?"fixed":"each";
      if(sourceIndex.has(ref))$(s+"ref").value=String(ref);
    }
    rebuild();
  }
  if(sourceIndex.has(Number(query.get("frame"))))go(sourceIndex.get(Number(query.get("frame"))));
  if(query.get("guv")){$("trackID").value=query.get("guv");$("find").click();if(selected)focusObject();}
})();
