"use strict";
(() => {
  const finite=Number.isFinite, num=(v,d=4)=>finite(v)?String(+v.toFixed(d)):"—";
  const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const average=a=>a.length?a.reduce((s,v)=>s+v,0)/a.length:null;
  const quantile=(a,p)=>{
    if(!a.length)return null;
    const x=p*(a.length-1),i=Math.floor(x);
    return a[i]+(a[Math.ceil(x)]-a[i])*(x-i);
  };
  const names=["实测等效直径","轮廓面积","周长","外接矩形长边","外接矩形短边","长宽比","圆度","凸实度"];
  const signalLabels=kind=>["固定核心","膜区","内部","全轮廓内"].flatMap(n=>[n+" · 原始平均"+kind,n+" · 扣背景平均"+kind]);
  const notes=["直径沿用本次尺寸测量选择。其他形状指标均取实测轮廓。","闭合轮廓在成像平面内包围的面积。","沿闭合轮廓逐段累加。边缘噪声会增加周长。","包围轮廓的最小面积旋转矩形的长边。","包围轮廓的最小面积旋转矩形的短边。","最小面积外接矩形的长边除以短边。接近 1 只表示两边相近，不能单独证明是圆。","4π × 轮廓面积 ÷ 周长²。越接近 1 越圆，边缘锯齿会使它降低。","轮廓面积 ÷ 凸包面积。明显凹陷会使它降低。"];
  const colors=["#00796e","#c37120","#4663a6"];
  const stats=a=>{
    a.sort((a,b)=>a-b);
    const v=average(a);
    return [a.length,v,quantile(a,.25),quantile(a,.5),quantile(a,.75),a.length>1?Math.sqrt(a.reduce((s,x)=>s+(x-v)**2,0)/(a.length-1)):null];
  };
  const delta=(a,b)=>finite(a)&&finite(b)?a-b:null;
  // Require one eligible observation in every frame of the chosen window.
  // An empty frame clears the intersection; never skip it as missing data.
  function fixedRows(selected,metric){
    let common;
    for(const list of selected){
      const ids=new Set();
      for(const o of list)if(o[2]&&finite(o[metric])&&(!common||common.has(o[0])))ids.add(o[0]);
      common=ids;
      if(!common.size)break;
    }
    return selected.map(list=>list.filter(o=>common.has(o[0])));
  }
  const csvCell=v=>{
    const t=typeof v==="string"&&/^\s*[=+\-@]/.test(v)?"'"+v:v;
    return '"'+String(t??"").replaceAll('"','""')+'"';
  };
  function save(name,body,type="text/csv;charset=utf-8"){
    const url=URL.createObjectURL(new Blob([body],{type}));
    const a=document.createElement("a");a.href=url;a.download=name;a.click();
    setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  function table(header,rows,attrs=()=>"",cells=v=>finite(v)?num(v,5):esc(v??"—")){
    return `<div class="m-scroll"><table><thead><tr>${header.map(h=>"<th>"+esc(h)+"</th>").join("")}</tr></thead><tbody>${rows.map((r,i)=>`<tr ${attrs(i)}>${r.map((v,j)=>"<td>"+cells(v,j,i)+"</td>").join("")}</tr>`).join("")}</tbody></table></div>`;
  }
  const opts=(a,current)=>a.map(([key,label])=>`<option value="${esc(key)}" ${key===current?"selected":""}>${esc(label)}</option>`).join("");
  const cards=items=>'<div class="m-nums">'+items.map(([s,v])=>`<div>${esc(s)}<strong>${esc(v)}</strong></div>`).join("")+'</div>';
  function chart(frames,lines,at){
    let lo=Infinity,hi=-Infinity;
    for(const [,a] of lines)for(const v of a)if(finite(v)){lo=Math.min(lo,v);hi=Math.max(hi,v);}
    if(!finite(lo))return '<p class="m-warn">当前条件下没有可用读数。缺测不会填成 0。请查看下方明细或切换指标。</p>';
    const pad=Math.max((hi-lo)*.1,Math.abs(hi)*.008,.0005);lo-=pad;hi+=pad;
    const precision=Math.max(1,Math.min(6,Math.ceil(-Math.log10((hi-lo)/4))+1));
    const x=i=>frames.length===1?520:86+(frames[i].n-frames[0].n)*936/(frames.at(-1).n-frames[0].n);
    const y=v=>185-163*(v-lo)/(hi-lo);
    const ticks=[...new Set(Array.from({length:8},(_,i)=>Math.round((frames.length-1)*i/7)))];
    let html=`<svg viewBox="0 0 1060 222" role="img" aria-label="按原始帧的实测变化，缺测处断开">`;
    for(let i=0;i<=4;i++){
      const v=lo+(hi-lo)*i/4;
      html+=`<path stroke="#dce9e6" d="M86 ${y(v)}H1022"/><text x="76" text-anchor="end" y="${y(v)+5}">${num(v,precision)}</text>`;
    }
    html+=ticks.map(i=>`<text x="${x(i)}" y="209" text-anchor="middle">${frames[i].n}</text>`).join("");
    html+=`<path stroke="#6e8587" stroke-dasharray="4 4" d="M${x(at)} 11V192"/>`;
    lines.forEach(([label,values],j)=>{
      let d="",dots="";
      values.forEach((v,i)=>{
        if(!finite(v))return;
        d+=(i&&finite(values[i-1])&&frames[i].n===frames[i-1].n+1?"L":"M")+x(i)+" "+y(v);
        dots+=`<circle cx="${x(i)}" cy="${y(v)}" data-frame="${i}" r="${i===at?5:frames.length<80?3:1.7}"><title>第 ${frames[i].n} 帧 · ${esc(label)} ${num(v,6)}</title></circle>`;
      });
      html+=`<g fill="${colors[j]}"><path fill="none" stroke="${colors[j]}" stroke-width="2" d="${d}"/>${dots}</g>`;
    });
    return '<div class="m-note">'+lines.map(([s],j)=>`<span class="m-dot" style="background:${colors[j]}"></span>${esc(s)}`).join("")+"　横轴为原始帧 · 点击数据点切换帧</div>"+html+"</svg>";
  }

  function report(host,fields,{live=false,start=0,id="",tab=0,jump,close}={}){
    let ix=0,k=10,channel=0,groups=fields.map(()=>["",""]),at=start,baseline=0,fixed=false;
    let f,frames,ids,byTime,number,label,unit,anchor;
    const tabs=live?["整体统计","单球轨迹"]:["整体统计","单球轨迹","同号配对","留存与采集","实验分组"];
    const $=s=>host.querySelector(s);
    const metric=(x,c)=>x>=12?12+8*c+(x-12):x;
    const initial=()=>{
      f=fields[ix];frames=f.frames;at=Math.max(0,Math.min(at,frames.length-1));
      baseline=Math.max(0,frames.findIndex(fr=>fr.n===f.anchor));
      byTime=frames.map(fr=>new Map(fr.rows.map(o=>[o[0],o])));
      ids=[...new Set(frames.flatMap(fr=>fr.rows.map(o=>o[0])))].sort((a,b)=>a.localeCompare(b,"en",{numeric:true}));
      // An explicit ID may exist only before the statistical window. Never
      // substitute the first measured object for a requested trajectory.
      if(!id)id=ids[0]||"";
      channel=Math.min(channel,f.channels.length-1);
    };
    initial();
    function render(){
      const ch=f.channels[channel];
      const kind=f.brightfieldOnly||f.signalUnit?.startsWith("明场灰度")?"灰度":"荧光";
      const labels=signalLabels(kind);
      const shapes=live||f.shapeMode!=="off";
      if(!shapes&&k<12)k=4;
      number=metric(k,channel);anchor=frames[baseline];
      label=k>=12?ch.name+" · "+labels[k-12]:names[k-4];
      unit=k>=12?f.signalUnit:k===5?f.unit+"²":k<9?f.unit:"";
      const title=label+(unit?" ("+unit+")":"");
      const options=(shapes?[10,9,11,4,5,6,7,8]:[4]).map(i=>[i,names[i-4]]);
      if(!live)labels.forEach((n,i)=>options.push([12+i,n]));
      const noTrack=tab===1&&!ids.includes(id);
      const header=`<div class="m-top"><header><h1>${shapes?"形状与变化":"尺寸与"+kind+"变化"}</h1><small>${live?"复核预览 · 当前名单":"正式统计 · 设置 "+esc(f.version)}</small></header>
        ${!live&&f.shapeMode==="cluster"?'<a href="形态分类.html">形态分类与更多尺寸 →</a>':""}
        ${live?'<button data-close>返回复核 ×</button>':'<a href="index.html">返回正式统计</a>'}</div>
        <nav>${tabs.map((n,i)=>`<button data-tab="${i}" aria-pressed="${tab===i}">${n}</button>`).join("")}</nav>
        <div class="m-tools">${tab===4?"":`<label>视野 <select id="m-field">${opts(fields.map((v,i)=>[i,v.key+" · "+v.label]),ix)}</select></label>`}
        ${tab===3?"":`<label>指标 <select id="m-metric">${opts(options,k)}</select></label>`}
        ${tab===0?`<label>统计对象 <select id="m-scope">${opts([["current","各帧入选"],["fixed","全段固定同号"]],fixed?"fixed":"current")}</select></label>`:""}
        ${k>=12||tab===3?`<label>通道 <select id="m-channel">${opts(f.channels.map((ch,i)=>[i,ch.name]),channel)}</select></label>`:""}
        ${tab===1?`<label>编号 <select id="m-id">${noTrack&&id?opts([[id,id+" · 时段内无记录"]],id):""}${opts(ids.map(s=>[s,s]),id)}</select></label>`:""}
        ${tab===2?`<label>比较基准 <select id="m-anchor">${opts(frames.map((v,i)=>[i,"第 "+v.n+" 帧"]),baseline)}</select></label>`:""}
        <button id="m-export">下载当前表 CSV</button></div>`;
      const frame=frames[at];
      let result="",cols=[],rows=[],lines=[],other="",extra="";
      const fr=frames.map((v,i)=>[v.n,v.minute]);
      const attrs=i=>`data-frame="${i}" class="${i===at?"active":""}"`;
      const freq=frames.map(fr=>fr.rows.filter(o=>o[1]));
      let warning=tab!==4&&f.warnings?.length?'<p class="m-warn">'+esc(f.warnings.join(" · "))+'。请结合采集参数判断，读数未按曝光或增益校正。</p>':"";
      if(tab===0){
        const source=fixed?fixedRows(freq,number):freq;
        const a=source.map(list=>stats(list.map(o=>o[number]).filter(finite)));
        const n=a[at];
        result=cards([["第 "+frame.n+" 帧 · 当帧入选数",freq[at].length],fixed?["固定组 n",n[0]]:["有效 / 入选",n[0]+" / "+freq[at].length],["均值",num(n[1])],["中位数",num(n[3])],["中间 50% 区间",num(n[2])+" – "+num(n[4])]]);
        if(fixed&&!n[0])warning+='<p class="m-warn">没有编号满足全段条件。可切回「各帧入选」检查缺测和筛选情况。</p>';
        lines=[[fixed?"固定组均值":"入选均值",a.map(v=>v[1])],["第 25 百分位",a.map(v=>v[2])],["第 75 百分位",a.map(v=>v[4])]];
        cols=["原始帧","时间(min)","当帧入选数",fixed?"固定组 n":"有效数",fixed?"固定组均值":"均值","P25","中位数","P75","样本标准差"];
        rows=fr.map((r,i)=>[...r,freq[i].length,...a[i]]);
        const detail=source[at].map(o=>[o[0],o[2]?"明确":"待定",o[number],...(shapes?o.slice(9,12):[])]);
        const byID=new Map();
        source.forEach((list,i)=>list.forEach(o=>{
          if(!o[2])return;
          const r=byID.get(o[0])||{values:[],obs:0};
          r.obs++;
          if(finite(o[number])){r.values.push(o[number]);r.first??=frames[i].n;r.last=frames[i].n;}
          byID.set(o[0],r);
        }));
        const summary=Array.from(byID,([key,r])=>[key,r.obs,r.first,r.last,...stats(r.values)]);
        other='<h2>'+(fixed?"全段固定同号":"本帧入选")+' · 点击编号看单球</h2>'+table(["编号","身份","所选值",...(shapes?names.slice(5):[])],detail,i=>`data-track="${esc(detail[i][0])}"`)+
        '<h2>按编号汇总 · 仅身份明确的入选帧</h2>'+table(["编号","入选帧数","首个有效帧","末个有效帧","有效帧数","均值","P25","中位数","P75","样本标准差"],summary,i=>`data-track="${esc(summary[i][0])}"`);
        extra=fixed?"仅统计本视野在统计时间窗内每一帧都入选、身份明确且当前指标有效的同一组编号。切换指标或通道会重算固定组，结果偏向容易连续追踪的对象。":
          "每颗有效的入选球等权。各帧可能换球。"+(live?"正式统计另含同号配对与留存。":"同号配对可单独比较两帧都有有效读数的球。");
      }else if(tab===1){
        if(noTrack){
          warning+='<p class="m-warn" role="status">'+esc(id||"当前视野")+
            (live?" 在当前统计时段没有实测记录。请返回复核调整统计范围，或选择其他编号。":" 在当前视野的统计表中没有入选记录。请核对视野和编号。")+'</p>';
        }
        const seq=byTime.map(m=>m.get(id));
        const current=seq[at];
        const a=seq.map(o=>o?.[1]&&o[2]?o[number]:null);
        result=cards([["第 "+frame.n+" 帧",num(a[at])],["明确且有效",a.filter(finite).length+" / "+frames.length],...(shapes?[["圆度",num(current?.[10])],["长宽比",num(current?.[9])],["凸实度",num(current?.[11])]]:[])]);
        lines=[[id||"未入选",a]];
        const shown=shapes?names:names.slice(0,1);
        cols=["原始帧","时间(min)","入选情况","身份","曲线值 · "+title,...shown.map((n,i)=>n+(i<5?" ("+f.unit+(i===1?"²":"")+")":""))];
        rows=fr.map((r,i)=>[...r,seq[i]?.[3]||(live?"未检出":"无入选记录"),seq[i]?(seq[i][2]?"明确":"待定"):"",a[i],...(seq[i]?.slice(4,4+shown.length)??Array(shown.length).fill(null))]);
        extra="曲线只连相邻原始帧中已入选、身份明确的实测值。"+(live?"表内另列未入选的观测，便于查找被筛掉的帧。":"缺少入选记录不等于未检出。");
      }else if(tab===2){
        const a=byTime[baseline];
        cols=["原始帧","时间(min)","本帧有效数","当帧均值","同号数","配对基准均值","配对本帧均值","差值均值","有效比值数","个体比值均值"];
        rows=freq.map((list,i)=>{
          const valid=list.filter(o=>finite(o[number]));
          const pairs=valid.filter(o=>o[2]&&a.get(o[0])?.[2]&&finite(a.get(o[0])[number]));
          const ref=o=>a.get(o[0])[number];
          const ratios=pairs.filter(o=>ref(o)>0).map(o=>o[number]/ref(o));
          return [...fr[i],valid.length,average(valid.map(o=>o[number])),pairs.length,average(pairs.map(ref)),average(pairs.map(o=>o[number])),average(pairs.map(o=>delta(o[number],ref(o)))),ratios.length,average(ratios)];
        });
        const r=rows[at];
        result=cards([["第 "+frame.n+" 帧 · 同号",r[4]],["基准均值",num(r[5])],["同号本帧均值",num(r[6])],["平均变化",num(r[7])],["平均个体比值",num(r[9])]]);
        lines=[["全部有效球",rows.map(r=>r[3])],["同号本帧",rows.map(r=>r[6])],["对应基准",rows.map(r=>r[5])]];
        extra="仅配对同视野、同编号且两端入选、身份明确、读数有效的球。每个目标帧的同号集合可能不同。先算每颗的本帧减基准及本帧除基准，再取均值。比值仅用正基线。切换比较基准仅改变此页。";
        const detail=freq[at].filter(o=>o[2]&&a.get(o[0])?.[2]).map(o=>{
          const v=a.get(o[0])[number];return [o[0],v,o[number],delta(o[number],v),v>0&&finite(o[number])?o[number]/v:null];
        });
        other='<h2>两端身份明确的同号球</h2>'+table(["编号","基准","本帧","变化","本帧 / 基准"],detail,i=>`data-track="${esc(detail[i][0])}"`);
      }else if(tab===3){
        const n=f.locked.length,r=frame.retention;
        result=cards([["第 "+f.anchor+" 帧锁定",n],["本帧同号可见",r[0]],["身份待定",r[1]],["未见同号",r[2]],["可见率",n?num(100*r[0]/n,1)+"%":"—"]]);
        lines=[["基准锁定",frames.map(()=>n)],["同号可见",frames.map(fr=>fr.retention[0])],["本帧入选",freq.map(a=>a.length)]];
        cols=["原始帧","时间(min)","同号可见","身份待定","未见","已排除本帧","入选","曝光(ms)","增益","条件变化","通道时差(s)","饱和区域","有效核心","背景P20"];
        rows=fr.map((r,i)=>[...r,...frames[i].retention,freq[i].length,...frames[i].qc[channel]]);
        extra="锁定分母只看基准帧的大小、形态、明确身份和手动决定。后续同号可见包含本帧被筛掉或手动排除的观测。未见可能是出视野、漏检或断轨。曝光和增益空白表示未知。仅检测编码上限，不能排除更低有效位深的截断。";
      }else{
        result=groupsUI();
      }

      const scrub=`<div class="m-slider"><span>第 ${frame.n} 帧</span><input id="m-range" type="range" min="0" max="${frames.length-1}" value="${at}" aria-label="切换原始帧">
        ${jump?'<button data-jump>在原图中查看</button>':""}</div>`;
      const trackTitle=tab===3?"编号数与留存":title;
      host.innerHTML=`<div class="morph">${header}${warning}${result}${tab===4?"":`<h2>${esc(trackTitle)}</h2>
        ${chart(frames,lines,at)}${scrub}<p class="m-note">${esc(extra)}</p>
        <h2>逐帧明细</h2>${table(cols,rows,attrs)}${other}`}
        <details><summary>测量方法和限制</summary><p>${esc(notes[k-4]||"平均读数按区域分别判断有效性。扣背景值减去同帧同通道背景的第 20 百分位数。")}</p>
        ${shapes?"<p>形状取自二维实测闭合轮廓，保留定位算法本身的约束。推荐用「按实际轮廓」检查杆状和不规则对象。缺少独立轮廓时留空。不能从二维轮廓推断体积或直接认定破裂。</p>":""}
        <p>原有 F/F₀ 采用原分析保存的参考值。本页同号比值单独取所选原始帧，按同通道、同区域与同一读数口径计算。</p></details></div>`;
      const bind=(q,event,fn)=>{const node=$(q);if(node)node.addEventListener(event,fn);};
      const redraw=()=>{render();};
      bind("#m-field","change",e=>{ix=+e.target.value;at=0;id="";initial();redraw();});
      bind("#m-channel","change",e=>{channel=+e.target.value;redraw();});
      bind("#m-id","change",e=>{id=e.target.value;redraw();});
      bind("#m-anchor","change",e=>{baseline=+e.target.value;redraw();});
      bind("#m-metric","change",e=>{k=+e.target.value;redraw();});
      bind("#m-scope","change",e=>{fixed=e.target.value==="fixed";redraw();});
      bind("#m-range","change",e=>{at=+e.target.value;redraw();$("#m-range").focus({preventScroll:true});});
      bind("[data-close]","click",close||(()=>{}));
      bind("[data-jump]","click",()=>jump(at,tab===1?id:null));
      host.onclick=e=>{
        const el=e.target.closest("[data-tab],[data-track],[data-frame]");
        if(!el)return;
        const {track,tab:mode,frame:i}=el.dataset;
        const pos=$(".m-scroll")?.scrollTop;
        if(track){id=track;tab=1;}else if(mode!==undefined){tab=+mode;}else at=+i;
        redraw();
        if(i!==undefined&&$(".m-scroll"))$(".m-scroll").scrollTop=pos;
        if(track||mode!==undefined){if(live)host.scrollTop=0;else host.scrollIntoView({block:"start"});}
      };
      const exporter=$("#m-export");
      function download(){
        const context=["视野编号","指标","单位","编号","比较基准帧"];
        const data=tab===4?[cols,...rows]:[[...context,...cols],...rows.map(r=>[f.key,trackTitle,tab===3?"个":unit,tab===1?id:"",tab===2?anchor.n:tab===3?f.anchor:"",...r])];
        save(tabs[tab]+(tab===0&&fixed?"_全段固定同号":"")+(tab===4?"":"_"+f.key)+".csv","\ufeff"+data.map(r=>r.map(csvCell).join(",")).join("\r\n"));
      }
      exporter.disabled=noTrack;
      if(!noTrack)exporter.onclick=download;
      if(tab===4){
        host.querySelectorAll(".m-group input").forEach(input=>input.oninput=()=>{
          groups[+input.dataset.i][+input.dataset.col]=input.value.trim();aggregate();
        });
        $("#m-save").onclick=()=>save("视野分组.json",JSON.stringify(fields.map((field,i)=>[field.key,field.label,...groups[i]]),null,2),"application/json");
        $("#m-load").onchange=async e=>{
          try{
            const data=JSON.parse(await e.target.files[0].text());
            if(!Array.isArray(data)||data.length!==fields.length||!fields.every((v,i)=>v.key===data[i][0]&&v.label===data[i][1]&&data[i].length===4&&data[i].every(s=>typeof s==="string")))throw Error();
            groups=data.map(row=>row.slice(2));redraw();
          }catch{$("#m-status").textContent="文件与当前视野列表不一致。请核对编号、名称和顺序。";}
        };
        aggregate();
      }
      function groupsUI(){
        return `<h2>以独立实验为单位汇总 · ${esc(title)}</h2><p class="m-note">同一次实验拍多个视野，请填写同一个重复编号。先按视野求均值，再对同一重复内的视野等权平均，最后对独立重复等权平均。未填写的视野不纳入。请核对各视野是否确实时间对齐。</p>
         <div class="m-group">${table(["视野","处理组","独立重复"],fields.map((v,i)=>[v.key+" · "+v.label,...groups[i]]),()=>"", (value,j,i)=>j===0?esc(value):`<input data-i="${i}" data-col="${j-1}" value="${esc(value)}" aria-label="视野 ${i+1} ${j===1?"处理组":"重复编号"}" maxlength="100">`)}</div>
         <div class="m-line"><button id="m-save">保存分组方案</button><label>载入方案 <input id="m-load" type="file" accept=".json"></label></div><p class="m-note" id="m-status"></p><div id="m-summary"></div>`;
      }
      function aggregate(){
        const buckets=new Map(),skip=[];
        fields.forEach((v,i)=>{
          const [g,rep]=groups[i];
          if(!g||!rep)return;
          const c=v.channels.findIndex(x=>x.name===ch.name&&x.id===ch.id);
          if((k>=12&&(c<0||v.signalUnit!==f.signalUnit))||(k<9&&v.unit!==f.unit)){skip.push(v.key);return;}
          for(const fr of v.frames){
            const values=fr.rows.filter(o=>o[1]).map(o=>o[metric(k,c)]).filter(finite);
            const key=JSON.stringify([g,fr.n,fr.minute??null]);
            if(!buckets.has(key))buckets.set(key,new Map());
            const reps=buckets.get(key);
            if(!reps.has(rep))reps.set(rep,[]);
            if(values.length)reps.get(rep).push(average(values));
          }
        });
        cols=["处理组","原始帧","时间(min)","指标","单位","有效视野数","有效独立重复数","重复均值","重复间样本标准差","各重复均值"];
        rows=Array.from(buckets,([key,reps])=>{
          const nums=Array.from(reps.values()).map(average).filter(finite);
          return [...JSON.parse(key),label,unit,[...reps.values()].reduce((s,r)=>s+r.length,0),nums.length,average(nums),stats(nums)[5],[...reps].map(([n,a])=>n+" = "+num(average(a),6)).join(" · ")];
        });
        rows.sort((a,b)=>a[0].localeCompare(b[0])||a[1]-b[1]);
        $("#m-status").textContent="按相同原始帧和记录时间分组。时间未知时仅按帧号。通道读数未进行跨批次校准。"+(skip.length?"单位或通道不匹配，跳过 "+skip.join("、"):"");
        $("#m-summary").innerHTML=rows.length?table(cols,rows):'<p class="m-warn">请先填写处理组和独立重复编号。</p>';
        exporter.disabled=!rows.length;
      }
    }
    render();
  }
  window.GUVShapes={
    open({field,view,frameIndex,id,tab,reason,jump}){
      const dialog=document.createElement("dialog");dialog.className="morph-dialog";dialog.setAttribute("aria-label","形状与变化");
      const frames=field.frames.map((fr,t)=>{
        const rows=[];
        for(const o of view.frames[t].objects){
          rows.push(record(o,true,o.provisional?"身份待定":"入选"));
        }
        return {n:fr.sourceFrame,minute:fr.minute,rows};
      });
      function record(o,yes,why){
        return [o.id,yes,!o.provisional,why,o.d,o.raw[27]?o.raw[19]:null,...(o.raw[27]||Array(6).fill(null))];
      }
      for(const track of view.tracks){
        for(const [t,o] of track.all){
          if(!track.candidate&&!track.removed&&track.rows.get(t)===o)continue;
          frames[t].rows.push(record(o,false,track.removed?"已移除":reason(t,o)||"未入选"));
        }
      }
      const offset=Math.max(0,view.frames.findIndex(fr=>fr.count!==null));
      const windowFrames=frames.slice(offset);
      const f={key:field.key,label:field.label,unit:field.spatialUnit,channels:field.channels,frames:windowFrames,
        warnings:windowFrames.some(fr=>fr.rows.some(o=>finite(o[10])))?[]:["暂无实测形状。旧项目可重新生成正式统计读取已保存的轮廓"]};
      const close=()=>dialog.close();
      document.body.append(dialog);
      dialog.onclose=()=>dialog.remove();
      report(dialog,[f],{live:true,id,tab,start:frameIndex-offset,close,jump:(t,key)=>{close();jump(t+offset,key);}});
      dialog.showModal();
    }
  };
  const root=document.getElementById("shape-report");
  if(root){
    const data=JSON.parse(document.getElementById("shape-data").textContent);
    const q=new URLSearchParams(location.search);
    const tab=Math.max(0,["group","single","paired","retention","experiments"].indexOf(q.get("tab")));
    const start=Math.max(0,data[0].frames.findIndex(fr=>fr.n===Number(q.get("frame"))));
    report(root,data,{tab,start,id:q.get("id")||""});
    if(q.get("metric")){
      const item=root.querySelector("#m-metric");
      if(item&&Array.from(item.options).some(o=>o.value===q.get("metric"))){
        item.value=q.get("metric");item.dispatchEvent(new Event("change"));
      }
    }
  }
})();
