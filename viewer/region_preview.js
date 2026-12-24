"use strict";

window.GUVRegionPreview=function(panel,{context,online,onApply}){
  const output=document.createElement("section");
  output.className="region-sample";
  output.innerHTML='<div class="region-caption" aria-live="polite"></div>'+
    '<div class="region-values" hidden><span>膜区平均荧光 <b></b></span><span>内部平均荧光 <b></b></span></div>'+
    '<p class="region-note"></p><button type="button" class="primary region-apply" hidden></button>';
  panel.append(output);
  const caption=output.querySelector(".region-caption"),values=output.querySelector(".region-values");
  const note=output.querySelector(".region-note"),apply=output.querySelector("button");
  const numbers=values.querySelectorAll("b");
  const retry=document.createElement("button");
  retry.type="button";retry.className="soft";retry.textContent="重试本帧";retry.hidden=true;
  retry.onclick=()=>{currentKey="";update();};output.append(retry);
  let timer,sequence=0,busy=false,currentKey="",waiting=null,visible=null;
  // The saved project is immutable. The key includes the original observation
  // identity, so a different frame, channel or contour never borrows a result.
  const recent=new Map();

  function message(text){
    visible=null;
    values.hidden=true;
    note.textContent=text;
  }
  function show(sample,ctx){
    visible=sample;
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
      recent.set(job.key,reply.values);
      if(recent.size>8)recent.delete(recent.keys().next().value);
      if(job.sequence===sequence)show(reply.values,context());
    }catch(err){
      if(job.sequence===sequence){message(GUVWorkspace.failure(err));retry.hidden=false;}
    }finally{
      busy=false;
      if(waiting)fetchSample();
    }
  }
  function update(){
    if(!panel.open){
      if(currentKey){currentKey="";waiting=null;sequence++;clearTimeout(timer);}
      return;
    }
    const ctx=context();
    if(!ctx)return;
    const {widths,field,frame,row,channel,changed,valid,locked,missing}=ctx;
    const body=row?{field:field.key,frame:frame.sourceFrame,id:row[0],channel,widths}:null;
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
