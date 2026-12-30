"use strict";
(() => {
  const study=window.GUV_STUDY, get=id=>document.getElementById(id);
  if (!study?.fields?.length) {get("guide").textContent="未读取到数据，请保留完整的项目目录。";return;}
  if (!study.simpleAnalysis) {location.replace("index.html");return;}
  GUVMountExpertControls(get("expert-controls"));
  const fields=study.fields, trial=study.previewOnly, cfg=study.simpleAnalysis, canvas=get("canvas"), ctx=canvas.getContext("2d");
  const online=location.protocol==="http:" && location.hostname==="127.0.0.1";
  const profiles={legacy:"传统匹配",conservative:"严格匹配",adaptive:"允许更大位移与尺寸变化"};
  const flow=window.GUVReviewFlow(study),params=new URLSearchParams(location.search);
  const output=params.get("shapeOutput");
  function carryOutput(q){
    if(["off","basic","cluster"].includes(output))q.set("shapeOutput",output);
    for(const key of ["events","eventChange","eventGap","eventFrames","eventOverlap"])
      if(params.has(key))q.set(key,params.get(key));
  }
  const planner=GUVWorkspace.planner(get("apply-impact"));
  const bars=GUVWorkspace.diameterBars(["lo","hi"],["loBar","hiBar"]);
  const workers=get("trial-workers");
  workers.value=GUVWorkspace.parameter(params,"workers",cfg.workers,1,32,10);
  workers.parentElement.hidden=!online;
  const settingsKeys=["regionWidths","fit","clear","clearStrictness","ranges","lo","hi","cohort","strategy","relink","topN","quality","stability"];
  const incoming=settingsKeys.some(k=>params.has(k));
  const draft=incoming&&params.get("resumeDraft")!=="1"?null:flow.read()?.draft;
  let initialBands=draft?.regionWidths||flow.def.regionWidths;
  if(params.has("regionWidths"))try{const w=JSON.parse(params.get("regionWidths"));if(GUVBands.valid(w))initialBands=w;}catch{}
  const bands=GUVBands.panel(get("top-panel"),initialBands,(_,ok)=>{
    draftChanged();
  },draw);
  const ranges=Object.fromEntries(Object.entries(flow.def.ranges).map(([k,v])=>[k,(draft?.ranges?.[k]||v).slice()]));
  for(const f of fields)ranges[f.spatialUnit]??=(f.smartSizeRange||[0,0]).slice();
  if(params.has("ranges"))try{const rs=JSON.parse(params.get("ranges"));for(const u in ranges){
    const r=rs?.[u];if(Array.isArray(r)&&r.length===2&&r.every(n=>Number.isFinite(n)&&n>=0)&&(!r[1]||r[0]<=r[1]))ranges[u]=r.slice();
  }}catch{}
  let field,frame,ratio,frameImage,selected=null,wanted=null,generation=0,rows=[],busy=false,playing=null;
  let idFrames=[],certain=[],selection=null,replay=null;
  let ranked=null,rankKey="",rankIds=null,badTop=false,initialTop=draft?draft.topN:flow.def.topN;
  if(params.has("topN")){
    const rule=GUVReliable.parse(params.get("topN"));
    if(rule===undefined)badTop=true;else initialTop=rule;
  }
  let initialQuality=draft?.quality||flow.def.quality;
  if(params.has("quality"))try{const p=JSON.parse(params.get("quality"));if(GUVQuality.valid(p))initialQuality=p;}catch{}
  const top=GUVReliable.controls(initialTop,()=>{refresh();draftChanged();},()=>{
    get("trial-reset").hidden=false;
    flow.incomplete();get("tuning-version").textContent=top.error();
  },initialQuality);
  const rankTable=GUVReliable.table((id,t)=>{
    wanted=id;
    if(rows.some(r=>Math.abs(r.id)===id)){refresh();return;}
    const i=field.frames.findIndex(fr=>fr.sourceFrame===t);if(i>=get("frame").options.length)get("subset").checked=false;timeline(t);
  });
  let linkedSettings=draft?.relink||flow.def.relink,badRelink=false;
  if(params.has("relink")){
    try{const v=JSON.parse(params.get("relink"));if(!GUVRelink.valid(v))throw Error();linkedSettings=v;}
    catch{badRelink=true;}
  }
  const askedMode=params.get("stability"),initialMode=GUVStability.valid(askedMode)?askedMode:(draft?.stability||flow.def.stability);
  get("stability-mode").value=initialMode;
  const showStrength=GUVStability.strengthControl(thresholds=>{
    relink.set(thresholds);
    syncStrength();identities();advanced.keyList();advanced.pending();refresh(selected?rows.indexOf(selected):-1);draftChanged();
  });
  function syncStrength(){
    const mode=get("stability-mode").value;
    showStrength(mode,relink.settings());
    get("stability-guide").textContent=flow.def.strategy.drift_tracking?"漂移追踪沿用已保存的编号。修改接回或匹配设置后，应用时重新追踪。":GUVStability.hint(mode)+"。大小、清晰度和已保存的接回证据可即时预看。更换找球或轮廓方案可先试跑 3–10 帧；应用时先核对已有接回证据。";
    get("waiting-key").hidden=mode==="off";
  }
  const relink=GUVRelink.panel(linkedSettings,()=>{
    const keep=selected?rows.indexOf(selected):-1;
    syncStrength();identities();advanced.keyList();advanced.pending();refresh(keep);draftChanged();
  },(t,id)=>{
    const i=field.frames.findIndex(fr=>fr.sourceFrame===t);if(i<0)return;
    wanted=id;if(i>=get("frame").options.length)get("subset").checked=false;
    timeline(t);
  },()=>{get("fit").value=field.trackingProfile.selected;get("fit").dispatchEvent(new Event("change",{bubbles:true}));},
  ()=>{flow.incomplete();get("trial-reset").hidden=false;get("tuning-version").textContent="本版项目 · "+study.study+" · 断轨参数输入尚未完成";});
  const advanced=window.GUVAdvanced(study,{
    context:()=>({field,frame,selected,idFrames,alternate:field?actualFit()!==field.trackingProfile.selected:false,
      relinkChanged:!!replay?.changed,range:field?ranges[field.spatialUnit]:null}),
    refresh:()=>{if(frame)refresh();},
    jump:t=>{
      const i=field.frames.findIndex(f=>f.sourceFrame===t);if(i<0)return;
      if(i>=get("frame").options.length)get("subset").checked=false;
      timeline(t);
    }
  },draft);
  for(const id of ["detection_policy","candidate_mode","segmentation_strategy","area_boundary"]){
    get("method-controls").append(get(id).closest("label"));
  }
  const showTarget=window.GUVTargetHelp(get,get("clear"),()=>{
    advanced.pending();refresh(selected?rows.indexOf(selected):-1);draftChanged();
  });
  get("title").textContent=trial?"试跑预览":"高级设置";
  get("results").hidden=!flow.confirmed;
  get("return-review").textContent=trial?"查看逐球记录":"返回复核";
  get("applyFull").textContent=trial?"运行全段并复核":"继续复核";
  get("clear").checked=params.has("clear")?params.get("clear")==="1":draft?.clearOnly??flow.def.clearOnly;
  const requestedLevel=params.get("clearStrictness");
  get("clear-strictness").value=GUVStrict.valid(requestedLevel)?requestedLevel:(draft?.clearStrictness||flow.def.clearStrictness);
  get("clear-strictness").disabled=!get("clear").checked;
  const shape=o=>GUVStrict.evaluate(o[24],get("clear-strictness").value);
  get("fit").value=params.get("fit")||draft?.trackingFit||cfg.trackingFit;
  if(!get("fit").value)get("fit").value="recommended";
  get("subset").checked=!!trial;get("n").value=GUVWorkspace.parameter(params,"trialFrames",cfg.trialFrames,3,10,5);
  for(const f of fields)get("field").add(new Option(f.source+" · "+f.label,f.key));
  if(fields.some(f=>f.key===params.get("field")))get("field").value=params.get("field");
  const origin=fields[get("field").selectedIndex];
  for(const [i,k] of ["lo","hi"].entries()){
    const n=Number(params.get(k));if(params.has(k)&&Number.isFinite(n)&&n>=0)ranges[origin.spatialUnit][i]=n;
  }
  get("applyFull").hidden=!online;get("applyTrial").hidden=!online;
  if(!online)get("status").textContent="离线预览。要应用参数，请从 GUV Studio 打开此项目。";
  if(advanced.invalid.length)get("status").textContent+=" "+advanced.invalid.join("、")+"参数无效，已使用项目内的设置。";
  if(badRelink)get("status").textContent+=" 传入的断轨参数无效，已恢复保存的设置。";
  if(requestedLevel!==null&&!GUVStrict.valid(requestedLevel))get("status").textContent+=" 传入的严格度无效，已使用项目的设置。";
  if(badTop)get("status").textContent+=" 优选规则无效，已恢复保存的设置。";
  if(location.hash==="#top-panel"){get("top-panel").open=true;requestAnimationFrame(()=>get("top-panel").scrollIntoView({block:"start"}));}
  function describe(o,i) {
    const id=idFrames[get("frame").selectedIndex][i],why=selection.reason(o),reasons=why?[why]:[];
    const saved=Number(o[0].split("_G").at(-1))*(o[8]==="身份待定"?-1:1);
    return {o,id,reasons,pending:id<0,stable:false,changed:id!==saved};
  }
  function name(id){return field.key+"_G"+String(Math.abs(id)).padStart(2,"0");}
  function circle(o){
    const c=o[18];
    return field.circleSize&&o[4]>0&&Array.isArray(c)&&c.length>=3&&c.slice(0,3).every(Number.isFinite)&&c[2]>0?c:null;
  }
  function point(o){const c=circle(o);return [((c?c[0]:o[1])+.5)*ratio-.5,((c?c[1]:o[2])+.5)*ratio-.5];}
  function radius(o){const c=circle(o);return c?c[2]*ratio:Math.max(3,((o[23]||o[20]||0)/field.pixelScale)*ratio/2);}
  function actualFit(){const v=get("fit").value;return v==="recommended"?(field.simpleFits?.recommended||field.trackingProfile.selected):v;}
  function identities(){
    const cache=field.simpleFits,chosen=actualFit();
    const hold=GUVRelink.keepSaved(field,flow.def.strategy)||advanced.strategy().drift_tracking===true;
    if(!hold&&cache&&chosen!==cache.current&&cache.profiles[chosen])idFrames=cache.profiles[chosen];
    else idFrames=GUVReliable.idsFrom(field);
    replay=GUVRelink.evaluate(field,idFrames,relink.settings(),chosen!==field.trackingProfile.selected,flow.def.relink,chosen,hold);
    idFrames=replay.ids;relink.update(field,replay);
    certain=field.frames.map((fr,t)=>new Set(idFrames[t].filter((id,i)=>id>0&&(!get("clear").checked||shape(fr.objects[i]).keep))));
  }
  const measurable=r=>GUVReliable.diameter(r.o,field.circleSize)>0&&GUVReliable.area(r.o,field.circleSize)>0;
  const check=trial&&window.GUVTrialCheck?GUVTrialCheck({
    study,canvas,ctx,stop,redraw:draw,hit:nearest,
    snapshot:()=>({field,frame,index:get("frame").selectedIndex,ratio,rows,wanted,selected,
      point,name,measured:measurable,image:frameImage,settings}),
    jump(key,t){
      if(field.key!==key){get("field").value=key;showField();}
      wanted=null;get("subset").checked=false;timeline(t);
    }
  }):null;
  function draw(){
    if(!frame)return;
    check?.begin();
    const inspect=check?.detection,z=check?.zoom||1;
    ctx.fillStyle="#101b19";ctx.fillRect(0,0,canvas.width,canvas.height);
    if(frameImage)ctx.drawImage(frameImage,0,0);
    else{ctx.fillStyle="white";ctx.fillText(window.GUVLocale?.translate("定位图正在读取，或此帧缺少图像")||"定位图正在读取，或此帧缺少图像",15,24);}
    if(check?.plain){check.overlay();return;}
    for (const r of rows) {
      if (!inspect && r.reasons.length && !get("excluded").checked) continue;
      const o=r.o,poly=o[21]||o[10],fit=circle(o);
      ctx.strokeStyle=selected===r?"#69dafa":inspect?(measurable(r)?"#5ae3a2":"#ffb14c"):selection.pending?"#b2bdba":selection.held.has(o)?"#f5b65a":r.reasons.length?"#e88085":r.pending?"#ffce63":"#5ae3a2";
      ctx.setLineDash(inspect?(measurable(r)?[]:[4/z,3/z]):r.reasons.length?[3,2]:r.pending?[5,2]:field.circleSize&&!fit?[2,3]:[]);
      ctx.lineWidth=(selected===r?3:1.35)/z;ctx.beginPath();
      if(fit){const [x,y]=point(o);ctx.arc(x,y,fit[2]*ratio,0,2*Math.PI);}
      else if(Array.isArray(poly)&&poly.length>=6){ctx.moveTo(poly[0],poly[1]);for(let j=2;j+1<poly.length;j+=2)ctx.lineTo(poly[j],poly[j+1]);ctx.closePath();}
      else {const [x,y]=point(o);ctx.arc(x,y,radius(o),0,2*Math.PI);}
      ctx.stroke();
      if(!inspect&&r.changed&&!r.reasons.length){const [x,y]=point(o);ctx.fillStyle="#65bdff";ctx.fillRect(x-2,y-2,4,4);}
    }
    ctx.setLineDash([]);
    if(!inspect&&frame.contactRegions?.length){
      ctx.strokeStyle=ctx.fillStyle="#daaeff";ctx.lineWidth=1.4;ctx.setLineDash([4,3]);
      for(const [x,y,w,h] of frame.contactRegions){
        ctx.strokeRect(x*ratio,y*ratio,(w-x)*ratio,(h-y)*ratio);
        ctx.fillText(window.GUVLocale?.translate("疑似黏连")||"疑似黏连",x*ratio,y*ratio-4);
      }
      ctx.setLineDash([]);
    }
    if(selected){
      if(!inspect)bands.draw(ctx,selected.o,ratio,study.preview);
      const [x,y]=point(selected.o),label=name(selected.id);
      ctx.font="bold "+14/z+"px sans-serif";
      const w=ctx.measureText(label).width+8/z,left=Math.max(0,Math.min(canvas.width-w,x)),top=Math.max(16/z,y-radius(selected.o));
      ctx.fillStyle="#153e41";ctx.fillRect(left,top-16/z,w,19/z);ctx.fillStyle="white";ctx.fillText(label,left+4/z,top);
    }
    check?.overlay();
  }
  function links(){
    // Only a saved ID can safely be opened in the original project. A preview
    // remapping may reuse the same number for a different object.
    const q=new URLSearchParams({field:field.key,frame:frame.sourceFrame});
    carryOutput(q);
    if(workers.checkValidity())q.set("workers",workers.value);
    if(get("n").checkValidity())q.set("trialFrames",get("n").value);
    const current=settings();
    if(!flow.same(current,flow.def))q.set("preview",JSON.stringify(current));
    const canOpen=selected&&!selected.changed&&!replay?.pending&&actualFit()===field.trackingProfile.selected;
    if(canOpen)q.set("guv",selected.o[0]);
    if(!trial)get("return-review").textContent=q.has("preview")?"预览改动":"返回复核";
    get("return-review").href="单球原图与轨迹.html?"+q;
    get("track").hidden=!canOpen;
    if(canOpen)get("track").href=get("return-review").href;
    else get("track").removeAttribute("href");
  }
  function detail(r){
    selected=r;links();
    advanced.current();
    if(!r){get("details").textContent=wanted!=null?name(wanted)+" · 这一帧缺测，可以继续向后查看。":"点击球看编号，翻帧可以跟随同一颗球。";return;}
    const o=r.o,d=(v,exponent=1)=>Number.isFinite(v)&&v>0?Number(v.toFixed(2))+" "+field.spatialUnit+(exponent===2?"²":""):"缺测";
    const status=(o[24]?.contact?o[24].contact+" · ":"")+(replay?.pending?"按已保存接回参数 · ":"")+(r.reasons.length?"排除（"+r.reasons.join("、")+"）":r.pending?"入选，编号待定":r.stable?"入选，同一编号的轨迹稳定":"入选，编号明确");
    const rank=ranked?.records.get(Math.abs(r.id));
    const size=d(GUVReliable.diameter(o,field.circleSize)),area=d(GUVReliable.area(o,field.circleSize),2);
    get("details").textContent=name(r.id)+" · "+status+(o[9]?.includes("弱边缘补检")?" · 弱边缘补检":"")+(rank?.rank?" · 可靠度第 "+rank.rank+" 名":"")+
      " · 实测等效直径 "+size+" · 实测面积 "+area+(field.circleSize?"（拟合圆）":"");

  }
  function refresh(keepIndex=-1){
    const i=get("frame").selectedIndex;
    const proposed=advanced.cohort(),original=flow.def.cohort;
    const newStart=flow.rebuildScope(proposed);
    const ref=newStart?(original.frames[field.key]??null):advanced.reference(),range=ranges[field.spatialUnit],n=top.get(),clear=get("clear").checked;
    const level=get("clear-strictness").value;
    const {excludedIds,includedIds}=GUVManual.current;
    const mode=get("stability-mode").value,signature=JSON.stringify([field.key,range,ref,proposed.mode,n,top.quality(),clear,level,mode,excludedIds[field.key],includedIds[field.key],GUVManual.current.excludedObservations?.[field.key]]);
    if(idFrames!==rankIds||rankKey!==signature){
      const remapped=replay.alternate||replay.changed;
      selection=GUVStability.select(field,idFrames,range,clear,level,mode,ref,n,
        remapped?[]:excludedIds[field.key],remapped?[]:includedIds[field.key],(newStart?original:proposed).mode,GUVManual.current.excludedObservations?.[field.key],top.quality());
      ranked=selection.ranking;rankKey=signature;rankIds=idFrames;
    }
    rankTable.update(ranked,field.key,(trial?"试跑排名只使用试跑帧，运行全段后重新排名。":"")+
      (replay.pending?"当前沿用已保存接回设置，修改需重新试跑。":""));
    rows=frame.objects.map(describe);
    const neighbors=ranked?.keptIds||certain;
    const previous=(!selection.windowStart||frame.sourceFrame>selection.windowStart)&&field.frames[i-1]?.sourceFrame===frame.sourceFrame-1?neighbors[i-1]:null;
    const next=field.frames[i+1]?.sourceFrame===frame.sourceFrame+1?neighbors[i+1]:null;
    const selectedRows=rows.filter(r=>!r.reasons.length);
    for(const r of selectedRows)r.stable=mode==="off"?r.id>0&&Boolean(previous?.has(r.id)||next?.has(r.id)):["stable","track_support"].includes(selection.stable.code(r.o));
    if(keepIndex>=0&&rows[keepIndex])wanted=rows[keepIndex].id;
    detail(wanted==null?null:rows.find(r=>Math.abs(r.id)===Math.abs(wanted)));
    const unavailable=selection.pending;
    get("count").textContent=unavailable?"对照帧未载入 · 入选数待算":(replay.pending?"已保存接回参数 · ":"")+"本帧入选 "+selectedRows.length+" 颗 · 本帧未入选 "+(rows.length-selectedRows.length)+" 颗"+(mode!=="off"?"（其中稳定性不足 "+selection.sizes[i].waiting+" 颗）":"")+
      (ranked?" · "+GUVReliable.caption(ranked)+(selection.t!==null?"（对照第 "+ref+" 帧）":""):
        selection.windowStart&&selection.t===null?" · 从第 "+selection.windowStart+" 帧起逐帧统计":selection.t!==null?" · 第 "+ref+" 帧入组 "+selection.members+" 个编号":
        field.frames.length>1?" · 当前分析段入选 "+selection.selectedIdCount+" 个编号":"");
    const recovered=frame.objects.filter(o=>o[9]?.includes("弱边缘补检")).length;
    if(trial&&!unavailable)get("count").textContent+=" · 本帧检出 "+rows.length+" · 入选且直径可测 "+selectedRows.filter(measurable).length;
    if(recovered)get("count").textContent+=" · 补检 "+recovered+" 颗";
    get("count").title=frame.contactRegions?.length?"紫框中相邻边缘难以分开，单个有细腰的变形球也可能触发。框本身不计数。":"";
    if(frame.contactRegions?.length)get("count").textContent+=" · 疑似黏连区域 "+frame.contactRegions.length+" 处";
    const alternate=actualFit()!==field.trackingProfile.selected;
    const changedIds=alternate||replay.changed;get("changedKey").hidden=!changedIds;
    get("settings").textContent=unavailable?"当前仅显示已保存的候选轮廓":(profiles[actualFit()]||"自动")+" · 身份待定 "+selectedRows.filter(r=>r.pending).length+" · "+(mode==="off"?"相邻帧稳定 ":"稳定段内 ")+selectedRows.filter(r=>r.stable).length+(mode!=="off"&&!selection.stable.assessable?" · 单帧仅作形态计数":"")+
      (changedIds?" · 入选中编号或状态变化 "+selectedRows.filter(r=>r.changed).length:"")+(replay.pending?" · 断轨修改待原图重算":"")+
      " "+GUVStability.bracketHint(field,mode,relink.settings());
    if(selection.sizes[i].outside)get("count").textContent="早于统计起点，本帧不参与统计。";
    if(newStart)get("count").textContent="当前显示已保存的追踪结果。应用新起点后更新编号和计数。";
    if(field.trackingStartFrame&&alternate)get("settings").textContent="当前显示已保存的编号。应用后按所选匹配方式从关键帧重新追踪。";
    draw();
  }
  function showFrame(){
    const i=get("frame").selectedIndex;frame=field.frames[i];
    relink.frame(frame.sourceFrame);
    get("prev").disabled=i===0;get("next").disabled=i===get("frame").options.length-1;
    frameImage=null;const current=++generation;refresh();
    if(frame.images.includes(field.locator)){const img=new Image();img.onload=()=>{if(current===generation){frameImage=img;draw();}};
      img.onerror=()=>{if(current===generation)get("status").textContent="本帧预览图缺失或损坏，请保留完整的项目文件夹。";};
      img.src="frames/"+encodeURIComponent(field.key)+"/"+String(i+1).padStart(2,"0")+"_c"+field.locator+".webp";}
  }
  function stop(){clearInterval(playing);playing=null;get("play").textContent="播放";}
  function timeline(wantedFrame){
    stop();const n=Number(get("n").value),limit=get("subset").checked&&Number.isInteger(n)&&n>=3&&n<=10?n:field.frames.length;
    const shown=field.frames.slice(0,limit),where=shown.findIndex(fr=>fr.sourceFrame===wantedFrame);
    get("frame").replaceChildren(...shown.map((f,i)=>new Option(f.sourceFrame,i)));
    get("frame").selectedIndex=Math.max(0,where);get("play").disabled=shown.length<2;
    const reuse=field.smartTuning?.reuse;
    get("guide").textContent=[trial?"原始帧 "+field.frames[0].sourceFrame+"–"+field.frames.at(-1).sourceFrame:"",
      reuse?.decision==="reused"?"已沿用校准":reuse?.decision==="recalibrated"?"已重新校准":"",
      get("subset").checked&&n>field.frames.length?"仅含 "+field.frames.length+" 帧，重新试跑可更新范围":""].filter(Boolean).join(" · ");
    get("guide").dataset.tip=reuse?.reason||"试跑帧只用于预览，确认全段运行后按完整时间窗追踪并排名。";
    showFrame();
  }
  function showField(linked=false){
    field=fields[get("field").selectedIndex];ratio=study.preview/field.native;wanted=null;
    if(linked){
      const value=params.get("guv")||"",prefix=field.key+"_G";
      const digits=value.startsWith(prefix)?value.slice(prefix.length):value;
      if(/^\d+$/.test(digits)&&Number.isSafeInteger(Number(digits))&&Number(digits)>0)wanted=Number(digits);
    }
    get("hi").setCustomValidity("");
    canvas.width=Math.max(1,Math.round(field.width*ratio));canvas.height=Math.max(1,Math.round(field.height*ratio));
    const range=ranges[field.spatialUnit];
    get("lo").value=range[0];get("hi").value=range[1];bars.sync(field);
    get("units").textContent=field.spatialUnit+" · 0 为不限";
    for(const item of get("fit").options){const k=item.value==="recommended"?(field.simpleFits?.recommended||field.trackingProfile.selected):item.value;
      item.disabled=!GUVRelink.keepSaved(field,flow.def.strategy)&&!field.trackingStartFrame&&k!==field.trackingProfile.selected&&!field.simpleFits?.profiles?.[k];}
    get("fitCacheHint").hidden=![...get("fit").options].some(item=>item.disabled);
    if(get("fit").selectedOptions[0]?.disabled)get("fit").value="recommended";
    identities();advanced.fieldChanged();timeline(Number(params.get("frame")));
  }
  function boundsChanged(){
    const low=Number(get("lo").value),high=Number(get("hi").value),bad=get("lo").validity.badInput||get("hi").validity.badInput||!Number.isFinite(low)||!Number.isFinite(high)||low<0||high<0||(high>0&&low>high);
    get("hi").setCustomValidity(bad?"直径上限须大于等于下限，0 表示不限":"");
    bars.sync(field);
    if(bad){flow.incomplete("range",settings());return;}
    ranges[field.spatialUnit]=[low,high];refresh();
  }
  function nearest(x,y,tolerance){
    const bounds=canvas.getBoundingClientRect();
    const available=check?.detection||get("excluded").checked?rows:rows.filter(r=>!r.reasons.length);
    return GUVWorkspace.hit(available,x,y,({o})=>{
      const [cx,cy]=point(o);
      return {x:cx,y:cy,r:radius(o),poly:circle(o)?null:o[21]||o[10]};
    },tolerance??Math.max(1,5*canvas.width/Math.max(1,bounds.width)/(check?.zoom||1)));
  }
  canvas.addEventListener("click",e=>{
    if(check?.inspect(e))return;
    const b=canvas.getBoundingClientRect();
    const r=nearest(...(check?check.coords(e):[(e.clientX-b.left)*canvas.width/b.width,(e.clientY-b.top)*canvas.height/b.height]));
    wanted=r?.id??null;detail(r);draw();
  });
  get("fit").onchange=get("clear").onchange=get("clear-strictness").onchange=()=>{get("clear-strictness").disabled=!get("clear").checked;const k=selected?rows.indexOf(selected):-1;identities();advanced.keyList();advanced.pending();refresh(k);};
  get("lo").oninput=get("hi").oninput=boundsChanged;
  get("excluded").onchange=draw;
  get("field").onchange=()=>showField();get("frame").onchange=showFrame;
  get("subset").onchange=()=>timeline(frame.sourceFrame);
  get("n").oninput=()=>{const n=Number(get("n").value);if(Number.isInteger(n)&&n>=3&&n<=10){get("subset").checked=true;timeline(frame.sourceFrame);}};
  for(const [id,step] of [["prev",-1],["next",1]])get(id).onclick=()=>{stop();get("frame").selectedIndex+=step;showFrame();};
  get("play").onclick=()=>{if(playing){stop();return;}if(get("next").disabled){get("frame").selectedIndex=0;showFrame();}
    get("play").textContent="暂停";playing=setInterval(()=>{if(get("next").disabled){stop();return;}get("frame").selectedIndex++;showFrame();},450);};
  function block(value){
    busy=value;
    get("target-fix").disabled=value;
    advanced.lock(value);
    relink.lock(value);
    top.lock(value);get("clear-strictness").disabled=value||!get("clear").checked;
    bands.lock(value);
    for(const id of ["applyFull","applyTrial","tracking-strength","stability-mode","clear","fit","lo","hi","loBar","hiBar","n","subset","trial-workers","trial-reset","field"])get(id).disabled=value;
  }
  function settings(){
    return {regionWidths:bands.get(),regionPolicy:flow.def.regionPolicy,stability:get("stability-mode").value,clearStrictness:get("clear-strictness").value,clearOnly:get("clear").checked,trackingFit:get("fit").value,ranges,
      strategy:advanced.strategy(),cohort:advanced.cohort(),relink:relink.settings(),topN:top.get(),quality:top.quality()};
  }
  function draftChanged(){
    if(frame)links();
    const s=settings(),valid=bands.valid()&&get("lo").checkValidity()&&get("hi").checkValidity()&&
      relink.valid()&&advanced.validate(false)&&(!get("top-enabled").checked||get("top-limit").checkValidity());
    if(valid)flow.storeDraft(s);else flow.incomplete("tuning");
    const modified=!flow.same(flow.def,s);
    showTarget(s);
    for(const id of ["detection_policy","candidate_mode","segmentation_strategy","area_boundary"]){
      get(id).closest("label").classList.toggle("method-edited",s.strategy[id]!==flow.def.strategy[id]);
    }
    get("trial-method-change").hidden=flow.same(s.strategy,flow.def.strategy);
    if(!get("trial-method-change").hidden)get("trial-method-change").textContent=
      s.strategy.drift_tracking!==flow.def.strategy.drift_tracking||s.strategy.split_detection!==flow.def.strategy.split_detection?
      "当前显示已保存的结果。重新试跑或运行全段后，才会更新追踪与分裂检查。":"主图保留上次的轮廓，点「重新试跑」才会更新边界。";
    const msg=!valid?" · 请检查参数，保留上次有效预览":modified?" · 全段运行将沿用当前设置":"";
    get("trial-reset").hidden=!modified&&valid;
    const needsPlan=valid&&modified&&online&&workers.checkValidity()&&
      ["strategy","relink","regionWidths","trackingFit","cohort"].some(k=>!flow.same(s[k],flow.def[k]));
    planner.update(needsPlan?{...s,action:"full",trialFrames:null,workers:workers.valueAsNumber}:null,
      valid&&modified?flow.impact(s):"",valid&&modified?get("applyFull"):null,
      valid&&modified?flow.workKind(s):"");
    if(!valid||!modified)get("applyFull").textContent=trial?"运行全段并复核":"继续复核";
    get("applyTrial").title=valid?flow.impact(s,"trial",Number(get("n").value)):"";
    get("tuning-version").textContent=study.study+msg;
    return valid;
  }
  async function apply(action){
    bars.flush();
    if(check?.pending){get("status").textContent="正在保存标记，请稍后再试。";return;}
    if(!bands.valid()||!top.valid()||!get("hi").checkValidity()||!get("lo").checkValidity())check?.view(false);
    if(!bands.valid()){bands.focus();return;}
    if(busy || !workers.reportValidity()|| !get("hi").reportValidity() || !get("lo").reportValidity() || !advanced.validate()||!relink.valid(true)||!top.valid())return;
    const n=Number(get("n").value);if(action==="trial"&&(!Number.isInteger(n)||n<3||n>10)){get("n").reportValidity();return;}
    planner.dispose();block(true);stop();get("status").textContent=action==="trial"?"正在试跑…":"正在应用到全段…";
    const payload={...settings(),action,trialFrames:action==="trial"?n:null,workers:workers.valueAsNumber};
    try {
      const url=await flow.run(payload,message=>{get("status").textContent=message;});
      const target=new URL(url,location.href);
      carryOutput(target.searchParams);
      target.searchParams.set("workers",workers.value);
      target.searchParams.set("field",field.key);
      target.searchParams.set("frame",frame.sourceFrame);
      if(action==="trial")check?.carry(target);
      flow.move(target.href,action);location.assign(target.href);
    } catch(e){get("status").textContent=e.message;block(false);}
  }
  get("applyTrial").onclick=()=>apply("trial");get("applyFull").onclick=()=>apply("full");showField(true);
  function restore(value){
    const i=selected?rows.indexOf(selected):-1;
    for(const unit of Object.keys(ranges))ranges[unit]=(value.ranges?.[unit]||flow.def.ranges[unit]||[0,0]).slice();
    get("clear").checked=value.clearOnly;
    get("clear-strictness").value=value.clearStrictness;
    get("clear-strictness").disabled=!value.clearOnly;
    get("stability-mode").value=value.stability;
    get("fit").value=value.trackingFit;
    get("hi").setCustomValidity("");
    [get("lo").value,get("hi").value]=ranges[field.spatialUnit];bars.sync(field);
    top.set(value.topN,value.quality);bands.set(value.regionWidths);relink.set(value.relink);
    advanced.sync(value);identities();syncStrength();advanced.keyList();advanced.pending();refresh(i);draftChanged();
  }
  flow.watch(()=>{
    if(busy||!frame)return;
    const pending=flow.read(),value=pending?.draft||flow.def;
    if(!pending?.incomplete&&!pending?.next&&!flow.same(value,settings()))restore(value);
    else refresh(selected?rows.indexOf(selected):-1);
  });
  if(draftChanged()&&incoming&&!badRelink&&!badTop)flow.consumeInputs([...settingsKeys,"resumeDraft"]);
  get("stability-mode").onchange=()=>{syncStrength();refresh();draftChanged();};syncStrength();
  get("trial-reset").onclick=()=>{
    if(busy)return;
    bars.flush();flow.clear();flow.consumeInputs([...settingsKeys,"resumeDraft","preview"]);
    restore(flow.def);
    if(online)get("status").textContent="已恢复本次试跑设置。";
  };
  get("drift_tracking").onchange=()=>{identities();advanced.keyList();refresh(selected?rows.indexOf(selected):-1);};
  const inputs=new Set(["fit","clear","clear-strictness","lo","hi","cohortMode","cohortFrame","detection_policy","candidate_mode","segmentation_strategy","area_boundary","core","sensitivity","center_method","keyframes","smart_bridge","drift_tracking","split_detection","trial-workers"]);
  for(const type of ["input","change"])document.addEventListener(type,e=>{if(inputs.has(e.target.id))draftChanged();});
  for(const id of ["useHere","pinKey","resetStrategy"])get(id).addEventListener("click",draftChanged);
})();
