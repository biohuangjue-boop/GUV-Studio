"use strict";
// Run with node --test and jsdom. No source images or installed application required.
const test=require("node:test"),assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {JSDOM,VirtualConsole}=require("jsdom");
const sleep=n=>new Promise(resolve=>setTimeout(resolve,n));
const read=name=>fs.readFileSync(path.join(__dirname,"..","viewer",name+".js"),"utf8");

function open(t,{pixels=[.2,.2],seed={version:"test",revision:0,value:{}},port=1111,deny=false,inline=false}={}){
  const dom=new JSDOM('<small id="flow-context"></small><select id="field"><option>A</option><option>B</option></select>'+
    '<input type="checkbox" id="show-membrane"><input type="checkbox" id="show-interior"><div id="panel"></div>',{
    url:"http://127.0.0.1:"+port+"/test/review.html",runScripts:"outside-only",virtualConsole:new VirtualConsole()});
  const w=dom.window,$=id=>w.document.getElementById(id);
  t.after(()=>w.close());
  w.GUV_STUDY={study:"synthetic",simpleAnalysis:{stage:"review"},smartAnalysis:{ranges:{"µm":[0,0]}},
    fields:pixels.map((n,i)=>({key:i?"B":"A",spatialUnit:n?"µm":"px",pixelScale:n||1}))};
  if(seed)w.GUVDraftSeed=structuredClone(seed);
  const sent=[];
  w.fetch=async(url,request)=>{
    assert.equal(url,"review-api/draft");
    const body=JSON.parse(request.body);
    sent.push(body);
    return deny?{ok:false,status:409}:{ok:true,json:async()=>({revision:body.revision+1})};
  };
  for(const script of ["clear_rules","quality_controls","relink_review","ranking_rule","reliable_tracks","stability_review","review_flow"])w.eval(read(script));
  const flow=w.GUVReviewFlow(w.GUV_STUDY);
  const panel=w.GUVBands.panel($("panel"),flow.def.regionWidths,(regionWidths,ok,regionPolicy)=>{
    if(ok)flow.storeDraft({...flow.def,regionWidths,regionPolicy});else flow.incomplete("regions");
  },()=>{},inline);
  function input(id,v,type="input"){
    $(id).value=v;
    $(id).dispatchEvent(new w.Event(type,{bubbles:true}));
  }
  return {w,$,flow,panel,input,sent};
}

test("per-field evidence is separate from fallback widths across fields, draft and reset",async t=>{
  const {$,panel,input,sent,w}=open(t,{inline:true});
  const [a,b]=w.GUV_STUDY.fields;
  const policy={channelName:"Cy5",adaptive:true};
  panel.suggest([1.5,1.5,1.5],{scope:"fields",fields:{
    A:{ok:true,scope:"reference",representative:"A_G13",channelName:"Cy5",widths:[3,1,2]},
    B:{ok:false,scope:"fixed",channelName:"Cy5",widths:[1.5,1.5,1.5]}}},policy);
  const box=$("region-settings"),fallback=box.querySelector(".mp-fallback");
  assert.match(box.querySelector(".mp-active").textContent,/单球参考 G13/);
  assert.equal(fallback.open,false);
  assert.ok(fallback.contains($("band-0")));
  fallback.open=true;
  input("band-0",.4);
  assert.deepEqual([...panel.base(a)],[3,1,2]);
  assert.deepEqual([...panel.base(b)],[2,1.5,1.5]);
  input("field","B","change");
  assert.match(box.querySelector(".mp-active").textContent,/备用宽度/);
  await sleep(170);
  assert.deepEqual(sent.at(-1).value.draft.regionPolicy,policy);
  fallback.querySelector("button").click();
  assert.equal(panel.policy().channelName,"Cy5");
  assert.deepEqual([...panel.base(b)],[1.5,1.5,1.5]);
  $("region-uniform").click();
  assert.equal(panel.policy().channelName,"");
  assert.equal($("region-adaptive").checked,true);
  assert.equal(fallback.hidden,true);
  assert.ok(!fallback.contains($("band-0")));
});

test("same scale defaults to physical widths but submits native half-pixels; changing units is reversible",async t=>{
  const {$,panel,input,sent}=open(t);
  assert.equal($("band-unit").value,"µm");
  assert.equal($("band-0").value,"0.3");
  input("band-0",.46);
  assert.match($("region-settings").querySelector("p").textContent,/内 2.5 .* px.*内 0.5 .* µm/);
  assert.deepEqual([...panel.get()],[2.5,1.5,1.5]);
  input("band-unit","px","change");
  assert.equal($("band-0").value,"2.5");
  input("band-unit","µm","change");
  assert.equal($("band-0").value,"0.5");
  input("band-0",4.01);
  assert.equal(panel.valid(),false);
  await sleep(165);
  assert.deepEqual(sent[0].value.draft.regionWidths,[2.5,1.5,1.5]);
  assert.equal("incomplete" in sent[0].value,false);
});

test("mixed scales prevent a false physical lock and show the actual per-field widths",t=>{
  const {$,panel,input}=open(t,{pixels:[.2,.8]});
  panel.lock(false);
  assert.equal($("band-unit").disabled,true);
  assert.equal($("band-unit").value,"px");
  const note=$("region-settings").querySelector("p");
  assert.match(note.textContent,/标定不一致.*内 0.3 .* µm/);
  input("field","B","change");
  assert.match(note.textContent,/当前视野 0.8 µm\/px，内 1.2/);
  const unknown=open(t,{pixels:[null,null]});
  assert.equal(unknown.$("band-unit").disabled,true);
  assert.match(unknown.$("region-settings").querySelector("p").textContent,/未标定/);
});

test("draft combines edits, recovers on a fresh port and discards without modifying saved measurements",async t=>{
  const first=open(t);
  const manual={includedIds:{A:["id1"]},excludedIds:{A:["id2"]},excludedObservations:{A:["3:id1"]}};
  first.flow.storeDraft({...first.flow.def,topN:5});
  first.w.GUVManual.write(manual);
  first.w.GUVDrafts.setEvent(null);
  first.w.dispatchEvent(new first.w.Event("pagehide"));
  await sleep(15);
  assert.equal(first.sent.length,1);
  assert.match(first.$("draft-status").textContent,/已保存本机草稿/);
  const second=open(t,{port:2222,seed:{...first.sent[0],revision:1}});
  assert.equal(second.flow.read().draft.topN,5);
  assert.equal(second.w.GUVDrafts.event,null);
  assert.deepEqual(structuredClone(second.w.GUVManual.current),manual);
  assert.equal(second.flow.def.topN,null);
  assert.match(second.$("draft-status").textContent,/已恢复本机草稿/);
  second.w.confirm=()=>false;
  second.$("discard-draft").click();
  assert.equal(second.sent.length,0);
  second.w.confirm=()=>true;
  second.$("discard-draft").click();
  await sleep(15);
  assert.deepEqual(second.sent,[{version:"test",revision:1,value:{}}]);
  assert.equal(second.flow.read(),null);
  assert.equal(second.w.GUV_STUDY.simpleAnalysis.excludedIds,undefined);
});

test("stale tabs visibly fail closed and a detached browser keeps its local draft",async t=>{
  const stale=open(t,{deny:true});
  stale.flow.storeDraft({...stale.flow.def,clearOnly:true});
  const detached=open(t,{seed:null});
  detached.flow.storeDraft({...detached.flow.def,topN:17});
  assert.equal(detached.flow.read().draft.topN,17);
  assert.match(detached.$("draft-status").textContent,/浏览器草稿/);
  await sleep(150);
  assert.match(stale.$("draft-status").textContent,/已在别处更新/);
  assert.equal(stale.$("discard-draft").textContent,"刷新");
  assert.equal(detached.sent.length,0);
});
