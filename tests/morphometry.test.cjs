"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM}=require("jsdom");
const tpl=fs.readFileSync(path.join(__dirname,"../viewer/morphometry.html"),"utf8");
function report(t,query="",empty=false,layerTest=false,configure=null){
  const labels=["近圆型","杆状型","异形型","过渡型","未分类"];
  const model={method:"示例",valid_count:4,clusters:[{id:1,label:labels[0],center:[1.1,.8,.99],count:4},{id:2,label:labels[3],center:null,count:0}],naming_rules:["<b>原样显示</b>"]};
  const data={labels,model,names:["实测轮廓面积","长宽比","长轴方向"],units:["area","ratio","degree"],notes:["说明","说明","轴向"],fields:empty?[]:[
    {key:"A",unit:"px",label:"<img src=x>",frames:[{n:1,rows:[]}]},
    {key:"03_00",unit:"µm",label:"视野",frames:[
      {n:3,minute:0,rows:[["03_00_G01",true,true,labels[0],14,1.1,null],["03_00_G173",false,true,labels[1],18,2.3,179]]},
      {n:4,minute:1,rows:[["03_00_G173",true,false,labels[2],19,1.8,1],["<b>G9</b>",true,true,labels[4],null,null,null]]},
      {n:5,minute:2,rows:[["03_00_G173",true,true,labels[1],21,2.5,0]]}
    ]},
    {key:"S",label:"单帧",unit:"px",frames:[{n:1,rows:[
      ["S_G01",true,true,labels[0],16,1.2,0],["S_G02",true,true,labels[1],20,2.1,179],
      ["S_G03",true,true,labels[4],null,null,null]
    ]}]}
  ]};
  configure?.(data);
  const requests=[],strokes=[],images=[];
  if(layerTest){
    data.names.push("最大Feret径","最小Feret径");
    data.units.push("length","length");
    data.notes.push("最长","最短");
    data.fields[1].frames.forEach((fr,i)=>{
      fr.pic=layerTest===true?"../frames/03_00/0"+(i+3)+"_c0.webp":layerTest;
      fr.rows.forEach(r=>r.push(10,6,[[1,2,11,2,11,8,1,8],[1,5,11,5],[6,2,6,8]]));
    });
  }
  const html=tpl.replace("@@MORPHOMETRY@@",()=>JSON.stringify(data).replaceAll("<","\\u003c"));
  const {window}=new JSDOM(html,{url:"file:///report/正式统计/形态分类.html"+query,runScripts:"outside-only"});
  t.after(()=>window.close());
  const doc=window.document;
  if(layerTest){
    window.Image=class{
      set src(s){this.path=s;this.naturalWidth=20;this.naturalHeight=10;requests.push(this);}
    };
    const ctx={fillRect(){},drawImage(...args){images.push(args);},moveTo(x,y){this.from=[x,y];},lineTo(x,y){this.to=[x,y];},
      beginPath(){},closePath(){},setLineDash(d){this.dashes=d.length;},
      stroke(){strokes.push({from:this.from,to:this.to,dashes:this.dashes,color:this.strokeStyle});}};
    window.HTMLCanvasElement.prototype.getContext=()=>ctx;
  }
  // Execute only the report program and its bundled UI resources. The embedded
  // study is JSON, and the language scripts run after the parser just as in Edge.
  for(const script of doc.querySelectorAll("script:not([src]):not([type])"))window.eval(script.textContent);
  for(const script of doc.querySelectorAll("script[src][defer]")){
    const file=script.getAttribute("src");
    assert.match(file,/^\.\.\/(ui_words|review_words|ui_locale)\.js$/);
    window.eval(fs.readFileSync(path.join(__dirname,"../viewer",path.basename(file)),"utf8"));
  }
  const el=id=>doc.getElementById(id);
  const change=(id,value)=>{const o=el(id);o.value=value;o.dispatchEvent(new window.Event("change"));};
  return {el,doc,window,change,requests,strokes,images};
}
test("classification evidence follows the current frame and never carries over to gaps",t=>{
  const {el}=report(t,"?field=03_00&guv=03_00_G01&frame=3",false,false,data=>{
    data.names.push("圆度","凸实度");data.units.push("ratio","ratio");data.notes.push("圆度","凸实度");
    data.model.assignment_notes={group:"按所在组的中位形态命名。"};
    data.fields[1].frames[0].rows[0].push(.752,.95,null);
    data.fields[1].frames[0].classification=[[1,"group"]];
  });
  assert.equal(el("shape-reason").hidden,false);
  assert.match(el("shape-reason").textContent,/0\.752/);
  assert.match(el("shape-reason").textContent,/中位数/);
  assert.match(el("shape-reason").textContent,/多瓣/);
  el("next").click();
  assert.equal(el("shape-reason").textContent,"");
  assert.equal(el("shape-reason").hidden,true);
});
test("direct links show unselected observations, original frame numbers and independent single-object history",t=>{
  const {el,doc,change}=report(t,"?field=03_00&frame=3&guv=03_00_G173");
  assert.equal(el("field").value,"1");
  assert.equal(el("scope").value,"all");
  assert.equal(el("id").textContent,"03_00_G173");
  assert.match(el("back").href,/field=03_00&frame=3&guv=03_00_G173$/);
  assert.match(el("groupValue").textContent,/1\.7/);
  assert.equal(el("singleCurve").querySelectorAll("circle").length,2);
  assert.equal(el("singleCurve").querySelector('path[stroke="#3464a1"]').getAttribute("d").includes("L"),false);
  doc.querySelector('[data-kind="1"]').click();
  assert.match(el("groupValue").textContent,/2\.3/);
  assert.equal(el("list").children.length,1);
  el("next").click();
  assert.match(el("identity").textContent,/身份待定/);
  assert.match(el("groupValue").textContent,/0 \/ 0/);
  change("scope","in");
  assert.equal(el("back").hidden,true);
  change("frame","2");
  assert.match(el("identity").textContent,/第 5 帧/);
  assert.match(el("back").href,/frame=5/);
});
test("axial angles have no ordinary mean and 0° is an actual measurement",t=>{
  const {el,change,doc}=report(t,"?field=03_00&frame=5&guv=03_00_G173");
  change("metric","2");
  assert.match(el("groupTitle").textContent,/方向有效数/);
  assert.doesNotMatch(el("groupValue").textContent,/均值/);
  assert.match(el("list").textContent,/0/);
  assert.equal(el("singleCurve").querySelector('path[stroke="#3464a1"]'),null);
  assert.equal(el("singleCurve").querySelectorAll("circle").length,2);
  doc.querySelector('[data-k="0"]').click();
  assert.equal(el("metric").value,"0");
  assert.match(el("groupTitle").textContent,/µm²/);
});
test("empty field, cross-frame lookup, filter reset and literal data labels",t=>{
  const {el,change,doc,window}=report(t);
  assert.equal(el("back").hidden,true);
  assert.match(el("groupCurve").textContent,/没有有效读数/);
  assert.equal(doc.querySelector("img"),null);
  assert.equal(el("rules").querySelector("b"),null);
  change("field","1");
  el("search").value="G9";
  el("search").dispatchEvent(new window.Event("input"));
  assert.equal(el("list").children.length,0);
  el("search").value="g173";
  el("find").dispatchEvent(new window.Event("submit",{cancelable:true}));
  assert.equal(el("id").textContent,"03_00_G173");
  el("search").value="";
  el("next").click();
  assert.equal(el("list").querySelector("b"),null);
  assert.match(el("list").textContent,/<b>G9<\/b>/);
  assert.match(el("groupValue").textContent,/1 \/ 2/);
  el("search").value="G01";
  el("find").dispatchEvent(new window.Event("submit",{cancelable:true}));
  assert.equal(el("id").textContent,"03_00_G01");
  assert.equal(el("frame").value,"0");
});
test("empty project returns an intelligible message",t=>{
  const {el}=report(t,"",true);
  assert.match(el("overview").textContent,/没有可用/);
});
test("a static field uses a distribution, includes the upper edge and skips missing values",t=>{
  const {el,change}=report(t,"?field=S");
  assert.match(el("groupTitle").textContent,/分布/);
  assert.match(el("groupValue").textContent,/2 \/ 3/);
  assert.equal(el("groupCurve").querySelectorAll("rect").length,3);
  change("metric","2");
  const bars=el("groupCurve").querySelectorAll("rect");
  assert.equal(bars.length,12);
  assert.match(bars[0].textContent,/1 个/);
  assert.match(bars[11].textContent,/1 个/);
  assert.doesNotMatch(el("groupValue").textContent,/均值/);
  assert.equal(el("singleCurve").querySelector("svg"),null);
});
test("crop loads only local previews, keeps aspect, exposes actual sizes and toggles each overlay",t=>{
  const {el,requests,strokes,images}=report(t,"?field=03_00&guv=03_00_G173",false,true);
  assert.equal(requests[0].path,"../frames/03_00/03_c0.webp");
  requests[0].onload();
  assert.equal(el("crop").hidden,false);
  assert.equal(el("longValue").textContent,"10 µm");
  assert.equal(el("shortValue").textContent,"6 µm");
  assert.equal(images[0][3]/images[0][4],2);
  const plates=strokes.filter(s=>s.color==="#ff81cc"&&s.dashes);
  assert.equal(plates.length,2);
  assert.ok(plates.every(s=>s.from[1]===s.to[1]));
  assert.notEqual(plates[0].from[1],plates[1].from[1]);
  const max=strokes.find(s=>s.color==="#ffcb40");
  assert.equal((max.from[0]+max.to[0])/2,320);
  assert.equal((max.from[1]+max.to[1])/2,320);
  strokes.length=0;el("shortLine").click();
  assert.equal(strokes.some(s=>s.color==="#ff81cc"),false);
  assert.ok(strokes.some(s=>s.color==="#44ffe2"));
  strokes.length=0;el("outline").click();
  assert.equal(strokes.some(s=>s.color==="#44ffe2"),false);
  strokes.length=0;el("longLine").click();
  assert.equal(strokes.length,0);
  assert.equal(requests.length,1);
});
test("late image responses never replace a different frame and missing previews leave data usable",t=>{
  const {el,requests,images}=report(t,"?field=03_00&guv=03_00_G173",false,true);
  el("next").click();
  requests[1].onload();requests[0].onload();
  assert.equal(images.length,1);assert.equal(images[0][0],requests[1]);
  el("next").click();requests[2].onerror();
  assert.equal(el("crop").hidden,true);
  assert.match(el("cropStatus").textContent,/未找到/);
  assert.match(el("measurements").textContent,/最长|最大Feret径/);
});
test("unknown image paths are rejected before assigning image.src",t=>{
  for(const src of ["https://invalid.example/p.webp","../frames/../0_c0.webp","../frames/x/0_c0.webp?redirect=1","../frames/%2E%2E/0_c0.webp"]){
    const {el,requests}=report(t,"?field=03_00",false,src);
    assert.equal(requests.length,0);
    assert.equal(el("crop").hidden,true);
  }
});

// This fixture deliberately includes an ambiguous frame, a missing class,
// off-roster measurements and a change of shape within one continuous ID.
function trajectoryReport(t){
  return report(t,"?field=03_00",false,false,({fields,labels})=>{
    fields[1].label='=A,"视野"';
    fields[1].frames=[1,1,0,1,4,1,2].map((j,i)=>({n:i+11,rows:[
      ["03_00_G01",i!==6,i!==5,labels[j],j===4?null:10+i,1+i/10,null],
      ["03_00_G02",true,true,labels[2],14,1.5,null],
      ["03_00_G03",true,true,labels[i===0?0:3],16,1.8,null]
    ]}));
  });
}
test("whole-track filters use classified same-ID observations within the selected roster",t=>{
  const {el,change,doc}=trajectoryReport(t);
  const population=el("groupValue").textContent;
  assert.equal(el("trackFilter").hidden,false);
  assert.equal(el("trackMin").value,"3");
  assert.equal(el("trackPercent").value,"70");
  assert.equal(el("trackRows").children.length,1);
  assert.deepEqual([...el("trackRows").querySelectorAll("td")].map(td=>td.textContent),
    ["03_00_G01","3 / 4","75%","1","1"]);
  change("trackPercent","75");
  assert.equal(el("trackRows").children.length,1);
  change("trackPercent","76");
  assert.equal(el("trackRows").children.length,0);
  assert.equal(el("trackCSV").disabled,true);
  change("trackPercent","70");
  change("trackMin","5");
  assert.equal(el("trackRows").children.length,0);
  change("trackMin","3");
  assert.equal(el("groupValue").textContent,population);
  change("scope","all");
  assert.equal(el("trackRows").children.length,0);
  change("trackPercent","60");
  assert.match(el("trackRows").textContent,/3 \/ 5/);
  change("trackType","2");
  assert.match(el("trackRows").textContent,/03_00_G02/);
  change("trackType","3");
  assert.match(el("trackRows").textContent,/03_00_G03/);
  assert.match(el("trackRows").textContent,/6 \/ 7/);
  change("trackType","0");
  assert.equal(el("trackRows").children.length,0);
  assert.equal(doc.querySelector('[data-kind="-1"]').getAttribute("aria-pressed"),"true");
  for(const bad of ["","0","1","2.5","8"]){
    change("trackMin",bad);
    assert.equal(el("trackCSV").disabled,true);
    assert.match(el("trackStatus").textContent,/整数/);
  }
  change("field","2");
  assert.equal(el("trackFilter").hidden,true);
  assert.equal(el("trackCSV").disabled,true);
});
test("track selection keeps all same-ID measurements, including changes of class",t=>{
  const {el,change}=trajectoryReport(t);
  change("frame","6");
  el("trackRows").querySelector("button").click();
  assert.equal(el("id").textContent,"03_00_G01");
  assert.equal(el("scope").value,"in");
  assert.match(el("identity").textContent,/第 11 帧.*杆状型/);
  // The unclassified observation has a valid aspect ratio. Keep this
  // measurement on the curve while excluding it from the class ratio.
  assert.equal(el("singleCurve").querySelectorAll("circle").length,6);
  change("frame","2");
  assert.match(el("identity").textContent,/近圆型/);
  change("frame","6");
  assert.match(el("identity").textContent,/异形型.*未入选/);
  assert.match(el("trackRows").textContent,/3 \/ 4/);
});
test("two-frame time series require both frames, and identity ambiguity cannot satisfy that minimum",t=>{
  const {el,change}=report(t,"?field=03_00",false,false,({fields})=>{fields[1].frames.pop();});
  assert.equal(el("trackMin").value,"2");
  change("scope","all");
  change("trackPercent","50");
  assert.equal(el("trackRows").children.length,0);
  assert.equal(el("trackCSV").disabled,true);
});
test("offline track CSV quotes labels, exports denominators and leaves original data unchanged",async t=>{
  const {el,window}=trajectoryReport(t);
  const original=el("morph-data").textContent;
  let blob,name;
  window.URL.createObjectURL=b=>{blob=b;return "blob:local";};
  window.URL.revokeObjectURL=()=>{};
  window.HTMLAnchorElement.prototype.click=function(){name=this.download;};
  el("trackCSV").click();
  assert.match(name,/03_00_杆状型\.csv$/);
  const csv=await new Promise((resolve,reject)=>{
    const read=new window.FileReader();
    read.onload=()=>resolve(read.result);read.onerror=reject;read.readAsText(blob);
  });
  const rows=csv.split("\r\n");
  assert.equal(rows.length,2);
  assert.match(rows[0],/身份明确且已分类帧数/);
  assert.match(rows[1],/^"03_00","'=A,""视野""","仅入选","03_00_G01","杆状型","70","3","3","4","75","1","1","1","25","3","75","0","0","0","0"$/);
  assert.equal(el("morph-data").textContent,original);
});

test("changing report language preserves selected ID, measurements, shape filters and the CSV source",async t=>{
  const {doc,el}=report(t,"?field=03_00&guv=03_00_G01&frame=3");
  const values=()=>Array.from(doc.querySelectorAll("select,input"),x=>[x.id,x.value,x.checked]);
  const initial=values(),source=el("morph-data").textContent;
  const original=doc.querySelector("h1").textContent;
  el("ui-language").click();await new Promise(resolve=>setTimeout(resolve,10));
  assert.equal(doc.documentElement.lang,"en");
  assert.equal(doc.querySelector("h1").textContent,"Shape and size");
  assert.deepEqual(values(),initial);
  assert.equal(el("morph-data").textContent,source);
  el("next").click();await new Promise(resolve=>setTimeout(resolve,10));
  const later=el("frame").value;
  el("ui-language").click();
  assert.equal(doc.querySelector("h1").textContent,original);
  assert.equal(el("frame").value,later);
  assert.equal(el("morph-data").textContent,source);
});
