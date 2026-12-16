"use strict";
window.GUVReviewMarks=(()=>{
  const study=window.GUV_STUDY?.study;
  const online=location.protocol==="http:"&&location.hostname==="127.0.0.1";
  const stores=new Map();
  const key=name=>name==="notes"?"guv-review:"+study+":v1":"guv-bookmarks:"+study+":v1";
  const index=rows=>new Map(rows.map(row=>[row.id,row]));
  const equal=(left,right)=>Object.keys(left).length===Object.keys(right).length&&Object.keys(left).every(k=>left[k]===right[k]);
  function local(name){try{const rows=JSON.parse(localStorage.getItem(key(name))||"[]");return Array.isArray(rows)?rows:[];}catch{return [];}}
  const shared=location.protocol==="file:"&&window.GUV_SHARED_REVIEW?.study===study&&
    window.GUV_SHARED_REVIEW.schema===1?window.GUV_SHARED_REVIEW:null;
  function removedIds(name){
    try { const ids=JSON.parse(localStorage.getItem(key(name)+":removed")||"[]");return new Set(Array.isArray(ids)?ids:[]); }
    catch { return new Set(); }
  }
  async function api(change){
    const response=await fetch("review-api/marks",change?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(change)}:{cache:"no-store"});
    if(!response.ok)throw new Error("无法同步本机复核记录，可导出 JSON 保留。");
    const data=await response.json();if(data.study!==study)throw new Error("复核记录项目不符");return data;
  }
  function open(name,initial=[],onChange=()=>{},onError=()=>{}){
    if(!["notes","bookmarks"].includes(name))throw Error("未知标记类型");
    if(stores.has(name)){
      const active=stores.get(name);active.listen(onChange,onError);return active;
    }
    const valid=Array.isArray(initial)?initial:[];
    // For old notes the original viewer already checked IDs, frame bounds and types.
    const baseline=name==="notes"?valid:Array.from(index([...local(name),...valid]).values());
    let records=index(baseline),version=0,queue=Promise.resolve();
    if(Array.isArray(shared?.[name])){
      const removed=removedIds(name);
      for(const item of shared[name]){
        const previous=records.get(item.id);
        if(!removed.has(item.id)&&(!previous||item.updated>previous.updated))records.set(item.id,item);
      }
    }
    const hooks=[[onChange,onError]];
    function persist(){try{localStorage.setItem(key(name),JSON.stringify([...records.values()]));return true;}catch{return false;}}
    function announce(){for(const [fn] of hooks)fn([...records.values()]);}
    function warn(e){for(const [,fn] of hooks)fn(e);}
    async function sync(change,revision){
      try {
        if(online) {
          const data=await api(change);
          if(version===revision){records=index(data[name]);persist();announce();}
        }
      } catch(e){warn(e);throw e;}
    }
    // Keep caller-visible promises rejectable while serializing later edits after a transient failure.
    function send(change,revision){
      const result=queue.then(()=>sync(change,revision));queue=result.catch(()=>{});return result;
    }
    const payload=(put,remove,seed=false)=>({study,collection:name,put,remove,seed});
    const store={
      listen(fn,err){hooks.push([fn,err]);fn([...records.values()]);},
      values:()=>[...records.values()],ready:null,
      save(next){
        const incoming=index(next),put=[],remove=[];
        for(const [id,v] of incoming)if(!records.has(id)||!equal(records.get(id),v))put.push(v);
        for(const id of records.keys())if(!incoming.has(id))remove.push(id);
        if(!put.length&&!remove.length)return queue;
        records=incoming;version++;
        let saved=persist();
        if(shared){
          const removed=removedIds(name);
          for(const id of remove)removed.add(id);
          for(const item of put)removed.delete(item.id);
          try{localStorage.setItem(key(name)+":removed",JSON.stringify([...removed]));}catch{saved=false;}
        }
        if(!saved&&!online)warn(Error("浏览器无法持久保存，请导出复核 JSON。"));
        announce();
        return online?send(payload(put,remove),version):Promise.resolve();
      }
    };
    stores.set(name,store);
    if(shared&&!persist())warn(Error("浏览器无法持久保存，请导出复核 JSON。"));
    announce();
    store.ready=online?send(baseline.length?payload(baseline,[],true):undefined,version):Promise.resolve();
    store.ready.catch(()=>{});
    window.addEventListener("storage",event=>{if(event.key===key(name)){records=index(local(name));announce();}});
    return store;
  }
  return {open};
})();
