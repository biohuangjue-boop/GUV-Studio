"use strict";

window.GUVRegionPreview=function(panel,{context,online,onApply,onSuggest}){
  const saved=window.GUV_STUDY?.simpleAnalysis?.regionCalibration;
  if(saved?.ok&&Array.isArray(saved.widths)){
    const applied=document.createElement("div");applied.className="mp-applied";
    applied.textContent="此版本分界依据 · "+saved.field+" 第 "+saved.frame+" 帧 · "+saved.channelName+" · "+
      (saved.scope==="frame"?"多球 "+saved.accepted+"/"+saved.examined:saved.scope==="reference"?"参考球 "+saved.representative:saved.id)+
      " · 内 / 外 / 间隔 "+saved.widths.join(" / ")+" px"+(saved.clamped||saved.clampedCount?" · 含近似截断":"");
    panel.append(applied);
  }
  const syncProfile=typeof onSuggest==="function"?membraneProfile(panel,context,online,onSuggest):()=>{};
  const output=document.createElement("section");
  output.className="region-sample";
  output.innerHTML='<div class="region-caption" aria-live="polite"></div>'+
    '<div class="region-values" hidden><span>膜区平均荧光 <b></b></span><span>内部平均荧光 <b></b></span></div>'+
    '<div class="mp-actual"></div><p class="region-note"></p><button type="button" class="primary region-apply" hidden></button>';
  panel.append(output);
  const caption=output.querySelector(".region-caption"),values=output.querySelector(".region-values");
  const note=output.querySelector(".region-note"),apply=output.querySelector("button");
  const numbers=values.querySelectorAll("b");
  const actual=output.querySelector(".mp-actual");
  const retry=document.createElement("button");
  retry.type="button";retry.className="soft";retry.textContent="重试本帧";retry.hidden=true;
  retry.onclick=()=>{currentKey="";update();};output.append(retry);
  let timer,sequence=0,busy=false,currentKey="",waiting=null,visible=null;
  // The saved project is immutable. The key includes the original observation
  // identity, so a different frame, channel or contour never borrows a result.
  const recent=new Map();

  function message(text){
    visible=null;
    actual.textContent="";
    values.hidden=true;
    note.textContent=text;
  }
  function show(result,ctx){
    const sample=Array.isArray(result)?result:result.values;
    visible=result;
    const w=result.widths||ctx.actual||ctx.base||ctx.widths;
    const base=ctx.base||ctx.widths;
    const reduced=w[2]<base[2];
    actual.classList.toggle("mp-reduced",reduced);
    actual.textContent=(reduced?"间隔 "+base[2]+" → "+w[2]+" px · ":"")+
      "内部距边界 > "+(w[0]+w[2])+" px · "+(sample[7]??0)+" 像素"+(reduced?" · 留意膜信号":"");
    if(result.widths)ctx.showActual?.(w);
    const metric=ctx.net?1:0;
    const units=ctx.unit?" "+ctx.unit:"";
    const reasons=[];
    for(const [i,offset] of [0,5].entries()){
      const n=sample[offset+metric];
      numbers[i].textContent=Number.isFinite(n)?n.toLocaleString("zh-CN",{maximumFractionDigits:2})+units:"—";
      const pixels=sample[offset+2],status=sample[offset+4];
      numbers[i].title=(Number.isFinite(pixels)?pixels+" 个像素 · ":"")+(status||"缺测");
      if(!Number.isFinite(n))reasons.push((i?"内部":"膜区")+" · "+(status==="实测"?"缺少有效背景":status||"缺测"));
    }
    values.hidden=false;
    note.textContent=reasons.join("，");
  }
  async function fetchSample(){
    if(busy||!waiting)return;
    const job=waiting;
    waiting=null;
    busy=true;
    try{
      const res=await fetch("review-api/region-preview",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(job.body)});
      const reply=await res.json();
      if(!res.ok||!Array.isArray(reply.values)||![10,15].includes(reply.values.length))
        throw Error(reply.message||"读取本帧原图失败");
      recent.set(job.key,reply);
      if(recent.size>8)recent.delete(recent.keys().next().value);
      if(job.sequence===sequence)show(reply,context());
    }catch(err){
      if(job.sequence===sequence){message(GUVWorkspace.failure(err));retry.hidden=false;}
    }finally{
      busy=false;
      if(waiting)fetchSample();
    }
  }
  function update(){
    const ctx=panel.open?context():null;
    syncProfile(ctx);
    if(!panel.open){
      if(currentKey){currentKey="";waiting=null;sequence++;clearTimeout(timer);}
      return;
    }
    if(!ctx){
      currentKey="";waiting=null;sequence++;clearTimeout(timer);
      caption.textContent="";message("请选择要查看的视野与帧。");apply.hidden=retry.hidden=true;
      return;
    }
    const {widths,field,frame,row,channel,changed,valid,locked,missing}=ctx;
    const body=row?{field:field.key,frame:frame.sourceFrame,id:row[0],channel,widths:ctx.base||widths,
      ...(ctx.policy?.adaptive?{adaptive:true}:{})}:null;
    const key=JSON.stringify([valid,locked,body]);
    const same=key===currentKey;
    if(!same){sequence++;clearTimeout(timer);waiting=null;currentKey=key;visible=null;retry.hidden=true;}
    apply.hidden=!online||(!changed&&!missing);
    apply.disabled=!valid||locked||!ctx.canApply;
    apply.textContent=ctx.otherChanges?"应用全部待改参数":missing&&!changed?"补测全段膜区":"应用参数到全段";
    const saved=row?.[25]?.[String(channel)];
    const name=field.channels.find(c=>c.id===channel)?.name||"";
    const title=row?ctx.id+" · 第 "+frame.sourceFrame+" 帧 · "+name:"";
    caption.textContent=(changed||!saved?"本帧预览":"已保存读数")+(title?" · "+title:"")+(ctx.net?" · 扣背景":" · 原始");
    if(!valid){message("请检查上方三个参数。");return;}
    if(locked){message("请先完成当前参数操作。");return;}
    if(!row){message("请选择本帧有轮廓的球。");return;}
    if(!changed&&saved){show(saved,ctx);return;}
    if(ctx.policy?.channelName&&!ctx.base){message("逐视野草稿待校准。点“智能分界”预览，或应用后从原图校准。");return;}
    if(recent.has(key)){show(recent.get(key),ctx);return;}
    if(!online){message("从 GUV Studio 打开此项目，可按原图预览并应用宽度。");return;}
    if(same){if(visible)show(visible,ctx);return;}
    message("读取原图，计算本帧荧光…");
    const job={body,key,sequence};
    timer=setTimeout(()=>{waiting=job;fetchSample();},100);
  }
  apply.onclick=()=>{if(!apply.disabled)onApply();};
  panel.addEventListener("toggle",update);
  document.getElementById("reading").addEventListener("change",update);
  return update;
};

function membraneProfile(panel,context,online,onSuggest){
  const box=document.createElement("section");
  box.className="mem-profile";
  box.innerHTML='<div class="mp-options">'+
    '<label data-tip="选择膜边界最清楚的荧光通道。只用它估计膜带宽度，各通道仍分别测量荧光。">膜信号通道<select id="region-reference"></select></label>'+
    '<label data-tip="逐视野模式分别用各自的首帧校准。选本球或本帧多球时，所有视野采用这一组宽度。">估计范围<select id="region-scope"><option value="fields">逐视野首帧</option><option value="single">本球</option><option value="frame">本帧多球</option></select></label>'+
    '<button type="button" id="region-smart" class="primary" data-tip="读取原图，沿轮廓的内外方向寻找荧光峰并估计膜宽。先预览，应用后才会更新全段读数。">智能分界</button></div>'+
    '<div class="mp-help"></div><div class="mp-status" role="status"></div>'+
    '<details class="mp-fields-list" hidden><summary></summary><div></div></details>'+
    '<details class="mp-evidence" hidden><summary></summary><div class="mp-proof"></div>'+
    '<button type="button" class="soft" id="region-locate" hidden title="跳到校准帧，优先显示参考通道。必要时显示全部编号，保持定量通道与入选名单不变。">定位参考球</button>'+
    '<span class="mp-locate-note" role="status"></span></details>'+
    '<button type="button" id="region-pick" class="soft" hidden title="检查本帧最多 512 颗有轮廓的候选。从单独通过的球中，选内宽、外宽和间隔最接近中位数的一颗。">另找一颗参考球</button>'+
    '<div id="region-profile-plot" class="mp-proof" hidden></div>'+
    '<div class="mp-actions"><button type="button" id="region-undo" class="soft" hidden>撤回分界</button>'+
    '<button type="button" id="region-profile-json" class="soft" hidden>导出分界依据 JSON</button></div>';
  const rule=panel.querySelector(".mp-rule");
  if(rule)rule.before(box);else panel.append(box);
  const $=s=>box.querySelector(s),reference=$("#region-reference"),scope=$("#region-scope"),
    go=$("#region-smart"),undo=$("#region-undo"),save=$("#region-profile-json"),pick=$("#region-pick"),
    plot=$("#region-profile-plot"),status=$(".mp-status"),help=$(".mp-help");
  let fieldKey="",key="",seq=0,pending=false,abort=null,record=null,previous=null;
  const list=$(".mp-fields-list");
  const evidence=$(".mp-evidence"),locate=$("#region-locate"),proof=$(".mp-evidence .mp-proof"),feedback=$(".mp-locate-note");
  let shown=null;
  function showEvidence(ctx){
    const ref=ctx?.policy?.channelName&&ctx.evidence;
    evidence.hidden=!ref;
    locate.disabled=!!ctx?.locked;
    if(shown===ref)return;
    shown=ref;
    proof.replaceChildren();feedback.textContent="";
    if(!ref){evidence.open=false;return;}
    locate.hidden=!ref.ok||!ref.representative||!ctx.locateReference;
    const id=ref.representative?.split("_").at(-1);
    evidence.querySelector("summary").textContent=ref.ok?"核对参考球 "+(id||"")+" · 第 "+ref.frame+" 帧":"查看使用备用宽度的原因";
    if(!ref.ok){proof.textContent=ref.reason||"无法校准首帧。";return;}
    // The saved evidence describes the calibration frame. Coverage is a
    // temporary estimate for a particular draft, not part of this record.
    renderProfile(proof,{...ref,coverage:null},ref,ref.widths);
    if(!ref.profile?.length)proof.append("此版本未保存参考剖面。");
    if(ctx.field.frames?.[0]?.manualContours?.[ref.representative])
      proof.append("此球已人工修正。上方为校准时的记录。");
  }
  locate.onclick=()=>{
    const ctx=context();
    if(ctx?.locked||!shown?.ok||shown!==ctx?.evidence)return;
    feedback.textContent=ctx.locateReference(shown)||"";
  };
  let listKey="";
  scope.value=window.GUV_STUDY?.fields?.length>1||window.GUV_STUDY?.simpleAnalysis?.regionPolicy?.channelName?"fields":"single";
  function showFields(ctx){
    const name=ctx?.policy?.channelName;
    list.hidden=!name;
    if(!name){listKey="";return;}
    const rows=ctx.fields.map(f=>ctx.referenceFor(f)).filter(Boolean);
    const current=JSON.stringify([name,ctx.field.key,ctx.widths,ctx.policy.adaptive,ctx.changed,rows.length,ctx.proposal?.accepted]);
    if(listKey===current)return;
    listKey=current;
    const count=k=>rows.filter(r=>r.scope===k).length;
    list.querySelector("summary").textContent="查看各视野 · 多球 "+count("frame")+" / 单球 "+count("reference")+" / 备用 "+count("fixed");
    const body=list.querySelector("div");
    body.replaceChildren();
    for(const r of rows){
      const b=document.createElement("button");
      b.type="button";b.className="soft";
      const which=r.scope==="frame"?"多球 "+r.accepted+"/"+r.examined:r.scope==="reference"?"单球 "+r.representative?.split("_").at(-1):"备用";
      b.textContent=r.label+" · "+which+" · "+(r.ok?r.widths:ctx.widths).join("/")+" px";
      b.title="第 "+r.frame+" 帧 · "+(r.reason?r.reason+" ":"")+"内宽 / 外宽 / 基础间隔。点击查看此视野。";
      b.dataset.key=r.field;
      b.setAttribute("aria-current",String(ctx.field.key===r.field));
      b.onclick=()=>ctx.selectField(r.field);
      body.append(b);
    }
  }
  const valid=w=>Array.isArray(w)&&w.length===3&&w.every(x=>Number.isFinite(x)&&x>=0&&x<=20&&Number.isInteger(2*x))&&w[0]+w[1]>0;
  const same=(a,b)=>a&&b&&a.every((x,i)=>b[i]===x);
  function stateKey(ctx){
    if(!ctx||!panel.open)return "";
    return JSON.stringify([ctx.field.key,ctx.frame.sourceFrame,ctx.row?.[0],ctx.id,ctx.channel,
      reference.value,scope.value,ctx.widths,ctx.policy,ctx.valid,ctx.locked]);
  }
  function sync(ctx){
    if(ctx){
      const f=ctx.field;
      const channels=f.channels.filter(c=>Number.isInteger(c.id)&&c.id!==f.brightfield);
      const next=JSON.stringify([f.key,channels.map(c=>[c.id,c.name])]);
      if(next!==fieldKey){
        fieldKey=next;
        reference.replaceChildren(...channels.map(c=>{
          const option=document.createElement("option");option.value=String(c.id);
          option.textContent=c.name||"通道 "+c.id;return option;
        }));
        const preferred=[channels.find(c=>c.name===ctx.policy?.channelName)?.id,f.membraneChannel,ctx.channel].find(n=>channels.some(c=>c.id===n));
        if(preferred!=null)reference.value=String(preferred);
      }
    }
    const current=stateKey(ctx);
    showFields(ctx);
    showEvidence(ctx);
    if(key!==current){
      key=current;seq++;abort?.abort();abort=null;pending=false;
      record=null;plot.replaceChildren();plot.hidden=save.hidden=pick.hidden=true;status.textContent="";
    }
    const locked=!online||!ctx||ctx.locked;
    if(ctx&&previous&&!same(ctx.widths,previous.suggestion))previous=null;
    undo.hidden=!previous;undo.disabled=locked||pending;
    reference.disabled=scope.disabled=locked||reference.value==="";
    go.disabled=reference.disabled||pending||(scope.value!=="fields"&&!ctx?.row)||!ctx?.valid||!valid(ctx?.widths);
    pick.disabled=go.disabled;
    go.textContent=pending?"分析中…":"智能分界";
    help.textContent=!online?"从桌面程序打开复核，才能读取原图并智能分界。":
      reference.value===""?"当前视野没有可用的荧光通道。":
      scope.value==="fields"?"各视野独立校准，整段沿用。先看多球，证据不足时用参考单球或备用宽度。":
      !ctx?.row?"请先选中本帧有轮廓的球。":"此处估计一组宽度，统一用于全部视野。定量通道不变。"+
      (scope.value==="frame"?" 等间距最多抽 24 个候选。需至少 3 个、占抽样至少 1/3 且占有效提议至少 60% 的球给出一致结果。":"");
  }
  reference.onchange=scope.onchange=()=>sync(context());
  function fresh(job,stamp){
    return job===seq&&stamp===stateKey(context());
  }
  go.onclick=()=>requestProfile(scope.value);
  pick.onclick=()=>{if(!pick.hidden)requestProfile("reference");};
  async function requestProfile(mode){
    const ctx=context();sync(ctx);
    if(go.disabled)return;
    const multi=mode==="fields";
    const body=multi?{field:ctx.field.key,channel:Number(reference.value),scope:mode,
      fallback:ctx.widths,adaptive:!!ctx.policy?.adaptive}:{field:ctx.field.key,frame:ctx.frame.sourceFrame,id:ctx.row[0],
      channel:Number(reference.value),scope:mode,...(ctx.policy?.adaptive?{adaptive:true}:{})};
    const before=ctx.widths.slice(),job=++seq,stamp=key;
    abort=new AbortController();pending=true;record=null;save.hidden=plot.hidden=pick.hidden=true;sync(ctx);
    status.textContent=multi?"正在逐视野读取首帧，核对亮环和可测数量…":mode==="reference"?"正在原图中逐个检查参考球，最多 512 颗…":"正在按原图检查亮峰与两侧信号…";
    let poll;
    async function progress(){
      if(!pending||job!==seq)return;
      try{
        const r=await fetch("review-api/region-progress",{cache:"no-store"});
        if(r.ok){
          const v=await r.json();
          if(pending&&job===seq&&v.current!=null)status.textContent=v.total?
            "校准视野 "+v.current+"/"+v.total+" · "+v.label+" · 核对首帧膜峰与取样覆盖":"正在载入项目和原图…";
        }
      }catch{}
      if(pending&&job===seq)poll=setTimeout(progress,1200);
    }
    if(multi)poll=setTimeout(progress,1000);
    try{
      const res=await fetch("review-api/region-profile",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify(body),signal:abort.signal});
      const reply=await res.json();
      if(!fresh(job,stamp))return;
      if(!res.ok)throw Error(reply.message||reply.reason||"读取原图失败。");
      const accepted=reply.ok===true&&valid(reply.widths);
      if(accepted){
        const suggested=reply.widths.slice();
        const policy=multi?reply.regionPolicy:ctx.policy&&{...ctx.policy,channelName:""};
        if(!same(before,suggested)||policy?.channelName!==ctx.policy?.channelName)
          previous={before,suggestion:suggested,policy:ctx.policy};
        key=stateKey({...ctx,widths:suggested,policy});
        onSuggest(suggested,reply,policy);
      }
      if(job!==seq)return;
      record={request:body,reply};
      pick.hidden=multi||accepted||mode==="reference"||reply.ok!==false;
      save.hidden=false;
      if(multi){
        listKey="";showFields(context());
        const rows=Object.values(reply.fields||{}),refs=rows.filter(r=>r.scope==="reference").length;
        const coverage=rows.map(r=>r.coverage).filter(Boolean);
        const total=k=>coverage.reduce((s,c)=>s+(c[k]||0),0);
        status.textContent=accepted?"已校准 "+reply.accepted+"/"+reply.examined+" 个视野，"+refs+" 个使用单球参考。"+
          (reply.examined>reply.accepted?(reply.examined-reply.accepted)+" 个使用备用宽度。":"")+
          (coverage.length?"首帧抽查 "+total("checked")+" 颗，两区均可测 "+total("before")+" → "+total("after")+"。":"")+
          (total("extraInterior")?"自适应新增 "+total("extraInterior")+" 条内部读数。":"")+
          (context().changed?"尚未应用。":"方案与当前一致。"):reply.reason;
        return;
      }
      status.textContent=accepted?(same(before,reply.widths)?"建议与当前宽度一致。":"已回填预览，尚未应用到全段。"):
        (reply.reason||"未找到可靠膜峰。")+" 宽度保持不变。";
      if(accepted&&(reply.clampedCount||reply.clamped))status.textContent+=
        (body.scope==="frame"?"其中 "+reply.clampedCount+" 颗球的":"")+"半高交点接近轮廓，近侧宽度按 0 px 处理，请核对叠图。";
      if(accepted&&reply.differentFields)status.textContent+=" 另有 "+reply.differentFields+" 个视野的边界方法或标定不同，统一应用前请核对。";
      renderProfile(plot,reply,body,accepted?reply.widths:null);
    }catch(error){
      if(job===seq&&error.name!=="AbortError")status.textContent=error.message||"分界失败。请检查原图是否可用。";
    }finally{
      clearTimeout(poll);
      if(job===seq){pending=false;abort=null;sync(context());}
    }
  }
  undo.onclick=()=>{
    sync(context());if(!previous||undo.disabled)return;
    const old=previous.before,policy=previous.policy;previous=null;
    onSuggest(old.slice(),null,policy);sync(context());
    status.textContent="已恢复智能分界前的宽度。";
  };
  save.onclick=()=>{
    sync(context());if(!record)return;
    const {request,reply}=record;
    const data={schema:"guv.membrane-profile.v1",request,
      distance:"原图 px，0 为轮廓，负向外、正向内",intensity:"参考通道原始信号中位数，未扣背景",
      widthsOrder:["inwardPx","outwardPx","gapPx"],
      qualityControl:"留出扇区内外侧单侧符号检验较大的 p。扇区相关，仅供技术质控。多球模式为代表剖面。"};
    for(const k of ["ok","reason","widths","peakPx","inside","outside","support","total","p","method",
      "pInside","pOutside","noise","contrast","acceptedIds","exampleWidths","halfInnerPx","halfOuterPx",
      "clamped","contourFraction","clampedCount","coverage","coverageAdaptive","differentFields",
      "scope","channelName","accepted","examined","representative","fields","regionPolicy"])data[k]=reply[k];
    data.profile=(reply.profile||[]).map(({x,y})=>({x,y}));
    const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json;charset=utf-8"}));
    const link=document.createElement("a");link.href=url;
    link.download=request.scope==="fields"?"逐视野分界依据.json":"膜区分界_"+request.id+"_F"+request.frame+"_C"+request.channel+".json";
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
  };
  return sync;
}

function renderProfile(plot,reply,body,widths){
  plot.replaceChildren();plot.hidden=false;
  const fmt=n=>Number.isFinite(n)?String(+n.toPrecision(4)):"—";
  function line(text,cls=""){
    const el=document.createElement("div");el.textContent=text;el.className=cls;plot.append(el);
  }
  line((body.scope==="reference"?"单球通过 "+fmt(reply.accepted)+"/"+fmt(reply.examined)+" · 参考球 "+(reply.representative||"未选出"):
    body.scope==="frame"?"多球 "+fmt(reply.accepted)+"/"+fmt(reply.examined)+" · 代表剖面 "+(reply.representative||"—"):
    "本球 "+body.id)+" · 第 "+body.frame+" 帧 · "+(reply.channelName||"通道 "+body.channel),"mp-title");
  if(widths&&body.scope==="reference")line("按宽度接近中位数的一颗估计。多球一致性未经确认，下面的实测预览仍为当前选中球。");
  if(widths&&reply.coverage){
    const c=reply.coverage;
    if(c.extraInterior)line("小球自适应新增 "+c.extraInterior+" 条内部读数。");
    line("本帧"+(c.checked<c.total?"抽查 "+c.checked+" 颗":" "+c.checked+" 颗")+" · 参考通道两区均可测 "+c.before+" → "+c.after+
      (c.lost||c.gained?"（新增 "+c.gained+"，失去 "+c.lost+"）":"")+(c.small?"。其中 "+c.small+" 颗内部像素不足。":""),c.lost?"mp-loss":"mp-band");
  }
  const profile=Array.isArray(reply.profile)?reply.profile.filter(d=>d&&Number.isFinite(d.x)):[];
  const ys=profile.map(d=>d.y).filter(Number.isFinite);
  if(ys.length>1){
    if(body.scope==="frame"&&widths)line("边线采用一致候选的宽度中位数，信号与质控仅代表图示单球。");
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    svg.setAttribute("viewBox","0 0 326 131");svg.setAttribute("role","img");
    svg.setAttribute("aria-label","参考通道原始信号中位数与距轮廓的像素距离。负值向外，正值向内。");
    function draw(tag,attrs,text){
      const node=document.createElementNS(svg.namespaceURI,tag);
      for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
      if(text!=null)node.textContent=text;
      svg.append(node);
    }
    const [inside,outside,gap]=widths||[0,0,0],start=inside+gap;
    const lo=Math.min(-1,-outside,...profile.map(d=>d.x)),hi=Math.max(1,start,...profile.map(d=>d.x));
    const min=Math.min(...ys),max=Math.max(...ys);
    const x=n=>48+(n-lo)*267/(hi-lo),y=n=>93-(n-min)*71/(max-min||1);
    const label=(s,xx,yy,anchor="middle")=>draw("text",{x:xx,y:yy,"text-anchor":anchor,fill:"#38525a","font-size":11},s);
    const edge=(n,color,dash)=>draw("line",{x1:x(n),x2:x(n),y1:13,y2:101,stroke:color,"stroke-dasharray":dash});
    if(widths){
      draw("rect",{x:x(-outside),y:13,width:x(inside)-x(-outside),height:88,fill:"#ffe1bc"});
      draw("rect",{x:x(start),y:13,width:x(hi)-x(start),height:88,fill:"#d2eeec"});
      edge(-outside,"#b45200","none");edge(inside,"#b45200","none");edge(start,"#00746c","4 2");
    }
    edge(0,"#34464f","2 2");
    let d="",connected=false;
    for(const v of profile){
      if(!Number.isFinite(v.y)){connected=false;continue;}
      d+=(connected?"L":"M")+x(v.x)+" "+y(v.y)+" ";connected=true;
    }
    draw("path",{d,stroke:"#1c4871","stroke-width":1.9,fill:"none"});
    draw("line",{x1:48,x2:315,y1:101,y2:101,stroke:"#97b2b5"});
    label(fmt(max),44,25,"end");label(fmt(min),44,97,"end");
    label(fmt(lo)+" 外",48,118,"start");label("内 +"+fmt(hi),315,118,"end");
    label("轮廓 0",x(0),11);
    plot.append(svg);
    line("横轴为原图 px，左侧向外，右侧向内。纵轴为参考通道原始信号中位数，未扣背景。");
    if(widths){
      line("橙色膜区 "+(outside?"−"+outside:"0")+" 至 "+(inside?"+"+inside:"0")+" px · 青色内部 > "+start+" px","mp-band");
      line("两侧边线取各自半峰高。向内回落到峰高约 10% 后确定基础间隔，按 0.5 px 取整。小球的实际间隔见单球读数。");
    }
    line("峰位 "+fmt(reply.peakPx)+" px · 外侧基线 "+fmt(reply.outside)+" · 内侧基线 "+fmt(reply.inside));
  }
  if(Number.isFinite(reply.total)&&reply.total>0){
    const details=document.createElement("details"),summary=document.createElement("summary");
    summary.textContent="剖面质控 · 扇区支持 "+fmt(reply.support)+"/"+fmt(reply.total)+" · p "+fmt(reply.p);
    details.append(summary,"留出扇区分别比较膜峰与内外侧，显示两次单侧精确符号检验中较大的 p。扇区彼此相关，仅用于技术质控，不能当作生物学重复。");
    plot.append(details);
  }
}
