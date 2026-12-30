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
test("previewed notes fill only selected empty fields, preserve earlier records and never submit the source",async t=>{
  const {w,$,input,calls}=await setup(t);
  const original=w.fetch,sources=[];
  w.fetch=async(url,opts)=>{
    if(url!=="experiment-import")return original(url,opts);
    sources.push(JSON.parse(opts.body));
    return {ok:true,json:async()=>({
      draft:{author:"原稿作者",project:"源项目",experiment:"实验一",purpose:"实际用途",findings:"源文中的现象",pending:"待复核",
        condition:"第一行\n第二行",groups:[{name:"control",fields:"01_00"}],
        sources:[{name:"doc.pdf",location:"第 2 页"}],conditions:[{name:"温度",value:"0",unit:"°C"}],
        outcomes:[{name:"diameter",value:"10",unit:"µm"}],
        template:{timing:{interval:"5",unit:"min"},dyes:[{name:"one",channel:"C1"}],dna:[{name:"DNA-1",value:"2",unit:"ng"}]}},
      warnings:[],evidence:{purpose:"<b id='bad'>非指令</b>"}
    })};
  };
  input("#ex-author","记录人");
  $("[data-add=dna]").click();input('[data-section=dna] [data-field=name]',"DNA-1");
  input('[data-section=dna] [data-field=value]',"1");input('[data-section=dna] [data-field=unit]',"ng");
  $("[data-record-import]").click();input("[data-import-text]","仅供解析，内容不保存");
  $("[data-extract]").click();await tick();
  assert.deepEqual(sources,[{text:"仅供解析，内容不保存"}]);assert.equal($("#bad"),null);
  assert.equal($("#ex-purpose").value,"");assert.equal($("#ex-findings").value,"");
  assert.equal($('[data-suggestion="author"]').disabled,true);
  assert.equal($('[data-suggestion="template.dna.0"]').disabled,true);
  $('[data-suggestion="findings"]').click();input("#ex-project","另一个项目");
  $("[data-import-apply]").click();assert.equal($("#ex-author").value,"记录人");
  assert.equal($("#ex-project").value,"另一个项目");assert.equal($("#ex-findings").value,"");
  assert.equal($("#ex-purpose").value,"实际用途");
  $("#ex-save").click();await tick();
  assert.equal(calls.length,2);const d=calls.at(-1).data;
  assert.equal(d.condition,"第一行\n第二行");assert.equal(d.pending,"待复核");
  assert.equal(d.groups[0].fields,"01_00");assert.equal(d.sources[0].location,"第 2 页");
  assert.equal(d.conditions[0].value,"0");assert.equal(d.outcomes[0].name,"diameter");
  assert.equal(d.template.timing.interval,"5");assert.equal(d.template.timing.unit,"min");
  assert.equal(d.template.dna.length,1);assert.equal(d.template.dna[0].value,"1");
  assert.equal(d.template.dyes[0].channel,"C1");
  assert.doesNotMatch(JSON.stringify(calls),/仅供解析/);
});
test("cancelled source preview cannot change the form when its request finishes late",async t=>{
  const {w,$,input,calls}=await setup(t);
  let finish;
  w.fetch=()=>new Promise(resolve=>{finish=resolve});
  $("[data-record-import]").click();input("[data-import-text]","目的：测试");
  $("[data-extract]").click();$(".gex-import .gex-tools button:last-child").click();
  finish({ok:true,json:async()=>({draft:{purpose:"测试"}})});await tick();
  assert.ok($("[data-import-apply]").hidden);assert.equal($("#ex-purpose").value,"");
  assert.equal($("[data-import-text]").value,"");assert.equal(calls.length,1);
  assert.doesNotMatch($("#experiment-tab").textContent,/未保存/);
});
