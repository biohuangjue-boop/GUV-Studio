"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const path=require("node:path");
const {JSDOM}=require("jsdom");
const src=name=>readFileSync(path.join(__dirname,"../viewer",name),"utf8");
const tick=()=>new Promise(resolve=>setImmediate(resolve));
async function setup(t,online=true){
  const dom=new JSDOM(src("index.html"),{url:"http://127.0.0.1:9889/token/page.html",runScripts:"outside-only"});
  const w=dom.window;
  t.after(()=>dom.window.close());
  const $=q=>w.document.querySelector(q);
  const calls=[];
  let fail=false;
  w.fetch=async(url,options)=>{
    assert.equal(url,"review-api/experiment");
    const post=options.body?JSON.parse(options.body):null;calls.push(post);
    return {ok:!fail,json:async()=>fail?{message:"版本冲突"}:post?.action==="save"?
      {record:{data:post.data,version:"a".repeat(32),savedAt:new Date().toISOString()}}:post?
        {message:"已通知桌面"}:{record:null,canArchive:true}};
  };
  for(const f of ["experiment_template.js","experiment_review.js"])w.eval(src(f));
  const page=w.GUVExperimentReview({study:"测试",fields:[{frames:[{minute:0},{minute:2}],channels:[{name:"C1"}]}]},
    {online,stage:"review"});
  page.switchPage("experiment");await tick();
  function input(q,v){$(q).value=v;$(q).dispatchEvent(new w.Event("input",{bubbles:true}))}
  return {w,$,page,input,calls,conflict:()=>{fail=true}};
}
test("An editable experiment follows the result, without applying analysis settings",async t=>{
  const {$,input,calls,page,conflict}=await setup(t);
  for(const k of ["project","author","experiment"])input("#ex-"+k,k);
  input("#ex-notes","特殊情况");
  input('[data-field=start]',"11:15:00");
  $("[data-add=dyes]").click();
  input('[data-section=dyes] [data-field=channel]',"C1");
  $("[data-add=dna]").click();
  input('[data-section=dna] [data-field=name]',"ID 1");
  input('[data-section=dna] [data-field=value]',"0");
  input('[data-section=dna] [data-field=unit]',"nM");
  page.switchPage("viewer");page.switchPage("experiment");
  assert.equal($("#ex-notes").value,"特殊情况");
  assert.equal($("#ex-archive").disabled,true);
  $("#ex-save").click();await tick();
  assert.equal(calls.length,2);
  assert.equal(calls[1].data.template.dna[0].value,"0");
  assert.equal(calls[1].data.template.dyes[0].channel,"C1");
  assert.equal(calls[1].data.template.timing.start,"11:15:00");
  assert.equal(calls[1].base,null);
  $("#ex-archive").click();await tick();
  assert.deepEqual(calls[2],{action:"library",base:"a".repeat(32)});
  input("#ex-findings","其他窗口有修改");
  conflict();$("#ex-save").click();await tick();
  assert.match($("#ex-status").textContent,/冲突/);
  assert.equal($("#ex-findings").value,"其他窗口有修改");
  assert.ok(!$("#ex-save").disabled&&$("#ex-archive").disabled);
});
test("A reusable template preserves current clock and attribution, never imports results",async t=>{
  const {w,$,input}=await setup(t);
  input("#ex-author","当前记录人");input("#ex-date","2026-01-01");
  input('[data-field=start]',"09:10");input("#ex-findings","当前结果");
  w.confirm=()=>true;
  const template={schema:"guv.experiment.v1",timing:{start:"15:00",interval:"2",unit:"min"},
    lipids:[{name:"A",value:"1",unit:"摩尔比",note:""}],dna:[],dyes:[],osmotic:[]};
  const file=$(".gex-tools input");
  Object.defineProperty(file,"files",{value:[{size:500,text:async()=>JSON.stringify({
    data:{author:"别人",date:"2000-01-01",findings:"别人的数据",template}})}]});
  await file.onchange();
  assert.equal($("#ex-author").value,"当前记录人");
  assert.equal($("#ex-date").value,"2026-01-01");assert.equal($("#ex-findings").value,"当前结果");
  assert.equal($('[data-field=start]').value,"09:10");
  assert.equal($('[data-field=interval]').value,"2");
  assert.equal($('[data-section=lipids] [data-field=name]').value,"A");
});
test("Offline viewers cannot save records to a project or submit to a library",async t=>{
  const {$,calls}=await setup(t,false);
  assert.ok($("#ex-save").disabled&&$("#ex-archive").hidden);
  assert.equal(calls.length,0);
});
