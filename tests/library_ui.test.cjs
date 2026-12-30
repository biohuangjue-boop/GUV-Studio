"use strict";
// node --test tests/library_ui.test.cjs with jsdom@26 on NODE_PATH. No network or disk data.
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM,VirtualConsole}=require("jsdom");
const source=name=>fs.readFileSync(path.join(__dirname,"..","viewer","library."+name),"utf8");
const wait=()=>new Promise(resolve=>setImmediate(resolve));
const pending={study:"合成测试",fields:1,observations:4,selected:0,stage:"confirmed",frames:3,channels:["GFP"],
  sources:["fixture.czi"],software:"1.57.5",summary:[{field:"01",frames:3,observations:4,selected:0,
    diameter:null,diameterCount:0,unit:"µm",key:"01_00",locator:"GFP",boundary:"实测轮廓"}],diameterBasis:"正式入选 · 仅实测",
  parameters:{topN:0,clearOnly:false,cohort:{mode:"all"}},acquisition:{GFP:{"曝光时间(ms)":["3","4"]}}};
async function page(t,options={}){
  const errors=[],requests=[],records=[],files=[];
  const vc=new VirtualConsole();
  vc.on("jsdomError",error=>errors.push(error.message));
  const dom=new JSDOM(source("html"),{url:"http://127.0.0.1/test/library.html",runScripts:"outside-only",virtualConsole:vc});
  const w=dom.window,$=s=>w.document.querySelector(s),all=s=>Array.from(w.document.querySelectorAll(s));
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.confirm=()=>true;
  w.Blob=Blob;
  w.URL.createObjectURL=file=>{files.push(file);return "blob:test";};
  w.URL.revokeObjectURL=()=>{};
  w.HTMLAnchorElement.prototype.click=()=>{};
  let author=options.author||"";
  const ok=data=>({ok:true,json:async()=>structuredClone(data)});
  const api={};
  w.fetch=async(url,opts)=>{
    assert.equal(url,"library-api");assert.equal(opts.method,"POST");
    assert.equal(opts.headers["Content-Type"],"application/json");
    const request=JSON.parse(opts.body);
    requests.push(request);
    if(api[request.action])return api[request.action](request,ok);
    if(request.action==="list")return ok({name:"临时目录",libraryId:"deadbeef01234567",author,records,pending:options.pending||null,warnings:[]});
    if(request.action==="save"){
      const {data,parent,attach}=request;
      const prior=records.find(r=>r.version===parent);
      const version=String(records.length+1).padStart(8,"0").padEnd(32,"0");
      const record={data,parent,version,recordId:prior?.recordId||version,savedAt:"2026-01-02T11:18:32Z",
        result:attach==="pending"?{...options.pending,archiveId:"01234567",bytes:10}:attach==="inherit"?prior.result:null};
      records.unshift(record);author=data.author;
      return ok({job:1,status:"done",record});
    }
    if(request.action==="restore")return ok({job:2,status:"done",output:"本地副本"});
    throw Error("unexpected action "+request.action);
  };
  function fill(selector,value){
    const target=$(selector);
    assert.ok(target,selector);target.value=value;target.dispatchEvent(new w.Event("input",{bubbles:true}));
  }
  function click(s){assert.ok($(s),s);$(s).click();}
  function start(project="项目一"){
    click("#new-experiment");fill("#f-project",project);fill("#f-experiment","实验一");fill("#f-author","甲");
  }
  w.eval(fs.readFileSync(path.join(__dirname,"..","viewer","experiment_template.js"),"utf8"));
  w.eval(fs.readFileSync(path.join(__dirname,"..","viewer","ranking_rule.js"),"utf8"));
  w.eval(source("js"));
  await wait();
  return {w,$,all,click,fill,start,records,requests,files,api};
}

test("first record, custom rows, field validation, pending archive and local restoration",async t=>{
  const {start,$,fill,all,click,requests,records}=await page(t,{pending});
  assert.equal($("#library-id").textContent,"库编号 deadbeef");
  assert.ok($("#new-pending"));start();
  assert.equal($("#refresh").disabled,true);
  assert.equal($("input[name=attach]:checked").value,"pending");
  fill("#f-members","乙、丙，Ben Chan;乙");fill("#f-notes","第一行\n第二行");
  click("#add-conditions");fill("#conditions [data-col=value]","0");click("#save");
  assert.equal(records.length,0);
  assert.equal($("#conditions [data-col=name]").validity.valid,false);
  fill("#conditions [data-col=name]","温度");fill("#conditions [data-col=unit]","°C");
  click("#add-outcomes");fill("#outcomes [data-col=name]","外观");fill("#outcomes [data-col=value]","清晰");
  click("#add-outcomes");all("#outcomes button")[1].click();
  click("#save");await wait();
  assert.equal(requests[1].attach,"pending");
  const {data}=records[0];
  assert.deepEqual(data.members,["乙","丙","Ben Chan"]);
  assert.deepEqual(data.conditions,[{category:"",name:"温度",value:"0",unit:"°C",note:""}]);
  assert.equal(data.notes,"第一行\n第二行");assert.equal(data.outcomes.length,1);
  assert.match($("#workspace").textContent,/曝光时间\(ms\)3、4/);
  assert.match($("#workspace").textContent,/正式入选/);
  assert.match($("#workspace").textContent,/实测轮廓/);
  assert.match($("#workspace").textContent,/入选观测0/);
  click("#restore");await wait();assert.match($("#workspace").textContent,/本地副本/);
  assert.deepEqual(requests.at(-1),{action:"restore",version:records[0].version});
  click(".trail button");fill("#search","0°C  曝光时间");
  assert.equal(all("[data-version]").length,1);
});

test("branch from history, compare changes and copy only conditions; search active leaves",async t=>{
  const {start,$,fill,all,click,records}=await page(t,{pending});
  start();fill("#f-members","乙");fill("#f-protocol","操作记录");fill("#f-findings","观察备注");
  click("#add-conditions");fill("#conditions [data-col=name]","温度");
  click("#save");await wait();
  click("#edit-record");fill("#f-author","乙");fill("#f-sample","A01");
  assert.equal($("input[name=attach]:checked").value,"inherit");click("#save");await wait();
  click("#tab-history");assert.match($(".compare").textContent,/A01/);
  assert.equal($("#compare").value,records[1].version);
  click("[data-history]");click("#edit-record");fill("#f-author","丙");fill("#f-sample","B01");
  click("#save");await wait();
  assert.equal(records[0].parent,records[2].version);
  assert.match($("#workspace").textContent,/并行版本/);
  click("#copy-record");
  assert.equal($("#f-author").value,"丙");assert.equal($("#f-protocol").value,"操作记录");
  assert.equal($("#f-findings").value,"");assert.equal($("#f-experiment").value,"");
  assert.equal($("#conditions [data-col=name]").value,"温度");
  assert.equal($("input[name=attach]:checked").value,"none");
  click("#cancel-edit");click(".trail button");
  assert.equal(all("[data-version]").length,2);
  fill("#search","温度  a01");assert.equal(all("[data-version]").length,1);
  assert.equal($("[data-version]").dataset.version,records[1].version);
  fill("#search","");$("#member").value="丙";$("#member").onchange();
  assert.equal(all("[data-version]").length,1);
  $("#member").value="甲";$("#member").onchange();
  assert.equal(all("[data-version]").length,2);
  assert.match($("#workspace").textContent,/历史参与/);
});

test("plain-text DOM, spreadsheet-safe CSV and lossless JSON",async t=>{
  const {start,$,fill,click,files,records}=await page(t,{pending});
  start("=1+2");fill("#f-notes",'<i id="tag">备注</i>');
  click("#add-conditions");fill("#conditions [data-col=name]","@x");fill("#conditions [data-col=value]","-0.25");
  click("#save");await wait();click("#tab-data");assert.equal($("#tag"),null);
  click("#tab-export");click("#export-one");
  const csv=await files[0].text();
  assert.ok(csv.includes('"\'=1+2"'));assert.ok(csv.includes('"\'@x"'));assert.ok(csv.includes('"-0.25"'));
  assert.ok(csv.includes('id=""tag""'));assert.ok(csv.includes("视野摘要"));assert.ok(csv.includes("曝光时间(ms)"));
  click("#export-json");assert.deepEqual(JSON.parse(await files[1].text()),records[0]);
});

test("save errors retain edits, cancellation keeps form usable and job requests scoped",async t=>{
  const {start,$,fill,click,api,requests,records}=await page(t);
  start();fill("#f-notes","保留输入");
  api.save=()=>({ok:false,json:async()=>({message:"暂时无法写入"})});
  click("#save");await wait();
  assert.match($("#form-status").textContent,/暂时无法写入/);assert.equal($("#f-notes").value,"保留输入");
  api.save=(body,ok)=>ok({job:3,status:"running",completed:2,total:3});
  api.cancel=(body,ok)=>ok({job:3,status:"running"});
  api.status=(body,ok)=>ok({job:3,status:"cancelled",message:"已取消"});
  click("#save");await wait();assert.equal($("#save").disabled,true);
  assert.equal($("progress").value,2);click("#cancel-job");
  await new Promise(resolve=>setTimeout(resolve,680));
  assert.deepEqual(requests.slice(-2),[{action:"cancel",job:3},{action:"status",job:3}]);
  assert.equal($("#save").disabled,false);assert.match($("#form-status").textContent,/已取消/);
  delete api.save;click("#save");await wait();
  assert.equal(records[0].data.notes,"保留输入");
});
test("linked groups, purpose and source flow to search, exports and history, with no stale evidence on copy",async t=>{
  const {start,$,all,fill,click,records,files,w}=await page(t,{pending});
  start();
  assert.equal($("#f-date").value,"");click(".today");assert.match($("#f-date").value,/^\d{4}-\d{2}-\d{2}$/);
  fill("#f-purpose","记录荧光");fill("#f-findings","第 2 帧变暗");fill("#f-conclusion","成因未知");
  fill("#f-pending","核对曝光");
  click("[data-add=groups]");
  fill("[data-section=groups] [data-field=condition]","蓝色");
  click("#save");await wait();
  assert.equal(records.length,0);
  assert.equal($("[data-section=groups] [data-field=name]").validity.valid,false);
  fill("[data-section=groups] [data-field=sample]","sample-004");
  const picker=$(".gex-choices select");picker.value="01_00";picker.dispatchEvent(new w.Event("change",{bubbles:true}));
  assert.equal($("[data-section=groups] [data-field=fields]").value,"01_00");
  fill("[data-section=groups] [data-field=fields]","01_00、02_01,01_00");
  click("[data-add=sources]");fill("[data-section=sources] [data-field=name]","protocol-001");
  fill("[data-section=sources] [data-field=location]","P2");
  click("#save");await wait();
  assert.equal(records[0].data.groups[0].fields,"01_00,02_01");
  assert.equal(records[0].data.sources[0].location,"P2");
  assert.match($("#workspace").textContent,/核对曝光/);
  click("#tab-data");assert.match($("#workspace").textContent,/记录荧光/);assert.match($("#workspace").textContent,/protocol-001/);
  click("#tab-export");click("#export-one");
  const csv=await files[0].text();
  for(const v of ["记录荧光","sample-004","01_00,02_01","protocol-001","P2","核对曝光"])assert.ok(csv.includes(v),v);
  click(".trail button");fill("#search","记录荧光 02_01 sample-004 protocol-001");
  assert.equal(all("[data-version]").length,1);
  click("[data-version]");click("#edit-record");fill("[data-section=groups] [data-field=sample]","sample-009");
  click("#save");await wait();click("#tab-history");assert.match($(".compare").textContent,/sample-009/);
  click("#copy-record");assert.equal($("#f-purpose").value,"记录荧光");
  assert.equal($("#f-findings").value,"");assert.equal($("#f-pending").value,"");
  assert.equal($("[data-section=groups] [data-field=name]"),null);
  assert.equal($("[data-section=sources] [data-field=name]"),null);
});
