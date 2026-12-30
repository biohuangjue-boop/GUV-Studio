// Bind the standard notebook to this exact saved analysis, independent of filter drafts.
"use strict";
window.GUVExperimentReview = function(study,flow) {
  const $=id=>document.getElementById(id), host=$("experiment"), tab=$("experiment-tab");
  if(!host || !tab || !window.GUVExperiment || window.self!==window.top)return null;
  const standard=window.GUVExperiment;
  const labels={project:"项目名称",experiment:"实验标题",author:"记录人",date:"实验日期",members:"实验成员",
    sample:"样本编号",batch:"批次",replicate:"独立重复",condition:"条件组 / 对照组",instrument:"仪器或成像方式",
    protocol:"操作步骤与采集设置",notes:"特殊备注、异常与排除原因",purpose:"实验目的",findings:"观察现象",conclusion:"解释与结论",pending:"待核对与下一步"};
  const hints={project:"填写项目库中的项目名",experiment:"本次实验或数据组",author:"署名",members:"多人用顿号分开",
    sample:"例如 A01",replicate:"例如 R1",notes:"如时间偏移、渗透条件变化或缺测原因",
    purpose:"希望比较什么？需要回答哪个问题？",findings:"写下实测现象，注明时间点和统计范围",
    conclusion:"注明哪些是推测，哪些有数据支持。",pending:"还需核对的编号、条件或问题"};
  const columns={category:"分类",name:"名称",value:"数值 / 文字",unit:"单位",note:"备注 / 来源"};
  const channels=[...new Set(study.fields.flatMap(f=>(f.channels||[]).map(c=>c.name)
    .concat([f.membraneLabel,f.egfpLabel])).filter(Boolean))];
  const phase=flow.stage==="trial"?"试跑":flow.confirmed?"已确认统计":"待复核";
  const short=value=>value?.slice(0,8)||"";
  const el=(tag,cls,...children)=>{
    const item=document.createElement(tag);
    if(cls)item.className=cls;
    for(const child of children.flat())if(child!=null)item.append(child);
    return item;
  };
  const div=(cls,...children)=>el("div",cls,...children),small=t=>el("small","",t);
  const button=(id,text,fn,cls="soft")=>{
    const b=el("button",cls,text);b.type="button";if(id)b.id=id;b.onclick=fn;return b;
  };
  const link=(text,target)=>{const a=el("a","",text);a.href=target;a.target="_blank";a.rel="noopener";return a};
  const section=(name,...items)=>el("section","ex-card",el("h3","",name),...items);
  function download(obj,name){
    const url=URL.createObjectURL(new Blob([JSON.stringify(obj,null,2)],{type:"application/json;charset=utf-8"}));
    const a=link(name,url);a.download=name;document.body.append(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),15000);
  }
  async function api(post){
    const options={cache:"no-store"};
    if(post)Object.assign(options,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(post)});
    let response,data;
    try{response=await fetch("review-api/experiment",options);data=await response.json();}
    catch{throw Error("连接中断。请保持桌面程序运行，保存前先确认最新版本。")}
    if(!response.ok)throw Error(data.message||"无法读取实验记录。");
    return data;
  }
  let record=null,canArchive=false,loaded=false,busy=false,dirty=false,status,form,save,archive,reset,info,version,component;
  const fields={},lists={},otherTables={};let links;
  function notice(text,error=false){
    status.textContent=text;status.classList.toggle("ex-error",error);
  }
  function state(){
    tab.textContent="实验与条件"+(dirty?" · 未保存":"");
    save.disabled=busy||!flow.online||(!dirty&&!!record);
    archive.disabled=busy||dirty||!record;
    reset.disabled=busy;
    version.textContent=record?"本地版本 "+short(record.version)+" · "+new Date(record.savedAt).toLocaleString("zh-CN"):"尚未填写";
    info.textContent=record?.origin?"来源库 "+short(record.origin.libraryId)+" · 库版本 "+short(record.origin.version):
      "独立记录 · 保存在当前分析目录";
  }
  function mark(){
    if(!dirty){dirty=true;notice("有未保存的修改。切换页签会保留输入。");state()}
  }
  function input(key,value){
    const lines=["condition","purpose","notes","protocol","findings","conclusion","pending"].includes(key);
    const field=el(lines?"textarea":"input");
    field.id="ex-"+key;
    if(key==="date")field.type="date";
    if(lines)field.rows=key==="condition"?1:3;
    field.required=["project","author","experiment"].includes(key);
    field.maxLength=key==="condition"?10000:lines?100000:({author:160,sample:2000,condition:10000,instrument:2000,members:40500}[key]||500);
    field.placeholder=hints[key]||"";
    field.value=key==="members"?(value||[]).join("、"):value??"";
    fields[key]=field;
    return el("label",lines&&key!=="condition"?"ex-wide":"",el("span","",labels[key]+(field.required?" *":"")),field);
  }
  function rows(key,existing){
    const list=div("ex-list");lists[key]=list;
    function add(item={},focus=false){
      if(list.childElementCount>=500){notice("每张补充表最多 500 行。",true);return}
      const row=div("ex-row");
      for(const [k,label] of Object.entries(columns)){
        const box=el(["value","note"].includes(k)?"textarea":"input");
        box.value=item[k]??"";box.dataset.col=k;box.maxLength=["value","note"].includes(k)?10000:k==="unit"?200:500;
        if(box.tagName==="TEXTAREA")box.rows=2;
        row.append(el("label","",label,box));
      }
      const remove=button(null,"移除",()=>{row.remove();mark()});
      row.append(remove);list.append(row);
      if(focus){mark();row.querySelector('[data-col="name"]').focus()}
    }
    otherTables[key]={list,insert:add};
    for(const item of existing||[])add(item);
    return div("ex-extra",list,button("ex-add-"+key,key==="conditions"?"+ 其他条件":"+ 结果指标",()=>add({},true)));
  }
  function collect(){
    const data=Object.fromEntries(Object.keys(labels).map(k=>[k,fields[k].value.trim()]));
    data.members=[...new Set(data.members.split(/[,，、;；\n]/).map(s=>s.trim()).filter(Boolean))];
    data.template=component.read();Object.assign(data,links.read());
    for(const key of Object.keys(lists)){
      data[key]=Array.from(lists[key].children,row=>{
        const obj=Object.fromEntries(Array.from(row.querySelectorAll("[data-col]"),n=>[n.dataset.col,n.value.trim()]));
        if(Object.values(obj).some(Boolean)&&!obj.name){
          row.querySelector('[data-col="name"]').focus();throw Error("请为补充条件或结果指标填写名称。")
        }
        return obj;
      }).filter(r=>r.name);
    }
    return data;
  }
  function savedSummary(){
    const frames=study.fields.reduce((s,f)=>s+f.frames.length,0);
    const first=study.fields[0],end=first.frames.at(-1)?.minute,start=first.frames[0]?.minute;
    const timing=Number.isFinite(end)&&Number.isFinite(start)&&first.frames.length>1?
      "首个视野时间跨度 "+Number((end-start).toFixed(5))+" min":"未读取到完整的首视野时间跨度";
    const nav=(id,text,page)=>button(id,text,()=>document.querySelector('[data-page="'+page+'"]').click());
    const links=div("ex-links",nav("ex-view","检查图像与追踪","viewer"),nav("ex-tables","查看图表与逐球实测","figures"),
      nav("ex-reviews","查看单帧复核意见","reviews"));
    if(flow.confirmed)links.append(link("打开正式统计 ↗","正式统计/index.html"));
    if($("acquisition-download")&&!$("acquisition-download").hidden){
      const a=link("成像参数 CSV",$("acquisition-download").href);a.download="";links.append(a);
    }
    return section("当前分析",el("b","ex-phase",phase),div("ex-id",study.study||"本次分析"),
      div("ex-counts",div("",el("b","",String(study.fields.length)),small("视野")),div("",el("b","",String(frames)),small("视野帧"))),
      small(timing),small("检测到的通道 · "+(channels.join("、")||"未标注")),links);
  }
  async function submit(){
    if(busy||!flow.online)return;
    if(!form.reportValidity())return;
    try{
      const data=collect();
      if(!data.project||!data.experiment||!data.author)throw Error("请填写项目、实验标题和记录人。");
      busy=true;state();form.inert=true;notice("正在保存当前分析的实验记录…");
      const reply=await api({action:"save",base:record?.version??null,data});
      record=reply.record;dirty=false;
      notice("已保存到本机。测量、入选和正式统计保持原样。");
    }catch(e){notice(e.message,true)}
    finally{busy=false;form.inert=false;state()}
  }
  async function push(){
    if(!record||busy||dirty||!canArchive)return;
    busy=true;state();
    try{notice((await api({action:"library",base:record.version})).message)}
    catch(e){notice(e.message,true)}
    finally{busy=false;state()}
  }
  function render(){
    const d=record?.data||{};
    const group=keys=>div("ex-grid",keys.map(k=>input(k,d[k])));
    const primary=group(["project","experiment","author","date","members","instrument","purpose","sample","condition","batch","replicate"]);
    component=standard.reusable(d.template,{channels,dateInput:fields.date});
    links=standard.links(d,()=>study.fields);
    const infoPanel=section("实验信息",primary),groupPanel=el("section","ex-card",links.sections.groups),
      standardPanel=section("标准条件",component.element,rows("conditions",d.conditions)),
      methods=section("操作与备注",group(["protocol","notes"])),
      results=section("观察与结论",small("下方是人工记录。软件计算的数值请查看图表与逐球实测。"),
        group(["findings","conclusion","pending"]),rows("outcomes",d.outcomes)),
      sources=el("section","ex-card",links.sections.sources);
    const intake=standard.intake({online:flow.online,labels,fields,template:component,otherTables:{...otherTables,...links.tables}});
    form=el("form","ex-form",standard.jumpLinks([["概况",infoPanel],["分组与视野",groupPanel],["实验条件",standardPanel],
      ["观察与结论",results],["记录来源",sources]]),intake,infoPanel,groupPanel,standardPanel,methods,results,sources);
    form.addEventListener("input",mark);form.addEventListener("change",mark);
    form.onsubmit=e=>{e.preventDefault();submit()};
    status=div("ex-status");status.id="ex-status";status.setAttribute("role","status");
    version=small("");info=small("");
    save=button("ex-save","保存实验记录",submit,"primary");
    archive=button("ex-archive","存入项目库…",push);archive.hidden=!canArchive||flow.stage==="trial";
    reset=button("ex-reload","重新载入",()=>{if(!dirty||confirm(window.GUVLocale?.translate("将放弃未保存的实验记录修改。确定载入本机已保存的版本？")??"将放弃未保存的实验记录修改。确定载入本机已保存的版本？"))load()});
    const output=button("ex-json","导出实验 JSON",()=>{
      try{
        if(!dirty&&record)download(record,"实验记录_"+short(record.version)+".json");
        else download({schema:"guv.experiment-draft.v1",base:record?.version??null,data:collect()},"实验草稿.json");
      }catch(e){notice(e.message,true)}
    });
    const toolbar=div("ex-toolbar",div("",el("h2","","实验与条件"),status),div("ex-actions",reset,output,archive,save));
    const source=section("记录版本",version,info,small("项目库只归档已保存的分析版本。手填条件和姓名会随项目副本共享。"));
    host.replaceChildren(toolbar,div("ex-body",form,el("aside","ex-side",savedSummary(),source)));
    dirty=false;
    notice(!flow.online?"离线页面可导出草稿。读取或保存项目记录请从桌面打开复核。":
      record?"已载入本机记录。修改后请先保存，再存入项目库。":"填写标 * 的三项即可保存。未知条件可留空。");
    state();
  }
  async function load(){
    if(busy)return;
    busy=true;
    if(!loaded)host.replaceChildren(div("ex-card","正在读取实验记录…"));
    else{state();form.inert=true}
    try{
      const reply=flow.online?await api():{};
      record=reply.record||null;canArchive=!!reply.canArchive;
      render();loaded=true;
    }catch(e){
      if(loaded)notice(e.message,true);
      else host.replaceChildren(div("ex-card",el("p","ex-error",e.message),button("ex-retry","重新载入",load)));
    }finally{busy=false;if(loaded){form.inert=false;state()}}
  }
  tab.hidden=false;
  window.addEventListener("beforeunload",e=>{if(dirty||busy&&loaded){e.preventDefault();e.returnValue=""}});
  for(const id of ["flow-confirm","flow-apply","flow-next"]){
    $(id)?.addEventListener("click",e=>{
      if(!dirty)return;
      e.preventDefault();e.stopImmediatePropagation();tab.click();
      notice("请先保存实验记录，或重新载入放弃修改，再创建分析版本。",true);
    },true);
  }
  return {switchPage(page){
    const selected=page==="experiment";host.hidden=!selected;
    document.body.classList.toggle("experiment-open",selected);
    if(selected&&!loaded)load();
  }};
};
