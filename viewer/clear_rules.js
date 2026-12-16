"use strict";
window.GUVStrict=(()=>{
  const names={relaxed:"宽松",standard:"标准",strict:"严格"};
  const valid=level=>Object.hasOwn(names,level);
  const normalize=level=>valid(level)?level:"standard";
  // Evidence belongs to the saved observation. Cache the derived decisions when
  // a frame is redrawn or a second tabular view evaluates the same observation.
  const cache=new WeakMap();
  function evaluate(raw,level="standard"){
    if(!raw||typeof raw.keep!=="boolean")return {keep:false,reasons:["missing_evidence"]};
    if(!Array.isArray(raw.reasons))return {keep:raw.keep,reasons:raw.keep?[]:["shape_rejected"]};
    level=normalize(level);
    let levels=cache.get(raw);
    if(!levels){levels={};cache.set(raw,levels);}
    if(levels[level])return levels[level];
    const reasons=raw.reasons,keep=raw.keep;
    const cov=raw.edgeCoverage,gap=raw.gapFraction,spread=raw.radialSpread;
    const complete=Number.isFinite(cov)&&cov>=0&&cov<=1&&
      Number.isFinite(gap)&&gap>=0&&gap<=1&&Number.isFinite(spread)&&spread>=0;
    if(level==="standard"||!complete||(!keep&&!reasons.length))return levels[level]={keep,reasons};
    const relaxed=level==="relaxed";
    const active=relaxed?reasons.filter(r=>r!=="weak_edge"&&r!=="open_arc"):reasons.slice();
    const add=code=>{if(!active.includes(code))active.push(code);};
    if(cov<(relaxed ? .667 : .875))add("weak_edge");
    if(gap>(relaxed ? .25 : .105))add("open_arc");
    if(spread>(relaxed ? .24 : .18))add("nonround");
    return levels[level]={keep:!active.length,reasons:active};
  }
  const reasonNames={weak_edge:"原图边缘覆盖不足",open_arc:"连续边界缺口过大",nonround:"原图边缘半径变化明显",missing_evidence:"缺少清晰单球证据",shape_rejected:"未通过单球形态判定"};
  return {names,valid,normalize,evaluate,reasonNames};
})();
