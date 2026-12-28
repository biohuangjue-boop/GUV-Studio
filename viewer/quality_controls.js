"use strict";
// Quality is a filter on already measured tracks. It must not change detection, identities or images.
window.GUVQuality=(()=>{
  const preset=(tracking,edge,measurement,minimumCoverage,minimumMeasured)=>({tracking,edge,measurement,minimumCoverage,minimumMeasured});
  const choices=[
    ["balanced","均衡（原标准）",preset(60,32,8,50,0)],
    ["continuous","少断帧",preset(85,12,3,80,0)],
    ["edges","清晰边界",preset(25,65,10,50,0)],
    ["size","尺寸实测",preset(25,25,50,50,90)]
  ];
  const defaults=choices[0][2];
  const keys=Object.keys(defaults);
  const valid=p=>!!p&&typeof p==="object"&&!Array.isArray(p)&&Object.keys(p).length===keys.length&&
    keys.every(k=>Number.isInteger(p[k])&&p[k]>=0&&p[k]<=100)&&p.tracking+p.edge+p.measurement>0;
  const normalize=p=>({...valid(p)?p:defaults});
  const pct=(n,d)=>Number((100*n/d).toFixed(2));
  function description(p){
    const {tracking:t,edge:e,measurement:m,minimumCoverage:c,minimumMeasured:s}=normalize(p);
    return "追踪 / 边缘 / 实测 "+t+" ∶ "+e+" ∶ "+m+"，合格 ≥ "+c+"%，其中实测 ≥ "+s+"%";
  }
  function scores(p,row,rounded){
    const {tracking:t,edge:e,measurement:m}=p;
    const a=e+m?e:defaults.edge,b=e+m?m:defaults.measurement;
    const coverage=rounded(1000*row.measuredFrames,row.goodFrames);
    const boundary=row.goodFrames?rounded(a*(3*row.edgePermille+1000-row.gapPermille)+4*b*coverage,4*(a+b)):0;
    row.boundaryScore=boundary;
    row.score=rounded(t*row.identityScore+(e+m)*boundary,t+e+m);
    if(Number.isInteger(row.legacyIdentityScore))
      row.legacyScore=rounded(t*row.legacyIdentityScore+(e+m)*boundary,t+e+m);
  }
  function parts(raw){
    const p=normalize(raw),{tracking:t,edge:e,measurement:m}=p,all=t+e+m;
    const a=e+m?e:defaults.edge,b=e+m?m:defaults.measurement;
    return {t:pct(t,all),b:pct(e+m,all),coverage:pct(3*a,4*(a+b)),gap:pct(a,4*(a+b)),size:pct(b,a+b)};
  }
  function controls(initial,onChange){
    const host=document.querySelector("#quality-controls");
    let current=normalize(initial),locked=false,enabled=false;
    const make=(tag,parent,text)=>{
      const item=document.createElement(tag);if(text!==undefined)item.textContent=text;parent.append(item);return item;
    };
    const heading=make("summary",host);
    const picker=make("div",host);picker.className="quality-picker";host.before(picker);
    const label=make("label",picker,"优先选择 ");
    const select=make("select",label);select.id="quality-preset";
    choices.forEach(([key,text])=>select.add(new Option(text,key)));
    const custom=new Option("自定义…","custom");select.add(custom);
    const toggle=make("button",picker,"自定义权重与门槛");toggle.type="button";toggle.className="quality-toggle";toggle.setAttribute("aria-controls",host.id);
    toggle.onclick=()=>{host.open=!host.open;};
    const back=make("button",host,"恢复原标准");back.type="button";back.id="quality-reset";
    const group=make("div",host);group.className="quality-grid";
    const weights=make("section",group),gates=make("section",group);
    make("b",weights,"怎样排名 · 相对权重");
    make("b",gates,"能否参选 · 最低比例");
    const inputs={},values={};
    for(const [key,name,info,part] of [
      ["tracking","追踪连续","合格帧占比、相邻帧对和可信连续段。可跨单帧漏检，异常跳变和折返降分。",weights],
      ["edge","边缘完整","平均边缘覆盖和连续缺口。",weights],
      ["measurement","尺寸实测","合格帧中同时有有效直径和面积的比例。",weights],
      ["minimumCoverage","合格帧 / 窗口","按当前统计窗口向上取整，至少两帧且有相邻原始帧。",gates],
      ["minimumMeasured","实测 / 合格帧","至少多少合格帧有有效的尺寸实测。",gates]
    ]){
      const row=make("label",part);row.title=info;make("span",row,name);
      const input=make("input",row);input.type="range";input.min="0";input.max="100";input.step="1";
      input.id="quality-"+key;input.setAttribute("aria-label",name);
      const output=make("output",row);output.setAttribute("for",input.id);
      inputs[key]=input;values[key]=output;
      input.oninput=()=>{
        const next={...current,[key]:input.valueAsNumber};
        if(!valid(next)){input.value=current[key];note.textContent="至少保留一项正权重，请先增加另一项。";return;}
        set(next);onChange({...current});
      };
    }
    const note=make("p",host);note.setAttribute("role","status");
    function sync(){
      host.hidden=picker.hidden=!enabled;
      select.disabled=back.disabled=toggle.disabled=locked||!enabled;
      Object.values(inputs).forEach(input=>input.disabled=locked||!enabled);
    }
    function set(value){
      current=normalize(value);
      const found=choices.find(([,,p])=>keys.every(k=>p[k]===current[k]));
      select.value=found?.[0]||"custom";
      heading.textContent="自定义权重与门槛";
      toggle.setAttribute("aria-expanded",String(host.open));
      for(const key of keys){
        inputs[key].value=current[key];
        values[key].textContent=current[key]+(key.startsWith("minimum")?"%":"");
      }
      const {tracking:t,edge:e,measurement:m}=current,total=t+e+m;
      note.textContent="权重换算后，追踪 "+pct(t,total)+"% · 边缘 "+pct(e,total)+"% · 尺寸实测 "+pct(m,total)+"%。至少要有一对相邻合格帧，缺测不补值。";
    }
    host.ontoggle=()=>{toggle.setAttribute("aria-expanded",String(host.open));toggle.textContent=host.open?"收起自定义":"自定义权重与门槛";};
    select.onchange=()=>{
      if(select.value==="custom"){host.open=true;inputs.tracking.focus();return;}
      const choice=choices.find(([key])=>key===select.value);
      if(choice){set(choice[2]);onChange({...current});}
    };
    back.onclick=()=>{set(defaults);onChange({...current});};
    set(initial);sync();
    return {get:()=>({...current}),set,lock(b,on){locked=b;enabled=on;sync();}};
  }
  return {valid,normalize,scores,description,parts,controls};
})();
