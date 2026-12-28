"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {JSDOM}=require("jsdom");
const source=fs.readFileSync(path.join(__dirname,"../viewer/region_preview.js"),"utf8");
const tick=()=>new Promise(r=>setImmediate(r));
const suggestion={ok:true,widths:[2,2.5,1],scope:"single",peakPx:0,inside:2,outside:3,support:9,total:10,p:.02,
  channelName:"Cy5",accepted:1,examined:1,method:"test",token:"private",profile:[{x:-4,y:2},{x:0,y:25},{x:1,y:null},{x:5,y:3}]};
function page(t,online=true){
  const w=new JSDOM('<select id="reading"></select><details id="panel" open></details>',
    {url:"http://127.0.0.1/",runScripts:"outside-only"}).window;
  t.after(()=>w.close());
  const $=s=>w.document.querySelector(s);
  const ctx={field:{key:"01_00",channels:[{id:0,name:"GFP"},{id:1,name:"Cy5"},{id:2,name:"明场"}],
    membraneChannel:1,brightfield:2},frame:{sourceFrame:2},row:["G1"],id:"G1",channel:0,
    widths:[1.5,1.5,1.5],valid:true,canApply:true,changed:false,locked:false};
  const values=[2,1,5,0,"实测",3,2,6,0,"实测"];
  ctx.row[25]={0:values,1:values};
  const requests=[],saved=[],applied=[],files=[];
  w.Blob=Blob;
  w.URL.createObjectURL=b=>{files.push(b);return "blob:x";};
  w.URL.revokeObjectURL=()=>{};
  w.HTMLAnchorElement.prototype.click=()=>{};
  w.GUVWorkspace={failure:e=>e.message};
  w.fetch=(url,params)=>{
    const body=JSON.parse(params.body);
    return new Promise(resolve=>requests.push({url,body,respond:(reply,ok=true)=>resolve({ok,json:async()=>reply})}));
  };
  w.eval(source);
  const sync=w.GUVRegionPreview($("#panel"),{online,context:()=>ctx,onApply:()=>applied.push(1),
    onSuggest:(widths,reply)=>{saved.push({widths,reply});ctx.widths=widths;
      ctx.changed=widths.some(x=>x!==1.5);sync();}});
  sync();
  return {ctx,$,sync,requests,saved,applied,files,choose:(selector,v)=>{
    $(selector).value=v;$(selector).dispatchEvent(new w.Event("change"));
  }};
}

test("the saved per-field trace is inspectable offline and cannot locate a stale reference",t=>{
  const {ctx,$,sync,requests,applied}=page(t,false);
  const ref={...suggestion,scope:"frame",field:ctx.field.key,frame:1,representative:"01_00_G20",accepted:3,examined:6};
  ctx.policy={channelName:"Cy5",adaptive:true};
  ctx.evidence=ref;ctx.fields=[ctx.field];ctx.referenceFor=()=>ctx.evidence;
  let selected=null;
  ctx.locateReference=e=>{selected=e.representative;return "已定位";};
  sync();
  assert.match($(".mp-evidence summary").textContent,/G20/);
  assert.match($(".mp-evidence svg").textContent,/轮廓/);
  $("#region-locate").click();
  assert.equal(selected,"01_00_G20");
  assert.equal($(".mp-locate-note").textContent,"已定位");
  ctx.evidence={ok:false,scope:"fixed",reason:"没有可靠峰",frame:1};
  selected=null;sync();
  assert.equal($("#region-locate").hidden,true);
  assert.match($(".mp-evidence .mp-proof").textContent,/没有可靠峰/);
  $("#region-locate").click();
  assert.equal(selected,null);assert.equal(requests.length,0);assert.equal(applied.length,0);
});

test("reference is independent, user-triggered, suggested values remain a draft until apply and can be undone",async t=>{
  const {$,ctx,sync,requests,saved,applied,files}=page(t);
  sync();assert.equal(requests.length,0);
  assert.equal($("#region-reference").value,"1");assert.equal($("#region-reference").options.length,2);
  $("#region-smart").click();assert.equal(requests.length,1);
  assert.equal(requests[0].url,"review-api/region-profile");
  assert.deepEqual(requests[0].body,{field:"01_00",frame:2,id:"G1",channel:1,scope:"single"});
  requests[0].respond(suggestion);await tick();
  assert.equal(saved.length,1);assert.equal(saved[0].reply.token,"private");
  assert.equal(ctx.channel,0);assert.equal(applied.length,0);
  assert.equal($("#region-undo").hidden,false);
  assert.match($("#region-profile-plot svg").textContent,/轮廓/);
  assert.match($("#region-profile-plot").textContent,/不能当作生物学重复/);
  $("#region-profile-json").click();
  const data=JSON.parse(await files[0].text());assert.equal(data.token,undefined);
  assert.deepEqual(data.request,requests[0].body);assert.deepEqual(data.profile,suggestion.profile);
  await new Promise(r=>setTimeout(r,140));
  assert.equal(requests[1].url,"review-api/region-preview");assert.equal(requests[1].body.channel,0);
  assert.deepEqual(requests[1].body.widths,suggestion.widths);
  $("#region-undo").click();assert.equal(saved[1].reply,null);
  assert.deepEqual(saved[1].widths,[1.5,1.5,1.5]);assert.equal(applied.length,0);
  requests[1].respond({values:Array(10).fill(0)});await tick();
  assert.match($(".region-values").textContent,/2/);
});

test("changes of subject, frame, widths, mode, reference or quantitation discard stale responses",async t=>{
  const {$,ctx,sync,requests,saved,choose}=page(t);
  for(const change of [()=>ctx.frame.sourceFrame++,()=>ctx.row[0]="G2",()=>ctx.widths=[1,2,2],
      ()=>ctx.channel=1,()=>choose("#region-reference","0"),()=>choose("#region-scope","frame"),
      ()=>$("#panel").open=false]){
    $("#region-smart").click();const pending=requests.at(-1);
    change();sync();pending.respond(suggestion);await tick();
    assert.equal(saved.length,0);assert.equal($("#region-profile-plot").hidden,true);
  }
});

test("multi-object mode describes its representative, rejects weak evidence, handles network errors",async t=>{
  const {$,choose,requests,saved,ctx}=page(t);
  choose("#region-scope","frame");$("#region-smart").click();
  assert.equal(requests[0].body.scope,"frame");
  requests[0].respond({...suggestion,ok:false,scope:"frame",accepted:2,examined:9,representative:"G3",reason:"证据不足"});
  await tick();assert.match($(".mp-status").textContent,/证据不足/);
  assert.match($("#region-profile-plot").textContent,/2\/9 .*代表剖面 G3/);
  $("#region-smart").click();requests[1].respond({...suggestion,widths:[1,2,0.2]});await tick();
  $("#region-smart").click();requests[2].respond({message:"无法打开原图"},false);await tick();
  assert.match($(".mp-status").textContent,/无法打开原图/);assert.equal(saved.length,0);
  assert.deepEqual(ctx.widths,[1.5,1.5,1.5]);
});

test("a rejected frame offers an explicit single reference and shows small interior losses",async t=>{
  const {$,choose,requests,saved,files}=page(t);
  choose("#region-scope","frame");$("#region-smart").click();
  requests[0].respond({ok:false,scope:"frame",reason:"未通过一致性检查",examined:24,accepted:0});await tick();
  assert.equal($("#region-pick").hidden,false);
  assert.equal(saved.length,0);
  $("#region-pick").click();
  assert.equal(requests[1].body.scope,"reference");
  requests[1].respond({...suggestion,scope:"reference",accepted:6,examined:120,representative:"G38",
    coverage:{checked:120,total:120,before:99,after:80,lost:22,gained:3,small:20},differentFields:3});
  await tick();assert.equal(saved.length,1);
  assert.match($("#region-profile-plot").textContent,/参考球 G38.*99 → 80.*20 颗内部像素不足/);
  assert.match($(".mp-status").textContent,/3 个视野/);
  assert.equal($("#region-pick").hidden,true);
  $("#region-profile-json").click();const info=JSON.parse(await files[0].text());
  assert.equal(info.coverage.after,80);assert.equal(info.request.scope,"reference");
  $("#region-undo").click();assert.equal($("#region-undo").hidden,true);
});

test("offline mode retains saved sample without enabling smart requests",t=>{
  const {$,requests}=page(t,false);
  assert.equal($("#region-smart").disabled,true);assert.equal($(".region-values").hidden,false);
  $("#region-smart").click();assert.equal(requests.length,0);
});
