"use strict";

// Common controls for both trial and full review. No saved project is modified here.
window.GUVWorkspace=(()=>{
  const el=id=>document.getElementById(id);
  function parameter(params,key,stored,min,max,defaultValue){
    const valid=v=>Number.isInteger(v)&&v>=min&&v<=max;
    const requested=Number(params.get(key));
    return valid(requested)?requested:valid(stored)?stored:defaultValue;
  }
  function geometryDelta(after,before,hasRegions,channel,geometry){
    const changes=(a,b)=>Number.isFinite(a)&&Number.isFinite(b)?a-b:null;
    const a=geometry(after),b=geometry(before);
    const reading=(values,i)=>GUVSignalColumns.regionValid(values,i)?values[i]:null;
    const regions=hasRegions?[10,0,5].map(i=>changes(reading(after[25]?.[channel],i),reading(before[25]?.[channel],i))):[];
    return [...regions,...a.map((v,i)=>changes(v,b[i]))];
  }
  // Hit test against the measured shape, including non-circular and nested outlines.
  // Fall back to a small target near the centroid for tiny or estimated objects.
  function contains(poly,x,y){
    let inside=false;
    for(let i=0,j=poly.length-2;i<poly.length;j=i,i+=2){
      const a=poly[i],b=poly[i+1],c=poly[j],d=poly[j+1];
      if((b>y)!==(d>y)&&x<(c-a)*(y-b)/(d-b)+a)inside=!inside;
    }
    return inside;
  }
  function hit(objects,x,y,geometry,tolerance=5){
    let best=null,score=Infinity;
    for(const obj of objects){
      const g=geometry(obj),dx=x-g.x,dy=y-g.y,d=Math.hypot(dx,dy);
      const poly=g.poly?.length>=6?g.poly:null;
      const exact=poly?contains(poly,x,y):d<=g.r;
      if(!exact&&d>tolerance)continue;
      const rank=exact?d/(d+1):1+d;
      if(rank<score){best=obj;score=rank;}
    }
    return best;
  }
  function menus(){
    const group=[...document.querySelectorAll("details.action-menu")];
    for(const menu of group){
      menu.addEventListener("toggle",()=>{
        if(!menu.open)return;
        for(const other of group)if(other!==menu)other.open=false;
      });
    }
    document.addEventListener("click",e=>{
      for(const menu of group)if(menu.open&&(!menu.contains(e.target)||e.target.closest("button,a")))menu.open=false;
    });
    document.addEventListener("keydown",e=>{
      if(e.key!=="Escape")return;
      for(const menu of group)if(menu.open){menu.open=false;menu.querySelector("summary").focus();}
    });
  }
  // The numeric boxes are authoritative and accept exact physical dimensions.
  // Frame scrubbing must not rescan the acquisition to infer slider bounds.
  function diameterBars(ids,barIds){
    const inputs=ids.map(el),bars=barIds.map(el),maxima=new WeakMap();
    let field,queued=0,dirty=null;
    function flush(){
      if(queued)cancelAnimationFrame(queued);
      queued=0;
      const input=dirty;dirty=null;
      if(input)input.dispatchEvent(new Event("input",{bubbles:true}));
    }
    for(const [i,b] of bars.entries()){
      b.oninput=()=>{
        inputs[i].value=b.value;
        dirty=inputs[i];
        if(!queued)queued=requestAnimationFrame(flush);
      };
      b.onchange=flush;
    }
    function sync(next){
      if(!next)return;
      if(next!==field){
        field=next;
        if(queued)cancelAnimationFrame(queued);
        dirty=null;queued=0;
      }
      if(!maxima.has(next)){
        let max=1;
        for(const fr of next.frames)for(const o of fr.objects)max=Math.max(max,GUVReliable.diameter(o,next.circleSize)??0);
        maxima.set(next,Math.ceil(max));
      }
      const max=Math.max(maxima.get(next),...inputs.map(i=>i.valueAsNumber||0));
      for(const [i,b] of bars.entries()){
        const input=inputs[i],n=input.valueAsNumber||0;
        b.disabled=input.disabled;
        b.max=max;
        b.step=field.spatialUnit==="px"?"0.5":"0.1";
        if(b.valueAsNumber!==n)b.value=n;
        b.setAttribute("aria-valuetext",n?n+" "+field.spatialUnit:"不限");
      }
    }
    return {sync,flush,lock(v){for(const b of bars)b.disabled=v;}};
  }
  // Preview only the latest request. Older applications lack this endpoint,
  // so always retain the synchronously computed description as a fallback.
  function actionLabel(kind){
    return {extend:"运行全段并复核",detect:"重新找球并复核",segment:"重新分割并复核",measure:"重测尺寸与荧光",
      rebuild:"重新建号并复核",track:"重新追踪并复核",filter:"仅更新筛选",regions:"更新膜区与内部荧光",
      split:"更新疑似分裂并复核",reuse:"沿用实测并保存设置"}[kind]||"保存新版本并复核";
  }
  function planner(container,delay=360){
    let timer,controller,signature="",generation=0,explanation="";
    function reset(){
      clearTimeout(timer);controller?.abort();controller=null;generation++;
    }
    function update(payload,fallback="",button=null,kind=""){
      const key=payload?JSON.stringify(payload):"";
      container.hidden=!fallback&&!payload;
      if(key===signature&&explanation===fallback){
        if(button)button.textContent=actionLabel(container.dataset.action||kind);
        return;
      }
      if(button)button.textContent=actionLabel(kind);
      delete container.dataset.action;
      reset();signature=key;explanation=fallback;
      container.textContent=fallback;
      delete container.dataset.kind;
      delete container.dataset.tip;
      container.removeAttribute("tabindex");
      if(!payload)return;
      const token=generation;
      timer=setTimeout(async()=>{
        controller=new AbortController();
        try{
          const res=await fetch("review-api/plan",{method:"POST",headers:{"Content-Type":"application/json"},body:key,signal:controller.signal});
          if(!res.ok||token!==generation)return;
          const info=await res.json();
          if(token!==generation||typeof info.label!=="string")return;
          const reused=Number.isInteger(info.reusableFields)&&info.totalFields>1?
            "可沿用 "+info.reusableFields+" / "+info.totalFields+" 个视野":"";
          const action=info.kind==="filter"&&kind!=="filter"?"reuse":
            info.kind==="track"&&kind==="rebuild"?"rebuild":info.kind==="detect"&&kind==="segment"?"segment":info.kind;
          container.dataset.action=action;
          if(button)button.textContent=actionLabel(action);
          const actionNote=action==="segment"?"核对找球校准，重新分割、追踪并测量。":info.reason;
          container.textContent=[action==="segment"?"更新分割":info.label,actionNote,reused].filter(Boolean).join(" · ");
          container.dataset.kind=info.kind;
          const edits=Array.isArray(info.changed)?info.changed.join("、"):"";
          container.dataset.tip=edits?"修改项 · "+edits:fallback;
          container.tabIndex=0;
        }catch{/* Compatibility with an older review service. */}
      },delay);
    }
    return {update,dispose(){reset();signature="";explanation="";}};
  }
  function progress(){
    const box=el("review-progress"),bar=el("review-progress-value"),cancel=el("review-cancel"),note=el("review-cancel-status");
    if(!box)return {update(){},finish(){}};
    let job,ending=false,abort;
    box.hidden=false;cancel.hidden=true;note.textContent="";
    bar.removeAttribute("value");
    cancel.onclick=async()=>{
      if(!Number.isSafeInteger(job)||ending)return;
      ending=true;cancel.disabled=true;note.textContent="正在请求取消…";
      abort=new AbortController();
      try{
        const result=await fetch("review-api/cancel",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify({job}),signal:abort.signal});
        if(!result.ok)throw Error();
        note.textContent="等待当前步骤停止…";
      }catch(e){
        if(e.name==="AbortError")return;
        note.textContent="取消请求未确认，请重试。";ending=false;cancel.disabled=false;
      }
    };
    return {
      update(value,counted){
        job=value.job;
        cancel.hidden=!Number.isSafeInteger(job);cancel.disabled=ending;
        if(counted&&Number.isFinite(value.completed)){
          bar.max=value.total;bar.value=value.completed;
        }else bar.removeAttribute("value");
      },
      finish(){abort?.abort();box.hidden=true;cancel.onclick=null;}
    };
  }
  function failure(err){
    const text=String(err?.message||"本帧预览失败。");
    if(/Failed to fetch|NetworkError|Load failed/i.test(text))return "无法连接桌面程序，请从 GUV Studio 重新打开项目。";
    if(/FileNotFound|No such file|系统找不到|缺少原图|原图.*不存在|丢失原图|找不到原图/i.test(text))
      return "未找到完整原图。请恢复原图路径，或在保存原图的电脑上重新打开项目。";
    if(/校准失败/.test(text))return text+" 请检查定位通道和关键帧。";
    return text;
  }
  return {parameter,geometryDelta,hit,menus,diameterBars,planner,actionLabel,progress,failure};
})();
