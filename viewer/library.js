"use strict";

// Only explicitly selected source material goes to the desktop draft reader.
// Picking local directories and reading the result archive stay in the app.
(()=>{
  const $=id=>document.getElementById(id);
  const main=$("workspace"),newButton=$("new-experiment"),member=$("member");
  const experiment=window.GUVExperiment;
  if(!experiment){
    $("connection").textContent="模板未载入";
    main.textContent="无法载入标准实验模板。请刷新页面或从桌面重新打开项目库。";
    $("refresh").onclick=()=>location.reload();
    return;
  }
  const labels={project:"项目名称",experiment:"实验标题",author:"本次记录人",date:"实验日期",
    members:"实验成员",sample:"样本 / 编号",condition:"条件组 / 对照组",batch:"批次",replicate:"独立重复",
    instrument:"仪器 / 成像方式",protocol:"操作步骤与采集设置",notes:"特殊备注与异常",
    purpose:"实验目的",findings:"观察现象",conclusion:"解释与结论",pending:"待核对与下一步"};
  const limits={project:500,experiment:500,author:160,sample:2000,batch:500,replicate:500,instrument:2000,
    condition:10000,protocol:100000,notes:100000,purpose:100000,findings:100000,conclusion:100000,pending:100000};
  const columns={category:"分类",name:"名称",value:"数值 / 文字",unit:"单位",note:"备注 / 来源"};
  const lengths={category:500,name:500,value:10000,unit:200,note:10000};
  const tableNames={conditions:"实验条件",outcomes:"结果指标"};
  const parts=Object.keys(tableNames),related=Object.entries(experiment.related);
  function experimentDate(d){
    const t=d.template?.timing;
    return [d.date,t?.start,t?.timezone?"UTC"+t.timezone:""].filter(Boolean).join(" ")||"未填实验日期";
  }
  const words=(...values)=>values.filter(v=>v!==null&&v!==undefined&&v!=="").join(" · ");
  const distinct=list=>[...new Set(list.filter(Boolean))];
  function el(tag,attrs={},...children){
    const node=document.createElement(tag);
    for(const [k,v] of Object.entries(attrs)){
      if(v===null||v===undefined||v===false)continue;
      if(k.startsWith("on"))node.addEventListener(k.slice(2),v);
      else node.setAttribute(k,v===true?"":String(v));
    }
    for(const child of children.flat())if(child!==undefined&&child!==false&&child!==null)node.append(child);
    return node;
  }
  const div=(cls,...kids)=>el("div",{class:cls},...kids);
  // Experiment text can be identical to a translated button label.
  const literal=text=>el("span",{translate:"no"},text);
  const small=text=>el("small",{},text),title=(n,text)=>el("h"+n,{},text);
  const button=(text,action,id,cls="",attrs={})=>el("button",{type:"button",id,class:cls,onclick:action,...attrs},text);
  const pill=(text,cls="")=>el("span",{class:"pill "+cls},text);
  const option=(value,label)=>el("option",{value},label);
  const notice=(msg,warn=false)=>div("notice"+(warn?" warn":""),msg);
  const panel=(...kids)=>el("section",{class:"panel"},...kids);
  const heading=(text,...kids)=>div("bar",title(2,text),div("actions",...kids));
  const kpis=items=>div("kpis",items.map(([label,value])=>div("",small(label),el("strong",{},value))));
  const fmt=x=>x==null?"—":Number(x).toLocaleString("zh-CN",{maximumFractionDigits:3});
  const when=v=>new Date(v).toLocaleString("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit",
    hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
  function today(){
    const d=new Date();
    return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
  }
  const short=id=>id?.slice(0,8)||"";
  const resultStage=r=>!r?"未附分析":r.stage==="confirmed"?"已确认统计":r.stage==="review"?"待复核":"已附分析";
  const people=d=>distinct([d.author,...d.members]);
  const nameList=text=>distinct(text.split(/[,，、;；\n]/).map(v=>v.trim()));
  const normalize=text=>text.normalize("NFKC").toLowerCase();
  let library=null,all=[],heads=[],names=[],projects=[],byVersion=new Map(),grouped=new Map(),contributors=new Map(),searchCache=new Map();
  let project="",person="",query="",busy=false,dirty=false,editor=false,toastTimer;
  function toast(text){
    clearTimeout(toastTimer);$("toast").textContent=text;
    toastTimer=setTimeout(()=>$("toast").textContent="",4200);
  }
  function banner(text){
    $("banner").textContent=text;
    $("banner").hidden=!text;
  }
  function lock(state){
    busy=state;
    for(const control of [$("refresh"),newButton,member,...$("projects").querySelectorAll("button")])
      control.disabled=state||editor||(!library&&control!==$("refresh"));
    main.inert=state;
  }
  function scrollTop(){
    document.documentElement.scrollTop=0;document.body.scrollTop=0;
    main.focus({preventScroll:true});
  }
  async function api(action,data={}){
    let response,json;
    try{
      response=await fetch("library-api",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({action,...data}),cache:"no-store"});
      json=await response.json();
    }catch{
      throw Error("暂时无法连接桌面程序。请保持本页打开，核对桌面程序和共享目录连接。");
    }
    if(!response.ok)throw Error(json?.message||"请求失败，请检查当前项目库。");
    return json;
  }
  const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  async function run(action,data,zone){
    const message=el("p",{role:"status"},"正在提交…"),bar=el("progress",{"aria-label":"任务进度"});
    let job;
    const cancel=button("取消任务",async()=>{
      cancel.disabled=true;
      try{await api("cancel",{job});message.textContent="正在取消…";}
      catch(e){message.textContent=e.message;cancel.disabled=false;}
    },"cancel-job","small");
    zone.replaceChildren(div("busy",div("bar",message,cancel),bar));
    cancel.hidden=true;
    let status=await api(action,data);
    job=status.job;
    while(status.status==="running"){
      cancel.hidden=false;
      message.textContent=status.message||"正在保存";
      if(status.total>0){bar.max=status.total;bar.value=status.completed||0;}
      else bar.removeAttribute("value");
      await pause(600);
      status=await api("status",{job});
      if(status.job!==job)throw Error("当前任务已变更，请刷新确认项目库内容。");
    }
    if(status.status!=="done")throw Error(status.message||(status.status==="cancelled"?"任务已取消。":"任务未完成。"));
    return status;
  }
  function index(data){
    library=data;all=data.records;grouped=new Map();searchCache=new Map();
    byVersion=new Map(all.map(r=>[r.version,r]));
    const parents=new Set(all.map(r=>r.parent));
    heads=all.filter(r=>!parents.has(r.version));
    for(const r of all){
      if(!grouped.has(r.recordId))grouped.set(r.recordId,[]);
      grouped.get(r.recordId).push(r);
    }
    contributors=new Map();
    for(const head of heads){
      const authors=new Set(),seen=new Set();
      for(let v=head;v&&v.recordId===head.recordId&&!seen.has(v.version);v=byVersion.get(v.parent)){
        seen.add(v.version);
        for(const n of people(v.data))authors.add(n);
      }
      contributors.set(head.version,[...authors]);
    }
    projects=distinct(heads.map(r=>r.data.project));
    names=distinct(all.flatMap(r=>people(r.data))).sort((a,b)=>a.localeCompare(b,"zh-CN"));
    if(!projects.includes(project))project="";
    if(!names.includes(person))person="";
    $("library-name").textContent=data.name;
    $("library-id").textContent=data.libraryId?"库编号 "+short(data.libraryId):"";
    $("connection").textContent="已读取 · "+new Date().toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit"});
    $("connection").classList.remove("warn");
    banner((data.warnings||[]).join("\n"));
    sidebar();
  }
  async function load(){
    if(busy||editor)return;
    lock(true);$("connection").textContent="正在读取…";
    try{
      index(await api("list"));
      home();
    }catch(e){
      $("connection").textContent="读取失败";$("connection").classList.add("warn");
      banner(e.message+(library?" 当前保留上次读取的版本。":""));
      if(!library)main.replaceChildren(div("panel empty",title(2,"项目库未载入"),
        el("p",{},"请确认共享文件夹可访问，或从桌面程序重新选择项目库。"),button("重试",load,null,"primary")));
    }finally{lock(false);}
  }
  function sidebar(){
    $("project-count").textContent=projects.length+" 个项目";
    const groupedProjects=new Map();
    for(const r of heads){
      if(!groupedProjects.has(r.data.project))groupedProjects.set(r.data.project,new Set());
      groupedProjects.get(r.data.project).add(r.recordId);
    }
    $("projects").replaceChildren(...["",...projects].map(p=>button(
      [el("strong",p?{translate:"no"}:{},p||"全部项目"),small((p?groupedProjects.get(p).size:grouped.size)+" 条实验")],
      ()=>{project=p;query="";home();},null,"",{"aria-pressed":String(project===p)}
    )));
    member.replaceChildren(option("","全部成员"),...names.map(n=>option(n,n)));
    member.value=person;
  }
  member.onchange=()=>{person=member.value;home();};
  function scoped(){
    return heads.filter(r=>(!project||r.data.project===project)&&(!person||contributors.get(r.version).includes(person)));
  }
  function matching(){
    const terms=normalize(query.trim()).split(/\s+/).filter(Boolean);
    return scoped().filter(r=>{
      if(!terms.length)return true;
      if(!searchCache.has(r.version)){
        const d=r.data;
        const text=[r.recordId,r.version,...contributors.get(r.version),...Object.keys(labels).map(k=>d[k]),
          ...related.flatMap(([k])=>(d[k]||[]).flatMap(row=>Object.values(row))),
          ...[...experiment.rows(d.template),...parts.flatMap(k=>d[k])]
            .map(row=>[...Object.values(row),row.value+row.unit].join(" ")),
          r.result?.study,...(r.result?.sources||[]),...(r.result?.channels||[]),
          ...acquisitionRows(r.result).flat(),...settingsRows(r.result).flat()].join(" ");
        searchCache.set(r.version,normalize(text));
      }
      return terms.every(term=>searchCache.get(r.version).includes(term));
    });
  }
  function versionName(r){
    const versions=grouped.get(r.recordId);
    return words("第 "+(versions.length-versions.indexOf(r))+" 次保存",r.data.author,when(r.savedAt),short(r.version));
  }
  function home(){
    editor=false;dirty=false;sidebar();lock(false);
    const records=scoped(),namesHere=distinct(records.flatMap(r=>contributors.get(r.version)));
    const search=el("input",{type:"search",id:"search",placeholder:"搜索样本、脂质、DNA、通道、结果或备注…",
      "aria-label":"搜索本页实验",value:query,oninput:e=>{query=e.target.value;display();}});
    const container=div("records"),count=small(""),exportVisible=button("导出筛选记录 CSV",()=>csv(matching()),"export-list");
    const header=div("bar",title(1,project?literal(project):"全部实验"),div("actions",exportVisible));
    const pending=library.pending;
    main.replaceChildren(header);
    if(pending){
      const saved=library.pendingRecord,origin=saved?.origin;
      const linked=origin?.libraryId===library.libraryId&&origin?byVersion.get(origin.version):null;
      const parent=linked&&linked.recordId===origin.recordId?linked:null;
      const caption=saved?words(saved.data.project,saved.data.experiment,"复核页 "+short(saved.version)):"桌面已选结果";
      main.append(div("notice bar",div("",el("strong",{},caption),
        small(words(pending.study,summaryText(pending))),
        origin&&!parent&&small("当前库未找到来源版本。保存会在这里新建独立实验。"),
        parent&&small("基于库版本 "+short(parent.version)+" 保存修订，保留其他成员的版本。")),
        button(parent?"存为本实验新版本":saved?"带入复核记录":"用此结果新建",()=>edit(parent,false,true),"new-pending","primary")));
    }
    if(!all.length){
      main.append(div("panel empty",title(2,"记录第一项实验"),el("p",{},
        "新建实验时填写项目名和成员。后续可以直接复用条件，逐次补充结果，保留每个版本。"),
        button("＋ 新建实验",()=>edit(),null,"primary")));exportVisible.hidden=true;return;
    }
    main.append(kpis([["实验记录",distinct(records.map(r=>r.recordId)).length],["成员",namesHere.length],
      ["已附分析的实验",distinct(records.filter(r=>r.result).map(r=>r.recordId)).length]]),
      div("bar",search,count),container);
    function display(){
      const rows=matching();exportVisible.disabled=!rows.length;
      count.textContent="匹配 "+rows.length+" 个当前版本";
      container.replaceChildren();
      if(!rows.length){
        container.append(div("empty",title(2,"没有匹配的实验"),button("清除筛选",()=>{
          project=person=query="";home();
        },null,"link")));return;
      }
      const seen=new Set(),multi=new Set();
      for(const r of heads){if(seen.has(r.recordId))multi.add(r.recordId);seen.add(r.recordId);}
      for(const r of rows){
        const d=r.data;
        container.append(button([
          el("div",{translate:"no"},el("strong",{},d.experiment),small(words(d.project,d.sample,d.condition))),
          el("div",{class:"member",translate:"no"},d.author,small(words(d.members.filter(n=>n!==d.author).join("、"),d.instrument))),
          div("date",small(experimentDate(d)),pill(resultStage(r.result),r.result?"":"soft"),
            multi.has(r.recordId)&&pill("并行版本","warn"),person&&!people(d).includes(person)&&pill("历史参与")),
          el("span",{class:"arrow","aria-hidden":"true"},"›")
        ],()=>detail(r),null,"record",{"data-version":r.version}));
      }
    }
    display();
  }
  function table(headers,values,cls=""){
    return div("scroll",el("table",{class:cls},
      el("thead",{},el("tr",{},headers.map(h=>el("th",{scope:"col"},h)))),
      el("tbody",{},values.map(row=>el("tr",{},row.map(cell=>el("td",{},cell??"—")))))));
  }
  function metadata(entries){
    return el("dl",{},entries.map(([key,value])=>div("",el("dt",{},key),el("dd",{},value||"—"))));
  }
  function summaryText(a){
    if(!a)return "未附结果";
    return words(resultStage(a),fmt(a.fields)+" 个视野",fmt(a.frames)+" 个视野帧",
      fmt(a.observations)+" 条球帧观测",a.selected!=null?fmt(a.selected)+" 条入选观测":"");
  }
  function trail(text,fn){
    return div("trail",button("‹ "+text,fn,null,"link"));
  }
  const settingNames={trackingFit:"追踪拟合",trackingStrength:"追踪力度",shapeMode:"形状统计",regionWidths:"膜区宽度",
    regionCalibration:"智能分界依据",regionPolicy:"逐视野分界与小球自适应",
    cohort:"入组范围",stability:"稳定程度",relink:"断轨接回",clearStrictness:"单球筛选力度",clearOnly:"仅清晰单球",
    eventDetection:"事件识别",quality:"质量偏好",topN:"质量优选",strategy:"识别策略",ranges:"大小范围"};
  const fieldSettings={key:"视野编号",format:"格式",locator:"定位通道",strategy:"分割模式",boundary:"面积边界",
    tracking:"追踪方案",signalUnit:"信号单位"};
  function acquisitionRows(a){
    return Object.entries(a?.acquisition||{}).flatMap(([name,details])=>Object.entries(details)
      .map(([key,values])=>[name,key,Array.isArray(values)?values.join("、"):String(values)]));
  }
  function settingsRows(a){
    const data=Object.entries(a?.parameters||{});
    if(a?.eventCounts!=null)data.push(["事件计数",a.eventCounts]);
    return data.filter(([,v])=>v!=null).map(([k,v])=>[settingNames[k]||k,
      k==="topN"?GUVRankingRule.ruleLabel(v):
      typeof v==="object"?JSON.stringify(v,null,2):typeof v==="boolean"?(v?"是":"否"):String(v)]);
  }
  function resultDetail(r){
    const a=r.result;
    if(!a)return notice("尚未关联分析结果。从桌面选中已分析的结果项目后，在此实验点「修订记录」即可关联。");
    const zone=div(""),action=button("恢复到本机",async()=>{
      if(busy)return;
      lock(true);main.inert=false;
      const controls=Array.from(main.querySelectorAll("button,select"));
      controls.forEach(control=>control.disabled=true);
      try{
        const reply=await run("restore",{version:r.version},zone);
        zone.replaceChildren(notice(words(reply.message||"已恢复到本机",reply.output)));
        if(library.canOpenReview)zone.append(button("打开取回的复核",async()=>{
          try{const opened=await api("review",{job:reply.job});toast(opened.message)}
          catch(error){toast(error.message)}
        },"open-restored","primary"));
      }catch(e){zone.replaceChildren(notice(e.message,true));}
      finally{lock(false);controls.forEach(control=>control.disabled=false);}
    },"restore","primary");
    const holder=div("",heading(a.study,action),small(words(resultStage(a),a.software?"GUV Studio "+a.software:"",
      Number.isFinite(a.bytes)?fmt(a.bytes/1048576)+" MiB":"")));
    const acquisition=acquisitionRows(a),settings=settingsRows(a);
    const fieldRows=(a.summary||[]).map(f=>Object.keys(fieldSettings).map(k=>f[k]||"—"));
    return panel(holder,zone,kpis([["视野",fmt(a.fields)],["视野帧",fmt(a.frames)],
      ["球帧观测",fmt(a.observations)],["入选观测",fmt(a.selected)]]),
      metadata([["原始文件",a.sources?.join("、")],["通道",a.channels?.join("、")],["归档编号",a.archiveId]]),
      !!a.summary?.length&&table(["视野","帧数","球帧观测","入选观测","有效直径数","平均等效直径"],a.summary.map(f=>[
        f.field,fmt(f.frames),fmt(f.observations),fmt(f.selected),fmt(f.diameterCount),
        f.diameter==null?"—":fmt(f.diameter)+" "+f.unit
      ]),"complex"),a.diameterBasis&&small(a.diameterBasis),small("同一编号在多帧出现会计作多条观测。空白数据以 — 表示。"),
      fieldRows.some(row=>row.slice(1).some(v=>v!=="—"))&&el("details",{},el("summary",{},"各视野定位与追踪方案"),
        table(Object.values(fieldSettings),fieldRows,"complex")),
      !!acquisition.length&&el("details",{},el("summary",{},"各通道成像参数"),small("每项最多展示 6 个不同的值。"),
        table(["通道","参数","记录值"],acquisition)),
      !!settings.length&&el("details",{},el("summary",{},"分析参数与事件记录"),table(["项目","归档值"],settings)));
  }
  const rowText=row=>Object.keys(columns).map(k=>row[k]||"").join(" / ");
  function compare(left,right){
    const changes=[];
    for(const key of Object.keys(labels)){
      const values=[left,right].map(r=>key==="members"?r.data.members.join("、"):(r.data[key]||""));
      if(values[0]!==values[1])changes.push([labels[key],...values]);
    }
    for(const [key,spec] of related){
      const pair=[left,right].map(r=>r.data[key]||[]);
      for(let i=0;i<Math.max(...pair.map(rows=>rows.length));i++){
        const cells=pair.map(rows=>Object.keys(spec.labels).map(k=>rows[i]?.[k]||"").join(" / "));
        if(cells[0]!==cells[1])changes.push([spec.title+" · "+(i+1),...cells]);
      }
    }
    const templateRows=[left,right].map(r=>experiment.rows(r.data.template));
    const group=row=>row.category==="实验时间"?row.category+" · "+row.name:row.category;
    for(const name of distinct(templateRows.flatMap(list=>list.map(group)))){
      const [x,y]=templateRows.map(list=>list.filter(row=>group(row)===name));
      for(let i=0;i<Math.max(x.length,y.length);i++){
        const a=x[i]?rowText(x[i]):"",b=y[i]?rowText(y[i]):"";
        if(a!==b)changes.push([name+(Math.max(x.length,y.length)>1?" · 第 "+(i+1)+" 行":""),a,b]);
      }
    }
    for(const key of parts){
      const x=left.data[key],y=right.data[key];
      for(let i=0;i<Math.max(x.length,y.length);i++){
        const a=x[i]?rowText(x[i]):"",b=y[i]?rowText(y[i]):"";
        if(a!==b)changes.push([tableNames[key]+" · 第 "+(i+1)+" 行",a,b]);
      }
    }
    if(left.result?.archiveId!==right.result?.archiveId)changes.push(["分析版本",...[left,right].map(r=>
      words(r.result?.study,summaryText(r.result),short(r.result?.archiveId)))]);
    return changes.length?table(["字段","对照版本","当前查看"],changes,"compare"):notice("实验字段和关联分析相同。");
  }
  function history(r){
    const versions=grouped.get(r.recordId),others=versions.filter(v=>v!==r);
    const list=panel(title(2,"保存历史"),small("每次修订都保留父版本。并行版本可分别查看和继续修订。"),
      table(["保存人","保存时间","版本","来源版本",""],versions.map(v=>[
        literal(v.data.author),when(v.savedAt),short(v.version),v.parent?short(v.parent):"初始",
        r===v?pill("正在查看"):button("查看",()=>detail(v,"history"),null,"small",{"data-history":v.version})
      ]),"complex"));
    if(!others.length)return list;
    const select=el("select",{id:"compare","aria-label":"选择对照版本"},others.map(v=>option(v.version,versionName(v))));
    select.value=others.find(v=>v.version===r.parent)?.version||others[0].version;
    const diff=div("");
    select.onchange=()=>diff.replaceChildren(compare(byVersion.get(select.value),r));
    select.onchange();
    return div("",panel(heading("仅看差异",select),small("条件和指标按行对照。对比不会改动任何版本。"),diff),list);
  }
  function detail(r,tab="data"){
    if(busy)return;
    dirty=false;editor=false;lock(false);sidebar();
    const d=r.data,versions=grouped.get(r.recordId),branches=heads.filter(v=>v.recordId===r.recordId);
    const visible=div("");
    const switcher=el("select",{id:"version","aria-label":"查看版本",onchange:e=>detail(byVersion.get(e.target.value),tab)},
      versions.map(v=>option(v.version,versionName(v))));
    switcher.value=r.version;
    const tabs=div("tabbar");
    main.replaceChildren(trail("返回实验列表",home),
      div("bar",title(1,literal(d.experiment)),div("actions",button("复制条件新建",()=>edit(r,true),"copy-record"),
        button("修订记录",()=>edit(r),"edit-record","primary"))),
      div("facts",literal(words(d.project,experimentDate(d),d.condition)),pill(resultStage(r.result),r.result?"":"soft")),
      div("bar",small("实验 "+short(r.recordId)),div("actions",small("查看版本"),switcher)));
    if(branches.length>1)main.append(notice("这条实验有 "+branches.length+" 个并行版本。进入「版本对比」核对差异，避免重复统计。",true));
    if(!branches.includes(r))main.append(notice("当前是历史版本。基于本版修订将另存为新分支。",true));
    main.append(tabs,visible);
    function show(key){
      tab=key;
      tabs.replaceChildren(...[["data","条件与记录"],["results","结果与分析"],["history","版本对比 · "+versions.length],
        ["export","导出"]].map(([k,label])=>button(label,()=>show(k),"tab-"+k,"",{"aria-pressed":String(key===k)})));
      visible.replaceChildren();
      const fields=(header,keys)=>panel(title(2,header),metadata(keys.map(k=>[labels[k],literal((k==="members"?d.members.join("、"):d[k])||"—")])));
      const section=k=>panel(title(2,tableNames[k]),d[k].length?
        table(Object.values(columns),d[k].map(row=>Object.keys(columns).map(c=>literal(row[c]))),"complex"):small("尚未填写"));
      const prose=k=>panel(title(2,labels[k]),div("prose",d[k]?literal(d[k]):"尚未填写"));
      if(key==="data"){
        visible.append(fields("实验信息",["author","members","date","sample","batch","replicate","instrument","condition"]),
          ...(d.purpose?[prose("purpose")]:[]),
          ...related.filter(([k])=>d[k]?.length).map(([k,spec])=>panel(title(2,spec.title),
            table(Object.values(spec.labels),d[k].map(row=>Object.keys(spec.labels).map(c=>literal(row[c]))),"complex"))),
          panel(title(2,"标准实验模板"),experiment.summary(d.template)),
          section("conditions"),prose("protocol"),prose("notes"));
      }else if(key==="results")visible.append(resultDetail(r),section("outcomes"),prose("findings"),prose("conclusion"),prose("pending"));
      else if(key==="history")visible.append(history(r));
      else visible.append(panel(title(2,"导出当前版本"),small(versionName(r)),
        el("p",{class:"prose"},"CSV 按模板、条件、手填指标和视野摘要逐行保存。JSON 保留完整字段和版本信息，适合交给 AI 读取。"),
        div("row",button("实验记录 CSV",()=>csv([r]),"export-one","primary"),
          button("当前版本 JSON",()=>json(r),"export-json"),
          button("全部版本 JSON",()=>json(versions),"export-history")),
        el("p",{class:"hint"},"以上导出不含图像与逐球明细。查看完整分析请到「结果与分析」恢复本机副本。")));
    }
    show(tab);scrollTop();
  }
  function edit(r=null,copy=false,fromReview=false){
    if(busy||editor)return;
    editor=true;dirty=false;lock(false);
    const revision=r&&!copy,prior=r?.data,pending=library.pending;
    const values=revision?{...prior,author:library.author||""}:
      {project,author:library.author||"",date:"",members:[],conditions:[],outcomes:[]};
    if(copy)for(const k of ["project","members","sample","condition","instrument","conditions","protocol","purpose"])values[k]=prior[k];
    if(copy)values.template=experiment.copy(prior.template);
    if(fromReview&&library.pendingRecord)Object.assign(values,library.pendingRecord.data);
    const zone=el("div",{id:"form-status",role:"status"},"* 为必填项。共享范围由文件夹权限决定。");
    const form=el("form",{id:"library-form",autocomplete:"off"});
    const fields=el("fieldset"),controls={},otherTables={};
    function changed(){dirty=true;}
    form.addEventListener("input",changed);
    form.addEventListener("change",changed);
    const lists=div("");
    function suggestions(key,items){
      const id="opts-"+key;
      lists.append(el("datalist",{id},distinct(items).slice(0,500).map(text=>option(text,text))));
      return id;
    }
    const suggestionsFor={
      project:suggestions("project",projects),author:suggestions("author",names)
    };
    for(const k of ["instrument","condition","sample","batch"])suggestionsFor[k]=suggestions(k,all.map(v=>v.data[k]));
    function field(k,placeholder="",cls="",rows=0){
      const must=["project","experiment","author"].includes(k);
      const input=el(rows?"textarea":"input",{type:rows?null:k==="date"?"date":"text",rows:rows||null,
        id:"f-"+k,list:suggestionsFor[k],required:must,maxlength:limits[k],placeholder});
      input.value=k==="members"?values.members.join("、"):values[k]||"";
      controls[k]=input;input.oninput=()=>input.setCustomValidity("");
      return el("label",{class:cls},el("span",{},labels[k],must&&el("b",{class:"required"}," *")),input);
    }
    const members=field("members","多个姓名用顿号或逗号分隔","span2");
    if(names.length){
      const chips=div("chips",names.slice(0,14).map(n=>button("＋ "+n,()=>{
        const input=$("f-members");
        input.value=distinct([...nameList(input.value),n]).join("、");changed();
      })));
      members.append(chips);
    }
    function rowEditor(kind){
      const isCondition=kind==="conditions",body=el("div",{id:kind});
      const past=all.flatMap(v=>v.data[kind]);
      const categories=isCondition?["样本","处理","时间","环境","成像","分析设置"]:["数量","尺寸","形状","荧光","事件","质量控制"];
      const listsByKey={
        category:suggestions(kind+"-categories",[...categories,...past.map(row=>row.category)]),
        name:suggestions(kind+"-names",past.map(row=>row.name)),
        unit:suggestions(kind+"-units",["µm","µm²","s","min","h","°C","%","px","a.u.",...past.map(row=>row.unit)])
      };
      function add(data={},focus=false){
        if(body.childElementCount>=500){toast("每个表最多可填写 500 行。");return;}
        const row=div("entry");
        for(const [key,label] of Object.entries(columns)){
          const input=el(["value","note"].includes(key)?"textarea":"input",{"data-col":key,
            list:listsByKey[key],maxlength:lengths[key],placeholder:key==="name"?(isCondition?"条件名":"指标名"):""});
          input.value=data[key]||"";
          row.append(el("label",{},label+(key==="name"?" *":""),input));
        }
        row.oninput=()=>row.querySelector('[data-col="name"]').setCustomValidity("");
        row.append(button("×",()=>{row.remove();changed();},null,"",{"aria-label":"移除此行",title:"移除此行"}));
        body.append(row);
        if(focus)row.querySelector('[data-col="name"]').focus();
      }
      otherTables[kind]={list:body,insert:add};
      for(const row of values[kind])add(row);
      return panel(heading(isCondition?"其他实验条件":tableNames[kind],button(isCondition?"＋ 添加条件":"＋ 添加指标",()=>add({},true),"add-"+kind)),
        small(isCondition?"补充标准模板以外的条件。旧记录中已有的自定义条件也保留在这里。":"按指标记录数值或文字。备注中可注明统计范围、时间点和来源。"),body);
    }
    const choices=div("choices");
    function choice(value,name,hint,checked){
      choices.append(el("label",{class:"choice"},el("input",{type:"radio",name:"attach",value,checked}),
        div("",el("strong",{},name),small(hint))));
    }
    const inherit=revision&&r.result;
    if(inherit)choice("inherit","沿用本版分析",words(inherit.study,summaryText(inherit)),!fromReview);
    if(pending)choice("pending","附上桌面所选结果",words(pending.study,summaryText(pending)),fromReview||!inherit&&!copy);
    choice("none","仅保存文字与表格","以后可在修订时关联分析。",!inherit&&(!pending||copy));
    const bind=el("input",{id:"bind-review",type:"checkbox",checked:fromReview||!library.pendingRecord});
    if(pending){
      const holder=el("label",{class:"choice"},bind,div("",el("strong",{},"同时更新本机复核页的实验记录"),
        small("在当前分析目录保存此版条件与项目库来源。已打开的复核页可点「重新载入」。")));
      const sync=()=>{holder.hidden=!choices.querySelector('input[value="pending"]').checked};
      choices.append(holder);choices.addEventListener("change",sync);sync();
    }
    function leave(){
      if(busy||(dirty&&!window.confirm(window.GUVLocale?.translate("放弃本次未保存的编辑？")??"放弃本次未保存的编辑？")))return;
      if(r)detail(r);else home();
    }
    const save=el("button",{id:"save",type:"submit",class:"primary"},revision?"保存新版本":"保存实验");
    const cancel=button("取消",leave,"cancel-edit");
    const dateField=field("date");dateField.htmlFor="f-date";
    dateField.querySelector("span").append(button("今天",()=>{
      controls.date.value=today();controls.date.dispatchEvent(new Event("input",{bubbles:true}));
    },null,"link today"));
    const template=experiment.reusable(values.template,{
      channels:distinct([...(pending?.channels||[]),...(r?.result?.channels||[])]),
      dateInput:dateField.querySelector("input")
    });
    const info=panel(title(2,"基本信息"),
      div("grid",field("project","选已有项目或输入新名称"),field("experiment","为这次实验起一个可检索的名称","span2"),
        field("author","输入或选择姓名"),dateField,field("instrument"),members,field("sample"),
        field("purpose","希望比较什么？需要回答哪个问题？","wide",2),
        field("condition","如对照组","",2),field("batch"),field("replicate","如 R1")));
    const links=experiment.links(values,()=>{
      const selected=choices.querySelector('input[name="attach"]:checked').value;
      return (selected==="pending"?pending:selected==="inherit"?r?.result:null)?.summary||[];
    });
    choices.addEventListener("change",links.update);
    const groups=panel(links.sections.groups),sources=panel(links.sections.sources);
    const methods=panel(title(2,"标准实验模板"),template.element);
    const protocols=panel(el("details",{open:!!(values.protocol||values.notes)},el("summary",{},"操作步骤、采集设置与备注"),
        div("grid",field("protocol","可粘贴操作流程、时间线、参数和原始数据位置","wide",5),
          field("notes","偏差、异常、排除原因及补充信息","wide",3))));
    const results=panel(title(2,"观察与结论"),div("grid",field("findings","记录各组、各时间点的实际观察","wide",3),
      field("conclusion","注明哪些是推测，哪些有数据支持。","wide",3),
      field("pending","还需核对的编号、条件或问题","wide",2)));
    const bindPanel=panel(title(2,"关联分析"),choices,small(pending?"归档包含分析文件和预览图。显微原图请另行保存。":
      "如需归档新结果，请在桌面程序选择分析项目后打开项目库。"));
    const conditions=rowEditor("conditions"),outcomes=rowEditor("outcomes");
    const intake=experiment.intake({online:true,labels,fields:controls,template,otherTables:{...otherTables,...links.tables}});
    fields.append(experiment.jumpLinks([["概况",info],["分组与视野",groups],["实验条件",methods],["观察与结论",results],["记录来源",sources]]),
      intake,info,bindPanel,groups,methods,conditions,protocols,results,outcomes,sources);
    form.append(fields,lists,div("savebar bar",zone,div("actions",cancel,save)));
    main.replaceChildren(trail("取消并返回",leave),title(1,revision?"修订实验":copy?"复制条件新建实验":"新建实验"));
    if(r)main.append(notice(revision?"基于 "+versionName(r)+" 修订。原版本会保留。":
      "已复制目的、成员和实验条件。请核对新日期和样本。视野分组、来源和结果未带入。"));
    main.append(form);scrollTop();
    function collect(){
      const data={};
      for(const key of Object.keys(labels)){
        const input=$("f-"+key),v=input.value.trim();
        if(input.required&&!v){input.setCustomValidity("请填写"+labels[key]);input.reportValidity();return null;}
        data[key]=key==="members"?nameList(v):v;
      }
      try{data.template=template.read();Object.assign(data,links.read())}
      catch(error){zone.replaceChildren(el("span",{class:"error",role:"alert"},error.message));return null;}
      for(const kind of parts){
        data[kind]=[];
        for(const row of $(kind).children){
          const values=Object.fromEntries(Array.from(row.querySelectorAll("[data-col]"),x=>[x.dataset.col,x.value.trim()]));
          if(!Object.values(values).some(Boolean))continue;
          if(!values.name){
            const name=row.querySelector('[data-col="name"]');
            name.setCustomValidity("请为此行填写名称。");name.reportValidity();return null;
          }
          data[kind].push(values);
        }
      }
      return data;
    }
    form.onsubmit=async e=>{
      e.preventDefault();
      if(busy)return;
      const data=collect();
      if(!data)return;
      const attach=form.querySelector('input[name="attach"]:checked').value;
      lock(true);main.inert=false;fields.disabled=save.disabled=cancel.disabled=true;
      try{
        const params={data,parent:revision?r.version:null,attach};
        if(attach==="pending"&&bind.checked)params.bindBase=library.pendingRecord?.version??null;
        const reply=await run("save",params,zone);
        const saved=reply.record;
        if(!saved)throw Error("未收到保存版本。请先刷新确认，避免重复保存。");
        dirty=false;
        zone.textContent="已保存，正在读取更新…";
        let updated;
        try{updated=await api("list");}catch{
          updated={...library,author:data.author,warnings:["保存成功，重新读取项目库失败。请稍后刷新。"]};
        }
        if(!updated.records.some(v=>v.version===saved.version))updated.records=[saved,...updated.records];
        index(updated);lock(false);
        detail(byVersion.get(saved.version),attach==="pending"?"results":"data");
        if(reply.warning)banner(words(reply.warning,...(updated.warnings||[])));
        toast("已保存 · "+short(saved.version));
      }catch(error){
        fields.disabled=save.disabled=cancel.disabled=false;
        lock(false);
        zone.replaceChildren(el("span",{class:"error",role:"alert"},error.message));
      }
    };
  }
  function download(name,type,text){
    const href=URL.createObjectURL(new Blob([text],{type}));
    const link=el("a",{href,download:"GUV-"+name,hidden:true});
    document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(href),30000);
  }
  function json(records){
    const r=Array.isArray(records)?records[0]:records;
    download(short(r.recordId)+"-"+(Array.isArray(records)?"全部版本":short(r.version))+".json",
      "application/json;charset=utf-8",JSON.stringify(records,null,2));
  }
  function cell(value){
    let text=String(value??"");
    // CSV is intended for spreadsheets. JSON keeps the original strings for round-trips.
    if(/^[\s\x00-\x1f]*[=+@\-]/.test(text.normalize("NFKC"))&&!/^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(text))text="'"+text;
    return '"'+text.replaceAll('"','""')+'"';
  }
  function csv(records){
    const prose=["purpose","protocol","notes","findings","conclusion","pending"];
    const keys=Object.keys(labels).filter(k=>!prose.includes(k)),fields=Object.keys(columns);
    const lines=[["实验编号","版本","来源版本","保存时间",...keys.map(k=>labels[k]),"分析项目","阶段","归档编号",
      "类型",...Object.values(columns),"视野","视野帧数","球帧观测","入选观测","平均等效直径","直径单位","有效直径数","直径统计口径",
      ...Object.values(fieldSettings),"组名","样本编号","组内条件","关联视野","文件或记录名","页码或位置"]];
    for(const r of records){
      const d=r.data,a=r.result;
      const meta=[r.recordId,r.version,r.parent,r.savedAt,...keys.map(k=>k==="members"?d.members.join("、"):d[k]),
        a?.study,resultStage(a),a?.archiveId];
      const n=lines.length;
      for(const k of prose)if(d[k])lines.push([...meta,"实验记录","",labels[k],d[k]]);
      for(const [k,spec] of related)for(const row of d[k]||[]){
        const line=[...meta,spec.title,"","","","",row.note];
        const offset=lines[0].length-(k==="groups"?6:2);
        Object.keys(spec.labels).filter(key=>key!=="note").forEach((key,i)=>line[offset+i]=row[key]);
        lines.push(line);
      }
      for(const row of experiment.rows(d.template))lines.push([...meta,"标准实验模板",...fields.map(f=>row[f])]);
      for(const k of parts)for(const row of d[k])lines.push([...meta,tableNames[k],...fields.map(f=>row[f])]);
      for(const row of a?.summary||[])lines.push([...meta,"视野摘要",...fields.map(()=>""),row.field,row.frames,
        row.observations,row.selected,row.diameter,row.unit,row.diameterCount,a.diameterBasis,
        ...Object.keys(fieldSettings).map(k=>row[k])]);
      for(const entry of acquisitionRows(a))lines.push([...meta,"成像参数",...entry]);
      for(const [key,value] of settingsRows(a))lines.push([...meta,"分析参数","",key,value]);
      if(n===lines.length)lines.push([...meta,"实验记录"]);
    }
    download((records.length===1?short(records[0].version):today())+".csv","text/csv;charset=utf-8",
      "\ufeff"+lines.map(row=>Array.from({length:lines[0].length},(_,i)=>cell(row[i])).join(",")).join("\r\n")+"\r\n");
  }
  newButton.onclick=()=>edit();
  $("refresh").onclick=load;
  window.addEventListener("beforeunload",e=>{
    if(dirty||busy&&editor){e.preventDefault();e.returnValue="";}
  });
  load();
})();
