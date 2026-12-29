"use strict";
// In-memory review sheets. Only the generated rows below enter the viewer.
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const {JSDOM}=require("jsdom");
const src=name=>fs.readFileSync(path.join(__dirname,"..","viewer",name),"utf8");
const core="固定核心平均荧光（原始）",whole="全轮廓内平均荧光（原始）",net="全轮廓内平均荧光（扣背景）";
const difference="膜区减内部平均荧光差（原始）";

function fixture(t,version=3){
  const object=(id,value,n)=>{
    const o=[id,40,40,4];
    o[13]={0:[20,20,5,15,1,0,49,"实测"]};
    o[19]=n;o[20]=o[23]=20;
    const regions=[110,105,50,0,"实测",35,30,80,0,"实测"];
    if(version===3)regions.push(...(value==null?[null,null,n,1,"达到编码上限"]:[value,value-5,n,0,"实测"]));
    o[25]={0:regions};
    return o;
  };
  const objects=[object("A_G1",0,200),object("A_G2",80,400),object("A_G3",null,300)];
  const field={key:"A",label:"synthetic",native:100,width:100,height:100,cohortMode:"all_frames",pixelScale:1,
    spatialUnit:"px",signalUnit:"ADU",primary:0,locator:0,channels:[{id:0,name:"GFP"}],
    regionFluorescence:{version,inwardPx:1,outwardPx:2,gapPx:3},
    frames:[{sourceFrame:1,objects,images:[]},{sourceFrame:2,objects:[],images:[]}]};
  const study={study:"synthetic",preview:100,fields:[field]};
  const {window:w}=new JSDOM(src("筛选后导出.html"),{runScripts:"outside-only",url:"https://example.invalid/"});
  t.after(()=>w.close());
  w.GUV_STUDY=study;
  let blob;
  w.Blob=Blob;w.URL.createObjectURL=b=>{blob=b;return "blob:csv"};
  w.HTMLAnchorElement.prototype.click=()=>{};
  for(const script of w.document.scripts){
    const file=script.getAttribute("src");
    if(file!=="data/study.js")w.eval(src(file));
  }
  w.eval(src("metric_export.js"));
  const saved={includedIds:{},excludedIds:{}};
  w.GUVManual={saved,current:saved};
  const def={cohort:{mode:"all"},ranges:{}};
  const flow={def,read:()=>null,liveFilters:()=>null,previewSettings:()=>def,same:Object.is,
    selection:()=>({keep:new Set(objects),sizes:[{},{}],reason:()=>""})};
  const model=w.GUVSelectionModel(study,flow);
  async function rows(){
    // All test values are comma-free and the application quotes each cell.
    const [header,...lines]=(await blob.text()).trim().split("\r\n").map(l=>l.slice(1,-1).split('","'));
    assert.equal(new Set(header).size,header.length);
    return lines.map(line=>{
      assert.equal(line.length,header.length);
      return Object.fromEntries(header.map((name,i)=>[name,line[i]]));
    });
  }
  return {w,model,field,rows};
}

test("post-filter uses only final fitted sizes and keeps the detector columns for audit",async t=>{
  const {w,field,rows}=fixture(t),$=id=>w.document.getElementById(id);
  field.circleSize=true;
  const [a,b,c]=field.frames[0].objects;
  for(const o of [a,b,c]){o[4]=28;o[11]=Math.PI*28**2/4;o[14]="原图拟合";}
  a[23]=4;b[23]=28;b[14]="仅估计";c[11]=null;
  $("low").value="28";$("high").value="28";
  $("low").dispatchEvent(new w.Event("input"));
  assert.match($("counts").textContent,/选中且有定位 1 颗.*因缺少筛选直径而排除 2/);
  $("values").click();
  const csv=await rows();assert.equal(csv.length,1);
  assert.equal(csv[0]["实测等效直径"],"28");
  assert.equal(csv[0]["实测轮廓等效直径"],"20");
  assert.equal(csv[0]["检测直径"],"4");
  assert.equal(csv[0]["筛选直径口径"],"实测等效直径（拟合圆）");
});

test("single, selection, and post-filter downloads share the same four signal labels",async t=>{
  const {model,w,field,rows}=fixture(t);
  for(const download of [()=>model.download(),()=>model.downloadSingle(field,"A_G1"),()=>w.document.getElementById("values").click()]){
    download();
    const [first]=await rows();
    assert.deepEqual([core,whole,net,"固定核心像素数","全轮廓内像素数","背景P20",difference,"内部间隔(px)"].map(k=>first[k]),
      ["20","0","-5","49","200","5","75","3"]);
    assert.equal(first["膜区平均荧光（原始）"],"110");
    assert.equal(first["内部平均荧光（原始）"],"35");
  }
  model.downloadSingle(field,"A_G1");
  const [,missing]=await rows();
  assert.equal(missing[whole],"");
  assert.equal(missing["全轮廓内像素数"],"");
});

test("group and custom exports weight each valid observation equally, keep true zero and exclude saturation",async t=>{
  const {model,w,rows}=fixture(t);
  model.downloadGroup();
  const [first,missing]=await rows();
  assert.equal(first[whole+"均值"],"40");
  assert.equal(first[net+"均值"],"35");
  assert.equal(first[whole+"有效数"],"2");
  assert.equal(first[core+"有效数"],"3");
  assert.equal(missing[whole+"均值"],"");
  assert.equal(missing[whole+"有效数"],"0");
  const custom=(mode,columns)=>w.GUVMetricExport.plan(model.sheetForExport(false),{mode,columns,valid:true});
  const frames=custom("frame",["whole","wholeNet"]);
  const [frame]=frames.entries();
  assert.equal(frame[frames.headers.indexOf(whole+"均值 (ADU)")],40);
  assert.equal(frame[frames.headers.indexOf(net+"有效数")],2);
  const detail=custom("object",["whole","wholeNet","wholePixels","wholeStatus","background"]);
  const [real,,sat]=detail.entries();
  assert.equal(real[detail.headers.indexOf(net+" (ADU)")],-5);
  assert.equal(real[detail.headers.indexOf("全轮廓内像素数")],200);
  assert.equal(sat[detail.headers.indexOf(whole+" (ADU)")],null);
  assert.equal(sat[detail.headers.indexOf("全轮廓内定量状态")],"达到编码上限");
  assert.match(detail.hints[detail.headers.indexOf(net+" (ADU)")],/P20/);
});

test("pure brightfield exports use gray levels without changing pixel values or positional columns",async t=>{
  const {model,w,field,rows}=fixture(t);
  field.brightfield=field.primary=0;
  field.signalUnit="明场灰度（ADU）";field.channels[0].name="明场";
  for(const download of [()=>model.download(),()=>model.downloadSingle(field,"A_G1"),()=>w.document.getElementById("values").click()]){
    download();
    const [first]=await rows();
    assert.equal(first["固定核心平均灰度（原始）"],"20");
    assert.equal(first["全轮廓内平均灰度（原始）"],"0");
    assert.equal(first["膜区减内部平均灰度差（原始）"],"75");
    assert.equal(first[core],undefined);
  }
  model.downloadGroup();
  assert.equal((await rows())[0]["全轮廓内平均灰度（原始）均值"],"40");
  const spec={mode:"object",columns:["raw","whole","difference"],valid:true};
  const sheet=model.sheetForExport(false);
  const set=w.GUVMetricExport.plan(sheet,spec);
  assert.match(set.headers.join(" "),/固定核心平均灰度/);
  assert.doesNotMatch(set.headers.concat(set.hints).join(" "),/荧光/);
  const other={...field,key:"B",brightfield:1,signalUnit:"ADU",channels:[{id:0,name:"GFP"}]};
  const mixed={...sheet,fields:[field,other]};
  const both=w.GUVMetricExport.plan(mixed,spec);
  assert.ok(both.headers.includes("强度单位"));
  assert.ok(both.headers.includes("固定核心平均信号强度（原始）"));
  const fluor=w.GUVMetricExport.plan(mixed,{...spec,channel:JSON.stringify([0,"GFP"])});
  assert.ok(fluor.headers.includes(core+" (ADU)"));
});

test("the custom spreadsheet menu previews and exports both raw and corrected whole-contour values",async t=>{
  const {model,w,rows}=fixture(t);
  const root=w.document.createElement("div");
  w.document.body.append(root);
  w.GUVMetricExport.mount(root,model.sheetForExport(false),{study:"synthetic",close(){}});
  root.querySelector('[data-metric="signal"]').click();
  const el=id=>root.querySelector("#mx-"+id);
  assert.ok(el("m-whole").checked&&el("m-wholeNet").checked);
  assert.match(el("m-whole").parentElement.title,/不含外侧膜带/);
  const th=Array.from(el("table").rows[0].cells).find(h=>h.textContent===net+"均值 (ADU)");
  assert.match(th.title,/P20/);
  assert.match(th.title,/等权/);
  el("save").click();
  const [row]=await rows();
  assert.equal(row[whole+"均值 (ADU)"],"40");
  assert.equal(row[net+"均值 (ADU)"],"35");
});

test("legacy region rows never reuse pixels, shift subsequent cells, or invent a whole-contour mean",async t=>{
  const {model,rows,w,field}=fixture(t,2);
  model.download();
  const [row]=await rows();
  assert.equal(row[whole],"");
  assert.equal(row["全轮廓内定量状态"],"未保存全轮廓读数");
  assert.equal(row[difference],"75");
  assert.equal(row["膜区内宽(px)"],"1");
  assert.equal(field.frames[0].objects[0][25][0].length,10);
  const old=w.GUVMetricExport.plan(model.sheetForExport(false),{mode:"frame",columns:["raw","whole"]});
  assert.deepEqual(Array.from(old.metrics,m=>m.key),["raw"]);
});

test("individual exports use actual interior separation, group sheets give the range",async t=>{
  const {model,rows,w,field}=fixture(t);
  field.regionFluorescence.adaptive=true;
  field.frames[0].regionGaps={A_G1:1.5};
  for(const download of [()=>model.downloadSingle(field,"A_G1"),()=>model.download(),()=>w.document.getElementById("values").click()]){
    download();
    const [first]=await rows();
    assert.equal(first["内部间隔(px)"],"1.5");
  }
  model.downloadGroup();
  const [group]=await rows();
  assert.equal(group["基础内部间隔(px)"],"3");
  assert.equal(group["最小实际间隔(px)"],"1.5");
  assert.equal(group["缩短间隔球数"],"1");
});

test("review and post-filter summaries reject clipped or inconsistent signals but preserve source",async t=>{
  const {model,rows,w,field}=fixture(t);
  const [first,second]=field.frames[0].objects;
  first[13][0]=[754.35,100,110,644.35,null,1,100,"达到编码上限"];
  first[25][0][3]=1; // A legacy record retained a mean despite reaching the ceiling.
  second[13][0][6]=0;
  model.downloadGroup();
  const [group]=await rows();
  assert.equal(group[core+"有效数"],"1");
  assert.equal(group[core+"均值"],"20");
  assert.equal(group["膜区平均荧光（原始）有效数"],"2");
  assert.equal(group[difference+"有效数"],"2");
  w.document.getElementById("summary").click();
  const [summary]=await rows();
  assert.equal(summary["主通道固定核心有效数"],"1");
  model.download();
  const [detail]=await rows();
  assert.equal(detail[core],"");
  assert.equal(detail["固定核心定量状态"],"达到编码上限");
  assert.equal(detail["膜区平均荧光（原始）"],"");
  assert.equal(detail[difference],"");
  assert.equal(first[13][0][0],754.35);
  assert.equal(first[25][0][0],110);
});

test("two-frame neighbour changes stay inspectable and are never counted or downloaded as 100% overlap",t=>{
  const {window:w}=new JSDOM(src("index.html"),{runScripts:"outside-only",url:"https://example.invalid/?events=1&eventOverlap=100&field=A"});
  t.after(()=>w.close());
  const el=id=>w.document.getElementById("event-"+id);
  const drafts=[];
  w.GUVDrafts={event:null,setEvent:v=>drafts.push(v)};
  for(const name of ["size_events.js","event_review.js"])w.eval(src(name));
  const field={key:"A",label:"synthetic",pixelScale:1,spatialUnit:"px",frames:[{sourceFrame:1},{sourceFrame:2}]};
  const tracks=[0,11].map((x,i)=>({id:"A_G"+i,rows:[10,12].map((d,j)=>[j,{d,area:d*d,nativeX:x,nativeY:0}])}));
  const view={tracks},written=[];
  const model={fields:[field],view:()=>view,csvFile:()=>({write:r=>written.push(r),save(){}})};
  const state={field,id:"A_G0"};
  const api=w.GUVEventReview({simpleAnalysis:{}},model,state,{jump(){},changed(){},paint(){}});
  api.update(false);
  assert.equal(drafts[0].overlap,100);
  assert.equal(w.location.search,"?field=A");
  assert.match(el("summary").textContent,/变大 2 · 变小 0 · 协同候选 0 · 邻近变化待核 1/);
  el("filter").value="pairs";el("filter").onchange();
  assert.equal(el("choice").disabled,true);
  el("filter").value="pending";el("filter").onchange();
  assert.equal(el("choice").options.length,2);
  el("choice").value="0";el("choice").onchange();
  api.update(false);
  assert.match(el("contact").textContent,/重合无法判定/);
  el("download").click();
  const header=written[0];
  const pair=written.find(r=>r[2]==="邻近变大（待核）");
  assert.equal(pair[header.indexOf("同步变化重合(%)")],null);
  el("enabled").click();
  assert.equal(drafts.at(-1),undefined);
});

test("track export matches the selected resolved roster and uses separate valid-frame counts",t=>{
  const {model,w,field}=fixture(t);
  const sheet=model.sheetForExport(false);
  const make=(id,d,intensity,provisional=false)=>({
    id,d,area:d===null?null:d*d,signals:{0:{mean:intensity}},provisional
  });
  const frames=[
    [make("A_G1",10,0),make("A_G2",100,500,true)],
    [make("A_G1",12,null),make("A_G3",14,7)],
    [make("A_G1",null,20),make("A_G2",200,800,true)]
  ];
  const selectedFrames=()=>frames.map((objects,i)=>({frame:{objects,n:i+1}}));
  const spec={fields:[field],selectedFrames,groupValues:sheet.groupValues};
  const view=w.GUVMetricExport.plan(spec,{mode:"track",columns:["diameter","area","raw"],sd:true,valid:true});
  const list=[...view.entries()];
  assert.equal(view.count(),2);
  assert.equal(list.length,2);
  const read=(row,name)=>row[view.headers.indexOf(name)];
  assert.equal(read(list[0],"尺寸有效数"),2);
  assert.equal(read(list[0],"等效直径均值 (px)"),11);
  assert.equal(read(list[0],"等效直径样本标准差 (px)"),Math.SQRT2);
  assert.equal(read(list[0],core+"均值 (ADU)"),10);
  assert.equal(read(list[0],core+"有效数"),2);
  assert.equal(read(list[1],core+"样本标准差 (ADU)"),null);
  const group=w.GUVMetricExport.plan(spec,{mode:"frame",columns:["diameter"],valid:true});
  assert.equal([...group.entries()][0][group.headers.indexOf("等效直径均值 (px)")],55);
});

test("single-GUV report keeps selected metric, valid-frame filtering and CSV in sync across pages", async t=>{
  const source=fs.readFileSync(path.join(__dirname,"..","guvstudio","reporting","track_page.py"),"utf8");
  const html=source.split('TEMPLATE = r"""')[1].split('"""')[0];
  const spec={sizes:["实测等效直径","实测截面积"],light:[core,"固定核心平均荧光（扣背景）"],
    sizeFile:"按编号轨迹.csv",lightFile:"单球通道统计.csv",conditions:{gain:"增益"}};
  const records=Array.from({length:64},(_,i)=>[
    "a_G"+(i+1),1,2,2,
    i===0?[[0,null,null],[0,null,null]]:i===1?[[1,1,null],[1,2,null]]:[[2,i,0],[2,i*2,0]],
    [[[2,0,0],[2,-2,0]],[[1,35,null],[0,null,null]]]
  ]);
  const fields=[{key:"a",name:"synthetic",source:"=test",unit:"µm",signalUnit:"ADU",primary:0,frames:2,
    uncertain:2,rows:records,channels:[[1,"GFP",false],[3,"Cy5",false]],
    acquisition:[{changes:["gain"],exposures:2},{changes:[],exposures:0}]}];
  const payload=JSON.stringify(spec)+",fields="+JSON.stringify(fields);
  const {window:w}=new JSDOM(html.replace("__TRACK_PAYLOAD__",payload),
    {runScripts:"outside-only",url:"https://example.invalid/results/page.html?field=a&guv=a_G64"});
  t.after(()=>w.close());
  let blob;
  w.Blob=Blob;w.URL.createObjectURL=b=>{blob=b;return "blob:csv"};
  w.HTMLAnchorElement.prototype.click=()=>{};
  w.eval(w.document.scripts[0].textContent);
  const $=id=>w.document.getElementById(id);
  assert.equal($("name").textContent,"a_G64");
  assert.match($("valid").textContent,/62$/);
  assert.match($("condition-text").textContent,/增益/);
  assert.equal($("prev").disabled,false);
  $("eligible").click();
  assert.equal($("min").value,"2");
  $("brief").click();
  const lines=(await blob.text()).trim().split("\r\n");
  assert.equal(lines.length,63);
  assert.match(lines[0],/实测等效直径样本标准差/);
  assert.match(lines[1],/"'=test"/);
  assert(lines.every(row=>!row.includes('"a_G1"')&&!row.includes('"a_G2"')));
  assert.match(lines.at(-1),/"a_G64"/);
  $("metric").value=3;$("metric").onchange();
  assert.match($("readout").textContent,/-2 ± 0/);
  assert.match($("review").href,/reading=net/);
  $("channel").value=3;$("channel").onchange();
  assert.match($("condition-text").textContent,/没有逐帧曝光/);
  assert.equal($("brief").disabled,true);
  assert.equal($("detail").hidden,true);
  $("eligible").click();
  assert.equal($("min").value,"0");
  assert.match($("missing").textContent,/64$/);
  assert.equal($("eligible").disabled,true);
  assert.equal($("readout").textContent,"—");
  $("reset").click();
  $("search").value="G64";$("search").oninput();$("brief").click();
  assert.equal((await blob.text()).trim().split("\r\n").length,2);
  $("lang").click();
  assert.equal($("name").textContent,"a_G64");
  assert.match($("condition-text").textContent,/gain/);
  assert.equal($("valid").textContent,"SD available in field · 62");
});
