"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM, VirtualConsole } = require("jsdom");
const viewer = path.join(__dirname, "..", "viewer");

function fixture(t) {
  const errors = [];
  const console = new VirtualConsole();
  console.on("jsdomError", err => errors.push(err.message));
  const d = new JSDOM(fs.readFileSync(path.join(viewer, "使用说明.html"), "utf8"), {
    runScripts: "dangerously", virtualConsole: console,
    beforeParse(window) { window.scrollTo = () => {}; }
  });
  t.after(() => {d.window.close(); assert.deepEqual(errors, []);});
  return d.window;
}

test("Guide is self-contained and every chapter is reachable", t => {
  const {document} = fixture(t);
  assert.equal(document.querySelectorAll("script[src],img[src],iframe,link[href]").length, 0);
  const sections = document.querySelectorAll("main section");
  assert.ok(sections.length >= 16);
  assert.equal(sections.length, document.querySelectorAll("nav a").length);
  for (const link of document.querySelectorAll('a[href^="#"]')) {
    assert.ok(document.getElementById(link.hash.slice(1)), link.hash);
  }
  for (const a of document.querySelectorAll("a[download]")) {
    assert.deepEqual(Buffer.from(a.href.split(",")[1],"base64"), fs.readFileSync(path.join(viewer, a.download)));
  }
  assert.equal(document.querySelectorAll("a[download]").length, 2);
});

test("Offline search handles keywords, empty results, clearing and navigation", t => {
  const w=fixture(t);
  const doc=w.document;
  const q=doc.querySelector("#query");
  function search(s) {q.value=s; q.dispatchEvent(new w.Event("input"));}
  search("自定义简表");
  assert.ok(!doc.querySelector("#sheets").hidden);
  search("膜区");
  assert.ok(!doc.querySelector("#signal").hidden);
  assert.ok(doc.querySelector("#signal mark"));
  assert.ok(doc.querySelector("#install").hidden);
  search("GFP 10");
  assert.ok(!doc.querySelector("#example").hidden);
  search("<invalid>& 未命中");
  assert.equal(doc.querySelector("#empty").hidden, false);
  doc.querySelector("#reset").click();
  assert.equal(doc.querySelectorAll("main section[hidden],mark").length, 0);
  search("csv");
  doc.querySelector(".ai").click();
  assert.ok(!doc.querySelector("#assistant").hidden);
  assert.equal(q.value, "");
});

test("AI prompt contains only static instructions and supports a clipboard fallback", async t => {
  const w=fixture(t);
  const doc=w.document;
  const copy=doc.querySelector("#copy");
  let saved="";
  const prompt=doc.querySelector("#prompt").textContent.trim();
  w.navigator.clipboard={writeText: async x=> {saved=x;}};
  copy.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(saved, prompt);
  assert.ok(saved.includes("未经我明确要求"));
  assert.ok(!saved.includes("file:"));
  w.navigator.clipboard=undefined;
  doc.execCommand=()=>false;
  copy.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(w.getSelection().toString().trim(), prompt);
  assert.match(doc.querySelector("#copied").textContent,/Ctrl\+C/);
});

test("offline practice explains the cohort, computes results and resets without project data",t=>{
  const w=fixture(t),d=w.document,ui=k=>d.getElementById("lesson-"+k);
  const next=()=>ui("next").click();
  const change=(k,v,type="change")=>{
    ui(k).value=v;
    ui(k).dispatchEvent(new w.Event(type,{bubbles:true}));
  };
  ui("load").click();next();
  assert.equal(ui("next").disabled,true);
  change("low",10,"input");
  assert.match(ui("count").textContent,/2 颗入选/);
  next();
  const frames=ui("frames").querySelectorAll("button");
  frames[1].click();
  change("scope","since");
  assert.match(frames[2].textContent,/3 颗入选/);
  assert.equal(ui("next").disabled,true);
  change("scope","anchor");
  assert.match(frames[0].textContent,/不统计/);
  assert.match(frames[2].textContent,/2 颗入选/);
  next();frames[2].click();
  ui("cells").querySelector("g").dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter"}));
  change("zone","whole");change("net","net");
  assert.match(ui("value").textContent,/1053\.67 − 100 = 953\.67/);
  next();next();
  assert.equal(ui("rows").rows.length,2);
  assert.equal(ui("rows").rows[1].cells[4].textContent,"766.835");
  let csv;
  w.HTMLAnchorElement.prototype.click=function(){csv=decodeURIComponent(this.href.split(",")[1]);};
  ui("save").click();
  assert.match(csv,/3,2,953\.67,580\.00,766\.835/);
  ui("reset").click();
  assert.equal(ui("rows").rows.length,0);
  assert.equal(ui("result").hidden,true);
});

test("guide conversion never assumes a scale when calibration is absent",t=>{
  const w=fixture(t),el=id=>w.document.getElementById(id);
  el("scale-example").click();
  assert.match(el("scale-answer").textContent,/0\.4 µm\/px.*20 µm/);
  for(const v of ["","0","-1"]){
    el("scale-pixels").value=v;
    el("scale-pixels").dispatchEvent(new w.Event("input"));
    assert.match(el("scale-answer").textContent,/50 px/);
    assert.doesNotMatch(el("scale-answer").textContent,/µm|Infinity|NaN/);
  }
});

test("topic guide keeps one visible answer, ranks exact topics and understands common aliases",async t=>{
  const w=fixture(t),d=w.document,query=d.getElementById("query");
  assert.equal(d.querySelectorAll("main section.here").length,1);
  assert.equal(d.querySelector("main section.here").id,"workflow");
  assert.equal(d.querySelectorAll(".journey li").length,5);
  // The old contact overlay was retired. "Touching" now describes only the
  // single-object screen. Its two spellings must open the same explanation.
  assert.doesNotMatch(d.getElementById("outline").textContent,/紫框|疑似黏连/);
  assert.match(d.getElementById("tune").textContent,/清晰单球筛选.*黏连/);
  assert.match(d.getElementById("review").textContent,/画新球/);
  for(const [keyword,id] of [["标定","scale"],["scale bar","scale"],["曝光","acquisition"],["粘连","tune"],["黏连","tune"],["画新球","review"],["移除整球","review"]]){
    query.value=keyword;
    query.dispatchEvent(new w.Event("input"));
    assert.equal(d.querySelector("#matches a").hash,"#"+id);
  }
  w.location.hash="#scale";
  w.dispatchEvent(new w.HashChangeEvent("hashchange"));
  assert.equal(d.querySelector("main section.here").id,"scale");
  assert.match(d.getElementById("scale").textContent,/自动标定.*0\.620944/);
  assert.equal(query.value,"");
  assert.equal(d.querySelectorAll("main section.here").length,1);
  assert.equal(d.querySelectorAll("#signal .zones figure").length,4);
  assert.equal(d.querySelectorAll("section h2").length,d.querySelectorAll("nav a").length);
  assert.doesNotMatch(d.querySelector("main").textContent,/\*\*|### /);
});
