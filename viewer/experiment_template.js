"use strict";
// Shared by the review workspace and the library. No image settings or results are changed here.
(()=>{
  const schema="guv.experiment.v1";
  const specs={
    lipids:{title:"脂质组成",add:"脂质",hint:"逐项记录组成，注明摩尔或质量口径。",columns:[
      ["name","脂质名称","名称或编号"],["value","数值","比例或浓度"],["unit","单位","选择或输入"],
      ["note","备注","批次、来源等"]],units:["mol%","wt%","摩尔比","质量比","mM","µM","mg/mL"]},
    dna:{title:"DNA",add:"DNA",hint:"可分别记录每个构建体的编号及浓度。",columns:[
      ["name","名称或编号","构建体 ID"],["value","数值","浓度或用量"],["unit","单位","选择或输入"],
      ["note","备注","批次、形式等"]],units:["nM","µM","ng/µL","µg/mL","ng","µg"]},
    dyes:{title:"染料与通道",add:"染料",hint:"名称与通道至少填一项。标记位置不改变软件的测量区域。",columns:[
      ["name","染料或标记","名称"],["channel","成像通道","选择或输入"],["target","标记位置","膜或内部"],
      ["value","数值","浓度等"],["unit","单位","选择或输入"],["note","备注","批次等"]],
      units:["nM","µM","mM","mol%","wt%","µg/mL"]},
    osmotic:{title:"渗透条件",add:"渗透条件",hint:"内外液分别记录。mOsm/kg 和 mOsm/L 的分母不同，保留原始单位。",columns:[
      ["side","位置或样本","内部、外部等"],["value","数值","测量值"],["unit","单位","选择或输入"],
      ["method","测量方式","实测或估算"],["note","备注","温度、时间点等"]],
      units:["mOsm/kg","mOsm/L","Osm/kg","Osm/L","kPa","Pa"]}
  };
  const limits={start:8,timezone:6,zero:2000,interval:100,duration:100,note:10000,name:500,side:500,
    target:500,channel:500,value:100,unit:200,method:2000};
  const timingLabels={start:"开始时间",timezone:"UTC 偏移",zero:"时间零点",interval:"采集间隔",
    duration:"总时长",note:"时间备注"};
  const durationUnits={interval:"unit",duration:"durationUnit"};
  const decimal=/^(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$/;
  const sections=Object.keys(specs);
  const join=values=>values.filter(Boolean).join(" · ");
  let serial=0;
  function node(tag,attrs,...children){
    const element=document.createElement(tag);
    for(const [k,v] of Object.entries(attrs))if(v!=null)element.setAttribute(k,String(v));
    for(const child of children.flat())if(child!=null)element.append(child);
    return element;
  }
  const div=(cls,...children)=>node("div",{class:cls},...children);
  const small=text=>node("small",{},text);
  function copy(template){
    if(!template)return undefined;
    // Never share mutable rows or carry a previous acquisition's absolute clock into a new experiment.
    const result=JSON.parse(JSON.stringify(template));
    if(result.timing)Object.assign(result.timing,{start:"",timezone:"",note:""});
    return result;
  }
  function rows(template){
    if(!template)return [];
    const t=template.timing||{},out=[];
    for(const [key,name] of Object.entries(timingLabels)){
      const value=t[key]||"",unit=t[durationUnits[key]]||"";
      if(value||unit)out.push({category:"实验时间",name,value,unit,note:""});
    }
    for(const section of sections){
      for(const r of template[section]||[]){
        const extra=[];
        if(r.channel)extra.push("通道 "+r.channel);
        if(r.target)extra.push("位置 "+r.target);
        if(r.method)extra.push("方式 "+r.method);
        out.push({category:specs[section].title,name:r.name||r.side||"",value:r.value||"",unit:r.unit||"",
          note:join([...extra,r.note])});
      }
    }
    return out;
  }
  function summary(template){
    const wrap=div("gex gex-summary");
    const values=rows(template);
    if(!values.length){
      wrap.append(small("尚未填写标准模板。其他实验条件和备注保留在原记录中。"));
      return wrap;
    }
    for(const group of new Set(values.map(r=>r.category))){
      const lines=div("gex-lines");
      for(const row of values.filter(r=>r.category===group)){
        const amount=row.value!==""?[row.value,row.unit].filter(Boolean).join(" "):row.unit?"未填数值 · "+row.unit:"";
        lines.append(div("gex-line",node("strong",{},row.name||"未填名称"),node("span",{},amount),small(row.note)));
      }
      wrap.append(div("gex-group",node("h3",{},group),lines));
    }
    return wrap;
  }
  function editor(template,{channels=[],dateInput}={}){
    const element=div("gex gex-editor"),prefix="gex-"+(++serial)+"-";
    const lists=div("gex-lists"),refs={},sectionsUI={};
    function opts(key,values){
      const id=prefix+key;
      lists.append(node("datalist",{id},[...new Set(values.filter(Boolean))].map(value=>node("option",{value}))));
      return id;
    }
    const common={
      channel:opts("channels",channels),target:opts("targets",["膜","内部","外部","整球"]),
      side:opts("sides",["内部","外部"]),method:opts("methods",["实测","估算"]),
      timezone:opts("zones",["+08:00","+00:00","-05:00","-08:00"])
    };
    function field(key,label,placeholder,value,list=common[key]){
      const decimalField=["value","interval","duration"].includes(key);
      const input=node(key==="note"?"textarea":"input",{
        "data-field":key,placeholder,maxlength:limits[key],list,
        inputmode:decimalField?"decimal":null,rows:key==="note"?1:null,autocomplete:"off"
      });
      input.value=value??"";
      return [node("label",{"class":"gex-"+key},node("span",{},label),input),input];
    }
    function fail(input,message){
      input.setCustomValidity(message);
      input.focus();
      input.reportValidity();
      throw Error(message);
    }
    function validateNumber(box,input,label){
      if(!box.value.trim())return;
      if(!decimal.test(box.value.trim()))fail(box,label+"须为非负十进制数，未测请留空。");
      if(!input.value.trim())fail(input,"请为"+label+"选择或填写单位。");
    }
    function changed(){
      element.dispatchEvent(new Event("input",{bubbles:true}));
    }
    // An error can be fixed by a related control (e.g. entering a channel in lieu of a dye).
    function clearErrors(){
      for(const n of element.querySelectorAll(":invalid"))if(n.setCustomValidity)n.setCustomValidity("");
    }
    element.addEventListener("input",clearErrors);
    element.addEventListener("change",clearErrors);
    const t=template?.timing||{},timeGrid=div("gex-time"),dateTip=small("");
    const dateTipText=()=>{
      dateTip.textContent=dateInput?.value?"实验日期 "+dateInput.value:"日期在实验信息中填写。";
    };
    dateTipText();dateInput?.addEventListener("input",dateTipText);dateInput?.addEventListener("change",dateTipText);
    for(const [key,placeholder] of [["start","HH:MM 或 HH:MM:SS"],["timezone","±HH:MM"],["interval","采集间隔"],
      ["duration","总时长"],["zero","注明从哪个时刻开始计时"],["note","如间隔有变化，记录时间点或原因"]]){
      const [label,box]=field(key,timingLabels[key],placeholder,t[key]);
      refs[key]=box;
      if(durationUnits[key]){
        const unit=durationUnits[key];
        const select=node("select",{"data-field":unit,"aria-label":timingLabels[key]+"单位"},
          ["","ms","s","min","h"].map(v=>node("option",{value:v},v||"单位")));
        select.value=t[unit]||"";
        refs[unit]=select;
        const id=prefix+key;
        box.id=id;
        const group=div("gex-"+key,node("label",{for:id},timingLabels[key]),div("gex-amount",box,select));
        timeGrid.append(group);
      }else timeGrid.append(label);
    }
    element.append(small("填写实验条件仅用于记录、检索与导出，原图时间轴、分析参数与测量值保持不变。"),
      div("gex-section",div("gex-head",node("h3",{},"实验时间"),dateTip),timeGrid));
    for(const key of sections){
      const spec=specs[key],list=div("gex-items"),counter=node("span",{class:"gex-count"});
      const status=node("small",{"aria-live":"polite",class:"gex-status"});
      const rowList=[];
      const unitList=opts(key+"-unit",spec.units);
      const add=node("button",{type:"button","data-add":key},"＋ 添加"+spec.add);
      const section=div("gex-section",div("gex-head",div("gex-caption",node("h3",{},spec.title),counter),add),
        small(spec.hint),list,status);
      section.dataset.section=key;
      element.append(section);
      sectionsUI[key]=rowList;
      function counts(){
        const n=rowList.length;
        counter.textContent=n?String(n):"";
        add.disabled=n>=500;
        status.textContent=n>=500?"本表已达 500 行。":"";
        if(key!=="lipids"||!n)return;
        const unit=rowList[0].unit.value.trim();
        if(!["mol%","wt%"].includes(unit)||rowList.some(r=>r.unit.value.trim()!==unit||
          !decimal.test(r.value.value.trim())))return;
        // A subtotal is a check only. Never infer a missing component or change a reported percentage.
        const sum=rowList.reduce((s,r)=>s+Number(r.value.value),0);
        status.textContent+="已填合计 "+Number(sum.toPrecision(12))+" "+unit+"。保留原值，不自动归一化。";
      }
      function insert(data={},focus=false){
        const inputs={},row=div("gex-row gex-"+key);
        for(const [k,title,placeholder] of spec.columns){
          const [label,box]=field(k,title,placeholder,data[k],k==="unit"?unitList:common[k]);
          inputs[k]=box;
          row.append(label);
        }
        const del=node("button",{type:"button","aria-label":"移除本行"+spec.add,title:"移除本行",class:"gex-remove"},"×");
        del.onclick=()=>{
          const i=rowList.indexOf(inputs);
          rowList.splice(i,1);row.remove();counts();changed();
          (rowList[i]?.[spec.columns[0][0]]||add).focus();
        };
        row.append(del);list.append(row);rowList.push(inputs);
        if(focus){counts();changed();inputs[spec.columns[0][0]].focus();}
      }
      for(const r of template?.[key]||[])insert(r);
      counts();
      add.onclick=()=>insert({},true);
      if(key==="lipids")list.addEventListener("input",counts);
    }
    element.append(lists);
    const values=inputs=>Object.fromEntries(Object.entries(inputs).map(([k,input])=>[k,input.value.trim()]));
    function read(){
      clearErrors();
      const timing=values(refs);
      if(timing.start&&!/^(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?$/.test(timing.start))
        fail(refs.start,"请输入 24 小时时间，例如 09:30 或 09:30:05。");
      if(timing.timezone&&!/^[+-](?:(?:0\d|1[0-3]):[0-5]\d|14:00)$/.test(timing.timezone))
        fail(refs.timezone,"请填写相对 UTC 的偏移，例如 +08:00，最大为 ±14:00。");
      for(const [key,unit] of Object.entries(durationUnits))validateNumber(refs[key],refs[unit],timingLabels[key]);
      const output={schema,timing};
      for(const key of sections){
        output[key]=[];
        for(const inputs of sectionsUI[key]){
          const item=values(inputs);
          if(!Object.values(item).some(Boolean))continue;
          if(key==="osmotic"){
            if(!item.side)fail(inputs.side,"请注明渗透条件对应的位置或样本。");
          }else if(key==="dyes"){
            if(!item.name&&!item.channel)fail(inputs.name,"请填写标记名称或成像通道。");
          }else if(!item.name)fail(inputs.name,"请填写"+specs[key].add+"名称或编号。");
          validateNumber(inputs.value,inputs.unit,specs[key].title+"的数值");
          output[key].push(item);
        }
      }
      return output;
    }
    return {element,read};
  }
  // A reusable file contains standard conditions only. Never import attribution, absolute
  // timestamps, results or the identity of another project into an analysis.
  function reusable(template,options){
    let active=editor(template,options);
    const file=node("input",{type:"file",accept:".json,application/json",hidden:""});
    const feedback=node("small",{role:"status"});
    const choose=node("button",{type:"button","data-template-import":""},"套用模板…");
    const save=node("button",{type:"button","data-template-export":""},"另存条件模板");
    const element=div("gex-reuse",div("gex-tools",choose,save,file),feedback,active.element);
    choose.title="读取模板或单个实验记录 JSON。仅替换标准条件，不带入绝对时间、人员或结果。";
    save.title="导出可重复使用的条件。相对时间与各行备注保留，不含开始时间、时区、时间备注或结果。";
    choose.onclick=()=>file.click();
    save.onclick=()=>{
      try{
        const data=copy(active.read());
        const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json;charset=utf-8"}));
        const a=node("a",{href:url,download:"GUV实验条件模板.json"});
        document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),15000);
        feedback.textContent="已导出标准条件，包含各行备注。开始时间、时区和实验结果未带入。";
      }catch(e){feedback.textContent=e.message}
    };
    file.onchange=async()=>{
      const selected=file.files?.[0];file.value="";if(!selected)return;
      try{
        if(selected.size>5*1024*1024)throw Error("模板文件过大。请选择单个实验或条件模板。");
        const raw=JSON.parse(await selected.text());
        const data=raw?.schema===schema?raw:raw?.data?.template;
        if(data?.schema!==schema)throw Error("请选择标准条件模板或单个含模板的实验记录 JSON。");
        const valid=row=>row&&typeof row==="object"&&!Array.isArray(row)&&Object.values(row).every(v=>typeof v==="string");
        if(!valid(data.timing||{})||sections.some(k=>!Array.isArray(data[k])||data[k].length>500||!data[k].every(valid)))
          throw Error("条件表缺少字段或包含错误的列类型。");
        const next=copy(data);
        // Keep the current experiment's clock when only reusing the relative time settings.
        next.timing??={};
        for(const key of ["start","timezone","note"]){
          const current=active.element.querySelector('.gex-time [data-field="'+key+'"]');
          if(current)next.timing[key]=current.value;
        }
        if(!window.confirm(window.GUVLocale?.translate("用所选模板替换相对时间、脂质、DNA、染料和渗透条件？当前实验的日期、开始时间、人员、补充条件及结果保留。")??"用所选模板替换相对时间、脂质、DNA、染料和渗透条件？当前实验的日期、开始时间、人员、补充条件及结果保留。"))return;
        const fresh=editor(next,options);
        active.element.replaceWith(fresh.element);active=fresh;
        element.dispatchEvent(new Event("input",{bubbles:true}));
        feedback.textContent="模板已带入。请核对本次通道、单位和批次，保存后生效。";
      }catch(e){feedback.textContent=e instanceof SyntaxError?"文件不是有效的 JSON。":e.message}
    };
    return {element,read:()=>active.read()};
  }
  window.GUVExperiment=Object.freeze({editor,summary,rows,copy,reusable});
})();
