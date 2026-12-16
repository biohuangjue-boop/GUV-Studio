"use strict";
window.GUVStability=(()=>{
  const modes={cautious:"谨慎",balanced:"均衡",flexible:"积极",off:"关闭"};
  const reasonNames={provisional:"跨帧身份待定",invalid_geometry:"缺少有效圆心或检测直径",shape:"未通过当前清晰单球筛选",
    missing_edge:"缺少可用的原图边缘",short_segment:"同一编号的连续观测不足"};
  const rules={cautious:[3,1,1,.4,.15,.85],balanced:[2,1,2,.6,.25,.75],flexible:[2,2,3,.8,.35,.68]};
  const valid=m=>Object.hasOwn(modes,m);
  function profile(mode,current){
    if(mode==="off")return {...current,enabled:false};
    const [,,max_gap,max_shift,max_size_change,min_similarity]=rules[mode];
    return {enabled:true,max_gap,max_shift,max_size_change,min_similarity};
  }
  function choice(mode,settings){
    if(mode==="off")return settings.enabled?"custom":"off";
    return GUVRelink.equal(settings,profile(mode,settings))?mode:"custom";
  }
  function strengthSettings(value){
    if(!Number.isInteger(value)||value<0||value>10)throw RangeError("追踪力度须为 0–10 的整数");
    const stability=value===0?"off":value<=2?"cautious":value<=7?"balanced":"flexible";
    const gap={off:2,cautious:1,balanced:2,flexible:3}[stability];
    // The saved anchor profiles use exact thousandths. Interpolate in integer units.
    const left=value<=5?"cautious":"balanced",right=value<=5?"balanced":"flexible";
    const fraction=value===0?1:value<=5?(value-1)/4:(value-5)/5;
    const blend=i=>Math.round((rules[left][i]+(rules[right][i]-rules[left][i])*fraction)*1000)/1000;
    return {stability,relink:{enabled:value>0,max_gap:gap,max_shift:blend(3),max_size_change:blend(4),min_similarity:blend(5)}};
  }
  function strengthNumber(relink){
    if(!relink.enabled)return 0;
    for(let n=1;n<=10;n++){
      const setting=strengthSettings(n);
      if(setting.relink.enabled===relink.enabled&&setting.relink.max_gap===relink.max_gap&&
        ["max_shift","max_size_change","min_similarity"].every(k=>Math.abs(setting.relink[k]-relink[k])<=1e-10))return n;
    }
    return null;
  }
  function strengthText(n){
    return n===null?"自定义":({0:"0 · 基础追踪",1:"1 · 谨慎",5:"5 · 均衡",10:"10 · 积极"}[n]||String(n));
  }
  function bracketHint(field,mode,relink){
    const request=strengthNumber(relink)===10;
    if(field.candidateMode==="free_outline")return request?"按实际轮廓模式只接回有实测轮廓的编号，缺测处留空。":"";
    if(field.frames.length<3||request===Boolean(field.bracketRecovery?.enabled))return "";
    return request?"当前预览沿用已保存的观测。应用后，10 级会从前后两帧核对原图，补测中间单帧缺口。":
      "当前预览包含已保存的双端补测。应用此力度后将按原图重算。";
  }
  function strengthControl(apply){
    const slider=document.getElementById("tracking-strength"),value=document.getElementById("tracking-strength-value");
    let queued=0,shown=null;
    function render(n){
      value.textContent=strengthText(n);
      slider.setAttribute("aria-valuetext",value.textContent);
      slider.dataset.custom=String(n===null);
    }
    function commit(){
      cancelAnimationFrame(queued);queued=0;
      const n=slider.valueAsNumber;
      if(n===shown)return;
      shown=n;apply(strengthSettings(n).relink);
    }
    slider.oninput=()=>{
      render(slider.valueAsNumber);
      if(!queued)queued=requestAnimationFrame(commit);
    };
    slider.onchange=commit;
    slider.onpointerup=()=>{if(shown===null)commit();};
    return (mode,relink)=>{
      shown=strengthNumber(relink);
      slider.value=shown??5;
      slider.title=(shown===null?"当前为自定义参数。移动滑杆改用 0–10 级。":"力度越高，允许接回的差异越大。")+
        " "+GUVRelink.summary(relink)+(shown===10?"。前后同号而中间漏一帧时，从两侧回到原图补测。":"");
      render(shown);
    };
  }
  const cache=new WeakMap(),identities=new WeakMap();
  // A size change or manual edit can reuse the same per-observation ID map.
  function mapIdentities(field,ids){
    const old=identities.get(ids);
    if(old?.field===field)return old;
    const signed=new WeakMap(),label=new WeakMap(),names=new Map();
    field.frames.forEach((fr,k)=>fr.objects.forEach((o,i)=>{
      const n=ids[k][i],positive=Math.abs(n);
      if(!names.has(positive))names.set(positive,field.key+"_G"+String(positive).padStart(2,"0"));
      signed.set(o,n);label.set(o,names.get(positive));
    }));
    const mapped={field,signed,label};
    identities.set(ids,mapped);return mapped;
  }
  function screen(field,ids,mode,clear,level){
    const sig=mode+"/"+clear+"/"+level,old=cache.get(ids);if(old?.sig===sig)return old;
    const codes=new WeakMap(),groups=new Map(),assessable=field.frames.length>1;
    field.frames.forEach((fr,t)=>fr.objects.forEach((o,i)=>{
      const id=ids[t][i],q=o[24];
      if(mode==="off"){
        if(id<=0&&o[9]?.includes("原图局部补找"))codes.set(o,"provisional");
        return;
      }
      const code=!Number.isSafeInteger(id)||id<=0?"provisional":(![o[1],o[2],o[23]].every(Number.isFinite)||o[23]<=0)?"invalid_geometry":
        clear&&!GUVStrict.evaluate(q,level).keep?"shape":!Number.isFinite(q?.edgeCoverage)||q.edgeCoverage<=0||q.edgeCoverage>1||
        !Number.isFinite(q?.gapFraction)||q.gapFraction<0||q.gapFraction>=1?"missing_edge":!assessable?"single_frame":"short_segment";
      codes.set(o,code);
      if(code==="short_segment"){
        let seq=groups.get(id);if(!seq){seq=[];groups.set(id,seq);}seq.push([fr.sourceFrame,o]);
      }
    }));
    if(mode!=="off"&&assessable){
      const [minimum,step]=rules[mode];
      for(const seq of groups.values()){
        seq.sort((a,b)=>a[0]-b[0]);
        for(let start=0;start<seq.length;){
          let end=start+1;
          while(end<seq.length&&seq[end][0]>seq[end-1][0]&&seq[end][0]-seq[end-1][0]<=step)end++;
          if(end-start>=minimum)for(let j=start;j<end;j++)codes.set(seq[j][1],"stable");
          start=end;
        }
      }
    }
    const code=o=>codes.get(o)||"off";
    const reason=o=>reasonNames[code(o)]||"";
    const result={sig,code,pass:o=>!reason(o),reason,assessable,mode};cache.set(ids,result);return result;
  }
  function hint(mode){
    return {cautious:"同号至少连续 3 帧",balanced:"同号至少连续 2 帧",flexible:"同号至少出现 2 次，期间最多缺 1 帧",off:"单帧合格即可入选"}[mode];
  }
  function select(field,ids,range,clear,level,mode,t,topN,excludedIds=[],includedIds=[],after=false,excludedObs=[]){
    const [lo,hi]=range;
    const size=o=>(!lo&&!hi)||(Number.isFinite(o[23])&&o[23]>0&&(!lo||o[23]>=lo)&&(!hi||o[23]<=hi));
    const countClear=fr=>fr.objects.filter(o=>size(o)&&GUVStrict.evaluate(o[24],level).keep).length;
    const since=after==="since";
    if((since||after===true||after==="anchor") && t!==null){
      const index=field.frames.findIndex(fr=>since?fr.sourceFrame>=t:fr.sourceFrame===t);
      const first=since&&index<0?field.frames.length:index;
      if(first>=0){
        const windowField={...field,frames:field.frames.slice(first),anchorFrame:since?null:t};
        const selected=select(windowField,ids.slice(first),range,clear,level,mode,since?null:t,topN,excludedIds,includedIds,false,excludedObs);
        selected.windowStart=t;
        const earlier=new WeakSet();
        const prefix=field.frames.slice(0,first).map((fr,k)=>{
          fr.objects.forEach((o,i)=>{
            earlier.add(o);selected.signed.set(o,ids[k][i]);
            selected.label.set(o,field.key+"_G"+String(Math.abs(ids[k][i])).padStart(2,"0"));
          });
          return {source:fr.sourceFrame,clearCount:countClear(fr),count:null,waiting:0,measured:0,median:null,q1:null,q3:null,outside:true};
        });
        selected.sizes=prefix.concat(selected.sizes);
        if(selected.ranking)selected.ranking.keptIds=prefix.map(()=>new Set()).concat(selected.ranking.keptIds);
        const why=selected.reason;
        selected.reason=o=>earlier.has(o)?"早于统计起点":why(o);
        return selected;
      }
    }
    const removed=new Set(excludedIds);
    const stable=screen(field,ids,mode,clear,level),{signed,label}=mapIdentities(field,ids);
    const shape=o=>!clear||GUVStrict.evaluate(o[24],level).keep;
    const ref=t===null?null:field.frames.find(fr=>fr.sourceFrame===t),pending=t!==null&&!ref;
    const added=new Set(includedIds);
    if(t!==null){
      const present=new Set(ref?.objects.map(o=>label.get(o)));
      for(const id of added)if(!present.has(id))added.delete(id);
    }
    const seed=ref?.objects.filter(o=>size(o)&&shape(o)&&(!field.anchorFrame||signed.get(o)>0));
    const initial=seed?new Set(seed.map(o=>Math.abs(signed.get(o)))):null;
    const members=seed?new Set(seed.filter(stable.pass).map(o=>Math.abs(signed.get(o)))):null;
    const ranking=GUVReliable.rank(field,ids,range,clear,t,topN,level,stable);
    if(ranking&&removed.size){
      const excluded=new Set();
      for(const id of removed){
        const number=Number(id.split("_G").at(-1));
        const row=ranking.records.get(number);
        if(row?.selected){
          row.selected=false;
          row.manuallyRemoved=true;
          excluded.add(number);
        }
      }
      ranking.selected=ranking.selected.filter(id=>!excluded.has(id));
      for(const group of ranking.keptIds)for(const id of excluded)group.delete(id);
    }
    if(members){
      for(const id of removed)members.delete(Number(id.split("_G").at(-1)));
      for(const id of added)members.add(Number(id.split("_G").at(-1)));
    }
    if(ranking&&added.size){
      for(const id of added){
        const n=Number(id.split("_G").at(-1));
        const row=ranking.records.get(n);
        if(!row)continue;
        if(!row.selected)ranking.selected.push(n);
        row.selected=true;
        row.manuallyAdded=true;
      }
      field.frames.forEach((fr,k)=>fr.objects.forEach((o,i)=>{
        if(added.has(label.get(o)))ranking.keptIds[k].add(ids[k][i]);
      }));
    }
    const skips=new Set(excludedObs),skipped=new WeakSet();
    if(skips.size)for(const fr of field.frames)fr.objects.forEach((o,i)=>{if(skips.has(fr.sourceFrame+":"+(fr.candidateKeys?.[i]||o[0])))skipped.add(o);});
    function reason(o){
      if(!o)return "这一帧缺测";
      if(skipped.has(o))return "已排除本帧观测";
      if(removed.has(label.get(o)))return "已从入选名单移除";
      if(pending)return "对照帧未载入";
      if(field.anchorFrame&&signed.get(o)<=0)return "身份待定，未计入关键帧组";
      if(added.has(label.get(o))&&signed.get(o)>0)return "";
      const n=Math.abs(signed.get(o));
      if(initial&&!initial.has(n))return "未在对照第 "+t+" 帧通过入组条件";
      if(t===null&&!size(o))return "检测直径超出范围或缺测";
      if(!shape(o))return "已有观测 · 清晰单球筛除（"+(GUVStrict.evaluate(o[24],level).reasons.map(k=>field.shapeQuality?.reasons?.[k]||GUVStrict.reasonNames[k]||k).join("、")||"轮廓未通过")+"）";
      if(!stable.pass(o))return stable.reason(o);
      if(members&&!members.has(n))return "对照帧稳定证据不足，未入组";
      return ranking?.reason(o,signed.get(o))||"";
    }
    const keep=new WeakSet(),held=new WeakSet(),selectedIds=new Set();
    const sizes=field.frames.map(fr=>{
      const values=[];let count=0,waiting=0;
      for(const o of fr.objects){
        if(!pending&&!added.has(label.get(o))&&!stable.pass(o)&&shape(o)&&(initial?initial.has(Math.abs(signed.get(o))):size(o))){waiting++;held.add(o);}
        if(reason(o))continue;
        keep.add(o);selectedIds.add(Math.abs(signed.get(o)));count++;
        const d=field.circleSize?o[4]:o[20],a=field.circleSize?o[11]:o[19];
        if(Number.isFinite(d)&&d>0&&Number.isFinite(a)&&a>0&&(!field.circleSize||o[14]?.startsWith("原图")))values.push(d);
      }
      values.sort((a,b)=>a-b);
      const q=p=>{if(!values.length)return null;const i=(values.length-1)*p,j=Math.floor(i);return values[j]+(values[Math.ceil(i)]-values[j])*(i-j);};
      return {source:fr.sourceFrame,clearCount:countClear(fr),count,waiting,measured:values.length,median:q(.5),q1:q(.25),q3:q(.75)};
    });
    return {keep,held,stable,signed,label,reason,sizes,t,members:members?.size,pending,ranking,topN,selectedIdCount:selectedIds.size};
  }
  return {modes,valid,profile,choice,strengthSettings,strengthNumber,strengthText,strengthControl,bracketHint,screen,hint,select};
})();
