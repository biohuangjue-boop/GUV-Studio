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
function mount(t,{online=true,query="",page="index.html",data=fixture(),variants}={}){
  const errors=[],downloads=[],requests=[];
  const virtualConsole=new VirtualConsole();
  virtualConsole.on("jsdomError",e=>errors.push(e));
  const dom=new JSDOM(src(page),{runScripts:"outside-only",pretendToBeVisual:true,virtualConsole,
    url:(online?"http://127.0.0.1/":"https://example.invalid/")+"review/"+page+query});
  const w=dom.window,d=w.document,$=id=>d.getElementById(id);
  w.GUV_STUDY=data;
  w.Blob=Blob;
  w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event("close"));};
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
    if(name==="data/review_variants.js")w.GUV_REVIEW_VARIANTS=variants;
    else if(name!=="data/study.js")w.eval(src(name)+"\n//# sourceURL="+name);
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

test("tail inspection compares saved frames, keeps measurements and exports evidence",async t=>{
  const data=fixture(),f=data.fields[0];
  f.frames[2].objects.shift();
  f.tailAudit={version:1,tracks:{"01_00_G01":{last:2,frame:3,checked:[3],similar:1,status:"other_id",candidateId:"01_00_G03"}}};
  const {$,click,event,downloads}=mount(t,{data});
  assert.equal($("inspect-tail").hidden,false);
  event("open-filter","change","selected");
  click("inspect-tail");
  assert.equal($("lookup").value,"01_00_G01");
  assert.equal($("compare").getAttribute("aria-pressed"),"true");
  assert.equal($("reference-frame").value,"1");
  assert.equal($("frame-number").value,"3");
  assert.match($("tail-text").textContent,/换号.*G03/);
  assert.equal($("tail-note").hidden,false);
  click("back");
  click("tail-jump");
  assert.equal($("frame-number").value,"3");
  click("tail-download");
  assert.match(await downloads[0].file.text(),/01_00_G01.*换号.*01_00_G03/);
  assert.equal(f.frames[2].objects.length,2);
});

test("tail controls stay hidden without a saved audit",t=>{
  const {$}=mount(t);
  for(const id of ["inspect-tail","tail-note","tail-download"])assert.equal($(id).hidden,true);
});

test("brightfield-only fields label intensities as gray levels, never change multi-channel quantification",t=>{
  const data=fixture(),bf=data.fields[0];
  bf.brightfield=0;
  bf.channels[0].name="明场 · Brightfield";
  const mixed=fixture().fields[0];
  Object.assign(mixed,{key:"02_00",file:"02",brightfield:1,brightfieldLabel:"明场 · Brightfield"});
  for(const fr of mixed.frames){
    fr.images.push(1);
    for(const o of fr.objects)o[0]=o[0].replace("01_00","02_00");
  }
  data.fields.push(mixed);
  const {$,event,d}=mount(t,{data});
  assert.equal($("brightfield-note").hidden,false);
  assert.equal($("regionHeading").textContent,"固定核心平均灰度");
  assert.equal($("channel-label").textContent,"明场通道");
  assert.match($("metric").options[0].textContent,/平均灰度/);
  $("profile").open=true;
  event("profile","toggle");
  assert.match($("trace-intensity-label").textContent,/平均灰度/);
  const mem=d.querySelector('#zones [data-zone="mem"]');
  mem.click();
  assert.match(mem.dataset.tip,/膜区平均灰度/);
  event("field","change",mixed.key);
  assert.equal($("brightfield-note").hidden,true);
  assert.equal($("channel-label").textContent,"荧光通道");
  assert.equal($("regionHeading").textContent,"膜区平均荧光");
  assert.equal($("trace-channel").options.length,1);
  assert.deepEqual(Array.from($("image-channel").options,o=>o.value),["c0","c1","bright-mix"]);
  event("image-channel","change","bright-mix");
  assert.equal($("trace-channel").value,"0");
  assert.match($("channel-key").textContent,/仅叠加显示/);
  event("field","change",bf.key);
  assert.equal($("brightfield-note").hidden,false);
  assert.match(mem.textContent,/膜区平均灰度/);
});

test("a brightfield locator and a membrane dye read distinct image planes in both overlays",t=>{
  const data=fixture(),f=data.fields[0];
  Object.assign(f,{locator:1,brightfield:1,brightfieldLabel:"明场",membraneChannel:2,
    hasMembrane:true,membraneLabel:"Cy5"});
  f.channels.push({id:2,name:"Cy5"});
  for(const fr of f.frames)fr.images.push(1,2);
  const {w,$,event}=mount(t,{data});
  assert.equal($("image-channel").value,"c1");
  assert.deepEqual(Array.from($("trace-channel").options,o=>o.value),["0","2"]);
  const loaded=[];
  w.Image=class{set src(url){loaded.push(url);}};
  // The first visible brightfield image is cached. Only the missing layer
  // should load when changing between BF + primary and membrane + primary.
  event("image-channel","change","bright-mix");
  assert.deepEqual(loaded,["frames/01_00/01_c0.webp"]);
  event("image-channel","change","mix");
  assert.deepEqual(loaded,["frames/01_00/01_c0.webp","frames/01_00/01_c2.webp"]);
  assert.match($("channel-key").textContent,/Cy5/);
  assert.equal($("trace-channel").value,"0");
  delete f.membraneChannel;
  f.membraneLabel="未知";
  event("field","change",f.key);
  assert.equal($("image-channel").querySelector('[value="mix"]'),null);
  assert.ok($("image-channel").querySelector('[value="bright-mix"]'));
});

test("image-only brightfield and membrane tabs never clear the quantitative channel",async t=>{
  const data=fixture(),f=data.fields[0];
  Object.assign(f,{locator:1,brightfield:1,membraneChannel:2,hasMembrane:true,membraneLabel:"Cy5",
    acquisition:{version:1,scene:1,z:1},imageChannels:[...f.channels,{id:1,name:"明场"},{id:2,name:"Cy5"}]});
  for(const fr of f.frames){
    fr.images.push(1,2);
    fr.acquisition={0:{exposure_ms:500},1:{exposure_ms:16},2:{exposure_ms:200}};
  }
  const {$,d}=mount(t,{data});
  $("acquisition-panel").open=true;
  await sleep(15);
  for(const [channel,exposure] of [[2,200],[1,16],[0,500]]){
    d.querySelector('#acquisition-content button[data-channel="'+channel+'"]').click();
    assert.equal($("image-channel").value,"c"+channel);
    assert.equal($("trace-channel").value,"0");
    assert.match($("acquisition-current").textContent,new RegExp(exposure+" ms"));
  }
});

test("trajectory filter keeps measured edges without using a weak seed",t=>{
  const data=fixture(),f=data.fields[0];
  data.smartAnalysis.clearOnly=true;
  for(const fr of f.frames){
    const o=fr.objects[0];
    o[22]="原图实测";o[27]=[90,32,31,1.03,.97,.99];
    if(fr.sourceFrame===2)Object.assign(o[24],{keep:false,reasons:["weak_edge"],edgeCoverage:.71});
  }
  const {w,$,event}=mount(t,{data});
  const ids=w.GUVReliable.idsFrom(f),weak=f.frames[1].objects[0];
  const select=(ref=null,limit=null,after=false)=>w.GUVStability.select(f,ids,[0,0],true,"standard","trajectory",ref,limit,[],[],after);
  assert.equal(select().stable.code(weak),"track_support");
  assert.equal(select().keep.has(weak),true);
  assert.equal(select(2).keep.has(weak),false);
  assert.equal(select(2,null,"since").keep.has(weak),false);
  assert.equal(select(1,1).keep.has(weak),true);
  assert.equal(select(2,1).keep.has(weak),false);
  event("flow-admission","change","trajectory");
  assert.match($("selection-count").textContent,/同号支持/);
  assert.match($("stability-guide").textContent,/弱边缘/);
  assert.equal(w.GUVStability.ringChange({...f,localRecovery:{ringGap:{maxGap:2}},candidateMode:"auto"},link),false);
  assert.equal(w.GUVStability.ringChange({...f,localRecovery:{},candidateMode:"auto"},link),true);
});

test("the moving core has its own pixel count and can be dimmer than both contour regions",t=>{
  const data=fixture();
  data.fields[0].frames[0].objects[0][25][0].splice(5,2,83,78);
  const second=data.fields[0].frames[1].objects[0];
  second[13][0][6]=23;
  const {d,event}=mount(t,{data});
  const buttons=[...d.querySelectorAll("#zones [data-zone]:not([data-zone=whole])")];
  const shown=()=>buttons.map(b=>Number(b.querySelector("b").textContent));
  const counts=()=>buttons.map(b=>Number(b.dataset.tip.match(/本帧取样 (\d+) 像素/)?.[1]));
  assert.deepEqual(shown(),[51,102,83]);
  assert.deepEqual(counts(),[15,110,150]);
  assert.match(buttons[0].dataset.tip,/中心区域/);
  event("reading","change","net");
  assert.deepEqual(shown(),[46,97,78]);
  event("frame-number","change","2");
  assert.deepEqual(counts(),[23,110,150]);
  assert.deepEqual(shown(),[47,99,41]);
});

test("whole contour uses its own saved readings, dynamic help and independent curve",async t=>{
  const data=fixture(),field=data.fields[0];
  field.regionFluorescence.version=3;
  for(const frame of field.frames)for(const o of frame.objects)o[25][0].push(80+frame.sourceFrame,75+frame.sourceFrame,500+frame.sourceFrame,0,"实测");
  const {d,w,$,click,event,downloads}=mount(t,{data,query:"?zone=whole&reading=net"});
  const btn=d.querySelector("[data-zone=whole]");
  assert.equal($("regionHeading").textContent,"全轮廓内平均荧光");
  assert.equal($("signalValue").textContent,"76.00");
  assert.equal($("signalChart").querySelectorAll("circle").length,3);
  assert.match($("group").href,/metric=wholeNet/);
  btn.getBoundingClientRect=()=>({left:300,right:400,top:90,bottom:150});
  btn.focus();
  d.dispatchEvent(new w.Event("scroll"));
  assert.equal($("control-tip").hidden,false);
  assert.match($("control-tip").textContent,/501 像素/);
  assert.match($("control-tip").textContent,/81\.00 − 5\.00/);
  event("frame-number","change","2");
  await Promise.resolve();
  assert.match($("control-tip").textContent,/502 像素/);
  assert.equal($("signalValue").textContent,"77.00");
  click("pair");
  assert.equal(btn.getAttribute("aria-pressed"),"false");
  assert.equal(d.querySelectorAll("#zones [aria-pressed=true]").length,2);
  click("pair");
  assert.equal(btn.getAttribute("aria-pressed"),"true");
  click("download-single");
  const csv=await downloads.at(-1).file.text();
  for(const key of ["core","mem","inner","whole"])for(const mode of ["mean","net"])
    assert.ok(csv.includes(w.GUVSignalColumns.name(key,mode)));
  assert.match(csv,/"82","77","502"/);
});

test("legacy records never infer a whole mean from the saved bands",t=>{
  const {d,$}=mount(t,{query:"?zone=whole"});
  const btn=d.querySelector("[data-zone=whole]");
  assert.equal(btn.querySelector("b").textContent,"—");
  assert.match(btn.dataset.tip,/旧项目/);
  btn.click();
  assert.equal($("regionHeading").textContent,"固定核心平均荧光");
});

test("explain the existing ranking without changing the roster, draft or weights",async t=>{
  for(const trial of [false,true]){
    const data=fixture({stage:trial?"trial":"review"});
    const {w,d,$,click,requests,event}=mount(t,{page:trial?"GUV预览.html":"index.html",data});
    w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
    w.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new w.Event("close"));};
    const draft=JSON.stringify(w.localStorage);
    assert.equal($("top-enabled").checked,false);
    click("score-help");
    assert.match(d.querySelector(".score-guide").textContent,/60%.*40%/);
    d.querySelector(".score-head button").click();
    assert.equal($("top-enabled").checked,false);
    assert.equal(JSON.stringify(w.localStorage),draft);
    click("top-enabled");
    event("top-limit","input","1");
    const box=$("top-rank-content").closest("details");
    box.open=true;
    box.dispatchEvent(new w.Event("toggle"));
    const s=d.querySelector("#top-rank-content button.score-link");
    assert.ok(s);
    assert.equal(s.textContent,"990");
    const ranked=JSON.stringify(w.localStorage);
    s.click();
    const result=d.querySelector(".score-guide").textContent;
    assert.match(result,/01_00_G01 · 990 分/);
    assert.match(result,/1000 × 60% ＋ 974 × 40%/);
    assert.match(result,/97.0%/);
    assert.match(result,/追踪贡献 600 分/);
    assert.match(result,/合计取整 990/);
    assert.match(result,/96.0%/);
    d.querySelector(".score-head button").click();
    assert.equal(JSON.stringify(w.localStorage),ranked);
    assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
    assert.equal($("top-limit").value,"1");
  }
});

test("quality changes ranks and coverage in place, formulas and confirmation agree",async t=>{
  const data=fixture();
  for(const fr of data.fields[0].frames){
    const a=fr.objects[0];a[24].edgeCoverage=.7;a[24].gapFraction=.18;
    // v4 ranks the weak edge in G02 as well. Keep its components below G01
    // without relying on the old implicit exclusion of weak outlines.
    const weak=fr.objects[1];weak[24].edgeCoverage=.2;weak[24].gapFraction=.7;weak[20]=weak[19]=null;
    if(fr.sourceFrame>1)a[20]=a[19]=null;
    if(fr.sourceFrame>1){const b=fr.objects[2];b[24].edgeCoverage=1;b[24].gapFraction=0;}
  }
  const {w,d,$,event,click,requests}=mount(t,{data});
  event("top-limit","input","1");
  $("top-review").open=true;event("top-review","toggle");
  const scope=d.querySelector("#top-rank-content select");
  scope.value="chosen";
  scope.dispatchEvent(new w.Event("change"));
  const row=()=>d.querySelector("#top-rank-content tbody tr")?.textContent;
  assert.match(row(),/G01/);
  assert.equal($("quality-controls").hidden,false);
  event("quality-preset","change","edges");
  assert.match(row(),/G03/);
  assert.equal($("frame-in").textContent,"0");
  d.querySelector("#top-rank-content .score-link").click();
  assert.match(d.querySelector(".score-guide").textContent,/× 25% ＋ 1000 × 75%/);
  d.querySelector(".score-head button").click();
  event("quality-minimumCoverage","input","67");
  assert.match(row(),/G01/);
  event("quality-minimumMeasured","input","50");
  assert.equal(row(),"没有符合条件的编号");
  assert.equal(d.querySelector("#top-rank-content .score-link"),null);
  assert.equal($("quality-preset").value,"edges");
  event("quality-preset","change","continuous");
  assert.equal($("quality-minimumCoverage").value,"67");
  assert.equal($("quality-minimumMeasured").value,"50");
  click("quality-reset");
  assert.match(row(),/G01/);
  event("quality-preset","change","size");
  assert.match(row(),/G03/);
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
  click("flow-confirm");await sleep(30);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.action,"confirm");
  assert.equal(body.selection.quality.minimumMeasured,0);
  assert.equal(body.selection.quality.measurement,50);
  assert.equal(body.selection.topN,1);
  await sleep(680);
});

test("extended recovery uses independent gates and quality in trial handoff",async t=>{
  const {w,d,$,event,click,requests}=mount(t,{page:"GUV预览.html",data:fixture({stage:"trial"})});
  click("top-enabled");event("quality-preset","change","continuous");
  event("tracking-strength","input","12");event("tracking-strength","change");
  assert.equal($("relink-extended").hidden,false);
  assert.match($("tracking-strength-value").textContent,/12/);
  assert.equal($("stability-mode").value,"balanced");
  for(let i=0;i<=12;i++)assert.equal(w.GUVStability.strengthNumber(w.GUVStability.strengthSettings(i).relink),i);
  click("applyTrial");await sleep(30);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.relink.max_gap,12);
  assert.equal(body.quality.minimumCoverage,0);
  await sleep(680);
});

test("same-ID raw search extends independently of fragment matching, including trial handoff",async t=>{
  const {w,$,event,click,requests}=mount(t,{page:"GUV预览.html",data:fixture({stage:"trial"})});
  const base=w.GUVStability.strengthSettings(5).relink;
  const extended={...base,same_id_gap:12};
  assert.equal(w.GUVRelink.valid(extended),true);
  assert.equal(w.GUVRelink.valid({...extended,same_id_gap:8}),false);
  assert.equal(w.GUVRelink.equal(base,extended),false);
  assert.equal(w.GUVStability.strengthNumber(extended),5);
  const field={localRecovery:{ringGap:{maxGap:2,arcs:{missing:1,limits:[.6,.25,.75]}}}};
  assert.equal(w.GUVStability.ringChange(field,extended),true);
  assert.equal(w.GUVStability.ringChange(field,{...base,max_shift:.4}),true);
  assert.equal(w.GUVStability.ringChange({...field,candidateMode:"free_outline"},extended),false);
  event("tracking-strength","input","6");event("tracking-strength","change");
  event("relink-same-id","change","12");
  event("tracking-strength","input","5");event("tracking-strength","change");
  assert.equal($("relink-max_gap").value,"2");
  assert.equal($("relink-same-id").value,"12");
  click("applyTrial");await sleep(30);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.relink.same_id_gap,12);
  assert.equal(body.relink.max_gap,2);
  assert.equal(body.relink.min_similarity,.75);
  await sleep(680);
});

test("saved same-ID explanations point to the right gap and clear on a restored frame",t=>{
  const data=fixture();
  const field=data.fields[0];
  field.candidateMode="auto";
  field.gapDiagnostics={version:1,byNumber:{"1":[[2,2,1,3,"edge"]]},labels:{edge:"本帧看不清足够长的圆弧"}};
  field.frames[1].objects.shift();
  data.simpleAnalysis.stability="off";
  const {w,$,click,d}=mount(t,{data});
  d.querySelector('#tracks .track[data-id="01_00_G01"]').click();
  assert.match($("selection-object").textContent,/G01/);
  assert.equal($("gap-reasons-file").hidden,false);
  assert.equal(w.GUVStability.missingReason(field,"01_00_G01",2),field.gapDiagnostics.labels.edge);
  assert.equal(w.GUVStability.missingReason(field,"01_00_G01",3),"");
  assert.equal(w.GUVStability.missingReason(field,"01_00_G02",2),"");
  assert.equal(w.GUVStability.missingReason(field,"01_01_G01",2),"");
  assert.equal(w.GUVRelink.valid({...link,same_id_gap:90}),true);
  click("next");
  assert.match($("selection-object").textContent,/本帧看不清足够长的圆弧/);
  click("next");
  assert.doesNotMatch($("selection-object").textContent,/本帧看不清足够长的圆弧/);
});

test("live and trial size filters, sliders and charts use measured diameters with no new analysis",t=>{
  for(const trial of [false,true]){
    const data=fixture({stage:trial?"trial":"review"}),field=data.fields[0];
    for(const f of field.frames){
      const o=f.objects[0];
      o[23]=59.02;o[4]=59.02; // detector/legacy display and actual contour disagree
      o[20]=f.sourceFrame===1?55.97:67.3;o[19]=Math.PI*o[20]**2/4;
    }
    const {$,event,click,requests}=mount(t,{data,page:trial?"GUV预览.html":"index.html"});
    assert.equal($(trial?"loBar":"flow-low-bar").max,"68");
    event(trial?"lo":"flow-low","input","57");
    if(trial)assert.match($("count").textContent,/^本帧入选 0 颗/);
    else{
      assert.equal($("frame-in").textContent,"0");
      assert.equal($("frame-clear").textContent,"0");
      assert.match($("draft-lines").textContent,/等效直径（px）.*57–不限/);
      click("next");
      assert.equal($("frame-in").textContent,"1");
      assert.equal($("frame-clear").textContent,"1");
      assert.match($("reason").textContent,/实测等效直径 67\.3/);
      assert.equal($("flow-confirm").hidden,false);
    }
    assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
  }
});

test("final size, measured-only ranking, reference membership and missing values share one rule",t=>{
  const data=fixture(),f=data.fields[0];
  f.spatialUnit="µm";f.pixelScale=.45;
  data.smartAnalysis.ranges={"µm":[0,0]};
  for(const fr of f.frames){
    const o=fr.objects[0];o[23]=60;o[4]=16;o[11]=Math.PI*16**2/4;
    o[20]=fr.sourceFrame===3?40:17;o[19]=Math.PI*o[20]**2/4;
  }
  const {w}=mount(t,{data}),api=w.GUVReliable,ids=api.idsFrom(f);
  const pick=(range,ref=null,top=null,mode="all")=>w.GUVStability.select(f,ids,range,false,"standard","off",ref,top,[],[],mode);
  const first=f.frames[0].objects[0],last=f.frames[2].objects[0];
  let p=pick([17,17],null,1);
  assert.equal(p.ranking.records.get(1).goodFrames,2);
  assert.equal(p.sizes[0].median,17);
  assert.equal(p.keep.has(first),true);
  assert.equal(p.keep.has(last),false);
  assert.match(p.reason(last),/实测等效直径超出范围/);
  p=pick([17,17],1,1,"reference");
  assert.equal(p.keep.has(last),true);
  assert.equal(p.ranking.records.get(1).goodFrames,3);
  p=pick([17,17],2,null,"anchor");
  assert.equal(p.sizes[0].outside,true);
  assert.equal(p.keep.has(last),true);
  assert.equal(pick([17,17],2,null,"since").keep.has(last),false);
  f.circleSize=true;
  assert.equal(pick([16,16]).keep.has(first),true);
  assert.equal(pick([17,17]).keep.has(first),false);
  first[14]="待复核估计";
  assert.equal(pick([0,100]).keep.has(first),false);
  assert.equal(pick([0,0]).keep.has(first),true);
  assert.equal(pick([0,0]).sizes[0].measured,1);
  first[14]="原图轮廓实测";f.circleSize=false;
  assert.equal(api.diameter(first.slice(0,19),false),16);
  first[19]=null;
  assert.equal(api.diameter(first,false),null);
  assert.match(pick([0,100]).reason(first),/实测等效直径缺测/);
  assert.equal(pick([0,0]).keep.has(first),true);
  first[19]=2;first[20]=NaN;
  assert.equal(api.diameter(first,false),null);
});

test("comparison reads measured sizes from raw, compact and inherited geometries",t=>{
  const data=fixture(),f=data.fields[0];f.circleSize=true;
  for(const frame of f.frames){
    const o=frame.objects[0];o[23]=60;o[20]=29;o[19]=Math.PI*29**2/4;
  }
  const variant={key:"v",frames:f.frames.map(fr=>({sourceFrame:fr.sourceFrame,objects:[
    ["V1",50,50,12,true,false,null,{diameter:31,area:31**2*Math.PI/4}],
    ["V2",75,50,31,true,false,null,{diameter:20,area:100*Math.PI}],
    ["V3",95,50,31,true,false,null]
  ]}))};
  const shared={key:"reuse",geometryKey:"v",frames:f.frames.map(fr=>({sourceFrame:fr.sourceFrame,
    assignments:[["X1",false],["X2",false],["X3",false]]}))};
  const variants={fields:{[f.key]:{variants:[variant,shared],recommended:"reuse"}}};
  const {$,event,click}=mount(t,{page:"参数与追踪复核.html",query:"?lo=31&hi=31",data,variants});
  assert.equal($("error").textContent,"");
  assert.equal($("ashown").textContent,"入选 1 / 定位 2");
  assert.equal($("bshown").textContent,"入选 1 / 定位 3");
  assert.match($("bsub").textContent,/等效直径缺测 1 颗/);
  $("trackSide").value="b";$("trackID").value="X1";click("find");
  assert.match($("picked").textContent,/本侧入选.*实测等效直径 31/);
  click("next");assert.equal($("ashown").textContent,"入选 0 / 定位 3");
  event("afilter","change","fixed");
  assert.equal($("ashown").textContent,"入选 1 / 定位 3");
});

test("current frame, selections, filters, anchor, undo, measurements",async t=>{
  const {$,d,event,click}=mount(t);
  assert.equal($("frame-found").textContent,"2");
  assert.equal($("frame-in").textContent,"2");
  assert.equal($("frame-clear").textContent,"1");
  assert.equal($("selected").textContent,"01_00_G01");
  assert.match($("reason").textContent,/实测等效直径 31/);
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
  assert.equal(last.cells[2].textContent,"—"); // Legacy project, no whole-contour estimate.
  assert.equal(last.cells[3].textContent,"2.00");
  assert.equal(last.cells[4].textContent,"3.00");
  assert.equal(last.cells[5].textContent,"1.00");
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

test("undo refreshes saved status and a size filter never turns the remove list into an add list",t=>{
  const data=fixture({stage:"confirmed"});
  data.simpleAnalysis.groupSummaryVersion=2;data.simpleAnalysis.trackSummaryVersion=1;
  const {$,d,event,click}=mount(t,{data});
  assert.equal($("flow-results").hidden,false);
  d.querySelector("#tracks .change").click();
  assert.equal($("flow-results").hidden,true);
  assert.match($("flow-title").textContent,/名单已调整/);
  click("undo");
  assert.equal($("flow-results").hidden,false);
  assert.equal($("flow-confirm").hidden,true);
  assert.match($("flow-title").textContent,/已确认/);
  click("mask-frame");click("undo");
  assert.equal($("flow-results").hidden,false);
  event("flow-high","input","25");
  assert.equal($("tracks").dataset.tab,"kept");
  assert.equal(d.querySelector("#tracks .track").dataset.id,"01_00_G02");
  assert.match($("selection-object").textContent,/未入选/);
  click("next");assert.equal($("tracks").dataset.tab,"kept");
  click("candidates");assert.equal($("tracks").dataset.tab,"candidates");
});

test("adding a searched or unselected row follows that ID to the kept list and can be undone",async t=>{
  const data=fixture();
  data.smartAnalysis.clearOnly=true;
  for(const f of data.fields[0].frames){
    const weak=f.objects[1];
    weak[0]="01_00_G134";
    f.objects.push([...weak]);
    f.objects.at(-1)[0]="01_00_G135";
  }
  const {$,click,event,d,requests}=mount(t,{data});
  const add=()=>d.querySelector('#tracks [data-id="01_00_G135"] .include').click();
  const selected=()=>{
    assert.equal($("selected").textContent,"01_00_G135");
    assert.equal($("tracks").dataset.tab,"kept");
    assert.equal(d.querySelector("#tracks .active").dataset.id,"01_00_G135");
    assert.equal($("frame-in").textContent,"2");
    assert.match($("trackInfo").textContent,/手动加入 · 3 \/ 3 帧/);
    assert.equal($("include-track").hidden,true);
  };
  click("candidates");add();selected();
  click("undo");
  assert.equal($("frame-in").textContent,"1");
  assert.equal($("tracks").dataset.tab,"candidates");
  event("lookup","input","G135");event("search","submit");add();selected();
  click("undo");
  for(const mode of ["visible","all"]){
    event("open-filter","change",mode);event("lookup","input","G135");event("search","submit");
    assert.equal($("tracks").hidden,true);
    assert.equal($("include-track").hidden,false);
    assert.equal($("include-track").disabled,false);
    click("include-track");selected();
    if(mode==="visible")click("undo");
  }
  click("flow-confirm");await sleep(30);
  const payload=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(payload.action,"confirm");
  assert.deepEqual(payload.includedIds,{"01_00":["01_00_G135"]});
  await sleep(680);
});

test("extending a partial selection includes remaining measurements once and preserves a masked frame",t=>{
  const data=fixture();
  data.smartAnalysis.ranges.px=[32,0];
  const {$,click,event}=mount(t,{data});
  event("lookup","input","G01");event("search","submit");
  assert.equal($("frame-in").textContent,"0");
  assert.equal($("include-track").textContent,"补入其余 1 帧");
  click("next");click("mask-frame");
  assert.equal($("frame-in").textContent,"0");
  click("include-track");
  assert.match($("trackInfo").textContent,/手动加入 · 2 \/ 3 帧 · 本帧已排除/);
  assert.equal($("frame-in").textContent,"0");
  click("next");assert.equal($("frame-in").textContent,"1");
  click("back");click("back");assert.equal($("frame-in").textContent,"1");
  click("undo");assert.equal($("frame-in").textContent,"0");
  click("next");assert.equal($("mask-frame").textContent,"恢复本帧");
});

test("manual add explains identity, time window and pending analysis restrictions at the point of use",t=>{
  const data=fixture({scope:"anchor"});
  data.smartAnalysis.clearOnly=true;
  data.fields[0].openIdentity=[{id:"01_00_G02",provisional:true}];
  const {$,click,event}=mount(t,{data});
  click("candidates");
  for(const [id,reason] of [["G02",/身份待定/],["G03",/对照第 1 帧没有/]]){
    event("lookup","input",id);event("search","submit");
    assert.equal($("include-track").hidden,false);
    assert.equal($("include-track").disabled,true);
    assert.match($("trackInfo").textContent,reason);
  }
  click("flow-tune");event("area_boundary","change","rim");
  click("candidates");
  assert.equal($("include-track").disabled,true);
  assert.match($("trackInfo").textContent,/先应用或撤销/);
});

test("an added ID with no observation here keeps the current frame and only counts real observations",t=>{
  const data=fixture();
  data.smartAnalysis.ranges.px=[25,0];
  const {$,click,event}=mount(t,{data});
  event("open-filter","change","all");
  event("lookup","input","G03");event("search","submit");
  click("include-track");
  assert.equal($("frame-in").textContent,"1");
  assert.match($("trackInfo").textContent,/手动加入 · 2 \/ 3 帧 · 本帧缺测/);
  assert.equal($("inspect-missing").hidden,false);
  assert.match($("inspect-missing").textContent,/第 2 帧的 G03/);
  click("next");
  assert.equal($("frame-in").textContent,"2");
});

test("a fully masked candidate requires restoring an observation before manual inclusion",t=>{
  const data=fixture();
  data.smartAnalysis.clearOnly=true;
  data.simpleAnalysis.excludedObservations={"01_00":data.fields[0].frames.map(f=>f.sourceFrame+":01_00_G02")};
  const {$,click}=mount(t,{data});
  click("candidates");
  assert.match($("trackInfo").textContent,/实测帧已全部排除/);
  assert.equal($("include-track").disabled,true);
  assert.equal($("mask-frame").textContent,"恢复本帧");
  click("mask-frame");
  assert.equal($("include-track").disabled,false);
  click("include-track");
  assert.equal($("frame-in").textContent,"2");
  assert.match($("trackInfo").textContent,/手动加入 · 1 \/ 3/);
  click("next");assert.equal($("frame-in").textContent,"2");
  assert.match($("trackInfo").textContent,/本帧已排除/);
});

test("single shape never silently exports a different ID outside the analysis window",async t=>{
  const data=fixture();
  for(const fr of data.fields[0].frames.slice(1))fr.objects.splice(1,1);
  for(const fr of data.fields[0].frames)for(const o of fr.objects)o[27]=[90,32,31,1.03,.97,.99];
  const {d,$,click,event,downloads}=mount(t,{data});
  click("next");click("flow-start-here");click("back");
  event("lookup","input","G02");event("search","submit");
  assert.equal($("selected").textContent,"01_00_G02");
  click("shape-single");
  assert.equal($("m-id").value,"01_00_G02");
  assert.match(d.querySelector(".morph-dialog").textContent,/G02 在当前统计时段没有实测记录/);
  assert.equal($("m-export").disabled,true);
  click("m-export");assert.equal(downloads.length,0);
  event("m-metric","change","4");assert.equal($("m-id").value,"01_00_G02");
  event("m-id","change","01_00_G01");
  assert.equal($("m-export").disabled,false);
  click("m-export");
  const csv=await downloads.at(-1).file.text();
  assert.match(csv,/01_00_G01/);assert.doesNotMatch(csv,/01_00_G02/);
});

test("simple table shares live filters, masks and numeric precision without modifying full exports",async t=>{
  const {w,$,d,click,event,downloads,requests}=mount(t,{online:false});
  const preset=name=>d.querySelector('#mx-presets [data-metric="'+name+'"]').click();
  click("download");click("custom-export");
  assert.equal($("mx-dialog").open,true);
  assert.equal($("mx-table").rows.length,4);
  assert.equal($("mx-table").rows[0].cells.length,6);
  assert.equal($("mx-table").rows[1].cells[2].textContent,"2");
  assert.equal($("mx-table").rows[1].cells[3].textContent,"21.5");
  preset("counts");assert.deepEqual([...$("mx-table").rows[1].cells].map(c=>c.textContent),["01_00","1","2","1","2"]);
  preset("regions");click("mx-save");
  const text=await downloads.at(-1).file.text();
  assert.match(text,/膜区减内部平均荧光差（原始）均值 \(ADU\)/);
  assert.match(text,/"59"/);
  click("mx-empty");assert.equal($("mx-save").disabled,true);
  click("mx-m-area");click("mx-remember");click("mx-close");
  click("download");assert.equal(await downloads[0].file.text(),await downloads.at(-1).file.text());
  assert.doesNotMatch(w.localStorage.getItem("guv.metric-export.columns.v1"),/G01|synthetic|01_00/);
  click("mask-frame");click("custom-export");
  assert.equal($("mx-m-area").checked,true);
  assert.equal($("mx-m-diameter").checked,false);
  preset("track");event("mx-id","change","01_00_G01");
  assert.deepEqual([...$("mx-table").rows[1].cells].slice(2,7).map(c=>c.textContent),["2","3","2","32.5","2"]);
  event("mx-mode","change","object");
  assert.equal($("mx-table").rows.length,3);
  click("mx-close");click("undo");event("flow-low","input","29");click("custom-export");preset("counts");
  assert.equal($("mx-table").rows[1].cells[4].textContent,"1");
  click("mx-close");
  assert.equal(requests.filter(r=>r.body).length,0);
});

test("a portable layout contains no values and time cropping never reselects tracks",async t=>{
  const {$,event,click,downloads,d}=mount(t,{online:false});
  click("custom-export");
  d.querySelector('[data-metric="track"]').click();
  event("mx-first","input","2");event("mx-last","input","2");
  assert.equal($("mx-table").rows.length,4);
  assert.deepEqual([...$("mx-table").rows[1].cells].slice(2,6).map(c=>c.textContent),["2","2","1","32"]);
  event("mx-last","input","1");assert.equal($("mx-save").disabled,true);
  click("mx-range-reset");assert.equal($("mx-save").disabled,false);
  assert.equal($("mx-table").rows[1].cells[4].textContent,"3");
  click("mx-template");
  const file=downloads.at(-1).file;
  const recipe=JSON.parse(await file.text());
  assert.equal(recipe.settings.mode,"track");
  assert.deepEqual(Object.keys(recipe.settings).sort(),["columns","mode","sd","source","time","valid"]);
  assert.deepEqual(recipe.settings.columns,["diameter","area"]);
  click("mx-empty");assert.equal($("mx-save").disabled,true);
  Object.defineProperty($("mx-open"),"files",{value:[file],configurable:true});
  event("mx-open","change");await sleep(15);
  assert.equal($("mx-save").disabled,false);
  Object.defineProperty($("mx-open"),"files",{value:[new Blob(["{}"])]});
  event("mx-open","change");await sleep(15);
  assert.match($("mx-status").textContent,/有效/);
  assert.equal($("mx-m-diameter").checked,true);
  click("mx-close");assert.equal($("frame-in").textContent,"2");
});

test("a confirmed sheet never incorporates draft masks, selection settings or edits",async t=>{
  const data=fixture({stage:"confirmed"});
  data.simpleAnalysis.excludedObservations={"01_00":["1:01_00_G01"]};
  const {w,$,event,click}=mount(t,{data});
  click("mask-frame");event("flow-low","input","29");
  const flow=w.GUVReviewFlow(data);
  const sheet=w.GUVSelectionModel(data,flow,{savedOnly:true});
  const view=w.GUVMetricExport.plan(sheet,{mode:"frame",columns:["count"]});
  assert.deepEqual([...view.entries()].map(row=>row.at(-1)),[1,3,3]);
  assert.equal(sheet.edit,undefined);
  const report=mount(t,{data,page:"数据简表.html"});
  assert.match(report.$("mx-source").textContent,/已确认/);
  assert.equal(report.$("mx-table").rows[1].cells[2].textContent,"1");
  assert.equal(report.$("mx-full").hidden,false);
  const unsaved=mount(t,{data:fixture(),page:"数据简表.html"});
  assert.match(unsaved.$("mx-confirmed").textContent,/请从完整复核/);
});

test("frozen exports follow the exact published indices and reject a mismatched timeline",async t=>{
  const data=fixture({stage:"confirmed"});
  data.confirmedRoster={version:1,fields:{"01_00":[null,[2,3,2,[0,2]],[3,3,2,[]]]}};
  const {w,$,click,event}=mount(t,{data,page:"数据简表.html"});
  w.GUVStability.select=()=>{throw Error("unexpected ranking")};
  click("mx-m-area");
  const rows=$("mx-table").rows;
  assert.equal(rows.length,3);
  assert.deepEqual([...rows[1].cells].map(c=>c.textContent),["01_00","2","2","26","2"]);
  assert.equal(rows[2].cells[2].textContent,"0");
  event("mx-mode","change","object");
  assert.deepEqual([...$("mx-id").options].map(c=>c.value),["","01_00_G01","01_00_G03"]);
  const broken=structuredClone(data);broken.confirmedRoster.fields["01_00"][1][0]=3;
  const bad=mount(t,{data:broken,page:"数据简表.html"});
  assert.ok(bad.$("mx-save").disabled);assert.match(bad.$("mx-summary").textContent,/不匹配/);

  const review=mount(t,{data});
  const rowsFor=async button=>{
    review.click(button);
    const csv=await review.downloads.at(-1).file.text();
    return csv.trim().split("\r\n").slice(1).map(line=>line.slice(1,-1).split('","'));
  };
  const counts=async()=> (await rowsFor("primary")).map(r=>[r[2],r[6]]);
  assert.match(review.$("roster-warning").textContent,/确认名单不同/);
  assert.deepEqual(await counts(),[["2","2"],["3","0"]]);
  assert.deepEqual((await rowsFor("download")).map(r=>[r[2],r[4]]),[["2","01_00_G01"],["2","01_00_G03"]]);
  assert.deepEqual((await rowsFor("download-single")).map(r=>r[5]),["否","是","否"]);
  review.click("custom-export");
  assert.deepEqual([...review.$("mx-table").rows].slice(1).map(r=>[r.cells[1].textContent,r.cells[2].textContent]),await counts());
  review.click("mx-close");
  review.click("mask-frame");
  assert.ok(review.$("roster-warning").hidden);
  assert.deepEqual(await counts(),[["1","1"],["2","3"],["3","3"]]);
  review.click("undo");
  assert.deepEqual(await counts(),[["2","2"],["3","0"]]);
  review.event("flow-low","input","29");
  assert.deepEqual(await counts(),[["1","1"],["2","1"],["3","1"]]);
  review.click("flow-use-saved");
  assert.deepEqual(await counts(),[["2","2"],["3","0"]]);
  const invalid=mount(t,{data:broken});
  for(const button of ["primary","download","download-single"])invalid.click(button);
  assert.equal(invalid.downloads.length,0);
  assert.match(invalid.$("flow-message").textContent,/不匹配/);
});

test("mixed units, missing channels, empty measurements and anchor windows remain explicit",async t=>{
  const data=fixture({scope:"anchor"});
  const f=data.fields[0],next=structuredClone(f);
  next.key="02_00";next.spatialUnit="µm";next.signalUnit="灰度";
  next.channels[0].name="Cy5";delete next.regionFluorescence;
  for(const fr of next.frames)fr.objects=[];
  data.fields.push(next);data.smartAnalysis.ranges["µm"]=[0,35];
  data.simpleAnalysis.cohort.frames={"01_00":2,"02_00":2};
  const {w}=mount(t,{data});
  const sheet=w.GUVSelectionModel(data,w.GUVReviewFlow(data),{savedOnly:true});
  const plan=spec=>w.GUVMetricExport.plan(sheet,{mode:"frame",valid:true,...spec});
  const both=plan({columns:["diameter","area","raw","count"]});
  assert.equal(both.count(),4);
  for(const u of ["长度单位","面积单位","强度单位"])assert.ok(both.headers.includes(u));
  const rows=[...both.entries()];
  assert.ok(rows.every(r=>r[1]>=2&&r.length===both.headers.length));
  assert.ok(rows[2].includes("µm²"));
  assert.deepEqual(Array.from(rows[2]).slice(-5),[null,0,null,null,0]);
  const filtered=plan({columns:["raw"],channel:w.GUVMetricExport.identity(f.channels[0])});
  assert.equal(filtered.skipped,1);
  assert.equal(filtered.count(),2);
  assert.ok(!filtered.headers.includes("强度单位"));
  assert.equal(plan({columns:[]}).count(),0);
  assert.equal(plan({mode:"object",columns:["diameter"],field:next.key}).count(),0);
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
  assert.equal($("draft-changes").hidden,false);
  assert.match($("draft-lines").textContent,/等效直径（px）.*12–50/);
  assert.match($("flow-low").dataset.tip,/原图像素/);
  assert.equal($("raw-window").hidden,true);
  click("flow-tune");event("area_boundary","change","disk");event("area_boundary","change","rim");
  assert.equal($("flow-confirm").hidden,true);
  await sleep(480);
  const plans=requests.filter(r=>r.url==="review-api/plan");
  assert.equal(plans.length,1);assert.equal(plans[0].body.strategy.area_boundary,"rim");
  assert.equal($("custom-export").disabled,true);
  assert.match($("draft-lines").textContent,/面积边界.*跟随描边 → 膜峰/);
  assert.match($("apply-impact").textContent,/更新实测/);click("flow-use-saved");
  assert.equal($("draft-changes").hidden,true);
  assert.equal($("custom-export").disabled,false);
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

test("a successful new trial from review carries the pending shape selection in the link",async t=>{
  const data=fixture();data.simpleAnalysis.shapeMode="off";
  const {$,w,event,click}=mount(t,{data});
  const original=w.fetch;
  w.fetch=async(url,opts)=>url==="review-api/apply"?
    {ok:true,json:async()=>({status:"done",job:78,url:"/fresh/trial.html?workers=4"})}:original(url,opts);
  event("shape-mode","change","cluster");
  click("flow-tune");click("expert-trial");await sleep(30);
  assert.equal($("expert-result").hidden,false,$("flow-message").textContent);
  const target=new URL($("expert-result").href);
  assert.equal(target.searchParams.get("shapeOutput"),"cluster");
  assert.equal(target.searchParams.get("workers"),"4");
});

test("trial shares the target and boundary prompts and carries the export choice",t=>{
  const data=fixture({stage:"trial"});data.smartAnalysis.clearOnly=true;data.simpleAnalysis.strategy={};
  const {$,event,click}=mount(t,{page:"GUV预览.html",data,query:"?shapeOutput=cluster"});
  assert.equal($("candidate_mode").closest("label").parentElement,$("method-controls"));
  assert.equal($("trial-method-change").hidden,true);
  event("candidate_mode","change","free_outline");
  assert.equal($("trial-method-change").hidden,false);
  assert.equal($("target-fix").dataset.kind,"include");
  click("target-fix");
  assert.equal($("clear").checked,false);
  assert.equal($("target-fix").hidden,true);
  event("segmentation_strategy","change","best_circle");
  assert.equal($("target-fix").dataset.kind,"follow");click("target-fix");
  assert.equal($("segmentation_strategy").value,"");
  assert.equal(new URL($("return-review").href).searchParams.get("shapeOutput"),"cluster");
  click("trial-reset");
  assert.equal($("candidate_mode").value,"");
  assert.equal($("clear").checked,true);
  assert.equal($("trial-method-change").hidden,true);
});

test("finding rods, screening circular objects and exporting shape have independent controls",async t=>{
  const data=fixture();data.smartAnalysis.clearOnly=true;data.simpleAnalysis.shapeMode="off";
  const {$,click,event,requests}=mount(t,{data});
  assert.match($("target-text").textContent,/筛掉/);
  assert.equal($("frame-clear-caption").textContent,"清晰单球");
  assert.equal($("flow-clear").checked,true);
  click("target-fix");
  assert.equal($("flow-clear").checked,false);
  assert.equal($("candidate_mode").value,"free_outline");
  assert.equal($("frame-clear-caption").textContent,"清晰单球（参考）");
  assert.equal($("flow-apply").hidden,true);
  assert.equal($("shape-mode").value,"off");
  assert.equal($("target-fix").dataset.kind,"export");
  click("target-fix");
  assert.equal($("shape-mode").value,"cluster");
  assert.equal($("candidate_mode").querySelectorAll("optgroup").length,1);
  assert.equal($("segmentation_strategy").querySelectorAll("optgroup").length,3);
  assert.equal(new Set([...$("segmentation_strategy").options].map(o=>o.value)).size,11);
  assert.equal($("flow-apply").hidden,true);
  event("segmentation_strategy","change","best_circle");
  assert.equal($("flow-apply").hidden,false);
  assert.equal($("target-fix").dataset.kind,"follow");
  click("target-fix");
  assert.equal($("segmentation_strategy").value,"");
  assert.equal($("flow-apply").hidden,true);
  assert.equal($("shape-mode").value,"cluster");
  click("flow-use-saved");
  assert.equal($("shape-mode").value,"off");
  assert.equal($("flow-clear").checked,true);
  assert.ok(!requests.some(r=>r.url==="review-api/apply"));
});

test("standalone closed-boundary override offers matching detection and carries shape draft",t=>{
  const data=fixture();data.simpleAnalysis.shapeMode="off";data.simpleAnalysis.strategy={};
  const {$,click,event}=mount(t,{data,query:"?shapeOutput=cluster"});
  assert.equal($("shape-mode").value,"cluster");
  assert.equal($("flow-use-saved").hidden,false);
  click("flow-use-saved");assert.equal($("shape-mode").value,"off");
  event("segmentation_strategy","change","free_outline");
  assert.equal($("target-fix").dataset.kind,"find");click("target-fix");
  assert.equal($("candidate_mode").value,"free_outline");
  assert.equal($("flow-apply").hidden,false);
  assert.match($("apply-impact").textContent,/分析对象 含杆状或异形/);
  assert.match($("apply-impact").textContent,/描边 原图闭合轮廓/);
});

test("optional morphology is confirmed without rerunning detection or changing selection",async t=>{
  const data=fixture({stage:"confirmed"});
  data.simpleAnalysis.shapeMode="off";data.simpleAnalysis.groupSummaryVersion=2;data.simpleAnalysis.trackSummaryVersion=1;
  const {$,click,event,requests}=mount(t,{data});
  assert.equal($("shape-option").hidden,false);
  assert.equal($("shape-mode").value,"off");
  assert.equal($("flow-confirm").hidden,true);
  const before=$("frame-in").textContent;
  event("shape-mode","change","cluster");
  assert.equal($("flow-confirm").hidden,false);
  assert.equal($("flow-apply").hidden,true);
  assert.equal($("frame-in").textContent,before);
  event("shape-mode","change","off");
  assert.equal($("flow-confirm").hidden,true);
  event("shape-mode","change","cluster");
  click("flow-confirm");await sleep(20);
  const body=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(body.action,"confirm");assert.equal(body.shapeMode,"cluster");
  assert.equal(body.selection,undefined);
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
  const {$,w,event,click,requests}=mount(t,{page:"GUV预览.html",query:"?workers=33&trialFrames=-1",data:fixture({stage:"trial"})});
  assert.equal($("trial-workers").value,"4");
  assert.equal($("n").value,"3");
  event("detection_policy","change","quality");
  const key=Object.keys(w.localStorage).find(k=>k.startsWith("guv-review-settings:"));
  assert.equal(JSON.parse(w.localStorage[key]).draft.strategy.detection_policy,"quality");
  event("trial-workers","input","32");
  assert.equal($("trial-workers").checkValidity(),true);
  event("trial-workers","input","33");
  assert.equal($("trial-workers").checkValidity(),false);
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

test("legacy review masks saturated core and rim readings without losing the interior",t=>{
  const data=fixture();delete data.simpleAnalysis;
  for(const frame of data.fields[0].frames){
    const obj=frame.objects[0];
    obj[13][0]=[754.35,100,110,644.35,null,1,100,"达到编码上限"];
    obj[25][0][3]=1;
  }
  const {$,event}=mount(t,{data,online:false});
  event("frame-number","change","2");
  const rows=Array.from($("observations").rows);
  assert.equal(rows.length,3);
  for(const row of rows){
    assert.equal(row.cells[1].textContent,"—");
    assert.equal(row.cells[3].textContent,"—");
    assert.notEqual(row.cells[4].textContent,"—");
  }
  assert.match(rows[1].textContent,/达到编码上限/);
  assert.match($("coverage").textContent,/当前通道核心有效 2/);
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
  assert.equal(calls,0);
  assert.equal($("window-run").hidden,false);
  click("window-run");await sleep(50);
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

test("saved field choices stay visible when a proposed method needs a new result",async t=>{
  const data=fixture(),field=data.fields[0];
  field.smartTuning={representative_frames:[1,3],selected:{sensitivity:1.18},trials:[{candidate_mode:"hybrid",sensitivity:1,score:92}]};
  field.trackingProfile.reason="尺寸变化";
  const {$,click,event,requests,w}=mount(t,{data});
  assert.equal($("review-expert").hidden,true);
  assert.ok(!$("method-used").closest("[hidden]"));
  click("flow-tune");
  assert.equal($("review-expert").hidden,false);
  for(const id of ["candidate_mode","segmentation_strategy","fit"]){
    assert.ok($("method-controls").contains($(id)));
    assert.ok(!$(id).closest("[hidden]"));
    assert.equal($(id).disabled,false);
  }
  assert.match($("method-used").textContent,/GFP.*实际轮廓.*1.18.*原图闭合轮廓.*允许更大变化/);
  assert.match($("method-evidence").textContent,/1、3.*尺寸变化.*92.0 分/);
  const original=w.fetch;
  w.fetch=async(url,opts)=>url==="review-api/plan"?{ok:true,json:async()=>({kind:"detect",label:"更新找球结果",reason:"重算",changed:["分割方法"]})}:original(url,opts);
  event("segmentation_strategy","change","rim");
  assert.match($("flow-apply").textContent,/重新分割/);
  assert.ok($("segmentation_strategy").closest("label").classList.contains("method-edited"));
  assert.match($("method-used").textContent,/原图闭合轮廓/);
  assert.equal($("flow-confirm").hidden,true);
  click("next");await sleep(530);
  assert.equal($("apply-impact").hidden,false);
  assert.match($("apply-impact").textContent,/分割.*追踪/);
  assert.match($("flow-apply").textContent,/重新分割/);
  assert.equal(requests.filter(r=>/window-preview|apply/.test(r.url)).length,0);
  click("window-run");await sleep(20);
  const local=requests.filter(r=>r.url==="review-api/window-preview");
  assert.equal(local.length,1);assert.equal(local[0].body.strategy.segmentation_strategy,"rim");
  click("flow-use-saved");assert.equal($("segmentation_strategy").value,"");
  assert.equal($("apply-impact").hidden,true);
  event("fit","change","conservative");
  assert.match($("flow-apply").textContent,/追踪/);
  assert.match($("draft-lines").textContent,/追踪匹配.*严格/);
  click("flow-use-saved");
  event("flow-low","input","15");
  assert.equal($("apply-impact").hidden,true);
  assert.match($("flow-title").dataset.tip,/仅更新筛选.*无需读取原图/);
  assert.match($("flow-context").textContent,/名单已更新/);
  assert.equal($("flow-apply").hidden,true);
  assert.equal($("flow-confirm").hidden,false);
});
test("a confirmed project with old detection limits asks for a new confirmation",t=>{
  const data=fixture({stage:"confirmed"});
  data.smartAnalysis.ranges.px=[16,0];
  data.smartAnalysis.selection="per_frame_detection_diameter";
  data.simpleAnalysis.groupSummaryVersion=1;
  const {$}=mount(t,{data});
  assert.equal($("size-migration").hidden,false);
  assert.equal($("flow-confirm").hidden,false);
  assert.match($("flow-confirm").textContent,/等效直径/);
  assert.match($("flow-results").textContent,/旧版/);
});

// Optional diagnostic: node --test --test-name-pattern="synthetic benchmark" with
// GUV_REVIEW_BENCH=1. GUV_REVIEW_SOURCE can point to an earlier viewer directory.
// Browser painting, file loading and Python computation are outside this timing.
if(process.env.GUV_REVIEW_BENCH==="1")test("synthetic benchmark, 100 frames × 500 candidate tracks",t=>{
  const data=fixture(),f=data.fields[0],base=f.frames[0].objects[0];
  f.frames=Array.from({length:100},(_,i)=>({
    sourceFrame:i+1,minute:null,images:[0],
    objects:Array.from({length:500},(_,j)=>{
      const r=base.slice();r[0]="01_00_G"+String(j+1).padStart(2,"0");r[20]=r[23]=10+j%50;r[19]=r[20]**2*Math.PI/4;return r;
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

test("acquisition follows the measured channel and frame, keeps missing exposure blank and never renders vendor markup",async t=>{
  const data=fixture(), field=data.fields[0];
  field.acquisition={version:1,scene:1,z:2};
  field.channels.push({id:1,name:"Cy5"});
  field.frames.forEach((fr,i)=>{
    fr.acquisition={0:{exposure_ms:i===1?null:40+i,pixel_um_x:.25,pixel_um_y:.25,detector:"<img src=x>"},
      1:{exposure_ms:120+i,exposure_source:"OME Plane ExposureTime（s）"}};
    fr.objects.forEach(o=>{o[13][1]=o[13][0];o[25][1]=o[25][0];});
  });
  field.frames[0].contactRegions=[[2,4,16,24]];
  const {$,d,event,requests,click}=mount(t,{data});
  click("task-finder");
  event("task-query","input","怎么查看曝光时间？");
  $("task-matches").firstElementChild.click();
  await sleep(35);
  assert.equal(d.activeElement,$("acquisition-panel").querySelector("summary"));
  assert.equal($("frame-extra").dataset.tip,undefined);
  assert.doesNotMatch($("frame-extra").textContent+$("selection-count").textContent,/疑似黏连|紫框/);
  assert.equal(Number($("frame-found").textContent),field.frames[0].objects.length);
  assert.equal($("acquisition-panel").hidden,false);
  assert.match($("acquisition-current").textContent,/Z2.*GFP.*40 ms/);
  assert.equal($("acquisition-download").hidden,false);
  assert.equal($("acquisition-csv").getAttribute("href"),"results/成像参数.csv");
  $("acquisition-panel").open=true;
  await sleep(15);
  assert.match($("acquisition-scale").textContent,/px.*文件有标定.*未采用/);
  assert.match($("acquisition-content").textContent,/<img src=x>/);
  assert.equal($("acquisition-content").querySelector("img"),null);
  const active=()=>d.querySelector("#acquisition-content tr[data-param=exposure_ms] .acq-active").textContent;
  assert.equal(active(),"40 ms");
  d.querySelector('#acquisition-content button[data-channel="1"]').click();
  assert.equal($("channel").value,"1");
  assert.equal(active(),"120 ms");
  event("frame-number","change","2");
  assert.equal($("frame-extra").dataset.tip,undefined);
  assert.equal(active(),"121 ms");
  event("channel","change","0");
  assert.equal(active(),"未记录可用曝光");
  assert.ok(!requests.some(req=>req.url==="review-api/apply"));
});

test("projects without a saved acquisition record have no broken link",t=>{
  const {$}=mount(t);
  assert.equal($("acquisition-panel").hidden,true);
  assert.equal($("acquisition-download").hidden,true);
});

// Simulate the app's desktop-only src rewrite without fetching anything.
async function startup(t,{offline=false,missing=false,brokenModule=false,inject=null,body=fixture()}={}){
  const {window:w}=new JSDOM(src("index.html"),{runScripts:"outside-only",url:"http://127.0.0.1/review/"});
  t.after(()=>w.close());
  const d=w.document,$=id=>d.getElementById(id),loaded=[],requests=[];
  const scripts=Array.from(d.querySelectorAll("script[src]"),s=>s);
  const dataIndex=scripts.findIndex(s=>s.getAttribute("src")==="data/study.js");
  assert.ok(dataIndex>=0);
  const expected=scripts.slice(dataIndex+1).map(s=>s.getAttribute("src"));
  if(!offline)for(const s of scripts.slice(dataIndex)){
    s.dataset.guvSrc=s.getAttribute("src");
    s.removeAttribute("src");
  }
  d.head.append=script=>{
    loaded.push(script.getAttribute("src"));
    if(brokenModule)return script.onerror(new Error("mock unavailable"));
    if(loaded.at(-1)==="viewer.js")w.GUVReviewReady();
    script.onload();
  };
  w.fetch=async path=>{
    requests.push(path);
    return {ok:!missing,headers:{get:()=>"40000000"},json:async()=>body};
  };
  w.eval($("review-bootstrap").textContent);
  assert.equal($("review-loading").hidden,false);
  if(inject)inject(w);
  if(offline)w.GUVReviewReady();
  d.dispatchEvent(new w.Event("DOMContentLoaded"));
  await sleep(0);
  return {w,$,loaded,requests,expected};
}

test("desktop starts once from JSON in dependency order, never compiling the study script",async t=>{
  const body=fixture(),{w,$,loaded,requests,expected}=await startup(t,{body});
  assert.equal(w.GUV_STUDY,body);
  assert.equal($("review-loading").hidden,true);
  assert.deepEqual(requests,["review-api/study"]);
  assert.deepEqual(loaded,expected);
  assert.equal(loaded.at(-1),"viewer.js");
  assert.ok(!loaded.includes("data/study.js"));
});

test("an interrupted read, missing fields or missing UI script leaves a retry and recovery instructions",async t=>{
  for(const opts of [{missing:true},{body:{fields:[]}},{brokenModule:true}]){
    const {$,loaded,requests}=await startup(t,opts);
    assert.equal($("review-loading").hidden,false);
    assert.equal($("review-retry").hidden,false);
    assert.match($("review-loading-message").textContent,/NAS/);
    assert.deepEqual(requests,["review-api/study"]);
    assert.ok(!loaded.includes("viewer.js")&&!loaded.includes("data/study.js"));
  }
});

test("unrelated browser errors during startup cannot put a working review behind the error screen",async t=>{
  for(const offline of [false,true]){
    const {$,requests}=await startup(t,{offline,inject:w=>{
      w.dispatchEvent(new w.ErrorEvent("error",{message:"ResizeObserver loop completed"}));
      w.dispatchEvent(new w.ErrorEvent("error",{filename:"https://example.invalid/unrelated.js"}));
    }});
    assert.equal($("review-loading").hidden,true);
    assert.deepEqual(requests,offline?[]:["review-api/study"]);
  }
});

test("an error from our own viewer reports its module and stops initialization",async t=>{
  const {$,loaded}=await startup(t,{inject:w=>w.dispatchEvent(new w.ErrorEvent("error",{
    filename:"http://127.0.0.1/review/viewer.js",lineno:24
  }))});
  assert.equal($("review-retry").hidden,false);
  assert.match($("review-loading-message").textContent,/viewer\.js.*24/);
  assert.deepEqual(loaded,[]);
});

test("detached review retains deferred data, with no desktop API request",async t=>{
  const {$,requests,loaded}=await startup(t,{offline:true});
  assert.equal($("review-loading").hidden,true);
  assert.deepEqual(requests,[]);
  assert.deepEqual(loaded,[]);
});

test("quality search, coverage and bilingual controls preserve the same IDs and user text",async t=>{
  const data=fixture(),f=data.fields[0];
  f.channels[0].name="均衡";
  data.study="仅更新筛选";
  const {w,d,$,click,event,requests}=mount(t,{data});
  await sleep(20);
  click("task-finder");
  event("task-query","input","70");
  $("task-query").dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter",bubbles:true,cancelable:true}));
  await sleep(45);
  assert.equal(d.activeElement,$("top-enabled"));
  click("top-enabled");
  assert.equal($("rank-insight").hidden,false);
  assert.match($("rank-counts").textContent,/目标 70 · 可排名 3 · 自动入选 3 · 最终名单 3/);
  assert.match($("rank-short").textContent,/共 3 条轨迹，已全部自动入选/);
  assert.equal($("rank-adjust").hidden,true);
  assert.equal($("rank-open-pool").hidden,true);
  assert.equal($("quality-minimumCoverage").value,"0");
  assert.equal($("quality-minimumMeasured").value,"0");
  event("quality-minimumCoverage","input","90");
  assert.match($("rank-counts").textContent,/可排名 2/);
  assert.match($("rank-short").textContent,/可用帧不足 3 帧 1 个/);
  click("rank-adjust");
  assert.equal(d.activeElement,$("quality-minimumCoverage"));
  click("rank-why");
  assert.equal($("top-review").open,true);
  assert.match($("top-rank-content").textContent,/01_00_G03/);
  click("quality-unlimit");
  assert.equal($("quality-minimumCoverage").value,"0");
  assert.match($("rank-counts").textContent,/可排名 3/);
  click("rank-formula");
  assert.match(d.querySelector(".score-guide").textContent,/60%.*40%/);
  d.querySelector(".score-head button").click();
  click("rank-current");
  assert.match(d.querySelector(".score-guide").textContent,/01_00_G0\d/);
  d.querySelector(".score-head button").click();
  const snapshot=()=>JSON.stringify(Array.from(d.querySelectorAll("input,select,textarea"),x=>[x.id,x.value,x.checked]));
  const before=snapshot();
  click("ui-language");await sleep(50);
  assert.equal(d.documentElement.lang,"en");
  assert.doesNotMatch($("rank-counts").textContent,/[\u3400-\u9fff]/);
  assert.equal($("trace-channel").selectedOptions[0].textContent.includes("均衡"),true);
  assert.equal($("study-name").textContent.includes("仅更新筛选"),true);
  assert.equal(snapshot(),before);
  click("ui-language");await sleep(50);
  assert.equal(d.documentElement.lang,"zh-CN");
  assert.match($("rank-counts").textContent,/可排名 3/);
  assert.equal(snapshot(),before);
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("questions in either language locate the relevant selection count without enabling or loosening ranking",async t=>{
  const {d,$,w,event,click,requests}=mount(t);
  async function locate(question,id){
    click("task-finder");
    event("task-query","input",question);
    $("task-query").dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter",bubbles:true,cancelable:true}));
    await sleep(45);
    assert.equal(d.activeElement.id,id,question);
    assert.equal($("task-guide").open,false,question);
  }
  await locate("怎么选出最好的 ７０ 个球？","top-enabled");
  await locate("评分公式怎么看？","top-enabled");
  await locate("前20%","top-enabled");
  await locate("最低分","top-enabled");
  assert.equal($("top-enabled").checked,false);
  click("top-enabled");
  const summary=$("rank-counts").textContent;
  await locate("明明选了70个，为什么最后只有3个入选？","rank-why");
  await locate("是不是有一个threshold吗？","rank-formula");
  await locate("按排名比例","top-percent");
  await locate("按数量","top-count");
  await locate("最低分","top-score");
  await locate("这帧怎么只有两个球","rank-frame-detail");
  click("task-finder");
  event("task-query","input","怎么查看曝光时间？");
  assert.match($("task-empty").textContent,/没有保存成像参数/);
  click("task-close");
  await locate("在哪里导出排名表","flow-confirm");
  click("ui-language");await sleep(30);
  await locate("Why did I get only 3 out of 70?","rank-why");
  await locate("Why are there fewer GUVs in this frame?","rank-frame-detail");
  await locate("How is my score calculated?","rank-formula");
  await locate("Select 25 percent","top-percent");
  await locate("score cutoff","top-score");
  await locate("How do I export a CSV?","custom-export");
  click("ui-language");await sleep(30);
  assert.equal($("rank-counts").textContent,summary);
  assert.equal($("top-enabled").checked,true);
  assert.equal($("quality-minimumCoverage").value,"0");
  assert.equal($("flow-admission").value,"balanced");
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("70 selected IDs and 3 usable observations are explained independently",async t=>{
  const data=fixture(),f=data.fields[0];
  for(const frame of f.frames){
    const source=frame.objects[0];
    frame.objects=Array.from({length:frame.sourceFrame===3?4:70},(_,i)=>{
      const o=structuredClone(source);
      o[0]="01_00_G"+String(i+1).padStart(2,"0");
      o[1]=12*i;
      if(frame.sourceFrame===3&&i===3)o[24]={keep:false,reasons:["weak_edge"],edgeCoverage:.3,gapFraction:.6};
      return o;
    });
  }
  data.smartAnalysis.clearOnly=true;
  const {d,$,click,event,requests}=mount(t,{data});
  click("top-enabled");
  event("frame-number","change","3");
  assert.match($("rank-counts").textContent,/目标 70 · 可排名 70 · 自动入选 70 · 最终名单 70/);
  assert.equal($("rank-short").hidden,true);
  assert.equal($("frame-in").textContent,"3");
  const total=$("rank-frame-detail");
  assert.match(total.textContent,/未计入 67 个/);
  assert.match(total.textContent,/本帧没有同号记录 66 个/);
  assert.match(total.textContent,/清晰单球筛除 1 个/);
  click("rank-frame-detail");
  assert.equal(d.querySelector("#top-rank-content select").value,"frame");
  assert.match($("top-rank-content").textContent,/第 3 帧未计入原因/);
  assert.match($("top-rank-content").textContent,/本帧没有同号记录/);
  event("open-filter","change","selected");
  const rowLink=id=>Array.from(d.querySelectorAll("#top-rank-content tbody td:nth-child(2) button")).find(b=>b.textContent.endsWith(id));
  rowLink("_G04").click();
  assert.equal($("open-filter").value,"all");
  assert.equal($("lookup").value,"01_00_G04");
  assert.equal($("frame-in").textContent,"3");
  rowLink("_G05").click();
  assert.equal($("lookup").value,"01_00_G05");
  assert.equal($("frame-number").value,"2");
  event("frame-number","change","1");
  assert.equal($("frame-in").textContent,"70");
  assert.equal(total.hidden,true);
  assert.match($("top-rank-content").textContent,/名单中的编号均已计入本帧/);
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("a ranking shortfall offers a reversible filter change without changing scores, diameter or linking settings",async t=>{
  const data=fixture();
  data.smartAnalysis.clearOnly=true;
  const {d,$,click,event,requests}=mount(t,{data});
  click("top-enabled");
  event("flow-low","input","11");
  event("quality-minimumCoverage","input","90");
  event("quality-tracking","input","82");
  const pool=$("rank-open-pool");
  const original=$("rank-counts").textContent;
  assert.equal(pool.hidden,false);
  assert.match(original,/可排名 1 /);
  const strength=$("tracking-strength").value;
  click("rank-open-pool");
  assert.equal($("flow-clear").checked,false);
  assert.equal($("flow-admission").value,"off");
  assert.equal($("quality-minimumCoverage").value,"0");
  assert.equal($("flow-low").value,"11");
  assert.equal($("quality-tracking").value,"82");
  assert.equal($("tracking-strength").value,strength);
  assert.match($("rank-counts").textContent,/可排名 3 /);
  assert.equal(pool.hidden,false);
  assert.match(pool.textContent,/恢复/);
  click("rank-open-pool");
  assert.equal($("flow-clear").checked,true);
  assert.equal($("flow-admission").value,"balanced");
  assert.equal($("quality-minimumCoverage").value,"90");
  assert.equal($("rank-counts").textContent,original);
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("search results reveal nested actions without closing their menus or applying settings",async t=>{
  const {d,$,w,event,click,requests}=mount(t);
  const before=$("top-enabled").checked;
  for(const [keyword,id,group] of [["导出","custom-export","export-menu"],["杆状 异形 事件","shape-mode","extra-menu"],
    ["固定 对照","scope-menu","scope-menu"],["CSV","custom-export","export-menu"]]){
    click("task-finder");
    event("task-query","input",keyword);
    $("task-query").dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter",bubbles:true,cancelable:true}));
    await sleep(30);
    assert.equal($(group).open,true,keyword);
    assert.equal(d.activeElement,id===group?$(id).querySelector("summary"):$(id),keyword);
  }
  assert.equal($("top-enabled").checked,before);
  assert.equal(requests.some(r=>r.url==="review-api/apply"),false);
});

test("rank count, percentage and minimum score have independent inputs and update the roster locally",async t=>{
  const {w,d,$,click,event,requests}=mount(t);
  const counts=()=>$("rank-counts").textContent.match(/\d+/g).slice(-3).map(Number);
  click("toggle-filters");click("top-enabled");
  event("top-limit","input","1");
  $("top-review").open=true;event("top-review","toggle");
  const filter=d.querySelector("#top-rank-content select"),find=d.querySelector("#top-rank-content input");
  const scores=()=>Array.from(d.querySelectorAll("#top-rank-content tbody .score-link"),x=>Number(x.textContent));
  assert.equal(filter.value,"all");
  const all=scores();
  assert.equal(all.length,3);
  assert.equal(d.querySelectorAll(".score-bins>*").length,20);
  click("rank-columns");
  assert.equal($("rank-columns").getAttribute("aria-pressed"),"true");
  assert.ok(d.querySelector(".top-table.show-evidence"));
  click("rank-columns");
  assert.equal(d.querySelector(".top-table.show-evidence"),null);
  filter.value="chosen";filter.dispatchEvent(new w.Event("change"));
  find.value="G03";find.dispatchEvent(new w.Event("input"));
  assert.deepEqual(scores(),[]);
  assert.match($("top-rank-content").textContent,/切换到「所有编号」/);
  filter.value="all";filter.dispatchEvent(new w.Event("change"));
  assert.equal(scores().length,1);
  find.value="";find.dispatchEvent(new w.Event("input"));
  click("top-percent");event("top-limit","input","50");
  assert.deepEqual(counts(),[3,2,2]);
  assert.match($("rank-indicator").textContent,/3 × 50% → 2/);
  event("top-limit","input","10.01");
  assert.equal($("top-error").hidden,false);
  assert.ok($("flow-confirm").disabled||$("flow-confirm").hidden);
  click("top-score");event("top-limit","input","1000");
  assert.deepEqual(counts(),[3,0,0]);
  assert.match($("rank-short").textContent,new RegExp(String(all[0])));
  click("rank-adjust");assert.equal(d.activeElement,$("top-limit"));
  event("top-limit","input",String(all[0]));
  const passed=all.filter(x=>x>=all[0]).length;
  assert.deepEqual(counts(),[3,passed,passed]);
  event("top-slider","input","0");event("top-slider","change");
  assert.deepEqual(counts(),[3,3,3]);
  assert.deepEqual(scores(),all);
  click("top-count");assert.equal($("top-limit").value,"1");
  click("top-percent");assert.equal($("top-limit").value,"50");
  click("top-score");assert.equal($("top-limit").value,"0");
  click("flow-reference-here");assert.deepEqual(counts(),[2,2,2]);
  click("flow-all");assert.deepEqual(counts(),[3,3,3]);
  click("top-count");event("flow-low","input","200");
  assert.equal($("rank-open-pool").hidden,true);
  click("rank-adjust");assert.equal(d.activeElement,$("flow-low"));
  assert.ok(!requests.some(x=>x.url==="review-api/apply"));
});
test("trial passes the selected minimum score to the full analysis, including a zero cutoff",async t=>{
  const {click,event,$,requests}=mount(t,{data:fixture({stage:"trial"}),page:"GUV预览.html",query:"?trialFrames=6&workers=7"});
  click("top-enabled");click("top-percent");event("top-limit","input","15.1");
  assert.match($("count").textContent,/最终名单 1/);
  click("top-score");event("top-limit","input","0");
  assert.match($("count").textContent,/最终名单 3/);
  click("applyFull");await sleep(100);
  const job=requests.find(r=>r.url==="review-api/apply");
  assert.deepEqual(job?.body?.topN,{mode:"score",value:0});
});

test("selected trajectory shows sample SD, updates after a masked frame, and leaves a singleton blank",t=>{
  const data=fixture({stage:"confirmed"});
  data.simpleAnalysis.groupSummaryVersion=2;
  data.simpleAnalysis.trackSummaryVersion=1;
  const {$,click,d}=mount(t,{data});
  const cells=i=>[...$("track-stats-values").rows[i].cells].slice(1).map(c=>c.textContent);
  assert.equal($("track-stats").hidden,false);
  assert.deepEqual(cells(0),["32","1","3"]);
  assert.deepEqual(cells(2),["52","1","3"]);
  assert.equal($("track-stats-link").hidden,false);
  assert.match($("track-stats-link").href,/guv=01_00_G01/);
  d.querySelector('#zones [data-zone="mem"]').click();
  assert.deepEqual(cells(2),["104","2","3"]);
  click("pair");
  assert.deepEqual(cells(3),["46","3","3"]);
  assert.deepEqual(cells(4),["58","1","3"]);
  click("mask-frame");
  assert.deepEqual(cells(0),["32.5","0.70711","2"]);
  assert.equal($("track-stats-link").hidden,true);
  click("next");click("mask-frame");
  assert.deepEqual(cells(0),["33","—","1"]);
  click("undo");click("undo");
  assert.deepEqual(cells(0),["32","1","3"]);
  assert.equal($("track-stats-link").hidden,false);
});
test("a legacy confirmed result can add cross-frame statistics without redetection",async t=>{
  const data=fixture({stage:"confirmed"});
  data.simpleAnalysis.groupSummaryVersion=2;
  const {$,click,requests}=mount(t,{data});
  assert.equal($("track-stats-link").hidden,true);
  assert.equal($("flow-confirm").hidden,false);
  assert.equal($("flow-confirm").textContent,"补充单球统计");
  click("flow-confirm");await sleep(30);
  const saved=requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(saved.action,"confirm");
  assert.equal(saved.selection,undefined);
});
test("trial inspection follows the clicked saved ID, forgets cleared IDs and keeps both links identical",async t=>{
  const data=fixture({stage:"trial"}),{w,$,event,click}=mount(t,{page:"GUV预览.html",data,
    query:"?frame=1&guv=01_00_G02&shapeOutput=cluster&workers=8&trialFrames=8"});
  const url=()=>new URL($("return-review").href);
  assert.equal($("tc-detection").getAttribute("aria-pressed"),"true");
  assert.equal(url().searchParams.get("guv"),"01_00_G02");
  const c=$("canvas");c.getBoundingClientRect=()=>({left:0,top:0,width:976,height:960});
  const at=(x,y)=>c.dispatchEvent(new w.MouseEvent("click",{clientX:x,clientY:y,bubbles:true}));
  at(50,50);
  assert.match($("tc-caption").textContent,/G01/);
  assert.equal(url().searchParams.get("guv"),"01_00_G01");
  assert.equal($("return-review").href,$("track").href);
  for(const [key,value] of [["workers","8"],["shapeOutput","cluster"],["trialFrames","8"]])
    assert.equal(url().searchParams.get(key),value);
  event("trial-workers","input","6");
  assert.equal(url().searchParams.get("workers"),"6");
  event("tc-zoom","change","4");click("next");
  assert.equal(url().searchParams.get("guv"),"01_00_G01");
  assert.equal(url().searchParams.get("frame"),"2");
  click("tc-selection");assert.equal($("tc-panel").hidden,true);
  click("tc-detection");event("tc-zoom","change","1");
  at(400,400);assert.equal(url().searchParams.has("guv"),false);
  assert.equal($("track").hasAttribute("href"),false);
  await sleep(10);
});

test("trial annotations use native pixels and remain separate from measured objects and manual membership",async t=>{
  const data=fixture({stage:"trial"}),f=data.fields[0];
  f.native=f.width=1952;f.height=1920;
  const original=JSON.stringify(f.frames.map(r=>r.objects));
  const {w,d,$,click,requests,downloads}=mount(t,{page:"GUV预览.html",data,online:false});
  await sleep(10);
  const c=$("canvas");
  c.getBoundingClientRect=()=>({left:0,top:0,width:976,height:960});
  click("tc-miss");
  c.dispatchEvent(new w.MouseEvent("click",{clientX:212,clientY:313,bubbles:true}));
  // jsdom does not load a preview image. A blank canvas cannot accept a mark.
  assert.equal($("tc-num").textContent,"0");assert.match($("tc-alert").textContent,/未载入/);
  w.Image=class{set src(v){this.onload()}};
  click("next");click("tc-miss");
  c.dispatchEvent(new w.MouseEvent("click",{clientX:212,clientY:313,bubbles:true}));
  await sleep(10);
  assert.equal($("tc-num").textContent,"1");
  click("tc-export");const json=JSON.parse(await downloads.at(-1).file.text());
  assert.equal(json.notes[0].x,424.5);assert.equal(json.notes[0].y,626.5);
  assert.equal(json.notes[0].sourceFrame,2);assert.equal(json.notes[0].object,"");
  assert.equal(json.notes[0].type,"漏检");
  assert.deepEqual(JSON.parse(JSON.stringify(w.GUVManual.current.includedIds)),{});
  click("tc-remove");assert.equal($("tc-num").textContent,"0");
  assert.equal(JSON.stringify(f.frames.map(r=>r.objects)),original);
  assert.equal(requests.length,0);
  click("tc-selection");click("tc-detection");
  assert.equal(d.body.classList.contains("check-detection"),true);
});

test("review passes unconfirmed event and shape settings through a trial to full review",async t=>{
  const expected={events:"1",eventChange:"25",eventGap:"10",eventFrames:"3",eventOverlap:"45",shapeOutput:"cluster"};
  const verify=url=>{
    for(const [key,value] of Object.entries(expected))assert.equal(url.searchParams.get(key),value,key);
  };
  const jobs=[];
  function complete(ui,path){
    const original=ui.w.fetch;
    ui.w.fetch=async(url,opts)=>{
      if(url!=="review-api/apply")return original(url,opts);
      jobs.push(JSON.parse(opts.body));
      return {ok:true,json:async()=>({status:"done",job:81,url:path})};
    };
  }
  const data=fixture();data.simpleAnalysis.shapeMode="off";
  const review=mount(t,{data});complete(review,"/new/trial.html?workers=4");
  review.click("event-enabled");
  for(const [id,value] of [["change","25"],["gap","10"],["frames","3"],["overlap","45"]])
    review.event("event-"+id,"input",value);
  review.event("shape-mode","change","cluster");
  review.click("flow-tune");review.click("expert-trial");await sleep(30);
  assert.equal(review.$("expert-result").hidden,false,review.$("flow-message").textContent);
  const result=new URL(review.$("expert-result").href);verify(result);
  const trial=mount(t,{page:"GUV预览.html",data:fixture({stage:"trial"}),query:result.search});
  verify(new URL(trial.$("return-review").href));
  complete(trial,"/new/review.html?source=trial");
  // Let jsdom stay in-document when flow.move stores the navigation target.
  const write=trial.w.GUVDrafts.write;
  trial.w.GUVDrafts.write=(type,key,value)=>{
    write(type,key,value);
    if(type==="draft"&&value?.next)trial.w.history.replaceState(null,"",value.next);
  };
  trial.click("applyFull");await sleep(30);
  const target=new URL(trial.w.location.href);
  assert.equal(target.pathname,"/new/review.html",trial.$("status").textContent);
  assert.equal(target.searchParams.get("source"),"trial");verify(target);
  assert.deepEqual(jobs.map(job=>job.action),["trial","full"]);
  for(const job of jobs)for(const key of [...Object.keys(expected),"eventDetection","shapeMode"])
    assert.equal(Object.hasOwn(job,key),false,key);
  const full=mount(t,{data:fixture(),query:target.search});
  assert.equal(full.$("shape-mode").value,"cluster");
  assert.equal(full.$("event-enabled").checked,true);
  assert.equal(full.$("event-change").value,"25");
  assert.equal(full.$("event-overlap").value,"45");
  assert.ok(!full.requests.some(r=>r.url==="review-api/apply"));
  full.click("flow-confirm");await sleep(20);
  const payload=full.requests.find(r=>r.url==="review-api/apply").body;
  assert.equal(payload.action,"confirm");
  assert.equal(payload.shapeMode,"cluster");
  assert.deepEqual(payload.eventDetection,{change:25,gap:10,minFrames:3,overlap:45});
});

test("trial preview and detail views preserve explicitly disabled events and shape options",async t=>{
  const data=fixture({stage:"trial"});
  const trial=mount(t,{page:"GUV预览.html",data,query:"?events=0&shapeOutput=off"});
  const detail=mount(t,{data,query:new URL(trial.$("return-review").href).search});
  const original=detail.w.fetch;
  detail.w.fetch=async(url,opts)=>url==="review-api/apply"?
    {ok:true,json:async()=>({status:"done",job:82,url:"/new/trial.html"})}:original(url,opts);
  detail.click("flow-tune");detail.click("expert-trial");await sleep(30);
  assert.equal(detail.$("expert-result").hidden,false,detail.$("flow-message").textContent);
  const target=new URL(detail.$("expert-result").href);
  assert.equal(target.searchParams.get("events"),"0");
  assert.equal(target.searchParams.get("shapeOutput"),"off");
  const saved=fixture();
  saved.simpleAnalysis.eventDetection={change:10,gap:15,minFrames:2,overlap:25};
  const review=mount(t,{data:saved,query:target.search});
  assert.equal(review.$("event-enabled").checked,false);
  assert.equal(review.$("shape-mode").value,"off");
});

test("resetting a linked shape choice survives refresh and keeps other URL state",t=>{
  const data=fixture();data.simpleAnalysis.shapeMode="off";
  const {w,$,click,event}=mount(t,{data,query:"?shapeOutput=cluster&workers=6&frame=2#review-expert"});
  assert.equal($("shape-mode").value,"cluster");
  event("shape-mode","change","basic");
  assert.equal(new URL(w.location.href).searchParams.get("shapeOutput"),"basic");
  click("flow-use-saved");
  const reset=new URL(w.location.href);
  assert.equal($("shape-mode").value,"off");
  assert.equal(reset.searchParams.has("shapeOutput"),false);
  assert.equal(reset.searchParams.get("workers"),"6");
  assert.equal(reset.searchParams.get("frame"),"2");
  assert.equal(reset.hash,"#review-expert");
  assert.equal(mount(t,{data,query:reset.search+reset.hash}).$("shape-mode").value,"off");
});

test("an existing trial link follows output edits without rerunning analysis",async t=>{
  const {w,$,event,click}=mount(t);
  const original=w.fetch,jobs=[];
  w.fetch=async(url,opts)=>{
    if(url!=="review-api/apply")return original(url,opts);
    jobs.push(JSON.parse(opts.body).action);
    return {ok:true,json:async()=>({status:"done",job:83,url:"/new/trial.html?workers=4#check"})};
  };
  click("event-enabled");event("event-change","input","25");
  click("flow-tune");click("expert-trial");await sleep(30);
  const link=$("expert-result"),params=()=>new URL(link.href).searchParams;
  assert.equal(link.hidden,false,$("flow-message").textContent);
  assert.equal(params().get("eventChange"),"25");
  assert.equal(params().get("shapeOutput"),"basic");
  event("event-change","input","43");
  assert.equal(params().get("eventChange"),"43");
  event("shape-mode","change","cluster");
  assert.equal(link.hidden,false);
  assert.equal(params().get("shapeOutput"),"cluster");
  assert.equal(params().get("workers"),"4");
  assert.equal(new URL(link.href).hash,"#check");
  click("flow-use-saved");
  assert.equal(params().get("shapeOutput"),"basic");
  assert.equal(params().get("eventChange"),"43");
  event("event-change","input","");
  assert.equal(link.hasAttribute("href"),false);
  event("event-change","input","13");
  assert.equal(params().get("eventChange"),"13");
  click("event-enabled");
  assert.equal(params().get("events"),"0");
  assert.equal(params().has("eventChange"),false);
  assert.deepEqual(jobs,["trial"]);
  event("expert-frames","input","7");
  assert.equal(link.hidden,true);
  click("event-enabled");assert.equal(link.hidden,true);
});

test("compare trial detection uses one bounded request, preserves relinking, adopts only on demand",async t=>{
  const data=fixture({stage:"trial"}),f=data.fields[0];
  data.simpleAnalysis.strategy={detection_policy:"quantity",smart_bridge:false,keyframes:[1],core:.41};
  data.simpleAnalysis.relink={...link,same_id_gap:12};
  f.candidateMode="multiscale";
  const {w,$,click,requests,event}=mount(t,{page:"GUV预览.html",data});
  w.Image=class {
    // A rectangular image is stored with square padding on the short side.
    naturalWidth=976;naturalHeight=976;
    set src(path){this.path=path;queueMicrotask(()=>this.onload?.());}
  };
  const send=w.fetch,calls=[];
  w.fetch=async(url,opts)=>{
    if(url!=="review-api/window-preview")return send(url,opts);
    calls.push(JSON.parse(opts.body));
    return {ok:true,json:async()=>({compare:true,side:976,field:{...f,detectionPolicy:"balanced"}})};
  };
  click("scheme-open");
  assert.ok($("scheme-dialog").open);
  assert.equal(calls.length,0);
  event("scheme-choice","change","balanced");
  click("scheme-run");await sleep(20);
  assert.deepEqual(calls[0].strategy,{smart_bridge:false,keyframes:[1],core:.41});
  assert.equal(calls[0].compare,true);
  assert.equal(calls[0].relink.same_id_gap,12);
  assert.match($("scheme-b-count").textContent,/检出 2/);
  click("scheme-next");await sleep(10);
  assert.match($("scheme-b-count").textContent,/检出 3/);
  assert.equal($("detection_policy").value,"quantity");
  assert.equal($("scheme-apply").disabled,false);
  assert.equal($("scheme-choice").querySelector('option[value="quality"]'),null);
  event("scheme-choice","change","edge");
  assert.ok($("scheme-apply").disabled);
  event("scheme-choice","change","balanced");click("scheme-apply");
  assert.equal(calls.length,1);
  assert.equal($("scheme-dialog").open,false);
  assert.equal($("detection_policy").value,"");
  assert.equal($("relink-same-id").value,"12");
  assert.equal(requests.filter(r=>r.url==="review-api/apply").length,0);
  click("applyFull");await sleep(40);
  const job=requests.find(r=>r.url==="review-api/apply");
  assert.equal(job.body.action,"full");
  assert.equal(job.body.relink.same_id_gap,12);
  assert.deepEqual(job.body.strategy,{smart_bridge:false,keyframes:[1],core:.41});
});

test("full review compares three frames, rejects a mismatched locator and keeps manual values",async t=>{
  const data=fixture(),f=data.fields[0];
  f.frames.push({...structuredClone(f.frames[2]),sourceFrame:4});
  const {w,$,d,click,event,requests}=mount(t,{data});
  w.Image=class{set src(v){this.onload?.();}};
  const original=w.fetch;
  const calls=[];
  w.fetch=async(url,opts)=>{
    if(url!=="review-api/window-preview")return original(url,opts);
    calls.push(JSON.parse(opts.body));
    return {ok:true,json:async()=>({compare:true,side:976,field:{...f,locator:calls.length===1?2:0,frames:f.frames.slice(0,3)}})};
  };
  click("flow-tune");event("sensitivity","input","1.27");event("relink-same-id","change","12");
  assert.equal($("method-details").open,false);
  assert.equal($("advanced").open,false);
  for(const id of ["detection_policy","sensitivity","candidate_mode","area_boundary","relink-same-id"]){
    assert.ok($("method-controls").contains($(id)));
    assert.equal(d.querySelectorAll("#"+id).length,1);
  }
  click("scheme-open");
  assert.equal($("scheme-frame").options.length,3);
  assert.equal($("scheme-choice").value,"custom");
  click("scheme-run");await sleep(10);
  assert.match($("scheme-status").textContent,/通道、尺寸/);
  assert.equal($("scheme-apply").disabled,true);
  assert.equal(calls[0].strategy.sensitivity,1.27);
  assert.equal(calls[0].relink.same_id_gap,undefined);
  event("scheme-choice","change","multiscale");
  click("scheme-run");await sleep(10);click("scheme-apply");
  assert.equal($("candidate_mode").value,"multiscale");
  assert.equal($("sensitivity").value,"");
  assert.equal($("relink-same-id").value,"12");
  assert.equal(requests.filter(r=>r.url==="review-api/apply").length,0);
  assert.equal(f.frames.length,4);
});

test("compare ignores a stale reply, does not expose offline actions",async t=>{
  const offline=mount(t,{online:false});
  assert.equal(offline.$("scheme-open").hidden,true);
  const data=fixture({stage:"trial"}),{w,click,$}=mount(t,{data,page:"GUV预览.html"});
  let done;
  const send=w.fetch;
  w.fetch=async(url,opts)=>url==="review-api/window-preview"?new Promise(resolve=>{done=resolve;}):send(url,opts);
  click("scheme-open");click("scheme-run");click("scheme-close");
  click("scheme-open");
  done({ok:true,json:async()=>({compare:true,side:976,field:data.fields[0]})});await sleep(10);
  assert.equal($("scheme-b-count").textContent,"—");
  assert.equal($("scheme-apply").disabled,true);
  assert.equal($("detection_policy").value,"quantity");
});

test("identity prompts isolate possible A-B-A substitutions and do not change IDs or measurements",t=>{
  const data=fixture(),f=data.fields[0];
  const [a,b,c]=f.frames;
  b.objects[0][0]="01_00_G04";
  const {w,$,click,d,requests}=mount(t,{data});
  const saved=JSON.stringify(f.frames.map(r=>r.objects));
  const found=w.GUVIdentityCheck.inspect(f);
  assert.equal(found.length,1);assert.equal(found[0].kind,"between");
  click("inspect-identity");
  assert.match($("identity-neighbours").textContent,/同号缺口内/);
  assert.equal($("lookup").value,"01_00_G04");
  d.querySelector("#identity-neighbours button").click();
  assert.equal($("lookup").value,"01_00_G01");
  assert.equal(JSON.stringify(f.frames.map(r=>r.objects)),saved);
  assert.equal(requests.filter(r=>r.url==="review-api/apply").length,0);
  f.openIdentity=[{id:"01_00_G04",provisional:true}];
  assert.equal(w.GUVIdentityCheck.inspect(f).length,0);
  f.openIdentity=[];
  const extra=structuredClone(b.objects[0]);extra[0]="01_00_G05";b.objects.push(extra);
  assert.equal(w.GUVIdentityCheck.inspect(f).length,0);
  b.objects.pop();a.objects.push(structuredClone(b.objects[0]));
  assert.equal(w.GUVIdentityCheck.inspect(f).length,0);
  a.objects.pop();b.objects[0][0]="01_00_G01";c.objects[0][1]=120;
  const alt=structuredClone(b.objects[0]);alt[0]="01_00_G04";c.objects.push(alt);
  assert.ok(w.GUVIdentityCheck.inspect(f).some(a=>a.kind==="nearer"&&a.other.id==="01_00_G04"));
});

test("quick review unifies filters and method controls and preserves auto across manual changes",async t=>{
  const data=fixture();
  data.fields[0].smartTuning={selected:{sensitivity:.84},representative_frames:[1,2]};
  const {d,$,click,event,requests}=mount(t,{data});
  assert.equal($("review-expert").hidden,true);
  click("toggle-filters");
  assert.equal($("review-expert").hidden,false);
  assert.equal($("main-filters").hidden,false);
  for(const id of ["flow-low","flow-clear","tracking-strength","area_boundary","sensitivity-bar","sensitivity-auto","relink-same-id"]){
    assert.ok($("review-expert").contains($(id)),id);
    assert.equal(d.querySelectorAll("#"+id).length,1);
  }
  assert.equal(d.querySelectorAll("#method-details").length,1);
  assert.equal($("method-advanced").open,false);
  assert.equal($("sensitivity-bar").value,"0.84");
  assert.equal($("sensitivity").value,"");
  assert.equal($("sensitivity-auto").getAttribute("aria-pressed"),"true");
  event("flow-low","input","18");
  assert.equal($("frame-in").textContent,"1");
  event("sensitivity-bar","input","1.18");
  assert.equal($("sensitivity").value,"1.18");
  assert.equal($("sensitivity-auto").getAttribute("aria-pressed"),"false");
  assert.equal($("flow-low").value,"18");
  click("expert-close");assert.equal($("main-filters").hidden,true);
  click("flow-tune");assert.equal($("sensitivity").value,"1.18");
  event("sensitivity","input","1.51");
  assert.match($("sensitivity-hint").textContent,/0.65/);
  assert.equal($("sensitivity").checkValidity(),false);
  click("sensitivity-auto");
  assert.equal($("sensitivity").value,"");
  assert.equal($("sensitivity-bar").value,"0.84");
  assert.equal($("sensitivity").checkValidity(),true);
  assert.equal($("flow-low").value,"18");
  assert.ok(!requests.some(r=>r.url==="review-api/apply"||r.url==="review-api/window-preview"));
});

test("trial slider is a draft until Compare and shows each actual sensitivity",async t=>{
  const data=fixture({stage:"trial"}),f=data.fields[0];
  f.smartTuning={selected:{sensitivity:.84},representative_frames:[1]};
  const {w,$,click,event}=mount(t,{page:"GUV预览.html",data});
  w.Image=class{set src(v){this.onload?.();}};
  const send=w.fetch,calls=[];
  w.fetch=async(url,opts)=>{
    if(url!=="review-api/window-preview")return send(url,opts);
    calls.push(JSON.parse(opts.body));
    return {ok:true,json:async()=>({compare:true,side:976,field:{...f,calibratedSensitivity:1.18,candidateMode:"multiscale"}})};
  };
  event("sensitivity-bar","input","1.18");assert.equal(calls.length,0);
  click("scheme-open");
  assert.equal($("scheme-choice").value,"custom");
  click("scheme-run");await sleep(20);
  assert.equal(calls[0].strategy.sensitivity,1.18);
  assert.match($("scheme-a-method").textContent,/0\.84/);
  assert.match($("scheme-b-method").textContent,/1\.18/);
  assert.equal($("scheme-apply").disabled,true);
  click("scheme-close");click("trial-reset");await sleep(20);
  assert.equal($("sensitivity").value,"");
  assert.equal($("sensitivity-bar").value,"0.84");
});

test("closing a pending comparison cancels only its own preview",async t=>{
  const {w,$,click}=mount(t,{data:fixture()});
  let running,closed;
  const send=w.fetch;
  w.fetch=async(url,opts)=>{
    if(url==="review-api/window-preview"){
      running=JSON.parse(opts.body);
      return new Promise((resolve,reject)=>opts.signal.addEventListener("abort",()=>reject(new Error("closed"))));
    }
    if(url==="review-api/window-status"){
      closed=JSON.parse(opts.body);return {ok:true,json:async()=>({active:false})};
    }
    return send(url,opts);
  };
  click("flow-tune");click("scheme-open");click("scheme-run");await sleep(10);
  assert.ok(running.previewId.length>=12);
  click("scheme-close");await sleep(10);
  assert.deepEqual(closed,{previewId:running.previewId,cancel:true});
  assert.equal($("scheme-dialog").open,false);
});

test("compact review keeps optional details closed and retains layers and track statistics across frames",async t=>{
  const {$,d,w,click,requests}=mount(t);
  const open=id=>$(id).querySelector("summary").click();
  for(const id of ["project-info","method-details","image-layers","track-stats"])
    assert.equal($(id).open,false,id);
  open("project-info");
  assert.ok($("project-info").contains($("study-name")));
  open("method-details");
  assert.equal($("project-info").open,false);
  assert.ok($("method-details").contains($("method-used")));
  open("track-stats");
  open("image-layers");
  assert.ok($("image-layers").contains($("show-membrane")));
  d.dispatchEvent(new w.KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
  assert.equal($("image-layers").open,false);
  assert.equal(d.activeElement,$("image-layers").querySelector("summary"));
  click("next");
  await sleep(25);
  assert.equal($("track-stats").open,true);
  assert.ok(!requests.some(req=>req.url==="review-api/apply"));
});

test("exposure stays open when a channel button is replaced and the user steps to another frame",async t=>{
  const data=fixture(),field=data.fields[0];
  field.acquisition={version:1,scene:1,z:1};
  field.frames.forEach((fr,i)=>{fr.acquisition={0:{exposure_ms:51+i}};});
  const {$,d,click}=mount(t,{data});
  $("acquisition-panel").querySelector("summary").click();
  await sleep(25);
  d.querySelector("#acquisition-content button[data-channel]").click();
  click("next");
  assert.equal($("acquisition-panel").open,true);
  assert.match($("acquisition-current").textContent,/52 ms/);
  assert.match($("acquisition-content").textContent,/52 ms/);
  click("toggle-filters");
  assert.equal($("acquisition-panel").open,false);
  assert.equal($("review-expert").hidden,false);
});

test("new roster actions keep a manually added ID restorable without discarding excluded frames",t=>{
  const data=fixture();
  data.smartAnalysis.clearOnly=true;
  const {$,click,d,w}=mount(t,{data});
  click("candidates");
  const id=$("selected").textContent;
  click("include-track");
  assert.equal($("frame-in").textContent,"2");
  click("mask-frame");
  assert.equal($("frame-in").textContent,"1");
  click("remove-track");
  assert.equal($("tracks").dataset.tab,"removed");
  assert.equal($("selected").textContent,id);
  assert.equal($("remove-track").hidden,true);
  assert.ok(d.querySelector("#tracks .restore"));
  assert.deepEqual(Array.from(w.GUVManual.current.excludedIds["01_00"]),[id]);
  assert.equal(w.GUVManual.current.includedIds["01_00"],undefined);
  click("include-track");
  assert.equal($("selected").textContent,id);
  assert.equal($("tracks").dataset.tab,"kept");
  assert.equal($("mask-frame").textContent,"恢复本帧");
  assert.equal($("frame-in").textContent,"1");
  click("mask-frame");
  assert.equal($("frame-in").textContent,"2");
  click("undo");
  assert.equal($("frame-in").textContent,"1");
  click("redo");
  assert.equal($("frame-in").textContent,"2");
});

test("undo returns to the edited frame, redo is invalidated by a new edit, and text edits stay local",t=>{
  const {$,d,w,click}=mount(t);
  const key=(target,key)=>target.dispatchEvent(new w.KeyboardEvent("keydown",{key,ctrlKey:true,bubbles:true,cancelable:true}));
  click("mask-frame");click("next");
  key($("lookup"),"z");
  assert.equal($("frame-number").value,"2");
  key(d,"z");
  assert.equal($("frame-number").value,"1");
  assert.equal($("frame-in").textContent,"2");
  key(d,"y");
  assert.equal($("frame-in").textContent,"1");
  click("undo");
  assert.equal($("redo").disabled,false);
  click("remove-track");
  assert.equal($("redo").disabled,true);
  click("undo");
  assert.equal($("frame-in").textContent,"2");
});

test("a new GUV is only available in desktop review, and the task finder can locate it",async t=>{
  const data=fixture();
  data.fields[0].regionFluorescence.version=3;
  const online=mount(t,{data}),offline=mount(t,{online:false});
  assert.equal(mount(t).$("add-contour").disabled,true);
  assert.equal(offline.$("add-contour").hidden,true);
  assert.equal(online.$("add-contour").hidden,false);
  online.click("task-finder");
  online.event("task-query","input","画新球");
  online.$("task-matches").firstElementChild.click();
  await sleep(45);
  assert.equal(online.d.activeElement,online.$("add-contour"));
});

test("observed-in-frame roster keeps filtered and masked measurements accessible without jumping",t=>{
  const data=fixture();
  data.smartAnalysis.ranges.px=[32,0];
  const {$,click,event,d}=mount(t,{data});
  const row=()=>d.querySelector('#tracks [data-id="01_00_G01"] .pick');
  const displayed=()=>["kept","candidates","removed"].reduce((n,k)=>n+Number($(k).querySelector("b").textContent),0);
  event("open-filter","change","roster-frame");
  click("kept");
  assert.equal(displayed(),2);
  assert.equal($("frame-in").textContent,"0");
  row().click();
  assert.equal($("frame-number").value,"1");
  assert.equal($("include-track").textContent,"补入其余 1 帧");
  click("next");click("mask-frame");
  assert.equal($("frame-in").textContent,"0");
  assert.equal(displayed(),3);
  row().click();
  assert.equal($("frame-number").value,"2");
  assert.equal($("mask-frame").textContent,"恢复本帧");
  event("open-filter","change","selected");
  assert.equal(row(),null);
  event("open-filter","change","roster-frame");click("kept");row().click();
  click("mask-frame");assert.equal($("frame-in").textContent,"1");
  event("open-filter","change","selected");
  assert.ok(row());
});

test("masking the only observation leaves the ID reachable with its identity intact",t=>{
  const data=fixture();
  const f=data.fields[0];
  f.frames[0].objects.push([...f.frames[0].objects[1]]);
  f.frames[0].objects.at(-1)[0]="01_00_G48";
  const {$,click,event,d}=mount(t,{data});
  event("open-filter","change","roster-frame");
  event("lookup","input","G48");event("search","submit");
  if(!$("include-track").hidden)click("include-track");
  click("mask-frame");
  assert.equal($("open-filter").value,"roster-frame");
  assert.ok(d.querySelector('#tracks [data-id="01_00_G48"]'));
  assert.equal($("track-stats-note").textContent,"没有符合条件的入选记录");
  assert.equal($("mask-frame").textContent,"恢复本帧");
  click("mask-frame");assert.equal($("track-stats-note").textContent,"");
});
