"use strict";
// Quality is a filter on already measured tracks. It must not change detection, identities or images.
window.GUVQuality=(()=>{
  const preset=(tracking,edge,measurement,minimumCoverage,minimumMeasured)=>({tracking,edge,measurement,minimumCoverage,minimumMeasured});
  const choices=[
    ["balanced","均衡",preset(60,32,8,0,0)],
    ["continuous","追踪连续优先",preset(85,12,3,0,0)],
    ["edges","边界完整优先",preset(25,65,10,0,0)],
    ["size","尺寸实测优先",preset(25,25,50,0,0)]
  ];
  const defaults=choices[0][2];
  const keys=Object.keys(defaults);
  const weightKeys=["tracking","edge","measurement"];
  const valid=p=>!!p&&typeof p==="object"&&!Array.isArray(p)&&Object.keys(p).length===keys.length&&
    keys.every(k=>Number.isInteger(p[k])&&p[k]>=0&&p[k]<=100)&&p.tracking+p.edge+p.measurement>0;
  const normalize=p=>({...valid(p)?p:defaults});
  const version=4;
  // v3 bundled minimums in the presets. Preserve explicit v4 limits and custom v3 profiles.
  function fromConfig(config){
    const p=normalize(config.quality);
    if((config.qualityVersion||config.rankingVersion||0)<version&&
       ["60,32,8,50,0","85,12,3,80,0","25,65,10,50,0","25,25,50,50,90"].includes(keys.map(k=>p[k]).join(","))){
      p.minimumCoverage=p.minimumMeasured=0;
    }
    return p;
  }
  const pct=(n,d)=>Number((100*n/d).toFixed(2));
  function description(p){
    const {tracking:t,edge:e,measurement:m,minimumCoverage:c,minimumMeasured:s}=normalize(p);
    const limits=[c?"可用帧占比 ≥ "+c+"%":"",s?"其中尺寸实测 ≥ "+s+"%":""].filter(Boolean);
    return "追踪 "+pct(t,t+e+m)+"% · 边缘 "+pct(e,t+e+m)+"% · 尺寸实测 "+pct(m,t+e+m)+"% · "+(limits.join(" · ")||"无额外门槛");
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
    const label=make("label",picker,"评分偏好 ");
    const select=make("select",label);select.id="quality-preset";
    choices.forEach(([key,text])=>select.add(new Option(text,key)));
    const custom=new Option("自定义…","custom");select.add(custom);
    const toggle=make("button",picker,"调整权重与最低比例");toggle.type="button";toggle.className="quality-toggle";toggle.setAttribute("aria-controls",host.id);
    toggle.onclick=()=>{host.open=!host.open;};
    const back=make("button",host,"恢复默认评分");back.type="button";back.id="quality-reset";
    const clear=make("button",picker,"取消最低比例");clear.type="button";clear.id="quality-unlimit";
    clear.onclick=()=>{set({...current,minimumCoverage:0,minimumMeasured:0});onChange({...current});};
    const group=make("div",host);group.className="quality-grid";
    const weights=make("section",group),gates=make("section",group);
    make("b",weights,"相对权重 · 数值越大越重要");
    make("b",gates,"可选限制 · 0 表示不限");
    const inputs={},values={};
    for(const [key,name,info,part] of [
      ["tracking","追踪连续","优先保留出现时间长、少中断的编号。位置跳变或突然折返会降低追踪分。",weights],
      ["edge","边缘完整","优先保留边缘覆盖高、最长缺口小的目标。只调分数，不会改变轮廓。",weights],
      ["measurement","尺寸实测","优先保留能测到等效直径和面积的帧占比较高的轨迹。",weights],
      ["minimumCoverage","可用帧占比","可用帧数除以统计时段内的采集帧数。例如 10 帧设 70%，至少 7 帧要有符合筛选的观测。不要求连续。",gates],
      ["minimumMeasured","尺寸实测占比","有有效直径和面积的帧数除以可用帧数。只关注荧光时建议保持 0。",gates]
    ]){
      const row=make("label",part);row.dataset.tip=info;make("span",row,name);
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
      clear.disabled=select.disabled=back.disabled=toggle.disabled=locked||!enabled;
      Object.values(inputs).forEach(input=>input.disabled=locked||!enabled);
    }
    function set(value){
      current=normalize(value);
      clear.hidden=!(current.minimumCoverage||current.minimumMeasured);
      const found=choices.find(([,,p])=>weightKeys.every(k=>p[k]===current[k]));
      select.value=found?.[0]||"custom";
      heading.textContent="调整权重与最低比例";
      toggle.setAttribute("aria-expanded",String(host.open));
      for(const key of keys){
        inputs[key].value=current[key];
        values[key].textContent=current[key]+(key.startsWith("minimum")?"%":"");
      }
      note.textContent=description(current);
    }
    host.ontoggle=()=>{toggle.setAttribute("aria-expanded",String(host.open));toggle.textContent=host.open?"收起自定义":"调整权重与最低比例";};
    select.onchange=()=>{
      if(select.value==="custom"){host.open=true;inputs.tracking.focus();return;}
      const choice=choices.find(([key])=>key===select.value);
      if(choice){
        // Editing a preference must not remove an explicit inclusion rule.
        set({...choice[2],minimumCoverage:current.minimumCoverage,minimumMeasured:current.minimumMeasured});
        onChange({...current});
      }
    };
    back.onclick=()=>{set(defaults);onChange({...current});};
    set(initial);sync();
    return {get:()=>({...current}),set,lock(b,on){locked=b;enabled=on;sync();}};
  }
  return {valid,normalize,fromConfig,version,scores,description,parts,controls};
})();
