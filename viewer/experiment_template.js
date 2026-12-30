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
    const lists=div("gex-lists"),refs={},sectionsUI={},tables={};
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
      tables[key]={list,insert:r=>{insert(r);counts()}};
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
    return {element,read,tables,refs};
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
    return {element,read:()=>active.read(),table:key=>active.tables[key],timing:key=>active.refs[key]};
  }

  // Experiment-wide associations are separate from the reusable formulation.
  const related={
    groups:{title:"分组与视野",add:"添加分组",hint:"每组可关联多个视野。用逗号分隔编号，保留每组的处理条件和样本信息。",
      labels:{name:"组名",sample:"样本编号",condition:"组内条件",fields:"视野编号",note:"备注"}},
    sources:{title:"记录来源",add:"添加来源",hint:"记录原始文件、页码或实验记录编号。仅保存文字，原文件不会附在记录里。",
      labels:{name:"文件或记录名",location:"页码或位置",note:"说明"}}
  };
  const cleanIDs=s=>[...new Set(s.split(/[,，、;；\n]/).map(v=>v.trim()).filter(Boolean))];
  function links(data,getFields){
    const tables={},sections={};
    for(const [key,spec] of Object.entries(related)){
      const list=div("gex-linked-list");
      const add=node("button",{type:"button","data-add":key},spec.add);
      const box=div("gex gex-links",div("gex-head",node("h3",{},spec.title),add),small(spec.hint),list);
      box.dataset.section=key;
      sections[key]=box;
      function insert(row={},focus=false){
        if(list.childElementCount>=500)return;
        const controls={},line=div("gex-linked-entry gex-"+key);
        const del=node("button",{type:"button",class:"gex-remove",title:"移除此行","aria-label":"移除此行"},"×");
        for(const [k,title] of Object.entries(spec.labels)){
          const input=node(k==="name"||k==="sample"?"input":"textarea",{
            maxlength:k==="name"?500:k==="sample"?2000:10000,"data-field":k,rows:2,
            placeholder:k==="fields"?"01_00, 02_00":null
          });
          input.value=row[k]??"";controls[k]=input;
          line.append(node("label",{"class":"gex-"+k},node("span",{},title),input));
        }
        const changed=()=>box.dispatchEvent(new Event("input",{bubbles:true}));
        line.oninput=()=>controls.name.setCustomValidity("");
        del.onclick=()=>{line.remove();add.disabled=false;changed();add.focus();};
        line.append(del);
        if(key==="groups"){
          const choices=div("gex-choices"),picker=node("select",{"aria-label":"从分析中选择视野"});
          choices.append(picker);line.append(choices);
          function options(){
            const fields=getFields().filter(f=>f?.key),selected=cleanIDs(controls.fields.value);
            choices.hidden=!fields.length;
            picker.replaceChildren(node("option",{value:""},"从分析中选择视野"),
              ...fields.map(f=>node("option",{value:f.key,translate:"no",disabled:selected.includes(f.key)?"":null},
                join([f.key,f.label||f.field]))));
          }
          picker.onchange=()=>{
            if(!picker.value)return;
            controls.fields.value=cleanIDs(controls.fields.value+","+picker.value).join(", ");
            controls.fields.dispatchEvent(new Event("input",{bubbles:true}));
            options();
          };
          controls.fields.onchange=options;line.updateFields=options;options();
        }
        list.append(line);add.disabled=list.childElementCount>=500;
        if(focus){changed();controls.name.focus()}
      }
      for(const r of data[key]||[])insert(r);
      add.onclick=()=>insert({},true);
      tables[key]={list,insert};
    }
    function read(){
      const output={};
      for(const [k,table] of Object.entries(tables)){
        output[k]=[];
        for(const line of table.list.children){
          const row=readRow(line);
          if(!Object.values(row).some(Boolean))continue;
          if(!row.name&&!(k==="groups"?row.sample:row.location)){
            const message=k==="groups"?"请填写组名或样本编号。":"请填写文件名或来源位置。";
            const input=line.querySelector('[data-field="name"]');
            input.setCustomValidity(window.GUVLocale?.translate(message)||message);
            input.focus();input.reportValidity();throw Error(message);
          }
          if(k==="groups")row.fields=cleanIDs(row.fields).join(",");
          output[k].push(row);
        }
      }
      return output;
    }
    function update(){for(const line of tables.groups.list.children)line.updateFields()}
    return {sections,tables,read,update};
  }
  function readRow(line){
    return Object.fromEntries(Array.from(line.querySelectorAll("[data-field],[data-col]"),i=>[i.dataset.field||i.dataset.col,i.value.trim()]));
  }
  // Keep the form in one document. Quick links scroll, so hidden fields cannot block validation.
  function jumpLinks(items){
    const wrap=div("gex-jumps");
    for(const [label,target] of items){
      const jump=node("button",{type:"button"},label);
      target.classList.add("gex-destination");
      jump.onclick=()=>{target.scrollIntoView?.({block:"start"});target.tabIndex=-1;target.focus({preventScroll:true})};
      wrap.append(jump);
    }
    return wrap;
  }

  // Extraction is explicitly requested and produces suggestions only. Source documents
  // stay out of the experiment and the library. Never overwrite an existing entry.
  function intake({online,labels,fields,template,otherTables}){
    const open=node("button",{type:"button","data-record-import":"","aria-expanded":"false"},"从 PDF 或文字提取");
    const box=div("gex-intake"),wrap=div("gex gex-import");
    if(!online){wrap.hidden=true;return wrap}
    const file=node("input",{type:"file",accept:".pdf,application/pdf,.txt,text/plain","data-import-file":"","aria-label":"选择 PDF 或 TXT 文件"});
    const text=node("textarea",{rows:4,maxlength:250000,"data-import-text":"","aria-label":"粘贴实验记录",
      placeholder:"也可以粘贴文字，每行一项。例如「目的：比较两组图像」「观察：第 5 帧边缘变暗」。"});
    const start=node("button",{type:"button","data-extract":""},"预览提取结果");
    const close=node("button",{type:"button"},"取消");
    const status=node("small",{role:"status"}),preview=div("gex-preview");
    const apply=node("button",{type:"button","data-import-apply":""},"填入勾选项");
    const hint=small("仅在本机读取。先核对来源，再填入空白项。已有内容保留，保存前可修改。");
    const sample=node("details",{},node("summary",{},"查看可识别的写法"),
      node("p",{},"每行使用「字段名：内容」。分组按组名、样本、条件、视野编号、备注排列，用竖线分隔。"),
      node("p",{},"分组：对照 | A01 | 无处理 | 01_00, 02_00"));
    const target=div("gex-drop",file,text);
    const tools=div("gex-tools",start,apply,close);
    box.append(hint,target,sample,tools,preview);
    wrap.append(div("gex-head",open,status),box);
    box.hidden=apply.hidden=true;
    let generation=0;
    const show=on=>{box.hidden=!on;open.setAttribute("aria-expanded",String(on));};
    function reset(){
      generation++;preview.replaceChildren();apply.onclick=null;apply.hidden=true;start.disabled=false;
      file.disabled=text.disabled=false;status.textContent="";
    }
    function cancel(){reset();file.value=text.value="";show(false)}
    open.onclick=()=>{if(!box.hidden)cancel();else{show(true);text.focus()}};
    close.onclick=cancel;
    // A suggested value is not an edit until the user applies it.
    for(const kind of ["input","change"])wrap.addEventListener(kind,e=>e.stopPropagation());
    text.oninput=()=>{if(text.value.trim())file.value="";reset()};
    file.onchange=()=>{if(file.files?.length)text.value="";reset()};
    function render({draft={},warnings=[],evidence={}}){
      const actions=[];
      preview.replaceChildren();
      for(const warning of warnings)preview.append(node("small",{class:"gex-warning"},warning));
      const entry=(label,path,value,insert)=>{
        if(!value)return;
        const reason=insert(false);
        const choice=node("input",{type:"checkbox","data-suggestion":path});
        choice.disabled=!!reason;choice.checked=!reason;
        const info=div("gex-source",node("b",{},label),node("span",{translate:"no"},value));
        if(reason)info.append(small(reason));
        if(evidence[path])info.append(node("small",{translate:"no",class:"gex-proof"},evidence[path]));
        preview.append(node("label",{class:"gex-suggestion"},choice,info));
        actions.push({choice,insert});
      };
      const put=(refs,values)=>commit=>{
        const inputs=refs();
        if(inputs.some(i=>!i||i.value.trim()))return "已填写，保留原值";
        if(inputs.some((i,n)=>i.maxLength>=0&&values[n].length>i.maxLength))return "超出长度，请手工核对";
        if(commit)inputs.forEach((i,n)=>{
          i.value=values[n];i.dispatchEvent(new Event("input",{bubbles:true}));
        });
      };
      for(const [k,title] of Object.entries(labels)){
        const value=draft[k];
        if(k==="members"&&Array.isArray(value))entry(title,k,value.join("、"),put(()=>[fields[k]],[value.join("、")]));
        else if(typeof value==="string")entry(title,k,value,put(()=>[fields[k]],[value]));
      }
      const timing=draft.template?.timing||{};
      for(const [k,title] of Object.entries(timingLabels)){
        const value=timing[k],unit=durationUnits[k],keys=unit?[k,unit]:[k];
        if(value)entry(title,"template.timing."+k,join([value,timing[unit]]),
          put(()=>keys.map(key=>template.timing(key)),keys.map(key=>timing[key]||"")));
      }
      for(const k of [...sections,...Object.keys(otherTables)]){
        const standard=sections.includes(k),items=(standard?draft.template:draft)?.[k];
        if(!Array.isArray(items))continue;
        const title=specs[k]?.title||related[k]?.title||(k==="conditions"?"其他实验条件":"结果指标");
        const names={dyes:["name","channel"],osmotic:["side"],sources:["name","location"],
          groups:["name","sample"],conditions:["category","name"],outcomes:["category","name"]}[k]||["name"];
        items.forEach((row,index)=>{
          const path=(standard?"template.":"")+k+"."+index;
          const parts=standard?specs[k].columns.map(c=>c[0]):related[k]?Object.keys(related[k].labels):["category","name","value","unit","note"];
          entry(title,path,join(parts.map(col=>row[col])),commit=>{
            const table=standard?template.table(k):otherTables[k];
            if(!table||table.list.childElementCount>=500)return "本表已达 500 行。";
            const exists=Array.from(table.list.children).some(line=>{
              const data=readRow(line);
              return names.every(n=>(data[n]||"").toLowerCase()===(row[n]||"").trim().toLowerCase());
            });
            if(exists)return "有同名条目，保留原记录";
            if(commit)table.insert(row);
          });
        });
      }
      const update=()=>{apply.disabled=!actions.some(a=>a.choice.checked)};
      for(const a of actions)a.choice.onchange=update;
      update();apply.hidden=apply.disabled;
      status.textContent=actions.length?"核对勾选项和原文后再填入。":"未提取到字段，请检查文字格式或手工填写。";
      apply.onclick=()=>{
        // Re-evaluate at apply time. The form can change while the user reads the preview.
        let added=0,skipped=0;
        for(const a of actions)if(a.choice.checked){if(a.insert(true))skipped++;else added++}
        if(added)wrap.parentElement.dispatchEvent(new Event("input",{bubbles:true}));
        if(skipped){render({draft,warnings,evidence});status.textContent="已跳过重复项或已填项，请核对。"}
        else{cancel();status.textContent="已填入草稿，核对后请保存实验记录。";open.focus();open.scrollIntoView?.({block:"center"})}
      };
    }
    start.onclick=async()=>{
      reset();
      const selected=file.files?.[0],ticket=generation;
      if(!selected&&!text.value.trim()){status.textContent="请选择文件或粘贴文字。";return}
      start.disabled=file.disabled=text.disabled=true;status.textContent="正在本机提取…";
      try{
        let payload={text:text.value};
        if(selected){
          const pdf=/\.pdf$/i.test(selected.name);
          if(!pdf&&!/\.txt$/i.test(selected.name))throw Error("请选择 PDF 或 TXT 文件。");
          if(selected.size>(pdf?12:1)*1024*1024)throw Error("PDF 最多 12 MiB，文字最多 25 万字。");
          const content=pdf?await new Promise((resolve,reject)=>{
            const reader=new FileReader();
            reader.onload=()=>resolve(String(reader.result).split(",")[1]);
            reader.onerror=()=>reject(Error("无法读取所选文件。"));
            reader.readAsDataURL(selected);
          }):await selected.text();
          payload={name:selected.name,[pdf?"pdf":"text"]:content};
        }
        if(ticket!==generation)return;
        if(payload.text?.length>250000)throw Error("PDF 最多 12 MiB，文字最多 25 万字。");
        const reply=await fetch("experiment-import",{method:"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify(payload),cache:"no-store"});
        const result=await reply.json();if(ticket!==generation)return;
        if(!reply.ok)throw Error(result.message||"无法读取所选文件。");
        render(result);
      }catch(error){if(ticket===generation)status.textContent=error.message}
      finally{if(ticket===generation)start.disabled=file.disabled=text.disabled=false}
    };
    return wrap;
  }
  window.GUVExperiment=Object.freeze({editor,summary,rows,copy,reusable,links,related,jumpLinks,intake});
})();
