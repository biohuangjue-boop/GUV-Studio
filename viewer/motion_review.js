"use strict";

// Inspect the saved pass, including trajectories outside the statistical roster.
// No new measurement, assignment or change to a draft takes place in this dialog.
window.GUVMotionReview=function(study,state,api){
  const $=id=>document.getElementById("motion-"+id);
  const dialog=$("dialog"),choice=$("choice"),channel=$("channel");
  const size=study.preview,side=510;
  const make=(tag,host,text)=>{
    const el=document.createElement(tag);
    if(text!=null)el.textContent=text;
    host.append(el);return el;
  };
  const short=id=>String(id||"—").split("_").at(-1);
  let field=null,split=false,records=[],cards=[],frameAt=null;
  const last={split:0,drift:0};
  function update(){
    if(field===state.field)return;
    if(dialog.open)dialog.close();
    field=state.field;
    last.drift=last.split=0;
    const drift=field.motionAudit,review=field.splitReview;
    const hasDrift=drift?.version===1&&Array.isArray(drift.links);
    const hasSplit=review?.version===1&&Array.isArray(review.candidates);
    $("results").hidden=!hasDrift&&!hasSplit;
    $("drift-group").hidden=!hasDrift;
    $("split-group").hidden=!hasSplit;
    if(hasDrift){
      $("drift").textContent=drift.skip==="short"?"漂移追踪 · 帧数不足":
        drift.skip==="fixed"?"漂移追踪 · 仅起始编号":"漂移追踪 · 额外接回 "+drift.accepted+" 段";
      $("drift").disabled=!drift.links.length;
    }
    if(hasSplit){
      $("split").textContent=review.note==="时序过短，无法检查分裂。"?"疑似分裂 · 帧数不足":"疑似分裂 · "+review.candidates.length+" 条候选";
      $("split").disabled=!review.candidates.length;
      $("note").textContent=review.note||"";
    }
    $("note").hidden=!hasSplit||!review.note;
  }
  function open(isSplit){
    update();
    split=isSplit;
    records=split?field.splitReview.candidates:field.motionAudit.links;
    if(!records.length||dialog.open)return;
    api.stop();
    $("heading").textContent=split?"疑似分裂（1→2）":"漂移追踪 · 接回对照";
    $("scope").textContent=" · "+field.key;
    choice.replaceChildren(...records.map((r,i)=>{
      const span=split?[r.lastSingle,r.firstPair]:[r.from,r.to];
      const ids=split?short(r.parent)+" → "+short(r.first)+" + "+short(r.second):
        short(r.fragment)+" → "+short(r.target);
      return new Option((i+1)+" / "+records.length+"　·　"+span.join(" → ")+"　·　"+ids,i);
    }));
    channel.replaceChildren(...Array.from(document.getElementById("image-channel").options,
      item=>new Option(window.GUVLocale?.sourceText(item)||item.textContent,item.value)));
    const membrane=api.membrane(field);
    const preferred=split&&field.splitReview.membrane&&Number.isInteger(membrane)?
      ["c"+membrane,"at647",state.channel]:[state.channel];
    channel.value=preferred.find(v=>Array.from(channel.options).some(o=>o.value===v))||channel.options[0]?.value;
    frameAt=new Map(field.frames.map((fr,i)=>[fr.sourceFrame,i]));
    dialog.showModal();
    inspect(last[split?"split":"drift"]);
    choice.focus();
  }
  function inspect(i){
    if(i<0||i>=records.length)return;
    last[split?"split":"drift"]=i;
    choice.selectedIndex=i;
    $("prev").disabled=i===0;
    $("next").disabled=i+1===records.length;
    const r=records[i],host=$("frames"),pool=new Map();
    host.replaceChildren();
    function add(n,label,ids){
      if(!Number.isInteger(n)||pool.has(n))return;
      const t=frameAt.get(n),fr=field.frames[t];
      const actual=split?r.labelsByFrame?.[n]:null;
      if(Array.isArray(actual)&&actual.length===ids.length&&actual.every(x=>typeof x==="string"))ids=actual;
      // A live alternative tracking preview can change frame.lookup. The CSV
      // refers to saved observations. Resolve those IDs before jumping.
      const objects=ids.map(id=>fr?.objects.find(o=>o[0]===id));
      pool.set(n,{n,t,label,ids,objects});
    }
    if(split){
      const before=[r.parent],pair=[r.first,r.second];
      add(r.lastSingle,"最后单轮廓",before);
      // The transition itself can contain no trusted ID. Let the user inspect
      // those images without drawing a predicted outline or assigning a child.
      for(let n=r.lastSingle+1;n<r.firstPair&&n<=r.lastSingle+2;n++)add(n,"过渡帧 · 仅看图像",[]);
      add(r.firstPair,"首次双轮廓",pair);
      add(r.reference,"变化前",before);
      add(r.gapFrame,"双峰间谷",pair);
      add(r.lastPair,"后续核对",pair);
    }else{
      add(r.from,"接回前",[r.target]);
      for(let n=r.from+1;n<r.to&&n<=r.from+6;n++)add(n,"缺测 · 仅看图像",[]);
      add(r.to,"接回后",[r.target]);
    }
    cards=[...pool.values()].sort((a,b)=>a.n-b.n);
    // One fixed crop for every frame. Independent centring can hide a shift.
    const scale=size/field.native;
    const points=cards.flatMap(card=>card.objects.filter(Boolean));
    const cx=o=>(o[1]+.5)*scale-.5,cy=o=>(o[2]+.5)*scale-.5;
    const radius=o=>Math.max(4,(o[4]||o[20]||0)*scale/(2*(field.pixelScale||field.pixelUm||1)));
    const crop=axis=>{
      const min=Math.min(...points.map(o=>axis(o)-radius(o))),max=Math.max(...points.map(o=>axis(o)+radius(o)));
      return points.length?[(min+max)/2,max-min]:[size/2,size];
    };
    const [x,w]=crop(cx),[y,h]=crop(cy);
    const span=Math.min(size,Math.max(60,1.8*Math.max(w,h)));
    const clamp=v=>Math.min(size-span/2,Math.max(span/2,v));
    host.style.setProperty("--cards",cards.length);
    for(const c of cards){
      const figure=make("figure",host),title=make("figcaption",figure);
      make("strong",title,"第 "+c.n+" 帧");
      make("span",title,c.label);
      c.canvas=make("canvas",figure);
      c.canvas.width=c.canvas.height=side;
      c.canvas.setAttribute("aria-label","第 "+c.n+" 帧");
      c.status=make("small",figure);
      c.x=clamp(x);c.y=clamp(y);c.zoom=side/span;
      c.shapes=c.objects.map(o=>o?{
        x:cx(o),y:cy(o),radius:radius(o),poly:o[19]!=null?(o[21]??o[10]):o[10]
      }:null);
      const controls=make("div",figure);
      c.ids.forEach((id,j)=>{
        const btn=make("button",controls,short(id)+" ↗");btn.type="button";btn.className="soft";
        btn.dataset.tip="在复核页定位这个编号和帧。不会把它加入统计。";
        btn.disabled=!c.objects[j];
        btn.onclick=()=>{dialog.close();api.jump(c.t,c.objects[j]);};
      });
    }
    alignFrames();
    const facts=$("evidence");facts.replaceChildren();
    const line=(s,tip)=>{const tag=make("span",facts,s);if(tip){tag.dataset.tip=tip;tag.tabIndex=0;}};
    if(split){
      if(Number.isFinite(r.areaRatio))line("面积比 "+Number(r.areaRatio.toFixed(3)),
        "双轮廓最初 3 帧的面积和中位数，除以最后单轮廓帧及此前 5 帧中实测面积的中位数。二维面积不能代表体积。");
      if(Number.isFinite(r.centroidError))line("质心偏差 "+Number((r.centroidError*100).toFixed(1))+"%",
        "首次双轮廓的面积加权质心到原球预测中心的距离，除以变化前最多 6 帧的实测等效直径中位数。");
      if(r.ambiguous)line("编号或配对存疑，请核对前后帧");
      if(Number.isInteger(r.gapFrame))line("第 "+r.gapFrame+" 帧起连续两帧出现双峰间谷",
        "从首次双轮廓起最多查 6 帧。两道相向的膜信号峰之间连续两帧可见低谷，标记其中首帧。");
      else line(field.splitReview.note||"未获得连续两帧的膜信号双峰间谷证据。");
      $("caution").textContent="候选来自本视野全部实测轮廓。暂时重叠或分割变化也会出现 1→2，不能单凭图像确认断膜。";
    }else{
      line("片段 "+short(r.fragment)+" → "+short(r.target));
      line("缺测 "+r.gap+" 帧");
      if(r.method==="continuous_rim")line("同尺度连续圆边","沿预测路径逐帧检查圆形边缘。通过核对的帧号记录在接回表中。");
      else if(r.method==="fixed_scale")line("同尺度端点","对比两端相同大小的局部图像，减小直径波动的影响。");
      else if(r.method==="endpoint")line("端点局部图像","按两端各自的直径对齐局部图像，比较边缘和亮度分布。");
      $("caution").textContent="以保存后的编号定位。缺测帧不填入估算值。";
    }
    paint();
  }
  function paint(){
    if(!dialog.open||state.field!==field)return;
    // Eight overlay cards may need 16 images, more than the main view cache.
    // Keep completed crops on their own canvases and request a few at a time.
    const outlines=$("outlines").checked;
    const ready=[channel.value,"ready",outlines].join("/");
    let pending=0;
    for(const c of cards){
      if(c.rendered===ready)continue;
      const entry=!Number.isInteger(c.t)?{status:"unavailable"}:
        pending>=3?{status:"loading"}:api.asset(field,c.t,channel.value);
      if(entry.status==="loading")pending++;
      const key=[channel.value,entry.status,outlines].join("/");
      if(key===c.rendered)continue;
      c.rendered=key;
      c.canvas.dataset.status=entry.status;
      const ctx=c.canvas.getContext("2d");
      ctx.fillStyle="#12222a";ctx.fillRect(0,0,side,side);
      if(entry.status!=="ready"){
        c.status.hidden=false;
        c.status.textContent=entry.status==="loading"?"载入图像…":"缺少此帧或此通道的预览图。";
        continue;
      }
      c.status.hidden=c.objects.every(Boolean);
      if(!c.status.hidden)c.status.textContent="该帧缺少对应的保存轮廓。";
      ctx.save();ctx.translate(side/2,side/2);ctx.scale(c.zoom,c.zoom);ctx.translate(-c.x,-c.y);
      ctx.drawImage(entry.image,0,0,size,size);
      if(outlines)c.shapes.forEach((g,j)=>{
        if(!g)return;
        ctx.lineWidth=2.4/c.zoom;ctx.strokeStyle=j?"#ffc559":"#5dece3";
        const p=g.poly;
        ctx.beginPath();
        if(p?.length>=6){
          ctx.setLineDash([]);ctx.moveTo(p[0],p[1]);
          for(let n=2;n<p.length;n+=2)ctx.lineTo(p[n],p[n+1]);
          ctx.closePath();
        }else{
          ctx.setLineDash([6/c.zoom,5/c.zoom]);ctx.arc(g.x,g.y,g.radius,0,2*Math.PI);
        }
        ctx.stroke();
        ctx.font="bold "+(24/c.zoom)+"px system-ui";ctx.textAlign="center";ctx.fillStyle=ctx.strokeStyle;
        ctx.fillText(short(c.ids[j]),g.x,g.y);
      });
      ctx.restore();
    }
  }
  $("drift").onclick=()=>open(false);$("split").onclick=()=>open(true);
  choice.onchange=()=>inspect(choice.selectedIndex);
  $("prev").onclick=()=>inspect(choice.selectedIndex-1);$("next").onclick=()=>inspect(choice.selectedIndex+1);
  $("close").onclick=()=>dialog.close();
  channel.onchange=$("outlines").onchange=paint;
  dialog.onclose=()=>{if(dialog.open)return;cards=[];records=[];frameAt=null;$("frames").replaceChildren();};
  // Keep the last single outline and the first pair together when a narrow
  // window cannot fit all of the evidence frames.
  function alignFrames(){
    if(!dialog.open||!cards.length)return;
    const host=$("frames"),r=records[choice.selectedIndex];
    const anchor=split&&r?cards.findIndex(c=>c.n===r.lastSingle):0;
    host.scrollLeft=anchor>0?host.children[anchor].offsetLeft-host.firstElementChild.offsetLeft:0;
    $("swipe").hidden=host.scrollWidth<=host.clientWidth+1;
  }
  window.addEventListener("resize",alignFrames);
  return {update,paint};
};
