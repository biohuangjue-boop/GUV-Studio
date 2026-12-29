"use strict";

// Keep this pure rule in sync with guvstudio.selection.ranking_rule.
// It operates on an already eligible, stably sorted list, before manual edits.
window.GUVRankingRule=(()=>{
  // The legacy wire key topN stores a count, null (off), or a single typed rule.
  // Eligibility precedes this step. Never use the number of objects in a frame.
  const modes={
    count:{name:"数量",prefix:"前",suffix:"条",min:1,max:500,step:1,seed:70,
      tip:"按综合分从高到低取前 N 条。可排名轨迹不足时全部保留。",error:"数量须为 1–500 的整数。"},
    percent:{name:"比例",prefix:"前",suffix:"%",min:0.1,max:100,step:0.1,seed:20,
      tip:"按每个视野的可排名轨迹数计算，向上取整。例如 93 条取前 20%，保留 19 条。",error:"比例为 0.1%–100%，最多一位小数。"},
    score:{name:"最低分",prefix:"≥",suffix:"分",min:0,max:1000,step:1,seed:700,
      tip:"保留综合分达到最低分的所有轨迹。同分一起保留，0 分保留全部可排名轨迹。",error:"最低分须为 0–1000 的整数。"}
  };
  function valid(n){
    if(Number.isInteger(n))return n>=1&&n<=500;
    if(!n||typeof n!=="object"||Array.isArray(n)||Object.keys(n).length!==2||
       !Object.hasOwn(n,"mode")||!Object.hasOwn(n,"value"))return false;
    const v=n.value;
    if(n.mode==="score")return Number.isInteger(v)&&v>=0&&v<=1000;
    return n.mode==="percent"&&Number.isFinite(v)&&v>=.1&&v<=100&&Math.round(v*10)/10===v;
  }
  const value=n=>valid(n)?n:null;
  function parse(text){
    if(text==="null"||text==="0")return null;
    try{
      const x=/^\d+$/.test(text)?Number(text):JSON.parse(text);
      if(valid(x))return x;
    }catch{}
    return undefined;
  }
  const ruleLabel=n=>!valid(n)?"不优选":n.mode==="score"?"综合分 ≥ "+n.value+" 分":
      n.mode==="percent"?"前 "+n.value+"%":"前 "+n+" 条";
  function decide(rule,candidates){
    const mode=rule.mode||"count",v=rule.value??rule,eligible=candidates.length;
    const target=mode==="score"?null:mode==="percent"?Math.floor((eligible*Math.round(v*10)+999)/1000):v;
    const automatic=mode==="score"?candidates.reduce((n,r)=>n+Number(r.score>=v),0):Math.min(eligible,target);
    const lowestSelectedScore=automatic?candidates[automatic-1].score:null;
    const boundaryTie=automatic>0&&automatic<eligible&&candidates[automatic].score===lowestSelectedScore;
    return {mode,value:v,eligible,target,automatic,lowestSelectedScore,boundaryTie};
  }
  const labelFor=r=>r.selectionRule.mode==="count"?"目标 "+r.target:ruleLabel(r.rule);
  const caption=r=>labelFor(r)+" · 最终名单 "+r.selected.length;
  function ruleDetail(r){
    const d=r.selectionRule;
    if(d.mode==="percent")return d.eligible+" × "+d.value+"% → "+d.target+" 条（向上取整）";
    if(d.mode==="score")return "综合分 ≥ "+d.value+" 分 · 达标 "+d.automatic+" 条 · 低于最低分 "+(d.eligible-d.automatic)+" 条";
    return "可排名 "+d.eligible+" 条 · 前 "+d.value+" 条 · 自动入选 "+d.automatic+" 条";
  }
  return Object.freeze({modes,value,valid,parse,ruleLabel,decide,labelFor,caption,ruleDetail});
})();
