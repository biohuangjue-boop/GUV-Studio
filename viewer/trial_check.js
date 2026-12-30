"use strict";
// Inspection is a view of the existing trial, never a source of measured objects.
// Notes use native image coordinates. A re-trial can overlay the old annotations
// in the same tab, but must not carry ID-based decisions into regenerated tracks.
window.GUVTrialCheck=({study,canvas,ctx,snapshot,redraw,stop,jump,hit})=>{
  const el=id=>document.getElementById(id),ui=id=>el("tc-"+id);
  const tools=["pick","miss","extra","sketch"],labels={miss:"漏检",extra:"误检",sketch:"轮廓偏差"};
  const help={
    pick:"点击轮廓查看编号。放大后可拖动画面。",
    miss:"点击没有轮廓的球心。",
    extra:"点击多画的轮廓。",
    sketch:"按住沿边缘画一圈，松开闭合。"
  };
  const limit=(v,m)=>Math.max(0,Math.min(m,v));
  const tr=s=>window.GUVLocale?.translate(s)||s;
  const signature=f=>JSON.stringify([f.file,f.key,f.source,f.label,f.width,f.height,f.pixelScale,f.locator,f.z]);
  const params=new URLSearchParams(location.search);
  const key="guv-review:"+study.study+":v1",prefix="trial-check-";
  let original=true,tool="pick",plain=false,zoom=1,ox=0,oy=0,gesture=null,suppress=false;
  let notes=[],prior=[],current="",activeField,lastFrame,ready=false,warning=false,waiting=0;
  const offline=()=>{if(!window.document)return;warning=true;ui("alert").textContent="本机未能保存，请先导出标记。";};
  const visible=n=>n.id?.startsWith(prefix)&&Number.isFinite(n.x)&&Number.isFinite(n.y)&&
    (!n.sketch||Array.isArray(n.sketch)&&n.sketch.length<=1024&&n.sketch.every(Number.isFinite));
  const fields=new Map(study.fields.map(f=>[f.key,f]));
  function all(){
    return [...notes.filter(visible),...prior];
  }
  const carryKey="guv-trial-overlay:"+location.pathname;
  try{
    const transferred=JSON.parse(sessionStorage.getItem(carryKey)||"null");
    if(transferred&&transferred.expires>Date.now()&&transferred.study!==study.study){
      prior=transferred.rows.filter(n=>{
        const f=fields.get(n.field);
        return f&&visible(n)&&signature(f)===n.source&&f.frames.some(fr=>fr.sourceFrame===n.sourceFrame);
      }).map(n=>({...n,prior:true,object:""}));
    }
    sessionStorage.removeItem(carryKey);
  }catch{}
  function carry(target){
    if(target.origin!==location.origin)return;
    try{
      // Keep this handoff local to the next trial, including when its frame window moves.
      const rows=notes.filter(n=>visible(n)&&fields.has(n.field)).map(n=>({...n,source:signature(fields.get(n.field))}));
      const k="guv-trial-overlay:"+target.pathname;
      if(rows.length)sessionStorage.setItem(k,JSON.stringify({study:study.study,expires:Date.now()+600000,rows}));
      else sessionStorage.removeItem(k);
    }catch{ui("alert").textContent="对照标记未传递，请回到上一次试跑查看。";}
  }
  function list(){
    const rows=all(),sel=ui("list");
    sel.replaceChildren(new Option(tr("定位标记"),""));
    for(const n of rows){
      const f=fields.get(n.field);
      if(!f)continue;
      sel.add(new Option((n.prior?tr("上次试跑")+" · ":"")+(study.fields.length>1?f.key+" · ":"")+"F"+n.sourceFrame+" · "+tr(n.type)+(n.object?" · "+n.object.split("_").at(-1):""),n.id));
    }
    if(!rows.some(n=>n.id===current))current="";
    sel.value=current;
    ui("num").textContent=String(rows.length);
    ui("remove").disabled=!current;
    ui("remove").textContent=rows.find(n=>n.id===current)?.prior?"移除对照":"撤销标记";
    ui("export").disabled=!rows.length;sel.disabled=!rows.length;
  }
  function sync(){
    if(!window.document)return;
    list();
    if(activeField)redraw();
  }
  let baseline=[];
  try{const v=JSON.parse(localStorage.getItem(key)||"[]");if(Array.isArray(v))baseline=v;}catch{}
  const store=GUVReviewMarks.open("notes",baseline,rows=>{notes=rows;sync();},offline);
  store.ready.finally(()=>{ready=true;}).catch(offline);
  function save(next){
    waiting++;
    store.save(next).catch(offline).finally(()=>{waiting--;});
  }
  function add(x,y,r,sketch){
    if(!ready){ui("alert").textContent="正在读取已有标记，请稍后再试。";return;}
    const {field,frame,index}=snapshot(),stamp=new Date().toISOString();
    const id=prefix+(crypto.randomUUID?.()||String(Date.now())+Math.random());
    let reviewer="试跑标记";
    try{reviewer=localStorage.getItem(key+":name")?.trim().slice(0,80)||reviewer;}catch{}
    current=id;
    const note={id,field:field.key,frame:index+1,sourceFrame:frame.sourceFrame,
      object:r?.o[0]||"",type:labels[tool],reviewer,x,y,text:"",replacement:"",diameter:null,
      ...(sketch?{sketch}:{}),created:stamp,updated:stamp};
    save([...notes,note]);choose("pick");
  }
  function native(x,y){
    const {ratio,field}=snapshot();
    return [limit((x+.5)/ratio-.5,field.width-1),limit((y+.5)/ratio-.5,field.height-1)];
  }
  function preview(x,y){
    const {ratio}=snapshot();return [(x+.5)*ratio-.5,(y+.5)*ratio-.5];
  }
  function coords(e){
    const b=canvas.getBoundingClientRect();
    return [ox+(e.clientX-b.left)*canvas.width/b.width/zoom,oy+(e.clientY-b.top)*canvas.height/b.height/zoom];
  }
  function center(x,y){
    ox=limit(x-canvas.width/(zoom*2),canvas.width*(1-1/zoom));
    oy=limit(y-canvas.height/(zoom*2),canvas.height*(1-1/zoom));
  }
  function setZoom(value){
    const {selected,point}=snapshot();
    const xy=selected?point(selected.o):[ox+canvas.width/(zoom*2),oy+canvas.height/(zoom*2)];
    zoom=value;ui("zoom").value=String(value);center(...xy);
    canvas.classList.toggle("magnified",zoom>1);redraw();
  }
  function choose(t){
    gesture=null;tool=t;if(t!=="pick")stop();
    if(!warning)ui("alert").textContent="";
    for(const k of tools)ui(k).setAttribute("aria-pressed",String(k===t));
    ui("how").textContent=help[t];canvas.classList.toggle("sketch",t==="sketch");
    if(t!=="pick"&&plain)toggleRaw();
  }
  function toggleRaw(){
    plain=!plain;ui("hide").setAttribute("aria-pressed",String(plain));
    ui("hide").textContent=plain?"显示轮廓":"看原图";
    if(plain)choose("pick");redraw();
  }
  function view(on){
    original=on;document.body.classList.toggle("check-detection",on);
    for(const [k,state] of [["detection",on],["selection",!on]])ui(k).setAttribute("aria-pressed",String(state));
    ui("panel").hidden=ui("caption").hidden=!on;
    ui("count").hidden=!on;
    choose("pick");plain=false;ui("hide").textContent="看原图";ui("hide").setAttribute("aria-pressed","false");
    if(activeField)redraw();
  }
  function begin(){
    const {field,frame,rows,wanted,selected,point,name,measured}=snapshot();
    if(!frame)return;
    if(activeField!==field){
      activeField=field;ox=oy=0;zoom=1;ui("zoom").value="1";canvas.classList.remove("magnified");
      current="";list();
    }
    if(lastFrame!==frame){gesture=null;lastFrame=frame;}
    if(selected&&ui("follow").checked&&zoom>1)center(...point(selected.o));
    ctx.save();ctx.setTransform(zoom,0,0,zoom,-ox*zoom,-oy*zoom);
    if(!original)return;
    const edge=field.circleSize?"拟合圆":field.areaBoundaryLabel;
    ui("count").textContent="本帧检出 "+rows.length+" · 直径可测 "+rows.filter(measured).length+
      (edge?" · 测量边界 · "+edge:"");
    ui("caption").textContent=selected?name(selected.id)+" · "+(measured(selected)?"直径可测":
      selected.o[14]==="粗轮廓待复核"?"已找到轮廓，原图边界未通过测量检查，直径留空。":"缺少有效直径")+
      (selected.pending?" · 身份待定":""):wanted!=null?name(wanted)+" · 本帧没有该编号的轮廓。可继续翻帧核对前后位置。":
      "绿线为直径可测，橙色虚线为直径缺测。本页显示所有已检出轮廓。";
  }
  function overlay(){
    const {field,frame}=snapshot();
    if(original&&!plain){
      const render=n=>{
        const [x,y]=preview(n.x,n.y),r=8/zoom;
        const color=n.prior?"#bbe4ff":n.type==="误检"?"#ff637a":n.sketch?"#50e4ff":"#ffd246";
        ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=(n.id===current?3:2)/zoom;
        ctx.setLineDash(n.prior?[4/zoom,3/zoom]:[]);
        if(n.sketch){
          for(let j=0;j<n.sketch.length;j+=2){
            const p=preview(n.sketch[j],n.sketch[j+1]);
            if(j)ctx.lineTo(...p);else ctx.moveTo(...p);
          }
          if(n!==gesture)ctx.closePath();
        }else if(n.type==="误检"){
          ctx.moveTo(x-r,y-r);ctx.lineTo(x+r,y+r);ctx.moveTo(x-r,y+r);ctx.lineTo(x+r,y-r);
        }else{
          ctx.moveTo(x-r,y);ctx.lineTo(x+r,y);ctx.moveTo(x,y-r);ctx.lineTo(x,y+r);
        }
        ctx.stroke();
        if(n.id===current){ctx.beginPath();ctx.arc(x,y,1.6*r,0,Math.PI*2);ctx.stroke();}
      };
      for(const n of all())if(n.field===field.key&&n.sourceFrame===frame.sourceFrame)render(n);
      if(gesture?.sketch)render(gesture);
    }
    ctx.restore();
  }
  function inspect(e){
    if(suppress){suppress=false;return true;}
    if(!original||tool==="pick")return false;
    if(!snapshot().image){ui("alert").textContent="定位图未载入，请稍后再试。";return true;}
    const p=coords(e),r=hit(...p);
    if(tool==="extra"&&!r){ui("alert").textContent="请点在误检轮廓内。";return true;}
    if(tool==="extra")add(...native(...snapshot().point(r.o)),r);
    if(tool==="miss")add(...native(...p),null);
    return true;
  }
  canvas.addEventListener("pointerdown",e=>{
    suppress=false;
    if(e.button!==0||gesture||!snapshot().image)return;
    const p=coords(e);
    if(tool==="sketch"){
      const [x,y]=native(...p);gesture={x,y,sketch:[x,y],id:null};
    }else if(zoom>1&&tool==="pick")gesture={x:e.clientX,y:e.clientY,ox,oy};
    if(gesture){stop();gesture.pointer=e.pointerId;canvas.setPointerCapture?.(e.pointerId);}
  });
  canvas.addEventListener("pointermove",e=>{
    const g=gesture;if(!g||g.pointer!==e.pointerId)return;
    if(g.sketch){
      const [x,y]=native(...coords(e));
      if(Math.hypot(x-g.sketch.at(-2),y-g.sketch.at(-1))<.65)return;
      if(g.sketch.length>=1024)g.sketch=g.sketch.filter((_,i)=>i%4<2);
      g.sketch.push(x,y);
    }else{
      const dx=e.clientX-g.x,dy=e.clientY-g.y;
      if(!suppress&&Math.hypot(dx,dy)<4)return;
      suppress=true;ui("follow").checked=false;
      const b=canvas.getBoundingClientRect();
      center(g.ox+(0.5-dx/b.width)*canvas.width/zoom,g.oy+(0.5-dy/b.height)*canvas.height/zoom);
    }
    redraw();
  });
  canvas.addEventListener("pointercancel",()=>{gesture=null;redraw();});
  canvas.addEventListener("pointerup",e=>{
    const g=gesture;if(!g||g.pointer!==e.pointerId)return;
    gesture=null;if(!g.sketch)return;
    suppress=true;
    const xs=g.sketch.filter((_,i)=>i%2===0),ys=g.sketch.filter((_,i)=>i%2);
    if(xs.length<3||Math.min(Math.max(...xs)-Math.min(...xs),Math.max(...ys)-Math.min(...ys))<1){
      ui("alert").textContent="请按住画出完整边界。";redraw();return;
    }
    const x=(Math.min(...xs)+Math.max(...xs))/2,y=(Math.min(...ys)+Math.max(...ys))/2;
    add(x,y,hit(...preview(x,y)),g.sketch);redraw();
  });
  ui("list").onchange=()=>{
    current=ui("list").value;const n=all().find(m=>m.id===current);list();if(!n){redraw();return;}
    stop();choose("pick");if(plain)toggleRaw();
    ui("follow").checked=false;jump(n.field,n.sourceFrame);
    current=n.id;list();setZoom(Math.max(zoom,2));center(...preview(n.x,n.y));redraw();
    if(n.prior)ui("alert").textContent=hit(...preview(n.x,n.y),0)?
      "上次标记处有候选，请对照边界。":"上次标记处未检出候选。";
  };
  ui("remove").onclick=()=>{
    const id=current;if(!id)return;
    current="";
    if(prior.some(n=>n.id===id)){prior=prior.filter(n=>n.id!==id);sync();return;}
    save(notes.filter(n=>n.id!==id));
  };
  ui("export").onclick=()=>{
    const {settings}=snapshot();
    const data={schema:1,study:study.study,coordinateSystem:"native_pixel_centers_zero_based",
      savedStrategy:study.simpleAnalysis.strategy,previewStrategy:settings().strategy,
      frames:study.fields.map(f=>({key:f.key,width:f.width,height:f.height,locator:f.locator,
        observations:f.frames.map(fr=>({frame:fr.sourceFrame,detected:fr.objects.length}))})),
      notes:notes.filter(visible),referenceOnly:prior.map(({source,...row})=>row)};
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));
    a.download="GUV-试跑标记.json";a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
  };
  for(const t of tools)ui(t).onclick=()=>choose(t);
  ui("zoom").onchange=()=>setZoom(Number(ui("zoom").value));
  ui("follow").onchange=()=>redraw();
  ui("hide").onclick=toggleRaw;
  ui("detection").onclick=()=>view(true);ui("selection").onclick=()=>view(false);
  ui("view").hidden=ui("bar").hidden=false;
  view(!location.hash&&!params.has("topN"));
  if(prior.length)ui("alert").textContent="浅蓝虚线来自上次试跑，按原图位置对照。";
  return {get detection(){return original;},get plain(){return plain;},get zoom(){return zoom;},
    begin,overlay,coords,inspect,carry,view,get pending(){return waiting>0;}};
};
