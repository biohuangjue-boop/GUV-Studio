"use strict";

// Raw-window work is independent of roster updates, frame playback and report publication.
window.GUVWindowPreview=function(study,flow,context){
  const el=id=>document.getElementById(id),panel=el("raw-window"),canvas=el("window-canvas");
  const note=el("window-status"),detail=el("window-measure"),channel=el("window-channel");
  let key="",version=0,abort,shown=null,selection=null,selected=-1,lastSettings,anchor=null;
  const cache=new Map(),retry=el("window-retry");
  // Applying filters and scrubbing frames must never enqueue pixel work.
  // A single explicit request previews just this method in a short window.
  const run=el("window-run");
  retry.onclick=()=>{cache.delete(key);key="";update(true);};
  run.onclick=()=>update(true);
  const overlay=el("window-saved");
  overlay.onchange=draw;
  function reset(){
    ++version;abort?.abort();abort=null;shown=null;selection=null;selected=-1;run.hidden=true;
    retry.hidden=canvas.hidden=channel.parentElement.hidden=true;detail.textContent="";el("window-count").textContent="";
  }
  function geometry(o,field,side){
    const ratio=side/field.native,point=n=>(n+.5)*ratio-.5;
    const fitted=field.circleSize&&o[14]?.startsWith("原图")&&o[18];
    const poly=(!fitted&&o[19]!=null&&(o[21]||o[10]))||null;
    return {x:point(fitted?o[18][0]:o[1]),y:point(fitted?o[18][1]:o[2]),
      r:fitted?ratio*o[18][2]:Math.max(2,ratio*(o[23]||0)/(2*field.pixelScale)),poly,
      diameter:GUVReliable.diameter(o,field.circleSize),area:GUVReliable.area(o,field.circleSize)};
  }
  const num=v=>Number.isFinite(v)?v.toLocaleString("zh-CN",{maximumFractionDigits:2}):"—";
  function draw(){
    if(!shown||!selection)return;
    const {field,frame,side,image}=shown,c=canvas.getContext("2d"),unit=field.spatialUnit;
    c.clearRect(0,0,canvas.width,canvas.height);c.drawImage(image,0,0);
    for(const [i,o] of frame.objects.entries()){
      const g=geometry(o,field,side);c.beginPath();
      if(g.poly?.length>=6){c.moveTo(g.poly[0],g.poly[1]);for(let j=2;j<g.poly.length;j+=2)c.lineTo(g.poly[j],g.poly[j+1]);c.closePath();}
      else c.arc(g.x,g.y,g.r,0,Math.PI*2);
      c.strokeStyle=i===selected?"#ffe45c":selection.keep.has(o)?"#35edab":"#ff887e";c.lineWidth=i===selected?3:1.5;c.stroke();
    }
    // The saved polygons are already in the original preview coordinate system.
    // Draw them on this same field and frame without reprocessing or joining IDs.
    if(overlay.checked&&!el("window-saved-label").hidden){
      c.save();c.strokeStyle="#da83ff";c.lineWidth=2.5;c.setLineDash([7,5]);
      for(const o of shown.saved){
        const g=geometry(o,context().field,side),poly=g.poly;
        c.beginPath();
        if(poly?.length>=6){
          const k=side/study.preview;
          c.moveTo(poly[0]*k,poly[1]*k);
          for(let i=2;i<poly.length;i+=2)c.lineTo(poly[i]*k,poly[i+1]*k);
          c.closePath();
        }else c.arc(g.x,g.y,g.r,0,Math.PI*2);
        c.stroke();
      }
      c.restore();
    }
    const o=frame.objects[selected];
    if(!o){detail.textContent=frame.objects.length?"此位置未找到匹配轮廓，可点击其他候选查看读数。":"本帧没有候选，请检查定位通道或检测参数。";return;}
    const ratio=side/field.native,px=n=>(n+.5)*ratio-.5;
    c.strokeStyle="#79cfff";c.lineWidth=1.5;
    c.beginPath();c.arc(px(o[1]),px(o[2]),Math.max(0,o[3]||0)*ratio/field.pixelScale,0,Math.PI*2);c.stroke();
    const g=geometry(o,field,side),m=o[13]?.[channel.value],r=o[25]?.[channel.value];
    detail.textContent="窗口 "+o[0].split("_").at(-1)+" · 实测等效直径 "+num(g.diameter)+" "+unit+" · 面积 "+num(g.area)+" "+unit+"² · "+
      [["core",m?.[0]],["whole",r?.[10]],["mem",r?.[0]],["inner",r?.[5]]]
        .map(([key,value])=>GUVSignalColumns.name(key,"mean",field)+" "+num(value)).join(" · ")+" "+field.signalUnit;
  }
  canvas.onclick=e=>{
    if(!shown)return;
    const rect=canvas.getBoundingClientRect(),x=(e.clientX-rect.left)*canvas.width/rect.width,y=(e.clientY-rect.top)*canvas.height/rect.height;
    const {field,frame,side}=shown;
    selected=frame.objects.indexOf(GUVWorkspace.hit(frame.objects,x,y,o=>geometry(o,field,side)));
    anchor={key:field.key,t:frame.sourceFrame,x,y};
    draw();
  };
  channel.onchange=draw;
  function screen(s){
    if(!shown)return;
    const {field,frame}=shown,t=s.cohort.mode==="all"?null:(s.cohort.frames[field.key]??context().field.frames[0].sourceFrame);
    const missing=s.cohort.mode!=="since"&&t!==null&&!field.frames.some(fr=>fr.sourceFrame===t);
    selection=GUVStability.select(field,shown.ids,s.ranges[field.spatialUnit]||[0,0],s.clearOnly,s.clearStrictness,s.stability,
      missing?null:t,s.topN,[],[],missing?false:s.cohort.mode,[],s.quality);
    const n=frame.objects.filter(o=>selection.keep.has(o)).length;
    el("window-count").textContent="当前帧检出 "+frame.objects.length+" 颗 · 窗口内通过筛选 "+n+" 颗"+(missing?" · 入组帧在窗口外，固定名单见全段复核":"");
    if(selection.sizes[field.frames.indexOf(frame)].outside)el("window-count").textContent="早于统计起点，本帧不参与统计。";
    draw();
  }
  async function display(value,serial){
    const img=new Image();img.src="data:image/webp;base64,"+value.image;await img.decode();
    if(serial!==version)return;
    const field=value.field,frame=field.frames.find(fr=>fr.sourceFrame===value.frame);
    shown={field,frame,side:value.side,image:img,ids:GUVReliable.idsFrom(field)};
    canvas.width=Math.round(value.side*field.width/field.native);canvas.height=Math.round(value.side*field.height/field.native);
    const previous=channel.value;
    channel.replaceChildren(...field.channels.map(ch=>new Option(ch.name,ch.id)));
    channel.value=field.channels.some(ch=>String(ch.id)===previous)?previous:String(field.primary);
    canvas.hidden=channel.parentElement.hidden=false;selected=-1;
    const ctx=context();
    shown.saved=ctx.field.key===field.key&&ctx.frame.sourceFrame===frame.sourceFrame&&
      ctx.field.native===field.native&&study.preview>0?ctx.frame.objects.filter(o=>
        GUVReliable.diameter(o,ctx.field.circleSize)!=null&&
        (ctx.field.circleSize?o[18]?.[2]>0:(o[21]||o[10])?.length>=6)):[];
    el("window-saved-label").hidden=!shown.saved.length;
    const target=anchor?.key===field.key&&anchor.t===frame.sourceFrame?anchor:ctx.original?
      {x:(ctx.original[1]+.5)*value.side/field.native-.5,y:(ctx.original[2]+.5)*value.side/field.native-.5}:null;
    if(target)selected=frame.objects.indexOf(GUVWorkspace.hit(frame.objects,target.x,target.y,o=>geometry(o,field,value.side)));
    else if(frame.objects.length)selected=0;
    note.textContent="新设置预览 · 第 "+value.frame+" 帧　（局部计算 "+field.frames[0].sourceFrame+"–"+field.frames.at(-1).sourceFrame+" 帧，编号与排名仅用于本窗口）";
    screen(lastSettings);
  }
  async function obtain(body,sig,serial){
    const controller=new AbortController();abort=controller;
    try{
      let value=cache.get(sig);
      if(!value){
        const res=await fetch("review-api/window-preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),signal:controller.signal});
        value=await res.json();if(!res.ok)throw Error(value.message||"原图预览未完成");
        if(serial!==version)return;
        if(!value.image)throw Error("这帧缺少定位通道图像");
        cache.set(sig,value);if(cache.size>2)cache.delete(cache.keys().next().value);
      }
      await display(value,serial);
    }catch(e){
      if(serial!==version||e.name==="AbortError")return;
      retry.hidden=false;
      note.textContent=GUVWorkspace.failure(e)+" 下方保留原项目的实测。";
    }
  }
  function update(requested=false){
    const {field,frame,locked}=context(),p=flow.read(),s=flow.previewSettings();
    const changed=k=>!flow.same(s[k],flow.def[k]);
    const pick=flow.selection(field);
    // Drift and 1→2 checks need temporal context beyond a local raw crop.
    const methods=options=>Object.fromEntries(Object.entries(options).filter(([k])=>!["drift_tracking","split_detection"].includes(k)));
    const raw=!flow.same(methods(s.strategy),methods(flow.def.strategy))||flow.rebuildScope(s.cohort)||
      (changed("trackingFit")&&(pick.missingProfile||pick.identityPreview))||
      (changed("relink")&&(GUVStability.ringChange(field,s.relink)||pick.replay.pending||pick.replay.changed||
        (field.candidateMode!=="free_outline"&&Boolean(field.bracketRecovery?.enabled)!==(GUVStability.strengthNumber(s.relink)>=10))));
    if(!raw||p?.incomplete||p?.next||locked){
      if(key){reset();key="";}panel.hidden=true;return;
    }
    panel.hidden=false;lastSettings=s;
    const start=s.cohort.mode==="forward"?(s.cohort.frames[field.key]??field.frames[0].sourceFrame):null;
    const body={field:field.key,frame:frame.sourceFrame,start,strategy:methods(s.strategy),trackingFit:s.trackingFit,relink:s.relink,
      regionWidths:context().regionBase||s.regionWidths,...(s.regionPolicy?.adaptive?{adaptive:true}:{}),
      workers:Math.min(3,Math.max(1,el("expert-workers").valueAsNumber||1))};
    const sig=JSON.stringify(body);
    if(sig===key&&!requested){if(shown){
      const screenKey=JSON.stringify([s.cohort,s.ranges,s.clearOnly,s.clearStrictness,s.stability,s.topN,s.quality]);
      if(screenKey!==shown.screenKey){screen(s);shown.screenKey=screenKey;}
    }return;}
    key=sig;reset();const serial=version;
    if(!flow.online){note.textContent="从 GUV Studio 打开项目并连接原图，即可按新参数测量当前帧。";return;}
    if(start!==null&&body.frame<start){note.textContent="当前帧早于起始帧。请选择第 "+start+" 帧或之后的帧。";return;}
    if(!requested&&!cache.has(sig)){
      run.hidden=false;
      note.textContent="第 "+body.frame+" 帧 · 只计算当前方案的局部结果，最多 3 帧。可叠加对照本版轮廓。";
      return;
    }
    note.textContent="正在按新参数计算本视野的局部预览…";
    obtain(body,sig,serial);
  }
  return {update};
};
