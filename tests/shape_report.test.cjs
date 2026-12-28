"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM}=require("jsdom");
const script=fs.readFileSync(path.join(__dirname,"../viewer/shape.js"),"utf8");

function view(t,fields){
  const dom=new JSDOM('<main id="shape-report"></main><script type="application/json" id="shape-data"></script>',{runScripts:"outside-only"});
  t.after(()=>dom.window.close());
  dom.window.HTMLElement.prototype.scrollIntoView=()=>{};
  const doc=dom.window.document;
  doc.querySelector("#shape-data").textContent=JSON.stringify(fields);
  dom.window.eval(script);
  return {el:s=>doc.querySelector(s),set:(selector,value)=>{
    const node=doc.querySelector(selector);node.value=value;
    node.dispatchEvent(new dom.window.Event(node.tagName==="INPUT"?"input":"change"));
  }};
}
function field(key,rows,unit="µm"){
  return {key,label:key,channels:[{name:"GFP",id:1}],unit,anchor:5,signalUnit:"au",locked:[],
    frames:rows.map((a,i)=>({n:5+i,rows:a.map(([id,v,ok=true])=>[id,true,ok,"入选",v,1,3,1,1,1,.8,.7,v]),qc:[[]],retention:[0,0,0,0]}))};
}
test("paired values align on the ID, exclude uncertain observations and retain actual zero",t=>{
  const {el,set}=view(t,[field("F",[[["A",1],["B",9],["C",3,false]],[["D",9],["C",3],["A",0]]])]);
  el('[data-tab="2"]').click();set("#m-metric","12");
  const r=el('tr[data-frame="1"]');
  assert.deepEqual(Array.from(r.cells,c=>c.textContent),["6","—","3","4","1","1","0","-1","1","0"]);
  set("#m-anchor","1");
  assert.equal(el('tr[data-frame="0"]').cells[8].textContent,"0");
  el('[data-tab="1"]').click();
  set("#m-id","C");
  assert.equal(el('tr[data-frame="0"]').cells[4].textContent,"—");
});
test("formal report labels follow the signal type when the field changes",t=>{
  const gray=field("A",[[["A",10]]]);gray.brightfieldOnly=true;
  const {el,set}=view(t,[gray,field("B",[[["B",12]]])]);
  set("#m-metric","12");
  assert.match(el("#m-metric").selectedOptions[0].textContent,/平均灰度/);
  set("#m-field","1");
  assert.match(el("#m-metric").selectedOptions[0].textContent,/平均荧光/);
});

test("group analysis averages fields within repeat first, skips incompatible units",t=>{
  const {el,set}=view(t,[field("A",[[["A",10],["B",20],["C",30]]]),field("B",[[["D",40]]]),field("C",[[["E",90]]]),field("D",[[["F",300]]],"px")]);
  set("#m-metric","4");el('[data-tab="4"]').click();
  for(let i=0;i<4;i++){
    set('input[data-i="'+i+'"][data-col="0"]',"treated");
    set('input[data-i="'+i+'"][data-col="1"]',i<2?"R1":"R2");
  }
  const r=el("#m-summary tbody tr");
  assert.equal(r.cells[5].textContent,"3");
  assert.equal(r.cells[6].textContent,"2");
  assert.equal(r.cells[7].textContent,"60");
  assert.match(el("#m-status").textContent,/跳过 D/);
});
