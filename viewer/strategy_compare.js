"use strict";

// Compare a single alternative against the saved evidence. The draft and
// selection remain untouched until the user explicitly adopts the alternative.
window.GUVStrategyCompare=function(study,flow,context,stop,accept){
  const open=document.getElementById("scheme-open");
  if(!open||!flow.online)return;
  open.hidden=false;
  const keys=["detection_policy","candidate_mode","sensitivity","segmentation_strategy","area_boundary","center_method"];
  const subset=s=>Object.fromEntries(keys.filter(k=>s[k]!=null).map(k=>[k,s[k]]));
  const presets={
    balanced:{},quantity:{detection_policy:"quantity"},edge:{candidate_mode:"edge_circle"},
    multiscale:{candidate_mode:"multiscale"},free:{candidate_mode:"free_outline",segmentation_strategy:"free_outline"}
  };
  const dialog=document.createElement("dialog");
  dialog.id="scheme-dialog";dialog.setAttribute("aria-labelledby","scheme-title");
  dialog.setAttribute("translate","no");
  document.body.append(dialog);
  const el=id=>dialog.querySelector("#scheme-"+id);
  const use=(zh,en)=>window.GUVLocale?.language==="en"?en:zh;
  const trial=!!study.previewOnly;
  const optionNames={
    balanced:["圆球 · 均衡自动","Round · balanced"],quantity:["圆球 · 尽可能多","Round · more candidates"],
    edge:["圆球 · 原图边缘约束","Round · edge-constrained"],multiscale:["圆球 · 多尺度","Round · multiple scales"],
    free:["杆状或异形 · 实际轮廓","Rods or irregular · free outline"],custom:["当前手调方案","Current custom settings"]
  };
  const hint={
    balanced:["每个视野自动选择方法和灵敏度。","Choose method and sensitivity per field."],
    quantity:["放宽候选筛选，重点检查弱边缘和重复圈。","Relax candidate filtering. Check faint edges and duplicates."],
    edge:["用原图边缘约束圆形。检查环形膜和接触处。","Fit circles using original edge evidence. Inspect rings and contacts."],
    multiscale:["同时搜索不同尺寸，留意小球和内外双圈。","Search multiple sizes. Check small objects and double outlines."],
    free:["不要求圆形。检查杆状目标、相邻轮廓和粘连。","No circle constraint. Check rods, contacts and merged objects."],
    custom:["按当前设置计算。自动模式可能更换找球方法。","Use current settings. Auto may reselect the detector."]
  };
  const titles=()=>keys.map((k,i)=>[k,...[
    ["检测侧重","Detection"],["目标形状","Targets"],["灵敏度","Sensitivity"],
    ["描边","Outline"],["测量边界","Area boundary"],["圆心","Center"]
  ][i]]);
  function name(k,v){
    if(k==="sensitivity")return String(v??use("自动","Auto"));
    const select=document.getElementById(k);
    const opt=[...(select?.options||[])].find(x=>x.value===(v??""));
    return opt?.textContent||v||use("自动","Auto");
  }
  function describe(s){
    return titles().map(([k,zh,en])=>use(zh,en)+" "+name(k,s[k])).join(" · ");
  }
  let ref,settings,frames,index,img,other,serial=0,imageSerial=0,controller,x=.5,y=.5,zoom=1;
  const cache=new Map();
  let tick=null,job=null;
  async function status(token,cancel){
    try{
      const res=await fetch("review-api/window-status",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({previewId:token,cancel}),keepalive:cancel});
      return res.ok?await res.json():null;
    }catch{return null;}
  }
  function watch(token,id){
    const started=Date.now();
    let pending=false;
    el("close").textContent=use("停止并关闭 ×","Stop & close ×");
    tick=setInterval(async()=>{
      if(pending||job!==token)return;
      pending=true;
      const data=await status(token,false);
      pending=false;
      if(!data?.active||id!==serial||job!==token)return;
      const count=data.total>0?" · "+data.completed+"/"+data.total:"";
      const en=/校准/.test(data.message)?"Calibrating":/检测|找球/.test(data.message)?"Detecting":
        /追踪|关联|断轨|补找/.test(data.message)?"Tracking":/测量|定量/.test(data.message)?"Measuring":"Computing";
      el("status").textContent=use(data.message,en)+count+"　"+Math.floor((Date.now()-started)/1000)+" s";
    },950);
  }
  function stopWatching(cancel=false){
    if(job&&cancel)void status(job,true);
    clearInterval(tick);tick=null;job=null;
    el("close").textContent=use("关闭 ×","Close ×");
  }
  const variant=()=>el("choice").value==="custom"?subset(settings.strategy):presets[el("choice").value];
  const applyTo=(s,v)=>({...Object.fromEntries(Object.entries(s).filter(([k])=>!keys.includes(k))),...v});
  const key=()=>JSON.stringify(variant());
  function detection(s){
    const match=subset(s);
    // For round objects the quality preset changes the initial postfilter,
    // not the detector. Here postfilters always stay unchanged.
    if(match.candidate_mode!=="free_outline"&&match.detection_policy==="quality")delete match.detection_policy;
    return match;
  }
  const same=()=>flow.same(detection(variant()),detection(flow.def.strategy));
  const point=(o,f,side)=>{
    const fit=f.circleSize&&o[14]?.startsWith("原图")&&o[18]?.[2]>0?o[18]:null;
    const ratio=side/f.native;
    return {x:((fit?fit[0]:o[1])+.5)*ratio-.5,y:((fit?fit[1]:o[2])+.5)*ratio-.5,
      r:fit?fit[2]*ratio:Math.max(2,(o[23]||0)*ratio/(2*f.pixelScale)),
      poly:fit?null:o[21]||o[10]};
  };
  function draw(which,f,side){
    const c=el(which),fr=f?.frames.find(v=>v.sourceFrame===frames[index]);
    const ctx=c.getContext("2d");
    ctx.setTransform(1,0,0,1,0,0);ctx.fillStyle="#08171d";ctx.fillRect(0,0,c.width,c.height);
    const label=el(which+"-count"),method=el(which+"-method");
    if(!fr){
      label.textContent="—";
      method.textContent=use("点击「计算对比」查看结果","Click Compare to load results");
      return;
    }
    const measured=fr.objects.filter(o=>GUVReliable.diameter(o,f.circleSize)!=null).length;
    label.textContent=use("检出 ","Found ")+fr.objects.length+use("　直径可测 ","   Measurable ")+measured;
    const pick=f.frameMethods?.[f.frames.indexOf(fr)]||{};
    const policy={balanced:use("均衡","Balanced"),quality:f.candidateMode==="free_outline"?use("优先清晰","High confidence"):use("均衡初检","Balanced detection"),quantity:use("尽可能多","More candidates")};
    const sensitivity=f.calibratedSensitivity??f.smartTuning?.selected?.sensitivity;
    const boundary=f.areaBoundary==="follow"?"":name("area_boundary",f.areaBoundary);
    method.textContent=[policy[f.detectionPolicy]||policy.balanced,name("candidate_mode",pick.candidate||f.candidateMode),
      Number.isFinite(sensitivity)?use("灵敏度 ","Sensitivity ")+sensitivity.toFixed(2):"",
      name("segmentation_strategy",pick.outline||f.outlineMethod),boundary].filter(Boolean).join(" · ");
    if(!img)return;
    const sx=(.5-x*zoom)*c.width,sy=(.5-y*zoom)*c.height;
    ctx.setTransform(zoom,0,0,zoom,sx,sy);
    // Saved previews may be square with unused padding on the right or
    // bottom. Draw at native preview scale and clip, never stretch the image.
    ctx.drawImage(img,0,0);
    if(!el("edges").checked)return;
    const factor=study.preview/side;
    ctx.scale(factor,factor);
    const weight=Math.max(1,c.width/Math.max(240,c.clientWidth))/(zoom*factor);
    ctx.lineWidth=weight*1.12;
    for(const o of fr.objects){
      const p=point(o,f,side),a=p.poly,ok=GUVReliable.diameter(o,f.circleSize)!=null;
      ctx.strokeStyle=ok?"#56efb0":"#ffb751";
      ctx.setLineDash(ok?[]:[3.2*weight,2.5*weight]);ctx.beginPath();
      if(a?.length>=6){
        ctx.moveTo(a[0],a[1]);for(let i=2;i+1<a.length;i+=2)ctx.lineTo(a[i],a[i+1]);
        ctx.closePath();
      }else ctx.arc(p.x,p.y,p.r,0,2*Math.PI);
      ctx.stroke();
    }
  }
  function redraw(){
    draw("a",ref,study.preview);draw("b",other?.field,other?.side);
  }
  function center(){
    const edge=.5/zoom;
    x=Math.min(1-edge,Math.max(edge,x));y=Math.min(1-edge,Math.max(edge,y));
    el("zoom").value=String(zoom);redraw();
  }
  function view(i){
    index=i;
    el("prev").disabled=i===0;el("next").disabled=i===frames.length-1;
    el("frame").selectedIndex=i;
    const n=ref.frames.findIndex(v=>v.sourceFrame===frames[index]);
    const id=++imageSerial;
    img=null;redraw();
    const pic=new Image();
    el("image-note").textContent=use("读取定位图…","Loading image…");
    pic.onload=()=>{
      if(id!==imageSerial)return;
      const padded=pic.naturalWidth===study.preview&&pic.naturalHeight===study.preview;
      if(!padded&&((pic.naturalWidth&&Math.abs(pic.naturalWidth-el("a").width)>1)||
         (pic.naturalHeight&&Math.abs(pic.naturalHeight-el("a").height)>1))){
        el("image-note").textContent=use("底图尺寸不匹配，无法叠图。","Image dimensions differ. Cannot overlay.");
        return;
      }
      img=pic;el("image-note").textContent="";redraw();ready();
    };
    pic.onerror=()=>{if(id===imageSerial)el("image-note").textContent=use("缺少这帧的定位图，请切换帧。","Image missing. Select a different frame.");};
    ready();
    pic.src="frames/"+encodeURIComponent(ref.key)+"/"+String(n+1).padStart(2,"0")+"_c"+ref.locator+".webp";
  }
  function ready(){
    const selected=flow.same(variant(),subset(settings.strategy));
    el("apply").disabled=!other||!img||!!controller||same()||selected;
    el("apply").textContent=selected?use("已是当前设置","Already selected"):use("采用右图方案","Use alternative");
    el("run").disabled=!!controller||same()||!!other;
    el("choice").disabled=!!controller;
  }
  function summary(){
    if(!other)return;
    const count=f=>f.frames.filter(fr=>frames.includes(fr.sourceFrame)).reduce((a,fr)=>{
      a[0]+=fr.objects.length;a[1]+=fr.objects.filter(o=>GUVReliable.diameter(o,f.circleSize)!=null).length;return a;
    },[0,0]);
    const [na,da]=count(ref),[nb,db]=count(other.field);
    const signed=n=>n>0?"+"+n:String(n);
    el("status").textContent=use(frames.length+" 帧合计　右图比左图　检出 "+signed(nb-na)+" 条，直径可测 "+signed(db-da)+" 条。同一球按帧计数。",
       frames.length+" frames. Right minus left, detections "+signed(nb-na)+", measurable "+signed(db-da)+". Counts are per observation, not unique objects.")+
      (flow.same(variant(),subset(settings.strategy))?use(" 已是当前设置。"," Already selected."):"");
  }
  function change(){
    other=cache.get(key());
    el("hint").textContent=use(...hint[el("choice").value]);
    el("params").textContent=describe(variant());
    const delta=titles().filter(([k])=>!flow.same(variant()[k],settings.strategy[k]));
    el("delta").textContent=delta.length?use("采用时更改　","Adoption changes   ")+delta.map(([k,zh,en])=>use(zh,en)+"  "+name(k,settings.strategy[k])+" → "+name(k,variant()[k])).join("　"):use("与当前设置相同","Matches your current settings");
    el("status").textContent=same()?use("这与已保存方案相同，请切换方案。","Same as the saved settings. Choose another."):
      use("只计算右侧方案。候选数量多不代表识别更准。","Only the right side is recomputed. More objects do not imply higher accuracy.");
    summary();ready();redraw();
  }
  async function run(){
    if(same()||controller)return;
    const id=++serial;
    controller=new AbortController();ready();
    job=window.crypto.randomUUID();
    watch(job,id);
    el("status").textContent=use("正在校准并计算这 "+frames.length+" 帧。可先查看左图。","Calibrating and computing "+frames.length+" frames. You can inspect the left side.");
    try{
      const s=flow.def,source=applyTo(s.strategy,variant());
      const body={compare:true,previewId:job,field:ref.key,frame:frames[index],start:ref.trackingStartFrame??null,
        strategy:source,trackingFit:s.trackingFit,relink:s.relink,regionWidths:s.regionWidths,
        workers:Math.min(frames.length,Math.max(1,Math.floor(context().workers)||1))};
      const response=await fetch("review-api/window-preview",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify(body),signal:controller.signal});
      const result=await response.json();
      if(serial!==id)return;
      if(!response.ok)throw Error(result.message||use("计算未完成","Comparison failed"));
      const f=result.field;
      if(!result.compare||!(result.side>0)||!f||!["key","locator","native","width","height","pixelScale"].every(k=>ref[k]===f[k])||
         f.frames?.length!==frames.length||!frames.every((n,j)=>f.frames[j]?.sourceFrame===n))
        throw Error(use("通道、尺寸、标定或帧号不同，已停止叠图。","Channel, size, calibration or frames differ. Overlay stopped."));
      other=result;
      cache.set(key(),other);if(cache.size>2)cache.delete(cache.keys().next().value);
      redraw();summary();
    }catch(e){
      if(id!==serial||e.name==="AbortError")return;
      other=null;
      el("status").textContent=use("未能计算。","Could not compare. ")+e.message;
    }finally{
      if(id===serial){stopWatching();controller=null;ready();}
    }
  }
  function close(){
    ++serial;++imageSerial;stopWatching(true);controller?.abort();controller=null;img=other=null;cache.clear();
    dialog.close();
  }
  window.addEventListener("pagehide",()=>{if(job)close();});
  function adopt(){
    const latest=context();
    if(latest.locked||ref!==latest.field||!flow.same(latest.settings.strategy,settings.strategy)){
      el("status").textContent=use("页面设置已改变，请关闭后重新比较。","Settings changed. Close and compare again.");return;
    }
    if(el("apply").disabled)return;
    const updated=applyTo(latest.settings.strategy,variant());
    close();accept(updated);
  }
  function wire(c){
    c.width=Math.round(study.preview*ref.width/ref.native);
    c.height=Math.round(study.preview*ref.height/ref.native);
    let drag=null;
    c.onpointerdown=e=>{if(!other&&c===el("b"))return;
      drag={x,y,px:e.clientX,py:e.clientY};c.setPointerCapture(e.pointerId);};
    c.onpointermove=e=>{
      if(!drag||zoom<=1)return;
      x=drag.x-(e.clientX-drag.px)/(zoom*c.clientWidth);y=drag.y-(e.clientY-drag.py)/(zoom*c.clientHeight);center();
    };
    c.onpointercancel=()=>{drag=null;};
    c.onpointerup=e=>{
      if(!drag)return;
      if(Math.hypot(drag.px-e.clientX,drag.py-e.clientY)<4){
        const r=c.getBoundingClientRect();
        x+=((e.clientX-r.left)/r.width-.5)/zoom;y+=((e.clientY-r.top)/r.height-.5)/zoom;
        zoom=Math.max(2,zoom);center();
      }
      drag=null;
    };
  }
  open.onclick=()=>{
    const ctx=context();
    if(!ctx.field||!ctx.frame||ctx.locked||flow.read()?.incomplete||flow.read()?.next){
      open.title=use("请先完成参数输入或等待当前任务结束。","Complete your settings or wait for the current job.");
      open.after(Object.assign(document.createElement("span"),{className:"scheme-alert",textContent:open.title}));
      const note=open.nextElementSibling;setTimeout(()=>note.remove(),4500);
      return;
    }
    stop();ref=ctx.field;settings=ctx.settings;
    x=y=.5;zoom=1;
    let times=ref.frames.map(fr=>fr.sourceFrame);
    const start=ref.trackingStartFrame!=null?times.indexOf(ref.trackingStartFrame):0;
    const cur=Math.max(start,times.indexOf(ctx.frame.sourceFrame));
    const first=trial&&times.length<=10?start:Math.max(start,Math.min(cur-1,times.length-3));
    frames=times.slice(first,trial&&times.length<=10?undefined:first+3);
    dialog.innerHTML=markup();
    wire(el("a"));wire(el("b"));
    el("field").textContent=(ref.label||ref.key)+"　"+(ref.channels?.find(c=>String(c.id)===String(ref.locator))?.name||"C"+ref.locator);
    const custom=!flow.same(detection(settings.strategy),detection(flow.def.strategy));
    for(const [k,pair] of Object.entries(optionNames)){
      if(k==="custom"&&!custom)continue;
      if(k!=="custom"&&flow.same(detection(presets[k]),detection(flow.def.strategy)))continue;
      el("choice").add(new Option(use(...pair),k));
    }
    for(const t of frames)el("frame").add(new Option(use("原始第 "+t+" 帧","Frame "+t),String(t)));
    el("choice").value=custom?"custom":
      flow.def.strategy.detection_policy==="quantity"?"balanced":"quantity";
    el("a-params").textContent=describe(flow.def.strategy);
    el("prev").onclick=()=>view(index-1);el("next").onclick=()=>view(index+1);
    el("frame").onchange=()=>view(el("frame").selectedIndex);
    el("zoom").onchange=()=>{zoom=+el("zoom").value;center();};
    el("edges").onchange=redraw;el("choice").onchange=change;
    el("run").onclick=run;el("close").onclick=close;el("apply").onclick=adopt;
    dialog.oncancel=e=>{e.preventDefault();close();};
    dialog.onkeydown=e=>{
      if(["SELECT","INPUT"].includes(e.target.tagName))return;
      if(e.key==="ArrowLeft")el("prev").click();else if(e.key==="ArrowRight")el("next").click();
    };
    dialog.showModal();
    view(cur-first);change();
  };
  function markup(){
    const panel=(side,label)=>'<section class="scheme-pane"><div class="scheme-heading"><strong>'+label+'</strong><b id="scheme-'+side+'-count"></b></div><div class="scheme-screen"><canvas id="scheme-'+side+'" aria-label="'+label+'"></canvas></div><div class="scheme-caption" id="scheme-'+side+'-method"></div></section>';
    return '<div class="scheme-top"><h2 id="scheme-title">'+use("对比找球方案","Compare detection")+'</h2><span id="scheme-field"></span><button id="scheme-close" type="button">'+use("关闭 ×","Close ×")+'</button></div>'+
      '<div class="scheme-row"><label>'+use("右图方案","Alternative")+' <select id="scheme-choice"></select></label><button id="scheme-run" type="button">'+use("计算对比","Compare")+'</button><span id="scheme-hint"></span></div>'+
      '<div class="scheme-row"><button id="scheme-prev" type="button">'+use("上一帧","Previous")+'</button><select id="scheme-frame" aria-label="'+use("原始帧","Source frame")+'"></select><button id="scheme-next" type="button">'+use("下一帧","Next")+'</button><select id="scheme-zoom" aria-label="'+use("同步缩放","Linked zoom")+'"><option value="1">'+use("全图","Fit")+'</option><option value="2">2×</option><option value="4">4×</option><option value="8">8×</option></select><label><input type="checkbox" checked id="scheme-edges"> '+use("显示轮廓","Outlines")+'</label><span>'+use("点击放大，拖动同步查看","Click to zoom. Drag either image to pan.")+'</span><span id="scheme-image-note"></span></div>'+
      '<div class="scheme-pair">'+panel("a",use("已保存","Saved"))+panel("b",use("备选","Alternative"))+'</div>'+
      '<div class="scheme-row scheme-legend"><span>'+use("绿实线　可测直径","Solid green · measurable")+'</span><span>'+use("橙虚线　仅定位","Dashed orange · location only")+'</span><span>'+use("筛选前的全部检出记录。短片段与全段追踪结果可能不同。","All detections before filtering. Short windows may track differently.")+'</span></div>'+
      '<div id="scheme-status" role="status"></div><details><summary>'+use("比较设置和适用范围","Settings and scope")+'</summary>'+
      '<p>'+use("左图　","Left   ")+'<span id="scheme-a-params"></span></p><p>'+use("右图　","Right   ")+'<span id="scheme-params"></span></p><p>'+use("两侧使用已保存的定位通道和追踪条件。左图保留已有修订，右图只重算当前视野的短片段。更换方案会影响全部视野的找球和测量，可能重新编号。","Both use the saved locator and tracking settings. The left retains edits. The right recomputes only this short window. Applying a new method may change identities across all fields.")+'</p></details>'+
      '<div class="scheme-actions"><div><div id="scheme-delta"></div><small>'+use("只更新页面设置，保留追踪和筛选条件。","Updates settings only. Tracking and filters stay unchanged.")+'</small></div><button id="scheme-apply" type="button">'+use("采用右图方案","Use alternative")+'</button></div>';
  }
};
