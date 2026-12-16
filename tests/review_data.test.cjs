"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const display = {};
const src = fs.readFileSync(path.join(__dirname,"..","viewer","review_data.js"),"utf8");
vm.runInNewContext(src, {window:display});
const {trackIndex,suggestions} = display.GUVReviewData;
const byId = row => row[0];

test("nearest real observation matches an exhaustive scan with gaps, ties and irregular sources", () => {
  for (const positions of [[1,2,3,4,5,6,7,8],[1,3,4,5,10,12,15,41],[1,9,5,4,4,11,12,7]]) {
    for (let mask = 0; mask < 256; mask++) {
      const frames = positions.map((sourceFrame,t) => ({sourceFrame, objects:(mask >> t) & 1 ? [["a",t]] : []}));
      const active = trackIndex(frames,byId);
      for (let t = 0; t < frames.length; t++) {
        let best = -1, delta = Infinity;
        for (let k = 0; k < frames.length; k++) {
          const d = Math.abs(positions[t]-positions[k]);
          if (k!==t && frames[k].objects.length && d<delta) { best=k; delta=d; }
        }
        assert.equal(active.nearest("a",t),best);
        assert.equal(active.nearest("missing",t),-1);
        if (mask) assert.equal(active.get("a")[t],frames[t].objects[0] || null);
        else assert.equal(active.get("a"),undefined);
      }
    }
  }
});

test("relink and undo preserve the corresponding original rows without filling missing frames", () => {
  const frames = [[["a",1]],[],[["c",3]],[["d",4]]].map(objects=>({objects}));
  const original = trackIndex(frames,byId,1);
  const first = original.get("a");
  const newIDs = trackIndex(frames,o=>o[0]==="c" ? "a" : o[0]);
  assert.deepEqual(Array.from(newIDs.keys()),["a","d"]);
  assert.equal(newIDs.get("a")[1],null);
  assert.equal(newIDs.get("a")[2],frames[2].objects[0]);
  assert.equal(frames[2].lookup.get("a")[0],"c");
  assert.equal(original.get("c")[2],frames[2].objects[0]);
  assert.notEqual(original.get("a"),first);
  original.activate();
  assert.equal(frames[2].lookup.has("a"),false);
  assert.equal(frames[2].lookup.get("c"),frames[2].objects[0]);
  assert.equal(original.get("a")[2],null);
  newIDs.activate();
  assert.equal(frames[2].lookup.has("a"),true);
});

test("5000 frames and 20000 short tracks only build the selected series", t => {
  let n=0;
  const frames = Array.from({length:5000},(_,i)=>({sourceFrame:i+1,objects:
    Array.from({length:4},()=>["01_00_G"+String(++n).padStart(2,"0")])}));
  const start=performance.now();
  const series = trackIndex(frames,byId);
  const time=performance.now()-start;
  assert.equal(Array.from(series.keys()).length,n);
  const id="01_00_G20000";
  assert.equal(series.get(id).filter(Boolean).length,1);
  assert.equal(series.nearest(id,0),4999);
  const field={key:"01_00",series};
  const index=new Map(Array.from(series.keys(),k=>[k,field]));
  assert.equal(suggestions(index,field,"").length,100);
  assert.equal(suggestions(index,field,"G20000")[0],id);
  assert.equal(suggestions(index,field,"01_00_g20000")[0],id);
  t.diagnostic(JSON.stringify({frames:5000,tracks:n,buildMs:time}));
});
