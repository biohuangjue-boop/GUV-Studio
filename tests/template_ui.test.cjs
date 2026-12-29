"use strict";
// Synthetic fixtures. No desktop preferences, user projects or network connection.
const test=require("node:test");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const {JSDOM,VirtualConsole}=require("jsdom");
const source=name=>readFileSync(join(__dirname,"..","viewer",name),"utf8");
const nextTask=()=>new Promise(resolve=>setImmediate(resolve));
const plain=x=>JSON.parse(JSON.stringify(x));
const example={
  schema:"guv.experiment.v1",
  timing:{start:"03:08:00",timezone:"+08:00",zero:"首个采集点",interval:".5",unit:"min",
    duration:"0",durationUnit:"s",note:"时间点未校正\n采集时钟"},
  lipids:[{name:"脂质 A",value:"60.00",unit:"mol%",note:"甲批"},
    {name:"脂质 B",value:"40",unit:"mol%",note:""}],
  dna:[{name:"D-02",value:"0",unit:"nM",note:"留零"}],
  dyes:[{name:"",channel:"C2",target:"膜",value:"",unit:"",note:"通道标记"}],
  osmotic:[{side:"内部",value:"",unit:"mOsm/kg",method:"待测",note:"未填"},
    {side:"外部",value:"300",unit:"mOsm/L",method:"实测",note:"自定义"}]
};
function setup(t){
  const errors=[],virtualConsole=new VirtualConsole();
  virtualConsole.on("jsdomError",error=>errors.push(error.message));
  const dom=new JSDOM(source("library.html"),{
    url:"http://127.0.0.1/test/library.html",runScripts:"outside-only",virtualConsole});
  const w=dom.window,doc=w.document;
  t.after(()=>{w.close();assert.deepEqual(errors,[]);});
  w.eval(source("experiment_template.js"));
  const $=s=>doc.querySelector(s);
  function fill(selector,value){
    assert.ok($(selector),selector);
    $(selector).value=value;
    $(selector).dispatchEvent(new w.Event("input",{bubbles:true}));
  }
  const field=(table,k)=>'[data-section="'+table+'"] [data-field="'+k+'"]';
  const click=s=>{assert.ok($(s),s);$(s).click();};
  return {w,doc,$,fill,field,click,api:w.GUVExperiment};
}

test("shared editor retains decimals, missing values, units, timezone and channel-only labels",t=>{
  const {api,doc,$,field,fill}=setup(t);
  const date=doc.createElement("input");
  const e=api.editor(example,{dateInput:date,channels:["C1","C2"]});
  doc.body.append(date,e.element);
  date.value="2026-12-02";
  date.dispatchEvent(new doc.defaultView.Event("input"));
  assert.match(e.element.textContent,/2026-12-02/);
  assert.deepEqual(plain(e.read()),example);
  assert.match(e.element.textContent,/合计 100 mol%/);
  assert.equal($(field("dyes","channel")).list.options.length,2);
  fill(field("lipids","unit"),"wt%");
  assert.doesNotMatch(e.element.textContent,/合计/);
  assert.equal(example.lipids[0].unit,"mol%");
  const summary=api.summary(example).textContent;
  for(const item of ["03:08:00","+08:00","首个采集点",".5 min","D-02","0 nM","C2","膜","mOsm/L","未填数值","实测"])
    assert.ok(summary.includes(item),item);
  const copy=api.copy(example);
  assert.equal(copy.timing.start,"");
  assert.equal(copy.timing.timezone,"");
  assert.equal(copy.timing.note,"");
  assert.equal(copy.timing.interval,".5");
  copy.dyes[0].channel="C1";
  assert.equal(example.dyes[0].channel,"C2");
});

test("invalid clocks, missing keys and units, and removal of invalid rows are handled before submission",t=>{
  const {doc,api,click,field,fill,$}=setup(t);
  const e=api.editor();
  doc.body.append(e.element);
  for(const [key,bad,good] of [["start","24:00","00:00"],["timezone","-14:01","-14:00"],
    ["interval","-1","0"],["duration","4e2","4.20"]]){
    fill('[data-field="'+key+'"]',bad);
    assert.throws(()=>e.read());
    assert.equal(doc.activeElement.dataset.field,key);
    fill('[data-field="'+key+'"]',good);
    if(key==="interval"||key==="duration"){
      assert.throws(()=>e.read(),/单位/);
      fill('[data-field="'+(key==="interval"?"unit":"durationUnit")+'"]',"ms");
    }
  }
  for(const [key,id] of [["lipids","name"],["dna","name"],["dyes","channel"],["osmotic","side"]]){
    click('[data-add="'+key+'"]');
    assert.equal(e.read()[key].length,0);
    fill(field(key,"value"),"0");
    assert.throws(()=>e.read());
    fill(field(key,id),"标记");
    assert.throws(()=>e.read(),/单位/);
    fill(field(key,"unit"),"自定义单位");
    assert.equal(e.read()[key][0].value,"0");
    fill(field(key,"value"),"NaN");
    assert.throws(()=>e.read(),/十进制/);
    click('[data-section="'+key+'"] .gex-remove');
    assert.equal(e.read()[key].length,0);
    assert.equal($(".gex :invalid"),null);
  }
});

test("legacy library revision gains structured template, routes search, comparison, copy and exports",async t=>{
  const {w,click,$,field,fill}=setup(t);
  const data={project:"示例",author:"甲",members:[],experiment:"测试",date:"2026-12-02",outcomes:[],
    conditions:[{category:"成像",name:"旧条件",value:"5",unit:"s",note:"旧记录"}]};
  const legacy={data,recordId:"demo",version:"1",parent:null,savedAt:"2026-12-02T00:02:00Z",result:null};
  const entries=[legacy],files=[];
  w.Blob=Blob;
  w.URL.createObjectURL=file=>{files.push(file);return "blob:example";};
  w.URL.revokeObjectURL=()=>{};
  w.HTMLAnchorElement.prototype.click=()=>{};
  w.fetch=async(url,options)=>{
    assert.equal(url,"library-api");
    const request=JSON.parse(options.body);
    const ok=x=>({ok:true,json:async()=>plain(x)});
    if(request.action==="list")return ok({name:"示例",records:entries,author:"乙"});
    assert.equal(request.action,"save");
    const record={...legacy,version:"2",parent:request.parent,data:request.data};
    entries.unshift(record);
    return ok({status:"done",record,job:1});
  };
  w.eval(source("ranking_rule.js"));
  w.eval(source("library.js"));
  await nextTask();
  click("[data-version]");
  assert.match($("#workspace").textContent,/旧条件/);
  click("#edit-record");fill('[data-field="start"]',"15:20");fill('[data-field="timezone"]',"+08:00");
  click('[data-add="dyes"]');
  fill(field("dyes","channel"),"Cy5");fill(field("dyes","target"),"膜");
  fill(field("dyes","note"),"<i id='not-markup'>标签</i>");
  click('[data-add="dna"]');fill(field("dna","name"),"@id");
  fill(field("dna","value"),"0.10");
  click("#save");await nextTask();assert.equal(entries.length,1);
  fill(field("dna","unit"),"nM");click("#save");await nextTask();
  assert.equal(entries[0].data.template.dna[0].value,"0.10");
  assert.deepEqual(entries[0].data.conditions,data.conditions);
  assert.equal(entries[1].data.template,undefined);
  assert.equal($("#not-markup"),null);
  click("#tab-history");
  assert.match($(".compare").textContent,/Cy5/);
  click("#tab-export");click("#export-one");click("#export-json");
  const csv=await files[0].text();
  for(const text of ["标准实验模板","Cy5","15:20","'@id","0.10","旧条件"])assert.ok(csv.includes(text),text);
  assert.deepEqual(JSON.parse(await files[1].text()).data.template,entries[0].data.template);
  click(".trail button");fill("#search","Cy5 0.10nM 旧条件");
  click("[data-version]");click("#copy-record");
  assert.equal($('[data-field="start"]').value,"");
  assert.equal($(field("dyes","channel")).value,"Cy5");
});
