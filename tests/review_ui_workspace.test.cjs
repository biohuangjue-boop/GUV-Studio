"use strict";
// node --test tests/review_ui_workspace.test.cjs with jsdom@26 on NODE_PATH.
// No network or real browser. Only synthetic observations and application source.
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM,VirtualConsole}=require("jsdom");
const dir=process.env.GUV_REVIEW_SOURCE||path.join(__dirname,"..","viewer");
const src=name=>fs.readFileSync(path.join(dir,name),"utf8");
const sleep=n=>new Promise(resolve=>setTimeout(resolve,n));
const link={enabled:true,max_gap:2,max_shift:.6,max_size_change:.25,min_similarity:.75};
function fixture({stage="review",scope="all"}={}){
  const trial=stage==="trial";
  const field={key:"01_00",file:"01",label:"视野 1",source:"synthetic",native:976,width:976,height:960,
    pixelScale:1,spatialUnit:"px",signalUnit:"ADU",candidateMode:"free_outline",outlineMethod:"free_outline",
    detectionPolicy:"quantity",areaBoundary:"follow",enrollAll:true,cohortMode:"all_frames",referenceIndex:0,
    circleSize:false,format:"TIF",primary:0,locator:0,channels:[{id:0,name:"GFP"}],smartSizeRange:[0,0],
    trackingProfile:{selected:"adaptive",recommended:"adaptive"},regionFluorescence:{version:2,inwardPx:1.5,outwardPx:1.5,gapPx:1.5},
    relinkAudit:{version:2,settings:link,proposals:[]},bracketRecovery:{enabled:false},selectionReport:{}};
  const object=(id,d,t)=>{
    const label="01_00_G0"+id;
    const poly=[20,40,80,40,80,60,20,60];
    const raw={0:[50+t,55,5,45+t,1,0,15,"实测"]},area=d*d*Math.PI/4;
    const q={keep:id!==2,reasons:id===2?["weak_edge"]:[],edgeCoverage:id===2?.7:.97,gapFraction:.04,radialSpread:.05};
    return [label,50*id,50,8,d,50+t,45+t,1,"逐帧全场",id===1?"弱边缘补检":"逐帧实测",poly,area,0,raw,"原图实测",.94,null,null,null,
      area,d,null,null,d,q,{0:[100+2*t,95+2*t,110,0,"实测",40+3*t,35+3*t,150,0,"实测"]}];
  };
  field.frames=[1,2,3].map(t=>({sourceFrame:t,minute:t-1,bg:5,images:[0],
    objects:[object(1,30+t,t),object(2,12,t),...(t>1?[object(3,20,t)]:[])]}));
  const simpleAnalysis={stage,workers:4,trialFrames:trial?3:null,regionWidths:[1.5,1.5,1.5],trackingFit:"recommended",
    strategy:{candidate_mode:"free_outline",detection_policy:"quantity"},cohort:{mode:scope,frames:scope==="all"?{}:{"01_00":1}},
    relink:link,relinkVersion:4,topN:null,stability:"balanced",clearStrictness:"standard"};
  return {preview:976,study:"test",previewOnly:trial,simpleAnalysis,smartAnalysis:{ranges:{px:[0,0]},clearOnly:false,clearStrictness:"standard"},
    fields:[field],figures:[],candidateCatalog:{}};
}
function mount(t,{online=true,query="",page="index.html",data=fixture()}={}){
  const errors=[],downloads=[],requests=[];
  const virtualConsole=new VirtualConsole();
  virtualConsole.on("jsdomError",e=>errors.push(e));
  const dom=new JSDOM(src(page),{runScripts:"outside-only",pretendToBeVisual:true,virtualConsole,
    url:(online?"http://127.0.0.1/":"https://example.invalid/")+"review/"+page+query});
  const w=dom.window,d=w.document,$=id=>d.getElementById(id);
  w.GUV_STUDY=data;
  w.Blob=Blob;
  w.URL.createObjectURL=file=>{downloads.push({file});return "blob:test";};
  w.URL.revokeObjectURL=()=>{};
  const clickLink=w.HTMLAnchorElement.prototype.click;
  w.HTMLAnchorElement.prototype.click=function(){
    if(this.download)downloads.at(-1).name=this.download;
    else clickLink.call(this);
  };
  w.scrollTo=()=>{};
  w.Element.prototype.scrollIntoView=()=>{};
  Object.defineProperty(w.Element.prototype,"clientWidth",{get(){return 360;}});
  Object.defineProperty(w.Element.prototype,"clientHeight",{get(){return 150;}});
  w.ResizeObserver=class{observe(){} disconnect(){}};
  w.HTMLCanvasElement.prototype.getContext=()=>new Proxy({measureText:()=>({width:15})},{get:(o,key)=>o[key]??(()=>{})});
  const ok=result=>({ok:true,json:async()=>result});
  w.fetch=async(url,opts={})=>{
    const body=opts.body?JSON.parse(opts.body):null;
    requests.push({url,body});
    if(url==="review-api/plan")return ok({kind:"measure",label:"更新实测",reason:"复用候选",changed:["面积边界"],totalFields:1});
    if(url==="review-api/marks")return ok({study:data.study,bookmarks:[],notes:[]});
    if(url==="review-api/apply")return ok({status:"running",job:31,completed:2,total:5,countLabel:"帧"});
    if(url==="review-api/cancel")return ok({});
    if(url==="review-api/status")return ok({status:"cancelled",job:31});
    return {ok:false,json:async()=>({message:"测试未提供原图"})};
  };
  for(const script of d.querySelectorAll("script[src]")){
    const name=script.getAttribute("src");
    if(name!=="data/study.js")w.eval(src(name)+"\n//# sourceURL="+name);
  }
  t.after(()=>{
    w.close();
    assert.deepEqual(errors.map(e=>String(e.detail?.stack||e)),[]);
  });
  function event(id,type,value){
    if(value!==undefined)$(id).value=value;
    $(id).dispatchEvent(new w.Event(type,{bubbles:true,cancelable:true}));
  }
  function click(id){$(id).click();}
  return {w,d,$,event,click,requests,downloads};
}

test("current frame, selections, filters, anchor, undo, measurements",async t=>{
  const {$,d,event,click}=mount(t);
  assert.equal($("frame-found").textContent,"2");
  assert.equal($("frame-in").textContent,"2");
  assert.equal($("frame-clear").textContent,"1");
  assert.equal($("selected").textContent,"01_00_G01");
  assert.equal($("signalChart").querySelectorAll("circle").length,3);
  assert.equal($("diameterChart").querySelectorAll("circle").length,3);
  event("open-filter","change","selected");
  assert.equal($("kept").querySelector("b").textContent,"2");
  click("next");assert.equal($("frame-in").textContent,"3");
  event("open-filter","change","roster");
  click("flow-anchor-here");click("back");
  assert.equal($("frame-in").textContent,"统计前");
  click("next");click("flow-all");
  click("flow-start-here");click("back");
  assert.equal($("frame-in").textContent,"统计前");
  click("flow-all");click("flow-reference-here");click("next");
  assert.equal($("frame-in").textContent,"2");
  click("flow-all");assert.equal($("frame-in").textContent,"3");
  event("flow-low-bar","input","15");event("flow-low-bar","change");
  assert.equal($("frame-in").textContent,"2");
  assert.equal($("flow-confirm").hidden,false);
  click("flow-use-saved");assert.equal($("frame-in").textContent,"3");
  click("flow-clear");assert.equal($("frame-in").textContent,"2");
  click("candidates");
  d.querySelector("#tracks .change").click();
  assert.equal($("frame-in").textContent,"3");
  click("undo");assert.equal($("frame-in").textContent,"2");
  click("kept");d.querySelector("#tracks .change").click();
  assert.equal($("frame-in").textContent,"1");
  click("removed");d.querySelector("#tracks .restore").click();
  assert.equal($("frame-in").textContent,"2");
  click("kept");click("mask-frame");
  assert.equal($("frame-in").textContent,"1");
  click("mask-frame");assert.equal($("frame-in").textContent,"2");
  click("profile-link");click("compare");
  assert.equal($("observations").rows.length,3);
  const [first,,last]=[...$("observations").rows];
  assert.equal(first.cells.length,last.cells.length);
  assert.equal(last.cells[2].textContent,"2.00");
  assert.equal(last.cells[3].textContent,"3.00");
  assert.equal(last.cells[4].textContent,"1.00");
});

test("current track CSV includes actual measurements and frame exclusion",async t=>{
  const {click,downloads}=mount(t,{online:false});
  click("mask-frame");click("download-single");
  assert.match(downloads[0].name,/G01/);
  const text=await downloads[0].file.text();
  assert.equal(text.trim().split("\n").length,4);
  assert.match(text,/已排除本帧观测/);
  assert.match(text,/"102"/);
  click("download");click("primary");
  assert.equal(downloads.length,3);
});

test("switching away from a raw restart requires a rebuilt timeline", t=>{
  const {$,click}=mount(t,{data:fixture({scope:"forward"})});
  click("flow-all");
  assert.equal($("flow-confirm").hidden,true);
  assert.equal($("flow-apply").hidden,false);
  click("flow-use-saved");
  assert.equal($("flow-confirm").hidden,false);
});

test("trial uses provided resource limits, short gap and true polygon hit testing",async t=>{
  const {w,$,event,click,requests}=mount(t,{page:"GUV预览.html",query:"?workers=6&trialFrames=8",data:fixture({stage:"trial"})});
  assert.equal($("trial-workers").value,"6");assert.equal($("n").value,"8");
  const row={x:30,y:20,r:4,poly:[0,0,60,0,60,40,0,40]};
  assert.equal(w.GUVWorkspace.hit([row],58,22,r=>r),row);
  assert.equal(w.GUVWorkspace.hit([row],74,20,r=>r),null);
  event("loBar","input","15");event("loBar","change");
  assert.equal($("lo").value,"15");
  click("applyTrial");await sleep(30);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.trialFrames,8);assert.equal(body.workers,6);assert.equal(body.ranges.px[0],15);
  assert.equal($("review-progress").hidden,false);
  click("review-cancel");await sleep(680);
  assert.equal(requests.find(r=>r.url==="review-api/cancel").body.job,31);
  assert.equal($("applyTrial").disabled,false);assert.match($("status").textContent,/已取消/);
});

test("advanced plans are debounced and separate from instantaneous filters",async t=>{
  const {$,event,click,requests}=mount(t,{query:"?workers=9&trialFrames=4"});
  assert.equal($("expert-workers").value,"9");assert.equal($("expert-frames").value,"4");
  event("flow-low","input","12");event("flow-high","input","50");
  event("tracking-strength","input","10");event("tracking-strength","change");
  assert.equal($("flow-apply").hidden,true);
  assert.equal($("raw-window").hidden,true);
  click("flow-tune");event("area_boundary","change","disk");event("area_boundary","change","rim");
  assert.equal($("flow-confirm").hidden,true);
  await sleep(480);
  const plans=requests.filter(r=>r.url==="review-api/plan");
  assert.equal(plans.length,1);assert.equal(plans[0].body.strategy.area_boundary,"rim");
  assert.match($("apply-impact").textContent,/更新实测/);click("flow-use-saved");
  assert.equal($("apply-impact").hidden,true);assert.equal($("flow-confirm").hidden,false);
});

test("full update preserves manual edits, flags untransferred edits, and permits cancellation",async t=>{
  const data=fixture();
  data.simpleAnalysis.manualTransfer={retained:2,unresolved:3};
  const {$,d,event,click,requests}=mount(t,{data});
  assert.equal($("transfer-audit").hidden,false);
  assert.match($("transfer-audit").textContent,/3 条/);
  click("mask-frame");
  d.querySelector('#tracks [data-id="01_00_G02"] .change').click();
  click("flow-tune");
  event("area_boundary","change","rim");
  click("flow-apply");await sleep(20);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.action,"full");
  assert.deepEqual(body.excludedObservations,{"01_00":["1:01_00_G01"]});
  assert.deepEqual(body.excludedIds,{"01_00":["01_00_G02"]});
  assert.deepEqual(body.includedIds,{});
  click("review-cancel");await sleep(710);
  assert.match($("flow-message").textContent,/取消/);
  assert.equal($("flow-apply").disabled,false);
  click("flow-use-saved");
  assert.equal($("frame-in").textContent,"0");
  click("undo");assert.equal($("frame-in").textContent,"1");
  click("undo");assert.equal($("frame-in").textContent,"2");
});

test("zero detections, old data without rings, and mixed field units",t=>{
  const data=fixture();
  const next=structuredClone(data.fields[0]);next.key="02_00";next.spatialUnit="µm";
  next.channels[0].name="Cy5";
  for(const fr of next.frames)for(const o of fr.objects)o[0]=o[0].replace("01_","02_");
  for(const fr of data.fields[0].frames)fr.objects=[];
  delete next.regionFluorescence;
  data.fields.push(next);data.smartAnalysis.ranges["µm"]=[0,35];
  const {$,event,click}=mount(t,{data});
  assert.equal($("frame-found").textContent,"0");
  assert.equal($("download-single").disabled,true);
  assert.equal($("measurement").hidden,true);
  event("field","change","02_00");
  assert.equal($("zones").hidden,true);
  assert.equal($("channel").selectedOptions[0].textContent,"Cy5");
  assert.equal($("flow-high").value,"35");
  assert.equal($("frame-in").textContent,"2");
  event("flow-low","input","18");assert.equal($("frame-in").textContent,"1");
  event("field","change","01_00");assert.equal($("flow-high").value,"0");
  event("field","change","02_00");assert.equal($("flow-low").value,"18");
  click("flow-use-saved");assert.equal($("flow-low").value,"0");
});

test("event parameters validate before confirming and do not recompute tracks",async t=>{
  const {$,event,click,requests}=mount(t);
  click("event-enabled");
  assert.equal($("event-panel").hidden,false);
  event("event-change","input","0");
  assert.equal($("flow-confirm").disabled,true);
  event("event-change","input","5");
  assert.equal($("flow-confirm").disabled,false);
  event("event-overlap","input","30");
  assert.equal($("flow-apply").hidden,true);
  click("flow-confirm");await sleep(15);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.action,"confirm");
  assert.deepEqual(body.eventDetection,{change:5,gap:15,minFrames:2,overlap:30});
  click("review-cancel");await sleep(710);
  assert.equal($("flow-confirm").disabled,false);
});

test("a change to detection policy survives navigation, invalid numbers block trial",async t=>{
  const {$,w,event,click,requests}=mount(t,{page:"GUV预览.html",query:"?workers=15&trialFrames=-1",data:fixture({stage:"trial"})});
  assert.equal($("trial-workers").value,"4");
  assert.equal($("n").value,"3");
  event("detection_policy","change","quality");
  const key=Object.keys(w.localStorage).find(k=>k.startsWith("guv-review-settings:"));
  assert.equal(JSON.parse(w.localStorage[key]).draft.strategy.detection_policy,"quality");
  event("trial-workers","input","13");
  click("applyTrial");
  event("trial-workers","input","4");
  event("n","input","");
  click("applyTrial");
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("legacy analysis still starts and renders the original observation table",t=>{
  const data=fixture();delete data.simpleAnalysis;
  const {$,event}=mount(t,{data,online:false});
  assert.equal($("flow-panel").hidden,true);
  assert.equal($("profile").open,true);
  assert.equal($("observations").rows.length,3);
  event("frame-number","change","3");
  assert.match($("main-frame-label").textContent,/3 帧/);
});

test("old drafts receive missing options and corrupted drafts cannot break review",t=>{
  const {w,$,event}=mount(t);
  event("flow-low","input","17");
  const key=Object.keys(w.localStorage).find(k=>k.startsWith("guv-review-settings:"));
  const read=draft=>{
    w.localStorage.setItem(key,JSON.stringify({draft}));
    w.dispatchEvent(new w.StorageEvent("storage",{key}));
  };
  read({clearOnly:true,ranges:{px:[0,20]}});
  assert.equal($("flow-clear").checked,true);
  assert.equal($("flow-high").value,"20");
  read({ranges:{px:null},cohort:null});
  assert.equal($("flow-high").value,"0");
  assert.equal($("frame-in").textContent,"2");
});

test("trial filters refresh before a run and reset in place without losing the frame",t=>{
  const data=fixture({stage:"trial"});
  data.fields[0].smartTuning={reuse:{decision:"reused",reason:"沿用首视野"}};
  const {$,event,click,requests}=mount(t,{data,page:"GUV预览.html",query:"?trialFrames=6&workers=7"});
  assert.match($("guide").textContent,/已沿用校准/);
  click("next");
  assert.match($("count").textContent,/入选 3 颗/);
  click("clear");
  assert.match($("count").textContent,/入选 2 颗/);
  event("hiBar","input","25");event("hiBar","change");
  assert.match($("count").textContent,/入选 1 颗/);
  assert.equal($("trial-reset").hidden,false);
  click("trial-reset");
  assert.equal($("clear").checked,false);
  assert.equal($("frame").selectedIndex,1);
  assert.equal($("hi").value,"0");
  assert.match($("count").textContent,/入选 3 颗/);
  assert.equal($("trial-reset").hidden,true);
  assert.equal($("trial-workers").value,"7");
  assert.equal($("n").value,"6");
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("raw preview failure can retry without changing saved observations",async t=>{
  const data=fixture();
  data.fields[0].smartTuning={reuse:{decision:"recalibrated",reason:"视野变暗"}};
  const {$,w,event,click}=mount(t,{data});
  assert.equal($("calibration-flag").hidden,false);
  assert.equal($("calibration-flag").dataset.tip,"视野变暗");
  let calls=0;
  const original=w.fetch;
  w.fetch=async(url,options)=>{
    if(url!=="review-api/window-preview")return original(url,options);
    const message=++calls===1?"找不到原图":"校准失败";
    return {ok:false,json:async()=>({message})};
  };
  click("flow-tune");event("area_boundary","change","rim");
  await sleep(550);
  assert.equal($("window-retry").hidden,false);
  assert.match($("window-status").textContent,/恢复原图路径/);
  click("window-retry");
  await sleep(550);
  assert.equal(calls,2);
  assert.match($("window-status").textContent,/定位通道/);
  assert.equal($("frame-in").textContent,"2");
  click("flow-use-saved");
  assert.equal($("raw-window").hidden,true);
  assert.equal($("flow-confirm").hidden,false);
});

// Optional diagnostic: node --test --test-name-pattern="synthetic benchmark" with
// GUV_REVIEW_BENCH=1. GUV_REVIEW_SOURCE can point to an earlier viewer directory.
// Browser painting, file loading and Python computation are outside this timing.
if(process.env.GUV_REVIEW_BENCH==="1")test("synthetic benchmark, 100 frames × 500 candidate tracks",t=>{
  const data=fixture(),f=data.fields[0],base=f.frames[0].objects[0];
  f.frames=Array.from({length:100},(_,i)=>({
    sourceFrame:i+1,minute:null,images:[0],
    objects:Array.from({length:500},(_,j)=>{
      const r=base.slice();r[0]="01_00_G"+String(j+1).padStart(2,"0");r[23]=10+j%50;return r;
    })
  }));
  const start=performance.now();
  const {event,click}=mount(t,{online:false,data});
  const ready=performance.now();
  for(let k=0;k<20;k++)click("next");
  const scrub=performance.now();
  for(let k=0;k<5;k++)event("flow-low","input",String(15+k));
  const end=performance.now();
  t.diagnostic(JSON.stringify({mountMs:ready-start,perFrameMs:(scrub-ready)/20,perFilterMs:(end-scrub)/5}));
});
