"use strict";
window.GUVRelink=(()=>{
  const defaults={enabled:false,max_gap:2,max_shift:.6,max_size_change:.25,min_similarity:.75};
  const keys=["max_gap","max_shift","max_size_change","min_similarity"];
  const units={max_gap:1,max_shift:1,max_size_change:100,min_similarity:100};
  const bounds={max_gap:[0,12],max_shift:[.1,1.5],max_size_change:[.05,.8],min_similarity:[.4,.98]};
  function valid(s){
    return s&&typeof s.enabled==="boolean"&&Object.keys(s).every(k=>k==="same_id_gap"||Object.hasOwn(defaults,k))&&
      (!Object.hasOwn(s,"same_id_gap")||[6,12,90].includes(s.same_id_gap))&&
      keys.every(k=>Number.isFinite(s[k])&&s[k]>=bounds[k][0]&&s[k]<=bounds[k][1])&&Number.isInteger(s.max_gap);
  }
  function normalize(s){return valid(s)?{...s}:{...defaults};}
  function equal(a,b){return a.enabled===b.enabled&&a.same_id_gap===b.same_id_gap&&keys.every(k=>a[k]===b[k]);}
  function summary(s){
    return s.enabled?"断轨接回 · 最多空 "+s.max_gap+" 帧，位移 ≤ "+s.max_shift+" 倍半径，直径变化 ≤ "+
      display(s.max_size_change,100)+"%，相似度 ≥ "+display(s.min_similarity,100)+"%"+(s.same_id_gap>s.max_gap?" · 同号补找至 "+s.same_id_gap+" 帧":""):"断轨接回关闭";
  }
  function display(value,factor=1){return Number.isFinite(value)?String(Number((value*factor).toFixed(2))):"—";}
  function decide(p,s){
    if(p.blocked)return p.blockedLabel||String(p.blocked);
    if(!s.enabled)return "已关闭断轨接回";
    const reasons=[];
    for(const [key,label,limit,minimum] of [["gap","空帧数",s.max_gap,false],["shift","位移",s.max_shift,false],
      ["sizeChange","直径变化",s.max_size_change,false],["similarity","图像相似度",s.min_similarity,true]]){
      if(!Number.isFinite(p[key]))reasons.push("缺少"+label);
      else if(minimum?p[key]<limit:p[key]>limit)reasons.push(label+(minimum?"低于下限":"超过上限"));
    }
    return reasons.join("、");
  }
  // The usual gap-link audit predates the optional drift pass. Replaying its
  // original fragment IDs can silently undo links already in the saved study.
  const keepSaved=(field,strategy)=>!!field.motionAudit||strategy?.drift_tracking===true;
  function evaluate(field,saved,settings,alternate,savedSettings,profile,hold=false){
    if(hold||keepSaved(field)){
      return {ids:saved,decisions:[],available:false,pending:alternate||!equal(settings,savedSettings),
        changed:false,alternate:false,note:"漂移追踪沿用已保存的编号。修改接回或匹配设置后，应用时重新追踪。"};
    }
    const audit=alternate?field.simpleFits?.relinkAudits?.[profile]:field.relinkAudit;
    const baseline=normalize(audit?.settings||savedSettings),edited=!equal(settings,baseline);
    function unavailable(note){return {ids:saved,decisions:[],available:false,pending:edited,changed:false,alternate,note};}
    if(!audit||![1,2].includes(audit.version)||!Array.isArray(audit.proposals)){
      return unavailable((alternate?"当前追踪档":"此项目")+"没有保存逐候选接回证据。当前编号与计数沿用已保存的接回设置。请在桌面重新试跑或全跑后核对。");
    }
    const original=saved.map(row=>row.slice()),times=new Map(field.frames.map((fr,i)=>[fr.sourceFrame,i]));
    const decisions=[],parents=new Map(),resolved=new Map(),affected=new Set();
    // A saved +old ID can be the outcome of the previous pass. Restore every
    // candidate's original signed identity before evaluating the new thresholds.
    for(const p of audit.proposals){
      const n=p.frames?.length;
      if(!n||!Number.isInteger(p.fragment)||p.fragment<=0||p.sourceIds?.length!==n||p.observationIndices?.length!==n)
        return unavailable("候选记录缺少原始编号或观测位置。请重新试跑以更新逐帧证据。");
      const reason=decide(p,settings);
      decisions.push({proposal:p,reason});
      if(!reason){
        if(!Number.isInteger(p.old)||p.old<=0||parents.has(p.fragment))return unavailable("同一片段出现多个接回目标，请重新核对项目。");
        parents.set(p.fragment,p.old);
      }
      for(let j=0;j<n;j++){
        const t=times.get(p.frames[j]),i=p.observationIndices[j],source=p.sourceIds[j];
        const expected=audit.version===2?p.savedTarget:(p.accepted?p.old:source);
        if(!Number.isInteger(i)||!Number.isInteger(source)||Math.abs(source)!==p.fragment||t===undefined||
           !Number.isInteger(expected)||saved[t]?.[i]!==expected)return unavailable("接回证据与已保存的观测顺序不一致。请重新试跑核对。");
        original[t][i]=source;
        affected.add(t);
      }
    }
    for(const fragment of parents.keys()){
      let id=fragment;const path=new Set();
      while(parents.has(id)&&!resolved.has(id)){
        if(path.has(id))return unavailable("接回记录中的编号形成循环，请重新核对项目。");
        path.add(id);id=parents.get(id);
      }
      const target=resolved.get(id)??id;
      for(const item of path)resolved.set(item,target);
    }
    for(const item of decisions){
      const p=item.proposal;
      item.target=resolved.get(p.fragment)??p.fragment;
      item.anchorTarget=resolved.get(p.old)??p.old;
      if(item.reason)continue;
      p.frames.forEach((t,j)=>{original[times.get(t)][p.observationIndices[j]]=item.target;});
    }
    for(const t of affected)if(new Set(original[t].map(Math.abs)).size!==original[t].length)
      return unavailable("候选指向同一帧的重复编号。请重新试跑核对。");
    const changed=original.some((row,t)=>row.some((id,i)=>id!==saved[t][i]));
    return {ids:original,decisions,available:true,pending:false,changed,alternate:false,version:audit.version,note:""};
  }
  function panel(initial,changed,locate,baseline,incomplete){
    const el=id=>document.getElementById("relink-"+id);
    let settings=normalize(initial),page=0,current=null,field=null,sourceFrame=null;
    const perPage=12;
    function fill(){
      el("enabled").checked=settings.enabled;
      el("same-id").value=String(settings.same_id_gap||0);
      el("same-id").disabled=!settings.enabled;
      for(const k of keys)el(k+"-bar").value=el(k).value=Number((settings[k]*units[k]).toPrecision(13));
    }
    function validInputs(report=false){
      for(const k of keys)if(!el(k).checkValidity()){
        if(report){el("panel").open=true;el(k).reportValidity();}
        return false;
      }return true;
    }
    function change(){
      if(!validInputs()){el("status").textContent="请在允许范围内输入参数。原图暂时显示上一组有效参数的预览。";incomplete();return;}
      settings={enabled:el("enabled").checked,...Object.fromEntries(keys.map(k=>[k,el(k).valueAsNumber/units[k]]))};
      const extra=Number(el("same-id").value);
      if(extra)settings.same_id_gap=extra;
      el("same-id").disabled=!settings.enabled;
      page=0;changed();
    }
    function render(){
      if(!current)return;
      const decisions=current.decisions,accepted=decisions.filter(x=>!x.reason).length;
      el("baseline").hidden=!current.alternate;
      const state=settings.enabled?(current.version===2?"自动 · 全局匹配":"已启用"):"关闭";
      el("badge").textContent=current.available?state+" · "+accepted+" 段接回":state;
      el("status").textContent=current.note||(decisions.length?"本视野共 "+decisions.length+" 对候选编号。按当前设置接回 "+accepted+
        " 对，未接回 "+(decisions.length-accepted)+" 对。点击编号可定位该段的原始帧。":"本视野已核对，没有保存符合候选条件的断轨片段。");
      if(settings.enabled&&field?.candidateMode!=="free_outline"&&field?.frames?.length>=3){
        const n=Math.max(settings.same_id_gap||0,settings.max_gap);
        el("status").textContent+=(n?" 同号缺口最多检查 "+n+" 帧。":"")+
          (GUVStability.ringChange(field,settings)?" 应用后按原图补找，候选编号数仅指不同编号的接回。":"");
      }
      el("list").hidden=!current.available||!decisions.length;
      if(el("list").hidden){el("rows").replaceChildren();return;}
      const filter=el("filter").value,query=el("search").value.trim().toUpperCase();
      const number=query.match(/^(?:(\d+_\d+)_)?G?(\d+)$/);
      const items=decisions.filter(x=>{
        const p=x.proposal;
        if(query&&(!number||(number[1]&&number[1]!==field.key)||![p.old,p.fragment,x.target].includes(Number(number[2]))))return false;
        if(el("current").checked&&!p.frames.includes(sourceFrame))return false;
        return filter==="all"||(filter==="accepted"?!x.reason:!!x.reason);
      });
      const pages=Math.max(1,Math.ceil(items.length/perPage));page=Math.min(page,pages-1);
      el("page").textContent=(page+1)+" / "+pages+" 页 · "+items.length+" 个";
      el("prev").disabled=page===0;el("next").disabled=page>=pages-1;
      const fragment=document.createDocumentFragment(),id=n=>field.key+"_G"+String(n).padStart(2,"0");
      for(const {proposal:p,reason,target,anchorTarget} of items.slice(page*perPage,(page+1)*perPage)){
        const tr=document.createElement("tr"),td=document.createElement("td"),button=document.createElement("button");
        button.type="button";button.textContent="G"+String(p.fragment).padStart(2,"0")+" → G"+String(p.old).padStart(2,"0");
        button.title=id(p.fragment)+" → "+id(p.old);button.onclick=()=>locate(p.frames[0],target);
        if(!reason&&target!==p.old)button.textContent+="（最终 G"+target+"）";
        td.append(button);tr.append(td);
        const ts=p.frames,frameCell=document.createElement("td");
        if(ts.length===1)frameCell.textContent=String(ts[0]);
        else{
          const frames=document.createElement("select");
          frames.setAttribute("aria-label","定位 "+id(p.fragment)+" 的原始帧");
          frames.add(new Option("定位 "+ts.length+" 个实测帧",""));ts.forEach(t=>frames.add(new Option("第 "+t+" 帧",t)));
          frames.onchange=()=>{if(frames.value)locate(Number(frames.value),target);};frameCell.append(frames);
        }
        for(const t of new Set((p.anchors||[]).map(a=>a.oldFrame))){
          const a=document.createElement("button");a.type="button";a.className="relink-anchor";
          a.textContent="原号第 "+t+" 帧";a.onclick=()=>locate(t,anchorTarget);frameCell.append(a);
        }
        tr.append(frameCell);
        const evidence=p.temporalEvidence;
        const outcome=evidence?"原图边界接回":"接回旧编号";
        if(evidence){
          const frames=evidence.frames;
          const spans=(evidence.windows||[frames]).map(w=>w[0]+"–"+w.at(-1)).join("、");
          tr.title="原图边界重合度 · 通道 "+(evidence.channel+1)+" · 第 "+spans+" 帧";
        }
        for(const text of [display(p.gap),display(p.shift),display(p.sizeChange,100)+"%",display(p.similarity,100)+"%",reason||outcome]){
          const c=document.createElement("td");c.textContent=text;tr.append(c);
        }fragment.append(tr);
      }
      el("rows").replaceChildren(fragment);
    }
    fill();
    el("enabled").onchange=el("same-id").onchange=change;
    for(const k of keys){
      el(k).oninput=()=>{if(el(k).checkValidity())el(k+"-bar").value=el(k).value;change();};
      el(k+"-bar").oninput=()=>{el(k).value=el(k+"-bar").value;change();};
    }
    el("reset").onclick=()=>{settings={...defaults,enabled:true};fill();change();};
    el("baseline").onclick=baseline;
    el("search").oninput=el("current").onchange=el("filter").onchange=()=>{page=0;render();};
    el("prev").onclick=()=>{page--;render();};el("next").onclick=()=>{page++;render();};
    if(location.hash==="#relink-panel"){el("panel").open=true;requestAnimationFrame(()=>el("panel").scrollIntoView({block:"start"}));}
    return {set(value){settings=normalize(value);fill();page=0;},settings:()=>({...settings}),valid:validInputs,update(f,v){if(f!==field){page=0;el("search").value="";}field=f;current=v;render();},
      frame(t){sourceFrame=t;if(el("current").checked){page=0;render();}},
      lock(value){for(const k of [...keys,...keys.map(k=>k+"-bar"),"enabled","reset","baseline"])el(k).disabled=value;
        el("same-id").disabled=value||!settings.enabled;}};
  }
  return {normalize,valid,equal,summary,decide,panel,evaluate,keepSaved};
})();
