"use strict";
// Full viewer, synthetic fields and a mocked desktop project session. No files are modified.
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM,VirtualConsole}=require("jsdom");
const viewer=process.env.GUV_REVIEW_SOURCE||path.join(__dirname,"..","viewer");
const read=name=>fs.readFileSync(path.join(viewer,name),"utf8");
const next=()=>new Promise(ok=>setTimeout(ok,5));
const track="01_00_G01",fieldKey="01_00";
const polygon=[[160,70],[180,70],[180,90],[160,90]];
const ring={frame:6,points:polygon,circle:false};

function study({gap=false,edited=false,old=false,empty=false,manualOnly=false}={}){
  const relink={enabled:true,max_gap:2,max_shift:.6,max_size_change:.25,min_similarity:.75};
  const field={key:fieldKey,file:"01",source:"synthetic",format:"TIF",label:"F01",width:320,height:104,native:320,
    pixelScale:1,spatialUnit:"px",signalUnit:"ADU",candidateMode:"free_outline",outlineMethod:"free_outline",
    areaBoundary:"follow",enrollAll:true,cohortMode:"all_frames",primary:0,locator:1,channels:[{id:0,name:"GFP"},{id:1,name:"膜"}],
    regionFluorescence:{version:old?2:3,inwardPx:1.5,outwardPx:1.5,gapPx:1.5},
    trackingProfile:{selected:"adaptive",recommended:"adaptive"},smartSizeRange:[0,0],referenceIndex:0,
    relinkAudit:{version:2,settings:relink,proposals:[]},selectionReport:{}};
  field.frames=[5,6,7].map((frame,i)=>{
    const q={keep:true,edgeCoverage:.8,gapFraction:.03,radialSpread:.06};
    const sig=[54,55,4,50,1,0,40,"实测"];
    const row=[track,170,80,5,22,54,50,1,"逐帧全场","逐帧实测",polygon.flat(),400,0,
      {0:sig,1:sig},"原图实测",.95,null,null,null,400,22,null,null,22,q];
    return {sourceFrame:frame,minute:i,bg:4,images:[0,1],objects:gap&&frame===6?[]:[row],
      ...(edited&&frame===6?{manualContours:{[track]:{method:"snap"}}}:{})};
  });
  if(empty)field.frames.forEach(fr=>fr.objects=[]);
  if(manualOnly){
    field.manualTrackIds=[track];
    field.frames[0].objects=[];field.frames[2].objects=[];
    field.frames[1].manualContours={[track]:{method:"free",points:polygon,original:null}};
  }
  return {study:"demo",preview:320,fields:[field],figures:[],candidateCatalog:{},
    simpleAnalysis:{stage:"review",workers:4,regionWidths:[1.5,1.5,1.5],trackingFit:"recommended",
      strategy:{candidate_mode:"free_outline",detection_policy:"balanced"},cohort:{mode:"all",frames:{}},
      relink,relinkVersion:4,topN:null,stability:"off",clearStrictness:"standard"},
    smartAnalysis:{ranges:{px:[0,0]},clearOnly:false,clearStrictness:"standard"}};
}
function mount(t,opts={}){
  const requests=[],errors=[],virtualConsole=new VirtualConsole(),downloads=[];
  virtualConsole.on("jsdomError",e=>errors.push(e.detail?.stack||String(e)));
  const url=(opts.offline?"https://example.invalid":"http://127.0.0.1")+"/review/index.html?field="+fieldKey+"&guv="+track+"&frame=6";
  const dom=new JSDOM(read("index.html"),{runScripts:"outside-only",pretendToBeVisual:true,url,virtualConsole});
  const w=dom.window,d=w.document,$=id=>d.getElementById(id),click=id=>$(id).click();
  w.GUV_STUDY=study(opts);w.Blob=Blob;w.confirm=()=>true;w.scrollTo=()=>{};
  w.URL.createObjectURL=blob=>{downloads.push(blob);return "blob:sample";};
  w.URL.revokeObjectURL=()=>{};w.HTMLAnchorElement.prototype.click=()=>{};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;};
  w.Element.prototype.scrollIntoView=()=>{};
  w.ResizeObserver=class{observe(){} disconnect(){}};
  w.HTMLCanvasElement.prototype.getContext=()=>new Proxy({measureText:()=>({width:16})},{get:(o,k)=>o[k]??(()=>{})});
  w.Path2D=class{moveTo(){} lineTo(){} closePath(){} arc(){}};
  w.Image=class{set src(value){if(value==="data:image/png;base64,test")queueMicrotask(()=>this.onload());}};
  const reply=(json,ok=true)=>({ok,json:async()=>json});
  w.fetch=async(url,init={})=>{
    const body=init.body?JSON.parse(init.body):null;
    requests.push({url,body});
    if(url==="review-api/marks")return reply({study:"demo",bookmarks:[],notes:[]});
    if(url==="review-api/apply")return reply({status:"error",message:"模拟另存失败，保留修改"});
    if(url!=="review-api/contour-preview")return reply({message:"测试未提供该操作"},false);
    if(body.create&&opts.missingSource)return reply({message:"找不到原图"},false);
    if(body.action==="image")return reply({image:"data:image/png;base64,test",width:opts.wrongSize?104:320,height:104});
    if(body.action==="open"&&body.create)
      return reply({current:null,previous:null,edited:false,id:opts.newId??fieldKey+"_G02"});
    if(body.action==="open")return reply({current:opts.gap?null:ring,previous:{...ring,frame:5},edited:opts.edited||opts.manualOnly});
    if(body.action==="snap")return opts.weak?reply({message:"边缘不清晰"},false):reply({frames:[{...ring,confidence:.91}]});
    if(body.action==="propagate")return reply({frames:[5,7].map(frame=>({...ring,frame,confidence:.73})),warnings:["第 8 帧证据不足"]});
    return reply({},false);
  };
  for(const tag of d.querySelectorAll("script[src]")){
    const name=tag.getAttribute("src");
    if(name!=="data/study.js")w.eval(read(name)+"\n//# sourceURL="+name);
  }
  const cv=$("ce-canvas");
  cv.getBoundingClientRect=()=>({left:0,top:0,width:520,height:520});
  cv.setPointerCapture=()=>{};
  function drag(points){
    const event=([clientX,clientY])=>({clientX,clientY,pointerId:42,button:0});
    cv.onpointerdown(event(points[0]));
    points.slice(1,-1).forEach(p=>cv.onpointermove(event(p)));
    cv.onpointerup(event(points.at(-1)));
  }
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  return {w,d,$,requests,click,downloads,drag,apply:()=>requests.filter(r=>r.url==="review-api/apply").at(-1)?.body,
    open:async()=>{click("edit-contour");await next();assert.equal($("contour-editor").open,true);}};
}

test("fill a missing middle frame from the previous contour, snap, and save only the checked neighbour",async t=>{
  const {$,d,click,open,apply,requests}=mount(t,{gap:true});
  assert.equal($("edit-contour").textContent,"补画本帧");
  await open();
  assert.equal(requests.find(r=>r.body?.action==="image").body.channel,1);
  assert.equal($("ce-save").disabled,true);
  click("ce-previous");click("ce-snap");await next();
  const snap=requests.find(r=>r.body?.action==="snap").body;
  assert.deepEqual(snap.points,polygon);
  assert.equal(snap.frame,6);
  assert.match($("ce-progress").textContent,/91%/);
  $("ce-neighbors").open=true;
  click("ce-run");await next();
  const flags=d.querySelectorAll("#ce-results input");
  assert.deepEqual(Array.from(flags,n=>n.checked),[false,false]);
  assert.match($("ce-warning").textContent,/证据不足/);
  d.querySelector('#ce-results button[data-frame="7"]').click();await next();
  assert.equal($("ce-snap").disabled,true);
  assert.match($("ce-line").textContent,/未勾选/);
  flags[1].click();
  assert.match($("ce-line").textContent,/已勾选/);
  click("ce-save");await next();
  assert.equal(apply().action,"contour");
  assert.deepEqual(apply().contour,{field:fieldKey,id:track,frame:6,edits:[
    {...ring,method:"snap"},{...ring,frame:7,method:"propagate"}]});
  assert.match($("ce-progress").textContent,/另存失败/);
  assert.equal($("ce-save").disabled,false);
});

test("circle centre, radius, freehand edit, drag adjustment and undo stay in native rectangular coordinates",async t=>{
  const {d,open,drag,click,apply}=mount(t);
  await open();
  d.querySelector('[data-mode="circle"]').click();
  drag([[260,260],[340,260]]);
  drag([[260,260],[280,260]]);
  click("ce-save");await next();
  const first=apply().contour.edits[0];
  assert.equal(first.method,"circle");
  assert.equal(first.circle,true);
  assert.deepEqual(first.points[0],[180,80]);
  click("ce-undo");
  click("ce-save");await next();
  assert.deepEqual(apply().contour.edits[0].points[0],[178,80]);
  d.querySelector('[data-mode="free"]').click();
  drag([[135,135],[385,135],[385,385],[135,385]]);
  click("ce-save");await next();
  const free=apply().contour.edits[0];
  assert.equal(free.method,"free");
  assert.equal(free.circle,false);
  assert.deepEqual(free.points,[[160,70],[180,70],[180,90],[160,90]]);
});

test("weak edge does not replace the draft or unmask an excluded observation",async t=>{
  const {$,open,click,apply}=mount(t,{weak:true});
  click("mask-frame");await open();
  assert.match($("ce-note").textContent,/已排除/);
  click("ce-previous");click("ce-snap");await next();
  assert.match($("ce-progress").textContent,/边缘不清晰/);
  click("ce-save");await next();
  assert.equal(apply().contour.edits[0].method,"previous");
  assert.deepEqual(apply().excludedObservations[fieldKey],["6:"+track]);
});

test("a saved correction appears in both CSVs and can be restored to the automatic result",async t=>{
  const {$,click,open,apply,downloads}=mount(t,{edited:true});
  assert.match($("contour-source").textContent,/智能贴边/);
  click("download-single");click("download");
  for(const blob of downloads){
    const csv=await blob.text();
    assert.match(csv,/轮廓来源/);assert.match(csv,/智能贴边/);
  }
  await open();
  assert.equal($("ce-restore").hidden,false);
  click("ce-restore");click("ce-save");await next();
  assert.deepEqual(apply().contour.edits,[{frame:6,method:"restore"}]);
});

test("incorrect image dimensions and offline copies cannot edit",async t=>{
  const {$,open}=mount(t,{wrongSize:true});
  await open();assert.match($("ce-progress").textContent,/尺寸/);
  assert.equal($("ce-previous").disabled,true);
  assert.equal($("ce-save").disabled,true);
  const offline=mount(t,{offline:true});
  assert.equal(offline.$("edit-contour").hidden,true);
  assert.equal(offline.$("add-contour").hidden,true);
  const old=mount(t,{old:true});
  assert.equal(old.$("edit-contour").disabled,true);
  assert.equal(old.$("add-contour").disabled,true);
  assert.match(old.$("contour-source").textContent,/缺少全轮廓/);
});

test("draw a new GUV without copying the selected ID, snap and keep only a checked neighbour",async t=>{
  const {$,d,click,requests,drag,apply,open}=mount(t);
  assert.equal($("add-contour").hidden,false);
  click("add-contour");await next();
  assert.equal($("contour-editor").open,true);
  assert.match($("ce-info").textContent,/01_00_G02/);
  assert.ok($("ce-previous").hidden&&$("ce-previous").disabled);
  assert.ok($("ce-restore").hidden&&$("ce-save").disabled);
  assert.equal($("ce-old").hidden,false);
  click("ce-overlay");assert.equal($("ce-old").hidden,true);
  click("ce-overlay");
  const initial=requests.filter(r=>r.url==="review-api/contour-preview");
  assert.equal(initial.length,2);
  for(const {body} of initial){
    assert.equal(body.create,true);assert.equal(body.id,"");assert.equal(body.frame,6);
  }
  // The deep link followed G01 at 2.32×. New ID editing starts in this
  // viewport, with a one-click way back to the entire rectangular source.
  assert.equal($("ce-center").textContent,"全图");
  click("ce-center");
  drag([[260,260],[286,260]]);
  assert.equal($("ce-center").textContent,"定位");
  click("ce-snap");await next();
  const snap=requests.find(r=>r.body?.action==="snap").body;
  assert.equal(snap.create,true);assert.equal(snap.id,"01_00_G02");
  assert.deepEqual(snap.points[0],[175.5,51.5]);
  $("ce-neighbors").open=true;click("ce-run");await next();
  const flags=d.querySelectorAll("#ce-results input");
  assert.deepEqual(Array.from(flags,input=>input.checked),[false,false]);
  flags[0].click();click("ce-save");await next();
  assert.deepEqual(apply().contour,{field:fieldKey,id:"01_00_G02",create:true,frame:6,edits:[
    {...ring,method:"snap"},{...ring,frame:5,method:"propagate"}]});
  assert.match($("ce-progress").textContent,/另存失败/);
  click("ce-close");await open();
  assert.equal($("ce-previous").hidden,false);
  assert.equal($("ce-save").disabled,true);
  assert.equal(requests.filter(r=>r.body?.action==="open").at(-1).body.id,track);
});

test("opening from a zoomed view retains the inspection area without reusing the selected ID",async t=>{
  const {click,drag,apply}=mount(t);
  click("add-contour");await next();
  drag([[260,260],[286,260]]);
  click("ce-save");await next();
  const {id,edits}=apply().contour;
  assert.notEqual(id,track);
  const p=edits[0].points;
  assert.equal((p[0][0]+p[48][0])/2,170);
  assert.equal((p[24][1]+p[72][1])/2,80);
  assert.ok(p[0][0]-170<16);
});

test("an empty field accepts a first manual ID, validates drafts and saves the original pixels",async t=>{
  const {$,click,drag,apply}=mount(t,{empty:true,newId:track});
  assert.equal($("add-contour").hidden,false);
  assert.equal($("edit-contour").hidden,true);
  click("add-contour");await next();
  assert.equal($("ce-old").hidden,true);
  drag([[260,260],[261,260]]);
  assert.ok($("ce-save").disabled);
  drag([[260,260],[280,260]]);click("ce-undo");
  assert.ok($("ce-save").disabled);
  drag([[260,260],[286,260]]);
  click("ce-save");await next();
  const contour=apply().contour;
  assert.equal(contour.id,track);assert.equal(contour.frame,6);assert.equal(contour.create,true);
  assert.equal(contour.edits.length,1);
  assert.deepEqual(contour.edits[0].points[0],[175.5,51.5]);
});

test("a stale new ID or unavailable source never enables edits or saving",async t=>{
  for(const opts of [{newId:track},{newId:"02_02_G01"},{missingSource:true}]){
    const {$,click,drag,apply}=mount(t,opts);
    click("add-contour");await next();
    assert.match($("ce-progress").textContent,/新编号不可用|找不到原图/);
    drag([[260,260],[286,260]]);click("ce-save");await next();
    assert.equal($("ce-save").disabled,true);
    assert.equal(apply(),undefined);
  }
});

test("removing the last outline of an entirely manual track warns before saving and can be undone",async t=>{
  const {$,open,click,apply}=mount(t,{manualOnly:true});
  await open();
  assert.equal($("ce-restore").textContent,"撤销添加");
  click("ce-restore");
  assert.match($("ce-progress").textContent,/移除此编号/);
  click("ce-undo");assert.equal($("ce-save").disabled,true);
  click("ce-restore");click("ce-save");await next();
  assert.deepEqual(apply().contour,{id:track,frame:6,field:fieldKey,edits:[{frame:6,method:"restore"}]});
});
