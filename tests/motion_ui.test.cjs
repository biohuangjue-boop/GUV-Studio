"use strict";
// Normal browser controls, synthetic saved observations and a local mock review service.
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {JSDOM,VirtualConsole}=require("jsdom");
const dir=process.env.GUV_REVIEW_SOURCE||path.join(__dirname,"..","viewer");
const read=f=>fs.readFileSync(path.join(dir,f),"utf8");
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function study({saved=false,second=false,trial=false}={}){
  const relink={enabled:true,max_gap:2,max_shift:.6,max_size_change:.25,min_similarity:.75};
  const strategy=saved?{drift_tracking:true,split_detection:true}:{};
  function field(key,report){
    const id=n=>key+"_G"+String(n).padStart(2,"0");
    function obs(n,x,r){
      const d=2*r,y=111,a=Math.PI*r*r;
      const polygon=Array.from({length:36},(_,i)=>[x+r*Math.cos(i*Math.PI/18),y+r*Math.sin(i*Math.PI/18)]).flat();
    const o=[id(n),x,y,r/2,d,66,64,1,"逐帧全场","逐帧实测",polygon,a,0,
        {0:[66,64,2,40,1,0,10,"实测"],1:[43,40,3,41,1,0,10,"实测"]},"原图实测",.95,null,null,null,a,d,null,null,d,
        {keep:true,edgeCoverage:.95,gapFraction:.03,radialSpread:.02,reasons:[]}];
      return o;
    }
    const frames=Array.from({length:6},(_,t)=>({sourceFrame:7+t,minute:t,bg:2,images:[0,1],
      objects:[...(t<2?[obs(1,100,26)]:[obs(2,81,18),obs(3,119,18)]),obs(8,300+5*t,14)]}));
    const f={key,file:"01",source:"synthetic",label:key,format:"TIF",frames,native:512,width:512,height:512,
      primary:0,locator:1,channels:[{id:0,name:"GFP"},{id:1,name:"Cy5"}],hasMembrane:true,membraneChannel:1,
      pixelScale:1,spatialUnit:"px",signalUnit:"ADU",cohortMode:"all_frames",enrollAll:true,referenceIndex:0,
      smartSizeRange:[0,0],circleSize:false,candidateMode:"free_outline",outlineMethod:"free_outline",areaBoundary:"follow",
      trackingProfile:{selected:"adaptive",recommended:"adaptive"},relinkAudit:{version:2,settings:relink,proposals:[]},
      simpleFits:{current:"adaptive",recommended:"adaptive",profiles:{conservative:frames.map(fr=>fr.objects.map((_,i)=>40+i))}},
      bracketRecovery:{enabled:false},regionFluorescence:{version:2,inwardPx:1.5,outwardPx:1.5,gapPx:1.5},selectionReport:{}};
    if(report){
      f.motionAudit={version:1,accepted:1,links:[{old:id(8),fragment:id(9),target:id(8),from:8,to:9,gap:0}]};
      f.splitReview={version:1,membrane:true,note:"",candidates:[{
        parent:id(1),first:id(2),second:id(3),reference:7,lastSingle:8,firstPair:9,lastPair:12,
        gapFrame:10,areaRatio:.96,centroidError:.1,ambiguous:false}]};
    }
    return f;
  }
  return {study:"synthetic-motion",preview:512,previewOnly:trial,figures:[],candidateCatalog:{},
    fields:[field("01_00",saved),...(second?[field("01_01",false)]:[])],
    simpleAnalysis:{stage:trial?"trial":"review",workers:2,trialFrames:trial?6:null,regionWidths:[1.5,1.5,1.5],
      trackingFit:"recommended",strategy,cohort:{mode:"all",frames:{}},relink,relinkVersion:4,topN:null,stability:"balanced",clearStrictness:"standard"},
    smartAnalysis:{clearOnly:false,clearStrictness:"standard",ranges:{px:[0,0]}}};
}
function mount(t,data,offline=false,imageQueue=null){
  const page=data.previewOnly?"GUV预览.html":"index.html";
  const errors=[],requests=[],vc=new VirtualConsole();vc.on("jsdomError",e=>errors.push(String(e.detail?.stack||e)));
  const dom=new JSDOM(read(page),{url:(offline?"https://example.invalid/":"http://127.0.0.1/")+page,
    runScripts:"outside-only",pretendToBeVisual:true,virtualConsole:vc});
  const w=dom.window,d=w.document,$=id=>d.getElementById(id);
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  if(imageQueue)w.Image=class {set src(value){imageQueue.push(()=>this.onload());}};
  w.GUV_STUDY=data;w.scrollTo=()=>{};w.Element.prototype.scrollIntoView=()=>{};
  w.ResizeObserver=class{observe(){}disconnect(){}};
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event("close"));};
  w.HTMLCanvasElement.prototype.getContext=()=>new Proxy({measureText:()=>({width:15})},{get:(o,k)=>o[k]||(()=>{})});
  Object.defineProperty(w.Element.prototype,"clientWidth",{get:()=>390});
  Object.defineProperty(w.Element.prototype,"clientHeight",{get:()=>220});
  const ok=body=>({ok:true,json:async()=>body});
  w.fetch=async(url,options={})=>{
    const body=options.body?JSON.parse(options.body):null;
    requests.push({url,body});
    if(url==="review-api/marks")return ok({study:data.study,bookmarks:[],notes:[]});
    if(url==="review-api/plan")return ok({kind:"split",label:"更新分裂候选",reason:"沿用编号与轮廓，有膜通道时读取局部原图核对。"});
    if(url==="review-api/apply")return ok({status:"cancelled"});
    return {ok:false,json:async()=>({message:"Mock request"})};
  };
  for(const s of d.querySelectorAll("script[src]")){
    const name=s.getAttribute("src");
    if(name!=="data/study.js")w.eval(read(name)+"\n//# sourceURL="+name);
  }
  const fire=(id,v,type="change")=>{$(id).value=v;$(id).dispatchEvent(new w.Event(type,{bubbles:true}));};
  return {w,d,$,fire,click:id=>$(id).click(),requests,applied:()=>requests.filter(x=>x.url==="review-api/apply").map(x=>x.body)};
}

test("opt-in controls use saved settings, plan their work and undo without touching the original project",async t=>{
  const data=study();data.fields[0].frames[0].manualContours={x:{}};
  const {$,w,click,requests,applied}=mount(t,data);
  assert.equal($("motion-results").hidden,true);
  assert.equal($("drift_tracking").checked,false);assert.equal($("split_detection").checked,false);
  $("extra-menu").open=true;click("split_detection");
  assert.equal($("event-enabled").checked,false);
  assert.match($("flow-apply").textContent,/分裂/);assert.equal($("flow-confirm").hidden,true);
  assert.equal($("raw-window").hidden,true);assert.equal(applied().length,0);
  await wait(480);
  assert.deepEqual(requests.find(x=>x.url==="review-api/plan").body.strategy,{split_detection:true});
  assert.equal($("apply-impact").dataset.action,"split");
  click("flow-tune");click("drift_tracking");
  assert.match($("flow-apply").textContent,/追踪/);
  click("flow-use-saved");assert.equal($("split_detection").checked,false);assert.equal($("drift_tracking").checked,false);
  click("split_detection");click("flow-apply");await wait(35);
  assert.equal(applied().length,1);assert.deepEqual(applied()[0].strategy,{split_detection:true});
  assert.deepEqual(data.simpleAnalysis.strategy,{});
  assert.equal(w.GUVReviewFlow(data).def.strategy.split_detection,undefined);
});

test("saved motion survives changed matching, linking and filters without replaying stale IDs",async t=>{
  const data=study({saved:true}),f=data.fields[0];
  f.relinkAudit.proposals=[{fragment:9,old:8,sourceIds:[9],observationIndices:[2],frames:[9],
    shift:1.4,sizeChange:.2,similarity:.4,gap:0,accepted:false}];
  const {w,$,click,fire,applied}=mount(t,data);
  assert.equal($("split_detection").checked,true);assert.equal($("drift_tracking").checked,true);
  click("flow-tune");fire("fit","conservative");fire("tracking-strength","9","input");fire("tracking-strength","9");
  assert.match($("relink-status").textContent,/保存/);
  assert.match($("flow-apply").textContent,/追踪/);assert.equal($("flow-confirm").hidden,true);
  const flow=w.GUVReviewFlow(data);flow.setScope(flow.def.cohort,"conservative");
  const result=flow.selection(f);
  assert.equal(result.identityPreview,false);
  assert.equal(result.replay.ids[2][2],8);assert.equal(result.replay.ids[0][0],1);
  click("flow-use-saved");
  fire("tracking-strength","8","input");fire("tracking-strength","8");assert.equal($("flow-apply").hidden,false);
  click("flow-use-saved");click("drift_tracking");click("split_detection");click("flow-apply");await wait(35);
  assert.deepEqual(applied()[0].strategy,{});
});

test("candidate list uses the full field, compares original frame numbers and reveals an excluded object",async t=>{
  const data=study({saved:true,second:true});
  const {w,d,$,click,fire,applied}=mount(t,data);
  assert.match($("motion-drift").textContent,/1 段/);assert.match($("motion-split").textContent,/1 条候选/);
  assert.equal($("motion-drift-csv").getAttribute("href"),"results/漂移接回.csv");
  assert.equal($("motion-split-csv").getAttribute("href"),"results/疑似分裂.csv");
  click("toggle-filters");click("top-enabled");click("top-score");fire("top-limit","1000","input");
  assert.equal($("frame-in").textContent,"0");assert.equal($("motion-split").hidden,false);
  fire("open-filter","selected");click("motion-split");
  assert.equal($("motion-dialog").open,true);
  assert.equal($("motion-channel").value,"c1");assert.match($("motion-evidence").textContent,/10%/);
  const cards=d.querySelectorAll("#motion-frames figure");
  assert.deepEqual([...cards].map(el=>el.querySelector("strong").textContent),["第 7 帧","第 8 帧","第 9 帧","第 10 帧","第 12 帧"]);
  assert.equal($("frame-number").value,"7");
  cards[2].querySelectorAll("button")[1].click();
  assert.equal($("motion-dialog").open,false);assert.equal($("lookup").value,"01_00_G03");
  assert.equal($("frame-number").value,"9");assert.equal($("frame-in").textContent,"0");
  assert.equal($("event-enabled").checked,false);
  click("motion-drift");assert.equal(d.querySelectorAll("#motion-frames figure").length,2);click("motion-close");
  assert.equal($("frame-number").value,"9");assert.equal($("lookup").value,"01_00_G03");
  fire("field","01_01");assert.equal($("motion-results").hidden,true);
  fire("field","01_00");assert.equal($("motion-results").hidden,false);
  click("ui-language");await wait(25);click("motion-split");await wait(25);
  for(const id of ["motion-heading","motion-results","motion-evidence","motion-caution","motion-frames"])
    assert.doesNotMatch($(id).textContent,/[\u3400-\u9fff]/);
  assert.equal(applied().length,0);assert.equal(w.GUVManual.current.includedIds["01_00"],undefined);
});
test("an offline project with contour-only candidates distinguishes poor evidence from no candidates",t=>{
  const data=study({saved:true}),r=data.fields[0].splitReview;
  r.membrane=false;r.note="未指定膜通道，仅检查轮廓变化。";
  Object.assign(r.candidates[0],{gapFrame:null,ambiguous:true});
  const {$,click,requests}=mount(t,data,true);click("motion-split");
  assert.match($("motion-evidence").textContent,/仅检查轮廓/);
  assert.match($("motion-evidence").textContent,/编号或配对存疑/);click("motion-close");
  assert.equal(requests.some(x=>x.url==="review-api/apply"),false);
});
test("an empty saved review explains a short time series and preserves CSV access",t=>{
  const data=study({saved:true}),f=data.fields[0];
  f.splitReview={version:1,membrane:false,note:"时序过短，无法检查分裂。",candidates:[]};
  f.motionAudit={version:1,accepted:0,links:[]};
  const {$}=mount(t,data);assert.equal($("motion-drift").disabled,true);
  assert.equal($("motion-split").disabled,true);assert.equal($("motion-split-csv").hidden,false);
  assert.match($("motion-note").textContent,/时序过短/);
});
test("trial keeps the saved drift IDs and submits the two independent switches to a full run",async t=>{
  const {d,$,click,fire,applied}=mount(t,study({saved:true,trial:true}));
  click("split_detection");fire("fit","conservative");
  assert.match($("relink-status").textContent,/保存/);
  click("applyFull");await wait(50);
  assert.deepEqual(applied()[0].strategy,{drift_tracking:true});
  assert.equal(d.querySelectorAll("#drift_tracking").length,1);
});

test("a changed ID at the reference, membrane check or later frame follows each stored observation",t=>{
  const data=study({saved:true}),f=data.fields[0],r=f.splitReview.candidates[0];
  // The parent ID changes once, and one ID is retained on a daughter.
  f.frames[1].objects[0][0]="01_00_G06";
  f.frames[3].objects[1][0]="01_00_G07";
  f.frames[5].objects[1][0]="01_00_G01";
  r.labelsByFrame={"7":[r.parent],"8":["01_00_G06"],"9":[r.first,r.second],
    "10":[r.first,"01_00_G07"],"12":[r.first,r.parent]};
  r.ambiguous=true;
  const {$,d,click}=mount(t,data);
  click("motion-split");
  const cards=d.querySelectorAll("#motion-frames figure");
  assert.match(cards[1].textContent,/G06/);
  assert.match(cards[3].textContent,/G07/);
  cards[4].querySelectorAll("button")[1].click();
  assert.equal($("frame-number").value,"12");
  assert.equal($("lookup").value,r.parent);
});
test("a candidate can be inspected after a draft without changing the saved IDs or statistical scope",async t=>{
  const data=study({saved:true}),{$,click,fire,w,d,applied}=mount(t,data);
  click("flow-reference-here");click("flow-tune");
  click("drift_tracking");click("split_detection");
  assert.equal($("motion-results").hidden,false);
  assert.equal($("flow-confirm").hidden,true);
  click("motion-split");click("motion-close");
  click("flow-use-saved");
  assert.equal($("drift_tracking").checked,true);assert.equal($("split_detection").checked,true);
  assert.equal($("flow-apply").hidden,true);assert.equal($("event-enabled").checked,false);
  click("ui-language");await wait(25);
  click("motion-drift");await wait(25);
  assert.doesNotMatch($("motion-dialog").textContent,/[\u3400-\u9fff]/);
  const item=$("motion-evidence").querySelector("span");
  assert.match(item.textContent,/G09.*G08/);
  d.querySelector("#motion-frames figure+figure button").click();
  assert.equal($("lookup").value,"01_00_G08");
  assert.equal($("frame-number").value,"9");
  click("ui-language");await wait(25);
  assert.match($("motion-drift").textContent,/接回 1 段/);
  assert.equal(w.GUVReviewFlow(data).read(),null);assert.equal(applied().length,0);
});
test("search exposes the independent switches without running them",async t=>{
  const {w,d,$,click,fire,applied}=mount(t,study());
  const find=async(text,id)=>{
    click("task-finder");fire("task-query",text,"input");
    $("task-query").dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter",bubbles:true,cancelable:true}));
    await wait(45);assert.equal(d.activeElement.id,id);
  };
  await find("疑似分裂","split_detection");
  await find("漂移追踪","drift_tracking");
  await find("track drifting GUVs","drift_tracking");
  await find("possible split","split_detection");
  assert.equal($("drift_tracking").checked,false);assert.equal($("split_detection").checked,false);
  assert.equal(applied().length,0);
});

test("unassigned transition frames expose the image without a guessed ID or contour",t=>{
  const data=study({saved:true}),field=data.fields[0];
  Object.assign(field.splitReview.candidates[0],{reference:7,lastSingle:7,firstPair:10,gapFrame:11});
  Object.assign(field.motionAudit.links[0],{from:7,to:11,gap:3,method:"continuous_rim"});
  const {d,click}=mount(t,data);
  click("motion-split");
  const cards=()=>[...d.querySelectorAll("#motion-frames figure")];
  const middle=cards().filter(c=>c.textContent.includes("过渡帧"));
  assert.equal(middle.length,2);
  assert(middle.every(c=>c.querySelector("canvas")&&!c.querySelector("button")));
  click("motion-close");click("motion-drift");
  const gap=cards().filter(c=>c.textContent.includes("缺测"));
  assert.equal(gap.length,3);
  assert(gap.every(c=>!c.querySelector("button")));
  assert.match(d.querySelector("#motion-evidence").textContent,/同尺度连续圆边/);
});

test("eight mixed-channel cards settle even with the bounded frame cache",t=>{
  const data=study({saved:true}),f=data.fields[0];
  f.frames.push(...[13,14].map(sourceFrame=>({...structuredClone(f.frames[5]),sourceFrame})));
  Object.assign(f.motionAudit.links[0],{from:7,to:14,gap:6,method:"continuous_rim"});
  const queue=[];
  const {d,$,click,fire}=mount(t,data,false,queue);
  function flush(){
    for(let i=0;i<100&&queue.length;i++)queue.shift()();
    assert.equal(queue.length,0,"preview kept re-requesting evicted channel images");
    const cards=d.querySelectorAll("#motion-frames canvas");
    assert.equal(cards.length,8);
    assert.deepEqual([...cards].map(c=>c.dataset.status),Array(8).fill("ready"));
  }
  fire("image-channel","mix");click("motion-drift");
  assert.equal($("motion-channel").value,"mix");
  flush();
  fire("motion-channel","c1");flush();
  fire("motion-channel","mix");flush();
  click("motion-outlines");flush();
});
