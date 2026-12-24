// The guide owns only these synthetic observations. No project or original image is opened.
(() => {
  const ui=k=>document.getElementById("lesson-"+k);
  const cells=[
    {id:"G01",d:20,x:72,y:74,first:1,whole:[1138.68,850,1053.67]},
    {id:"G02",d:14,x:210,y:52,first:1,whole:[820,720,680]},
    {id:"G03",d:6,x:174,y:132,first:1,whole:[350,410,390]},
    {id:"G04",d:18,x:300,y:112,first:3,whole:[null,null,960]}
  ];
  const frames=[1,2,3],bg=100,svg="http://www.w3.org/2000/svg";
  const tasks=[
    "载入一组图，运行全段","把最小检测直径调到 10 µm",
    "以第 2 帧入组，只向后统计","查看第 3 帧 G01 的全轮廓内平均荧光（扣背景）",
    "核对两帧的入选编号，生成统计","完成 · 你已得到同一组球的两帧读数"
  ];
  const sim=ui("cells"),buttons=[],dots=[];
  let step,t,anchor,pick,loaded;
  function shape(name,attributes){
    const e=document.createElementNS(svg,name);
    for(const [k,v] of Object.entries(attributes))e.setAttribute(k,v);
    return e;
  }
  function choose(i){
    if(step<1||step>=4)return;
    pick=i;render();
  }
  for(const [i,c] of cells.entries()){
    const g=shape("g",{role:"button","aria-label":c.id+"，直径 "+c.d+" 微米"});
    const r=c.d*2;
    const ring=shape("circle",{r,fill:"url(#cell-light)",stroke:"#a6ffd2"});
    const selected=shape("circle",{r:r+5,fill:"none",stroke:"#ffcf60","stroke-width":2});
    const name=shape("text",{y:r+18});
    name.textContent=c.id+" · "+c.d+" µm";
    const roi=shape("circle",{fill:"#b89aff",opacity:".75","pointer-events":"none"});
    g.append(ring,roi,selected,name);sim.append(g);
    g.onclick=()=>choose(i);
    g.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();choose(i);}};
    dots.push({g,roi,selected});
  }
  for(const f of frames){
    const b=document.createElement("button");
    b.type="button";b.textContent="第 "+f+" 帧";
    b.append(document.createElement("span"));
    b.onclick=()=>{t=f;if(cells[pick]?.first>t)pick=null;render();};
    ui("frames").append(b);buttons.push(b);
  }
  const threshold=()=>Number(ui("low").value);
  const mode=()=>ui("scope").value;
  const inside=f=>!["since","anchor"].includes(mode())||f>=anchor;
  const eligible=(c,f)=>inside(f)&&c.first<=f&&c.d>=threshold()&&
    (!["anchor","reference"].includes(mode())||c.first<=anchor);
  const kept=f=>cells.filter(c=>eligible(c,f));
  const value=(c,f)=>c.whole[f-1]-bg;
  function read(){
    if(pick===null)return;
    const c=cells[pick],whole=c.whole[t-1];
    const v=pick===0?{core:[200,850,1800][t-1],whole,mem:[3000,850,350][t-1],inner:[795.27,850,1183.17][t-1]}:
      {core:whole-40,whole,mem:whole+130,inner:whole-25};
    const raw=v[ui("zone").value];
    ui("id").textContent=c.id;
    ui("value").textContent=ui("net").value==="net"?raw.toFixed(2)+" − 100 = "+(raw-bg).toFixed(2):"原始均值 "+raw.toFixed(2);
  }
  function updateTask(){
    let note="",next="",ready=true;
    const fixed=anchor===2&&mode()==="anchor";
    const fluorescent=pick===0&&t===3&&ui("zone").value==="whole"&&ui("net").value==="net";
    if(step===0){
      note=loaded?"已载入 3 帧。练习跳过试跑，直接运行全段。":"点击「添加文件 · 使用模拟图」。不需要实验文件。";
      if(loaded)next="运行全段并复核";
    }else if(step===1){
      ready=threshold()===10;
      note=ready?"G03 直径只有 6 µm，已从名单中排除。它仍保留在原图上。":"拖动滑块，观察灰色轮廓与各帧入选数。此处只筛名单，不重找球。";
      next="下一步 · 选入组帧";
    }else if(step===2){
      ready=fixed;
      note=ready?"第 1 帧不计入。第 3 帧新出现的 G04 没有入组，所以仍是 2 颗。":
        t!==2?"先点击图下方的「第 2 帧」，再选择统计范围。":
        mode()==="since"?"这个选项允许 G04 加入。请改选「以本帧入组，只向后统计」。":
        "打开统计范围，选择「以本帧入组，只向后统计」。如果起点选错，先恢复逐帧选球再选。";
      next="下一步 · 查单球";
    }else if(step===3){
      ready=fluorescent;
      note=t!==3?"切换到第 3 帧，观察 G04 的轮廓。":pick!==0?"点击图中的 G01。":
        ui("zone").value!=="whole"?"在 GFP 下选择「全轮廓内平均荧光」，留意取样范围。":
        !ready?"选择「扣背景均值」，本帧球外背景 P20 为 100。":"计算正确。全轮廓内原始均值 1053.67，减去背景后为 953.67。";
      next="下一步 · 确认名单";
    }else if(step===4){
      note="第 2、3 帧均选入 G01 与 G02。确认会另存统计，原始检测记录保留。";
      next="确认当前筛选并生成统计";
    }else{
      note="每帧分别对两颗球的扣背景读数取平均。可下载练习表，或重新练习。";
    }
    ui("task").textContent=tasks[step];
    ui("note").textContent=note;
    ui("progress").textContent=step===5?"已完成":"第 "+(step+1)+" / 5 步";
    document.querySelectorAll(".lesson-progress i").forEach((bar,i)=>bar.classList.toggle("on",i<=step));
    ui("next").hidden=!next;ui("next").disabled=!ready;ui("next").textContent=next;
  }
  function render(){
    ui("import").hidden=loaded;
    ui("filter").hidden=step===0;
    ui("reading").hidden=step<3||pick===null;
    ui("low").disabled=step!==1;
    ui("scope").disabled=step!==2;
    ui("zone").disabled=ui("net").disabled=step!==3;
    ui("result").hidden=step!==5;
    ui("size").textContent=threshold()+" µm";
    ui("limits").textContent=mode()==="all"?"逐帧选球，允许新球入选。":
      "第 "+anchor+" 帧"+(mode()==="since"?"起，可加入新球。":mode()==="anchor"?"入组，之前不统计。":"入组，前后均统计。");
    ui("current").textContent=step?"第 "+t+" 帧 · "+cells.filter(c=>c.first<=t).length+" 颗检出":loaded?"样本已载入":"模拟视野";
    ui("count").textContent=step?(inside(t)?kept(t).length+" 颗入选":"统计范围外"):"";
    ui("frames").hidden=step===0;
    for(const [i,{g,roi,selected}] of dots.entries()){
      const c=cells[i],shown=c.first<=t;
      g.style.display=shown?"":"none";
      g.setAttribute("transform","translate("+(c.x+(t-1)*3)+" "+c.y+")");
      g.setAttribute("tabindex",shown&&step>0&&step<4?"0":"-1");
      g.setAttribute("aria-pressed",String(pick===i));
      g.classList.toggle("out",step>0&&!eligible(c,t));
      g.style.opacity=loaded?"1":".35";
      selected.style.display=pick===i?"":"none";
      const zone=ui("zone").value,r=c.d*2;
      roi.style.display=pick===i&&step>=3?"":"none";
      roi.setAttribute("r",zone==="whole"||zone==="mem"?r:zone==="core"?r*.48:r*.75);
      roi.setAttribute("fill",zone==="mem"?"none":zone==="inner"?"#4dd6ef":"#bfa8ff");
      roi.setAttribute("stroke",zone==="mem"?"#ffac51":"none");
      roi.setAttribute("stroke-width",5);
    }
    for(const [i,b] of buttons.entries()){
      b.setAttribute("aria-pressed",String(t===i+1));
      b.disabled=step>=4;
      b.firstElementChild.textContent=inside(i+1)?kept(i+1).length+" 颗入选":"不统计";
    }
    read();updateTask();
  }
  function results(){
    return [2,3].map(f=>{
      const values=kept(f).map(c=>value(c,f));
      return [f,values.length,...values.map(n=>n.toFixed(2)),(values.reduce((a,b)=>a+b,0)/values.length).toFixed(3)];
    });
  }
  function start(){
    step=0;t=1;anchor=1;pick=null;loaded=false;
    ui("low").value=0;ui("scope").value="all";ui("zone").value="core";ui("net").value="raw";
    ui("rows").replaceChildren();render();
  }
  ui("reset").onclick=start;
  ui("load").onclick=()=>{loaded=true;render();ui("next").focus();};
  ui("low").oninput=render;
  ui("scope").onchange=()=>{anchor=t;render();};
  ui("zone").onchange=ui("net").onchange=render;
  ui("next").onclick=()=>{
    if(ui("next").disabled||ui("next").hidden)return;
    step++;
    if(step===3)pick=null;
    if(step===4){t=3;pick=0;}
    if(step===5)for(const row of results()){
      const tr=ui("rows").insertRow();
      for(const v of row)tr.insertCell().textContent=v;
    }
    render();
    if(step===1)ui("low").focus();
    if(step===2||step===3)buttons[step-1].focus();
    if(step===5)ui("save").focus();
  };
  ui("save").onclick=()=>{
    const h=["原始帧","入选数","G01","G02","入选组均值"];
    const a=document.createElement("a");
    a.href="data:text/csv;charset=utf-8,"+encodeURIComponent("\uFEFF"+[h,...results()].map(r=>r.join(",")).join("\r\n"));
    a.download="模拟练习_GFP_全轮廓内平均荧光_扣背景.csv";a.click();
  };
  start();
})();

// This calculator never changes project calibration. Missing dimensions stay unknown.
(() => {
  const fields=["known-um","scale-pixels","object-pixels"].map(id=>document.getElementById(id));
  const result=document.getElementById("scale-answer");
  const show=v=>Number(v.toPrecision(6));
  function convert(){
    const [um,px,diameter]=fields.map(f=>f.valueAsNumber);
    const scale=um/px;
    const known=um>0&&px>0&&Number.isFinite(scale)&&scale>0;
    result.textContent=known?"像素大小 "+show(scale)+" µm/px"+
        (diameter>0&&Number.isFinite(scale*diameter)?"　·　直径 "+show(diameter*scale)+" µm":""):
      (diameter>0?"直径 "+diameter+" px。":"")+"缺少可靠标定，保留像素单位。";
  }
  for(const field of fields)field.oninput=convert;
  document.getElementById("scale-example").onclick=()=>{
    fields.forEach((input,i)=>{input.value=[10,25,50][i];});
    convert();
  };
  convert();
})();
