"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM}=require("jsdom");
const script=fs.readFileSync(path.join(__dirname,"../viewer/shape.js"),"utf8");

function render(t,fields){
  const {window}=new JSDOM(fields?'<main id="shape-report"></main><script id="shape-data" type="application/json"></script>':"",{runScripts:"outside-only"});
  t.after(()=>window.close());
  window.HTMLElement.prototype.scrollIntoView=()=>{};
  window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  const el=s=>window.document.querySelector(s);
  const set=(s,v)=>{const n=el(s);n.value=v;n.dispatchEvent(new window.Event("change"));};
  const row=i=>Array.from(el('tr[data-frame="'+i+'"]').cells,c=>c.textContent);
  const download={};
  window.URL.createObjectURL=blob=>{download.blob=blob;return "blob:test";};
  window.HTMLAnchorElement.prototype.click=function(){download.name=this.download;};
  if(fields)el("#shape-data").textContent=JSON.stringify(fields);
  window.eval(script);
  return {window,el,set,row,download};
}
function obs(id,d,a,b,certain=true,kept=true){
  return [id,kept,certain,"",d,100,33,13,9,1.44,.83,.92,a,...Array(7).fill(null),b,...Array(7).fill(null)];
}
function field(key,shapeMode,frames){
  return {key,shapeMode,label:key,unit:"µm",signalUnit:"DN",anchor:5,locked:[],
    channels:[{id:0,name:"GFP"},{id:1,name:"RFP"}],
    frames:frames.map((rows,i)=>({n:i+5,rows,qc:[[],[]],retention:[0,0,0,0]}))};
}
test("fixed IDs use all frames, the selected channel and the exact metric; CSV identifies the fixed group",async t=>{
  const {window,el,set,row,download}=render(t,[field("F",undefined,[
    [obs("A",5,20,0),obs("B",6,40,70),obs("C",8,30,12),obs("D",9,50,9),obs("E",7,22,14)],
    [obs("B",7,null,90),obs("A",8,0,3),obs("C",8,30,11,false),obs("D",9,50,9,true,false)],
    [obs("A",11,10,9),obs("B",8,6,12),obs("C",8,28,12),obs("D",9,5,6),obs("E",7,22,15)]
  ])]);
  assert.equal(el("#m-scope").value,"current");
  assert.equal(row(0)[3],"5");
  set("#m-scope","fixed");
  set("#m-metric","4");
  assert.deepEqual(row(0).slice(2,5),["5","2","5.5"]);
  assert.deepEqual(row(1).slice(2,5),["3","2","7.5"]);
  assert.equal(el('[data-track="C"]'),null);
  set("#m-metric","12");
  assert.deepEqual(row(1).slice(2,5),["3","1","0"]);
  assert.equal(el('[data-track="B"]'),null);
  set("#m-channel","1");
  assert.deepEqual(row(1).slice(2,5),["3","2","46.5"]);
  el("#m-export").click();
  assert.match(download.name,/全段固定同号/);
  const text=await new Promise(resolve=>{
    const r=new window.FileReader();r.onload=()=>resolve(r.result);r.readAsText(download.blob);
  });
  assert.match(text,/"当帧入选数","固定组 n","固定组均值"/);
  assert.match(text,/"RFP · 固定核心.*"6","","3","2","46.5"/);
  set("#m-scope","current");
  assert.equal(row(1)[3],"3");
});
test("an empty observation frame excludes every ID; switching to a single-frame field resets the intersection",t=>{
  const {el,set,row}=render(t,[field("F","basic",[[obs("A",10)],[],[obs("A",8)]]),field("G","cluster",[[obs("A",11)]])]);
  set("#m-scope","fixed");
  for(let i=0;i<3;i++)assert.deepEqual(row(i).slice(3,5),["0","—"]);
  assert.match(el(".m-warn").textContent,/没有编号/);
  assert.equal(el('a[href="形态分类.html"]'),null);
  set("#m-field","1");
  assert.deepEqual(row(0).slice(3,5),["1","0.83"]);
  assert.match(el('a[href="形态分类.html"]').textContent,/形态分类与更多尺寸/);
});
test("shape reporting off preserves diameter and signals in the correct columns, retention and pairing",t=>{
  const {el,set,row}=render(t,[field("F","off",[[obs("A",10,20,66)],[obs("A",8,10,55)]])]);
  assert.equal(el("#m-metric").value,"4");
  assert.equal(el('#m-metric option[value="10"]'),null);
  assert.equal(row(1)[4],"8");
  assert.doesNotMatch(el("main").textContent,/长宽比|圆度|凸实度|周长/);
  set("#m-metric","12");
  set("#m-channel","1");
  assert.equal(row(0)[4],"66");
  el('[data-tab="1"]').click();
  assert.deepEqual(row(1).slice(4),["55","8"]);
  assert.doesNotMatch(el("main").textContent,/长宽比|圆度|凸实度|周长/);
  el('[data-tab="2"]').click();
  assert.deepEqual(row(1).slice(5,8),["66","55","-11"]);
  el('[data-tab="3"]').click();
  assert.ok(el("tr[data-frame]"));
  assert.equal(el("#m-scope"),null);
});
test("live fixed scope counts only the current time window and excludes provisional identities",t=>{
  const {window,el,set,row}=render(t);
  const one=(id,d,provisional=false)=>({id,d,provisional,raw:{19:4,27:[1,2,3,4,.8,.9]}});
  const frames=[{objects:[],count:null},{objects:[one("A",1),one("B",5)],count:2},{objects:[one("B",7,true),one("A",3)],count:2}];
  window.GUVShapes.open({field:{key:"A",channels:[],spatialUnit:"px",frames:frames.map((v,i)=>({sourceFrame:i+1}))},
    view:{frames,tracks:[]},tab:0,frameIndex:1});
  set("#m-scope","fixed");
  set("#m-metric","4");
  assert.deepEqual(row(0).slice(0,5),["2","—","2","1","1"]);
  assert.deepEqual(row(1).slice(0,5),["3","—","2","1","3"]);
  assert.equal(el('[data-track="B"]'),null);
});
