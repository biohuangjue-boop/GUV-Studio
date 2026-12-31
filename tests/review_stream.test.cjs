"use strict";
// Run via node --test tests/review_stream.test.cjs. Use real byte boundaries,
// including breaks inside a UTF-8 codepoint or JSON escape.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(process.env.GUV_REVIEW_SOURCE || path.join(__dirname,"..","viewer"),"study_stream.js"));
const modulePromise = import("data:text/javascript;base64," + source.toString("base64"));

function response(text, chunk, extra=0) {
  const bytes = Buffer.from(text);
  let at = 0;
  return new Response(new ReadableStream({
    pull(controller) {
      if (at >= bytes.length) return controller.close();
      controller.enqueue(bytes.subarray(at, at + chunk));
      at += chunk;
    }
  }), {headers: {"Content-Length": String(bytes.length + extra)}});
}

test("streamed study matches JSON.parse for every chunk boundary and preserves all observations",async()=>{
  const {readStudy} = await modulePromise;
  const frame = {objects:[null,["球🌱",12.345,9e-7,-0,true,null,[[3,4],[0,6]],{id:"{\\\"}\n\t[]"}]],sourceFrame:1};
  const body = {study:"中文",fields:[{key:"1",frames:[frame,frame],cohort:[]},{key:"2",frames:[]}],metadata:{},x:false};
  for (const text of [JSON.stringify(body),JSON.stringify(body,null,2),
      ' { "__proto__": {"x":1}, "a":0,"a":3,"v":-0,"test":"\\u00aa\\n", "fields": [] } ']) {
    const expected = JSON.parse(text);
    for (const size of [1,2,3,7,39,1024]) {
      let progress = 0;
      const study = await readStudy(response(text,size), bytes=>{
        assert.ok(bytes>progress);
        progress = bytes;
      });
      assert.equal(progress,Buffer.byteLength(text));
      assert.deepStrictEqual(study,expected);
    }
  }
});

test("a partial transport, malformed frame or invalid envelope must never yield a partial project",async()=>{
  const {readStudy} = await modulePromise;
  const noop = ()=>{};
  await assert.rejects(readStudy(response('{"fields":[]}',3,1),noop), /Incomplete/);
  for(const bad of ['','null','[]','1','{','{}{}','{"x":1,}', '{"a":01}', '{"a" "b"}','{"a":}',
      '{"a":[,1]}','{"a":[0 1]}','{"a":[1,]}','{"a":["x"]}garbage','{"fields":[{"frames":[{"n":1,}]}]}',
      '{"fields":[{"frames":[{"n":false},','{"fields":[{"frames":[true,{"i":2}3]}]}','{"a":[}']){
    await assert.rejects(readStudy(response(bad,2),noop),SyntaxError,bad);
  }
});

test("large multi-field structure can be consumed with bounded read chunks",async()=>{
  const {readStudy} = await modulePromise;
  const s = JSON.stringify({fields:Array.from({length:3},(_,key)=>({key,frames:Array.from({length:185},(_,i)=>({
    i,objects:[[key,123,i,"[]\\".repeat(800)]]
  }))}))});
  assert.deepStrictEqual(await readStudy(response(s,1379),()=>{}),JSON.parse(s));
});

test("offline pieces reconstruct the same JSON across gzip, UTF-8 and frame boundaries", async () => {
  const {gzipSync} = require("node:zlib");
  const {readStudy,packedStudy}=await modulePromise;
  const data={study:"实测↗",fields:[{frames:Array.from({length:88},(_,i)=>({objects:[i, i*1.11,null,"环边"]}))}]};
  const plain=Buffer.from(JSON.stringify(data)),zip=gzipSync(plain);
  const parts=[];
  for(let n=0;n<zip.length;n+=31)parts.push(zip.subarray(n,n+31).toString("base64"));
  let count=0;
  const from=(list,size=plain.length)=>readStudy(packedStudy(size,list.length,i=>list[i]),n=>count=n);
  assert.deepEqual(await from(parts),data);
  assert.equal(count,plain.length);
  await assert.rejects(from(parts.slice(0,-1)));
  await assert.rejects(from(parts,plain.length+1));
  await assert.rejects(from([parts[0],undefined]));
  await assert.rejects(from([parts[1],...parts.slice(1)]));
});
