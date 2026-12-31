"use strict";

// Native pixel centres are integers. The square review preview can have padding,
// so editing and fitting use the original frame and its own width and height.
window.GUVContourEditor=({state,model,stop,block,snapshot,save,viewport})=>{
  const $=key=>document.getElementById("ce-"+key);
  const dialog=document.getElementById("contour-editor"),button=document.getElementById("edit-contour");
  const add=document.getElementById("add-contour");
  const guidance="只画未编号的球。已有编号请用「补画本帧」。";
  const canvas=$("canvas"),ctx=canvas.getContext("2d"),side=canvas.width;
  const modes=Array.from($("modes").querySelectorAll("button"));
  const labels={previous:"沿用上一帧",circle:"手动画圆",free:"自由勾画",snap:"智能贴边",restore:"恢复自动结果"};
  const evidence="边缘支持度是沿轮廓具有一致边缘证据的采样比例，不能判断是否同一颗球。";
  const hints={
    adjust:"拖动内部移动轮廓，拖边缘微调。方向键移动 1 px，滚轮缩放。",
    circle:"从圆心按住拖到边缘，松开后可微调。",
    free:"按住沿边缘勾画，松开闭合轮廓。",
    pan:"拖动画面，滚轮缩放。点「定位」回到所选球。"
  };
  const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
  const center=points=>{
    let x0=Infinity,y0=Infinity,x1=-Infinity,y1=-Infinity;
    for(const [x,y] of points){x0=Math.min(x0,x);x1=Math.max(x1,x);y0=Math.min(y0,y);y1=Math.max(y1,y);}
    return [(x0+x1)/2,(y0+y1)/2,Math.max(x1-x0,y1-y0)/2];
  };
  const ring=([x,y],r)=>Array.from({length:96},(_,i)=>{
    const a=i*Math.PI/48;
    return [x+r*Math.cos(a),y+r*Math.sin(a)];
  });
  let session;
  const edits=s=>[...(s.draft?.method?[s.draft]:[]),...s.results.filter(row=>s.keep.has(row.frame))];
  const focus=s=>s.results.find(row=>row.frame===s.show)||s.draft;
  const valid=(s,p)=>p?.length>=3&&p.length<=1024&&p.every(([x,y])=>
    x>=0&&y>=0&&x<=s.field.width-1&&y<=s.field.height-1);
  const area=points=>{
    let sum=0;
    for(let i=0,j=points.length-1;i<points.length;j=i++)
      sum+=points[j][0]*points[i][1]-points[i][0]*points[j][1];
    return Math.abs(sum)*.5;
  };
  const note=(text,error=false)=>{
    $("progress").textContent=text;
    $("progress").toggleAttribute("data-error",error);
  };
  function refresh(){
    const {field,time,id}=state,fr=field.frames[time],source=document.getElementById("contour-source");
    const edit=fr?.manualContours?.[id];
    const old=model.online&&!(field.regionFluorescence?.version>=3);
    source.hidden=!id||!edit&&!old;
    source.textContent=old?"此版缺少全轮廓测量，请先用新版完成全段分析。":
      edit?"轮廓来源 · "+GUVSignalColumns.outlineSource(fr,id)+(field.circleSize&&!edit.circle?" · 按人工轮廓面积计算等效直径":""):"";
    button.hidden=!model.online||!id;
    button.textContent=fr?.lookup.has(id)?"修正轮廓":"补画本帧";
    const reason=old?source.textContent:!(field.width>0&&field.height>0)?"原图尺寸缺失，无法勾画。":block();
    button.disabled=!!reason;
    button.title=reason||"从原图手绘、智能贴边或沿用上一帧。保存为新版本，保留原有编号和排除记录。";
    if(add){
      add.hidden=!model.online||!fr;
      add.disabled=!!reason;
      add.dataset.tip=reason||guidance;
    }
  }
  async function request(s,action,extra={}){
    const response=await fetch("review-api/contour-preview",{
      method:"POST",headers:{"Content-Type":"application/json"},signal:s.abort.signal,
      body:JSON.stringify({...s.target,action,...extra})
    });
    const result=await response.json();
    if(!response.ok)throw Error(result.message||result.error||"读取轮廓失败。");
    return result;
  }
  // Existing outlines are a read-only reference while drawing a new ID.
  // Convert preview geometry once per frame, never during a pointer move.
  function detectedOutlines(field,frame){
    if(!frame?.objects.length||typeof Path2D==="undefined")return null;
    const path=new Path2D(),ratio=field.native/window.GUV_STUDY.preview;
    const nativePixel=x=>(x+.5)*ratio-.5;
    for(const row of frame.objects){
      const manual=frame.manualContours?.[row[0]]?.points;
      const poly=row[19]!=null?(row[21]??row[10]):row[10];
      if(manual?.length){
        path.moveTo(...manual[0]);
        for(let i=1;i<manual.length;i++)path.lineTo(...manual[i]);
      }else if(field.circleSize&&row[18]?.[2]>0){
        const [x,y,r]=row[18];
        path.moveTo(x+r,y);path.arc(x,y,r,0,Math.PI*2);
      }else if(poly?.length>=6&&ratio>0){
        path.moveTo(nativePixel(poly[0]),nativePixel(poly[1]));
        for(let i=2;i+1<poly.length;i+=2)path.lineTo(nativePixel(poly[i]),nativePixel(poly[i+1]));
      }else continue;
      path.closePath();
    }
    return path;
  }
  function paint(s){
    const {image,x,y,scale}=s;
    const proposal=s.drag?.points||focus(s)?.points,box=$("size");
    box.hidden=!proposal||proposal.length<3;
    if(!box.hidden){
      const f=s.field,unit=f.spatialUnit||"px",a=area(proposal)*(f.pixelScale||1)**2;
      const fr=f.frames.find(r=>r.sourceFrame===s.show),o=fr?.lookup.get(s.target.id);
      const old=o?.[f.circleSize?4:20],d=2*Math.sqrt(a/Math.PI);
      const delta=old>0?(d/old-1)*100:null;
      const suffix=delta==null?"原先无有效直径":("原值 "+old.toFixed(2)+" "+unit+"  ·  "+(delta>0?"+":"")+delta.toFixed(1)+"%");
      box.textContent="预览直径 "+d.toFixed(2)+" "+unit+"  ·  面积 "+a.toFixed(2)+" "+unit+"²"+(s.target.create?"":"\n"+suffix);
    }
    ctx.fillStyle="#061017";ctx.fillRect(0,0,side,side);
    if(!image){
      ctx.textAlign="center";ctx.font="26px system-ui";ctx.fillStyle="#d5eff0";
      ctx.fillText(s.failed?"图像不可用":"正在读取原图…",side/2,side/2);
      return;
    }
    ctx.save();ctx.translate(side/2,side/2);ctx.scale(scale,scale);ctx.translate(-x,-y);
    ctx.imageSmoothingEnabled=scale<10;
    ctx.drawImage(image,-.5,-.5,s.field.width,s.field.height);
    if($("overlay").checked){
      if(s.detected){
        ctx.strokeStyle="#63c5ffbe";ctx.lineWidth=1.6/scale;ctx.stroke(s.detected);
      }
      function outline(points,color,dashed){
        if(!points?.length)return;
        ctx.beginPath();ctx.moveTo(...points[0]);
        for(let i=1;i<points.length;i++)ctx.lineTo(...points[i]);
        ctx.closePath();
        ctx.setLineDash(dashed?[10/scale,8/scale]:[]);
        ctx.strokeStyle="#031617a8";ctx.lineWidth=5/scale;ctx.stroke();
        ctx.strokeStyle=color;ctx.lineWidth=2.7/scale;ctx.stroke();
      }
      if(s.show===s.target.frame&&s.original&&(s.draft!==s.original||s.drag?.points))
        outline(s.original.points,"#fbd884",true);
      outline(s.drag?.points||focus(s)?.points,"#60ffcf",false);
    }
    ctx.restore();
  }
  function locate(s){
    const p=focus(s)?.points||s.previous?.points||s.original?.points;
    const [x,y,r]=p?.length?center(p):s.fallback;
    s.x=x;s.y=y;s.scale=side/Math.max(22,Math.min(s.fullSize,5.2*r));
    paint(s);
  }
  function startView(s){
    const view=s.target.create&&viewport?.();
    if(!(view?.zoom>1&&view.center?.every(Number.isFinite)))return locate(s);
    s.x=clamp(view.center[0],0,s.field.width-1);
    s.y=clamp(view.center[1],0,s.field.height-1);
    s.scale=side/s.fullSize*view.zoom;
    paint(s);
  }
  function zoom(s,factor,[px,py]=[0,0]){
    const scale=clamp(s.scale*factor,side/s.fullSize,side/8);
    s.x=clamp(s.x+px*(1/s.scale-1/scale),0,s.field.width-1);
    s.y=clamp(s.y+py*(1/s.scale-1/scale),0,s.field.height-1);
    s.scale=scale;paint(s);
  }
  function controls(s){
    const anchor=s.show===s.target.frame,ready=s.loaded&&!!s.image&&!s.busy;
    const editing=anchor&&ready,canFit=editing&&!!s.draft?.points;
    const n=edits(s).length;
    $("center").textContent=s.target.create&&!s.draft?"全图":"定位";
    $("previous").hidden=!!s.target.create;
    $("previous").disabled=!editing||!s.previous;
    $("snap").disabled=!canFit;
    $("run").disabled=!canFit||!(+$("before").value||+$("after").value);
    $("restore").hidden=!s.edited;
    $("restore").disabled=!editing||s.draft?.method==="restore";
    $("undo").disabled=!editing||!s.history.length;
    $("save").disabled=!ready||!n||!!s.drag;
    $("save").textContent=s.busy==="save"?"正在重测…":"保存新版本并重测"+(n?" · "+n+" 帧":"");
    $("close").disabled=s.busy==="save";
    $("channel").disabled=!!s.busy;
    $("before").disabled=$("after").disabled=!editing;
    $("frame").textContent="第 "+s.show+" 帧"+(!anchor?" · 预览":"");
    $("line").textContent=!s.loaded?"":!anchor?(s.keep.has(s.show)?"实线 · 已勾选":"实线 · 未勾选"):
      !s.draft?.points?(s.draft?s.restoreLabel:s.target.create?"":"本帧缺测"):s.draft===s.original?"实线 · 当前轮廓":"实线 · 拟保存";
    $("old").hidden=!$("overlay").checked||(s.target.create?!s.detected:!anchor||!s.original||s.original===s.draft);
    for(const el of modes){
      el.disabled=!ready||!anchor&&el.dataset.mode!=="pan"||el.dataset.mode==="adjust"&&!s.draft?.points;
      el.setAttribute("aria-pressed",String(el.dataset.mode===(anchor?s.mode:"pan")));
    }
    canvas.style.cursor=!anchor||s.mode==="pan"?"grab":s.mode==="adjust"?"move":"crosshair";
    $("instruction").textContent=!anchor?"预览邻帧。点下方锚点帧返回编辑。":
      s.target.create&&s.mode==="circle"?"滚轮放大，拖动画圆。":hints[s.mode];
    for(const el of $("results").querySelectorAll("button,input")){
      el.disabled=!!s.busy;
      if(el.matches("button"))el.setAttribute("aria-current",String(+el.dataset.frame===s.show));
    }
  }
  async function showImage(s,frame){
    const key=++s.sequence;
    s.show=frame;s.failed=false;s.image=null;s.drag=null;s.detected=null;
    controls(s);paint(s);
    try{
      const data=await request(s,"image",{frame,channel:+$("channel").value});
      if(session!==s||key!==s.sequence)return;
      const image=new Image();
      const loaded=new Promise((ok,fail)=>{
        image.onload=ok;image.onerror=()=>fail(Error("原图解码失败，请重试。"));
      });
      image.src=data.image;
      await loaded;
      if(session!==s||key!==s.sequence)return;
      if(data.width!==s.field.width||data.height!==s.field.height)
        throw Error("原图尺寸与项目不一致，不能修改。");
      if(s.target.create)s.detected=detectedOutlines(s.field,s.field.frames.find(fr=>fr.sourceFrame===frame));
      s.image=image;controls(s);paint(s);
    }catch(e){
      if(session!==s||key!==s.sequence)return;
      s.failed=true;note(e.message,true);controls(s);paint(s);
    }
  }
  function clearResults(s){
    s.results=[];s.keep.clear();$("results").replaceChildren();$("warning").textContent="";
  }
  function setDraft(s,row,undo=false){
    if(!undo){s.history.push(s.draft);if(s.history.length>50)s.history.shift();}
    clearResults(s);s.draft=row;
    s.mode=row?.points?"adjust":"circle";
    $("overlay").checked=true;
    note(row?.method==="restore"?s.restoreNote:row?.method?labels[row.method]+" · 未保存":
      row?"已回到原轮廓。":s.target.create?"保存后加入名单，按统计范围计入。":"本帧缺测，先沿用上一帧或勾画轮廓。");
    controls(s);paint(s);
  }
  function frameOptions(id,total){
    const sel=$(id);
    sel.replaceChildren(...Array.from({length:1+Math.min(total,5)},(_,i)=>new Option(String(i),String(i))));
    sel.value=String(Math.min(2,total));
  }
  function fallbackView(field,time,id){
    const fullSize=Math.max(field.width,field.height);
    const full=[(field.width-1)/2,(field.height-1)/2,fullSize/5];
    if(!id)return full;
    const near=field.series.nearest(id,time),obj=near>=0?field.frames[near].lookup.get(id):null;
    return obj?[obj[1],obj[2],(obj[4]||obj[23]||20)/(2*(field.pixelScale||1))]:full;
  }
  async function open(create=false){
    if(session||!model.online||block()||(create?add.disabled:button.disabled||!state.id))return;
    stop();
    const {field,time}=state,frame=field.frames[time].sourceFrame,id=create?"":state.id;
    const fullSize=Math.max(field.width,field.height);
    const fallback=fallbackView(field,time,id);
    const target={field:field.key,frame,id};
    if(create)target.create=true;
    const s=session={target,field,show:frame,abort:new AbortController(),sequence:0,
      history:[],results:[],keep:new Set(),draft:null,mode:"circle",snapshot:snapshot(),fallback,fullSize,
      x:fallback[0],y:fallback[1],scale:side/fullSize,busy:"open"};
    const isNewTrack=field.manualTrackIds?.includes(id);
    const last=isNewTrack&&field.series.nearest(id,time)<0;
    const added=isNewTrack||field.frames[time].manualContours?.[id]?.original===null;
    s.restoreLabel=last?"撤销添加":added?"撤销补画":"恢复自动结果";
    s.restoreNote=last?"保存后将移除此编号。":added?"将撤销本帧补画。":"将撤回本帧的人工修正。原本缺测时，保存后恢复缺测。";
    $("restore").textContent=s.restoreLabel;
    document.getElementById("contour-title").textContent=create?"画新球":field.frames[time].lookup.has(id)?"修正轮廓":"补画本帧";
    $("old").textContent=create?"蓝线 · 已有编号":"虚线 · 原轮廓";
    $("old").classList.toggle("ce-existing",create);
    const locator=field.locator??field.primary??0;
    const options=new Map((field.channels||[]).map(ch=>[ch.id,ch.name]));
    if(field.brightfield===locator)options.set(locator,field.brightfieldLabel||"明场");
    if(!options.has(locator))options.set(locator,"通道 "+(locator+1));
    const name=options.get(locator);
    $("channel").replaceChildren(...Array.from(options,([n,text])=>new Option(text+(n===locator?" · 定位":""),n)));
    $("channel").value=String(locator);$("overlay").checked=true;
    $("snap").title="在 "+name+" 原图上优先找膜环亮峰或暗谷，单侧阶跃取梯度。更换显示通道不改变定位通道。"+evidence;
    const showTarget=()=>{$("info").textContent=[field.label,s.target.id,"第 "+frame+" 帧"].filter(Boolean).join(" · ");};
    showTarget();
    $("note").textContent=create?guidance:model.excludedFrame(field,time,id)?
      "本帧已排除。保存后如需计入，请点「恢复本帧」。":"保留编号、筛选条件和排除记录。";
    $("note").dataset.tip="贴边与重追使用 "+name+"。"+(model.confirmed?"新版本将重建正式统计。":"确认前仅更新实测和初步统计。")+
      "全量重跑从自动候选开始，不沿用人工轮廓。";
    $("neighbors").open=false;$("neighbors").hidden=field.frames.length<2;
    frameOptions("before",time);frameOptions("after",field.frames.length-time-1);
    clearResults(s);note("读取原图和轮廓…");dialog.showModal();
    const image=showImage(s,frame);
    try{
      const data=await request(s,"open");
      if(session!==s)return;
      if(create){
        // ID allocation belongs to the desktop session, including on empty fields.
        if(typeof data.id!=="string"||!data.id.startsWith(field.key+"_G")||!/^[0-9]+$/.test(data.id.slice(field.key.length+2))||
            field.series.has(data.id)||data.current||data.previous||data.edited)throw Error("新编号不可用，请重新打开。");
        s.target.id=data.id;showTarget();
      }
      s.original=s.draft=data.current;s.previous=data.previous;s.edited=data.edited;
      s.mode=s.draft?"adjust":"circle";
      $("previous").title=s.previous?"复制第 "+s.previous.frame+" 帧轮廓，可继续微调。":"上一帧没有同一编号的可用轮廓。";
      startView(s);await image;
      if(session!==s)return;
      s.loaded=true;
      if(!s.failed)note(create?"保存后加入名单，按统计范围计入。":s.draft?"在原图上检查边缘，修改后再保存。":s.previous?"本帧缺测，可先沿用上一帧再智能贴边。":"本帧缺测，请画圆或自由勾画。");
    }catch(e){if(session===s)note(e.message,true);}
    finally{if(session===s){s.busy=null;controls(s);}}
  }
  function close(){
    const s=session;
    if(!s||s.busy==="save")return;
    if(edits(s).length&&!window.confirm(window.GUVLocale?.translate("放弃尚未保存的轮廓修改？")??"放弃尚未保存的轮廓修改？"))return;
    session=null;s.abort.abort();dialog.close();
  }
  button.onclick=()=>open();
  if(add)add.onclick=()=>open(true);
  $("close").onclick=close;
  dialog.oncancel=e=>{e.preventDefault();close();};
  $("channel").onchange=()=>showImage(session,session.show);
  $("overlay").onchange=()=>{controls(session);paint(session);};
  $("center").onclick=()=>locate(session);
  $("minus").onclick=()=>zoom(session,.75);
  $("plus").onclick=()=>zoom(session,4/3);
  for(const el of modes)el.onclick=()=>{session.mode=el.dataset.mode;controls(session);};
  $("previous").onclick=()=>{
    const s=session;
    setDraft(s,{points:s.previous.points,circle:s.previous.circle,frame:s.target.frame,method:"previous"});locate(s);
  };
  $("undo").onclick=()=>{const s=session;setDraft(s,s.history.pop(),true);locate(s);};
  $("restore").onclick=()=>setDraft(session,{frame:session.target.frame,method:"restore"});
  $("before").onchange=$("after").onchange=()=>{clearResults(session);controls(session);};
  function offset(e){
    const r=canvas.getBoundingClientRect();
    return [((e.clientX-r.left)/r.width-.5)*side,((e.clientY-r.top)/r.height-.5)*side];
  }
  function native(s,e){
    const [x,y]=offset(e);
    return [s.x+x/s.scale,s.y+y/s.scale];
  }
  const distance=(a,b)=>Math.hypot(a[0]-b[0],a[1]-b[1]);
  function manual(s,points,circle){
    if(!valid(s,points)){note("轮廓超出原图或点数不够，请在图内重新勾画。",true);paint(s);return;}
    const r=center(points)[2];
    if(r<2||area(points)<4){note("轮廓过小，请放大后重新勾画。",true);paint(s);return;}
    setDraft(s,{frame:s.target.frame,points,circle,method:circle?"circle":"free"});
  }
  function adjust(s,drag,p){
    const points=s.draft.points,[x,y,r]=drag.center;
    const dx=p[0]-drag.start[0],dy=p[1]-drag.start[1];
    if(!drag.edge)return points.map(([a,b])=>[a+dx,b+dy]);
    if(s.draft.circle)return ring([x,y],Math.max(2,r+distance(p,[x,y])-distance(drag.start,[x,y])));
    // Move only a short arc around the grabbed point, tapering at both ends.
    const span=Math.max(2,r*.4);
    return points.map(([a,b])=>{
      const w=Math.exp(-(((a-drag.edge[0])**2+(b-drag.edge[1])**2)/(span*span)));
      return [a+w*dx,b+w*dy];
    });
  }
  canvas.addEventListener("wheel",e=>{
    e.preventDefault();if(session&&!session.drag)zoom(session,e.deltaY>0?.83:1/.83,offset(e));
  },{passive:false});
  canvas.onpointerdown=e=>{
    const s=session;
    if(!s||s.busy||!s.image||s.drag||!s.loaded||e.button!==0)return;
    const mode=s.show===s.target.frame&&!e.shiftKey?s.mode:"pan",start=native(s,e);
    const drag=s.drag={mode,start,at:offset(e),id:e.pointerId,x:s.x,y:s.y};
    if(mode!=="pan")$("overlay").checked=true;
    if(mode==="free")drag.points=[start];
    if(mode==="adjust"){
      const points=s.draft.points;
      drag.center=center(points);
      const near=points.reduce((a,b)=>distance(a,start)<distance(b,start)?a:b);
      if(distance(near,start)<Math.min(30/s.scale,drag.center[2]*.45))drag.edge=near;
    }
    canvas.setPointerCapture(e.pointerId);controls(s);
  };
  canvas.onpointermove=e=>{
    const s=session,d=s?.drag;
    if(!d||d.id!==e.pointerId)return;
    const p=native(s,e);
    if(d.mode==="pan"){
      const at=offset(e);
      s.x=clamp(d.x+(d.at[0]-at[0])/s.scale,0,s.field.width-1);
      s.y=clamp(d.y+(d.at[1]-at[1])/s.scale,0,s.field.height-1);
    }else if(d.mode==="circle")d.points=ring(d.start,distance(d.start,p));
    else if(d.mode==="adjust")d.points=adjust(s,d,p);
    else if(distance(p,d.points.at(-1))>=Math.max(.2,2/s.scale)){
      if(d.points.length>=1024)d.points=d.points.filter((_,i)=>i%2===0);
      d.points.push(p);
    }
    paint(s);
  };
  canvas.onpointerup=e=>{
    const s=session,d=s?.drag;
    if(!d||d.id!==e.pointerId)return;
    canvas.onpointermove(e);s.drag=null;
    if(d.points&&(d.mode!=="adjust"||distance(offset(e),d.at)>1))
      manual(s,d.points,d.mode==="circle"||d.mode==="adjust"&&s.draft.circle);
    controls(s);
  };
  canvas.onlostpointercapture=canvas.onpointercancel=e=>{
    if(session?.drag&&session.drag.id===e.pointerId){
      session.drag=null;controls(session);paint(session);
    }
  };
  dialog.onkeydown=e=>{
    const s=session;
    if(!s||s.busy||s.drag||s.show!==s.target.frame)return;
    if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="z"){e.preventDefault();$("undo").click();return;}
    if(e.target.closest("select,input")||!s.draft?.points||!s.image)return;
    const delta={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if(!delta)return;
    e.preventDefault();
    manual(s,s.draft.points.map(([x,y])=>[x+delta[0],y+delta[1]]),s.draft.circle);
  };

  function proposals(s,frames,warnings){
    clearResults(s);
    const nodes=$("results"),anchor=s.target.frame;
    function add(frame,text){
      const line=document.createElement("div"),view=document.createElement("button");
      view.type="button";view.textContent=text;view.dataset.frame=frame;
      view.onclick=()=>{if(s.show!==frame)showImage(s,frame);};
      line.append(view);nodes.append(line);
      return line;
    }
    s.results=frames.filter(f=>f.frame!==anchor&&valid(s,f.points)).sort((a,b)=>a.frame-b.frame);
    if(s.results.length)add(anchor,"返回第 "+anchor+" 帧 · 锚点");
    for(const row of s.results){
      const label=document.createElement("label"),input=document.createElement("input");
      const index=s.field.frames.findIndex(f=>f.sourceFrame===row.frame),fr=s.field.frames[index];
      const tag=model.excludedFrame(s.field,index,s.target.id)?"已排除":fr.manualContours?.[s.target.id]?"已有人工修正":
        fr.lookup.has(s.target.id)?"已有轮廓":"缺测";
      input.type="checkbox";input.setAttribute("aria-label","保留第 "+row.frame+" 帧");
      input.onchange=()=>{
        if(input.checked)s.keep.add(row.frame);else s.keep.delete(row.frame);
        controls(s);
      };
      label.append(input," 保留");
      const view=add(row.frame,"第 "+row.frame+" 帧 · "+tag);
      view.append(label);
      view.title="勾选后此帧将使用新轮廓。"+(Number.isFinite(row.confidence)?"边缘支持度 "+Math.round(100*row.confidence)+"%。"+evidence:"");
    }
    $("warning").textContent=warnings.join(" ");
  }
  async function fit(action){
    const s=session,snap=action==="snap";
    if(!s?.draft?.points||s.busy)return;
    s.busy=action;controls(s);note(snap?"正在定位通道原图上查找边缘…":"正在检查邻帧边缘…");
    try{
      const {points,circle}=s.draft;
      const {frames,warnings=[]}=await request(s,action,{points,circle:!!circle,
        before:snap?0:+$("before").value,after:snap?0:+$("after").value});
      if(session!==s)return;
      if(snap){
        const row=frames.find(f=>f.frame===s.target.frame);
        if(!row||!valid(s,row.points))throw Error(warnings.join(" ")||"未找到可靠边缘，保留当前轮廓。");
        setDraft(s,{points:row.points,circle:row.circle,frame:row.frame,method:"snap"});
        note("已贴边"+(Number.isFinite(row.confidence)?" · 边缘支持度 "+Math.round(100*row.confidence)+"%。"+evidence:"。")+(warnings.join(" ")||"请对照原图检查。"));
      }else{
        proposals(s,frames,warnings);
        note(s.results.length?"可预览 "+s.results.length+" 帧。勾选后才替换邻帧轮廓。":"未找到可靠的邻帧轮廓，当前修改仍可保存。");
      }
    }catch(e){if(s===session)note(e.message,true);}
    finally{if(session===s){s.busy=null;controls(s);}}
  }
  $("run").onclick=()=>fit("propagate");
  $("snap").onclick=()=>fit("snap");
  $("neighbors").ontoggle=()=>{
    const s=session;
    if(!$("neighbors").open&&s&&s.show!==s.target.frame&&!s.busy)showImage(s,s.target.frame);
  };
  $("save").onclick=async()=>{
    const s=session;
    if(!s||s.busy||!edits(s).length)return;
    const rows=edits(s).map(({points,circle,frame,method})=>method==="restore"?{frame,method}:
      {frame,method:method||"propagate",points,circle:!!circle});
    if(snapshot()!==s.snapshot){note("项目设置或名单已有变化，请关闭并重新核对。",true);return;}
    const reason=block();
    if(reason){note(reason,true);return;}
    s.busy="save";controls(s);note("按原图重新测量，正在另存新版本…");
    // Make the existing job cancellation action accessible inside the modal.
    const progress=document.getElementById("review-progress");
    const oldParent=progress?.parentNode,after=progress?.nextSibling;
    if(oldParent)dialog.insertBefore(progress,dialog.lastElementChild);
    try{
      await save({...s.target,edits:rows},msg=>note(msg));
      note("已保存，正在打开修正版…");
    }catch(e){s.busy=null;controls(s);note(e.message,true);}
    finally{if(oldParent)oldParent.insertBefore(progress,after);}
  };
  return {refresh};
};
