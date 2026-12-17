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
