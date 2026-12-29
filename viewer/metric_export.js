"use strict";

// Both the review dialog and the immutable report use this projection of
// GUVSelectionModel. No original images, new detection, or writes to the study.
window.GUVMetricExport=(()=>{
  const labels=window.GUVSignalColumns;
  const background="同帧同通道球外背景采样强度的第 20 百分位数（P20）。";
  const signals=[
    {zone:"core",keys:["raw","net"],area:"取随球心移动的圆，半径在首次观测或参考帧确定。只测中心，边缘亮时可能比内部和膜区都低。"},
    {zone:"whole",keys:["whole","wholeNet"],area:"取实测闭合轮廓上和以内的全部像素，含内侧膜带、间隔和邻球重叠部分，不含外侧膜带。"},
    {zone:"mem",keys:["mem","memNet"],area:"把实测轮廓向内、向外的膜带合并取样，去掉与邻球及其膜带重叠的像素。"},
    {zone:"inner",keys:["inside","insideNet"],area:"在轮廓内跳过内侧膜带和预留间隔，再去掉与邻球及其膜带重叠的像素。"}
  ];
  const catalog=[
    {key:"detected",title:"检出数",section:"数量",help:"本帧全部已编号实测，尚未按大小或形态筛选。",frame:r=>r.detected},
    {key:"clear",title:"清晰单球数",section:"数量",help:"在直径范围内通过当帧清晰度判定的数量。",frame:r=>r.clear},
    {key:"count",title:"入选数",section:"数量",help:"实际参加统计的当帧观测数。",frame:r=>r.frame.objects.length},
    {key:"diameter",title:"实测等效直径",section:"尺寸",unit:"length",help:"按所选面积边界换算，与大小筛选使用同一数值。缺乏可靠边界时留空。",read:o=>o.d},
    ...[
      ["perimeter","实测轮廓周长","length","沿实测闭合轮廓逐段求和。"],
      ["boxLong","外接矩形长边","length","包围轮廓的最小面积旋转矩形长边。"],
      ["boxShort","外接矩形短边","length","包围轮廓的最小面积旋转矩形短边。"],
      ["aspect","长宽比",null,"最小面积外接矩形长边除以短边。"],
      ["roundness","圆度",null,"4π × 轮廓面积 ÷ 周长²。轮廓越接近圆，数值越接近 1。"],
      ["solidity","凸实度",null,"轮廓面积除以凸包面积，明显凹陷会降低该值。"]
    ].map(([key,title,unit,help],index)=>({key,title,unit,help:help+"只使用实测轮廓。",section:"形状",read:o=>o.raw?.[27]?.[index]??null})),
    {key:"area",title:"实测截面积",section:"尺寸",unit:"area",help:"同一实测边界内的二维面积。",read:o=>o.area},
    {key:"detector",title:"检测直径",section:"尺寸",unit:"length",detail:true,help:"精修前的定位尺寸，供核对找球过程。大小筛选使用实测等效直径。",read:o=>o.detectedDiameter},
    {key:"x",title:"中心 X (px)",section:"位置与质量",detail:true,help:"原图像素坐标。",read:o=>o.nativeX},
    {key:"y",title:"中心 Y (px)",section:"位置与质量",detail:true,help:"原图像素坐标。",read:o=>o.nativeY},
    {key:"identity",title:"编号状态",section:"位置与质量",detail:true,help:"标出跨帧身份待定的观测。",read:o=>o.provisional?"身份待定":"明确"},
    ...signals.flatMap(({zone,keys,area})=>["mean","net"].map((reading,i)=>({
      key:keys[i],title:labels.name(zone,reading),section:"荧光信号",unit:"signal",region:zone!=="core",whole:zone==="whole",
      help:area+(i?"该区原始平均荧光减去"+background+"结果可为负，背景不足时留空。":"该区原图像素强度之和除以取样像素数。"),
      read:(o,v)=>(zone==="core"?v:v[zone])?.[reading]
    }))),
    {key:"difference",title:labels.delta,section:"荧光信号",unit:"signal",region:true,help:"对同球、同帧、同通道，用膜区原始平均荧光减去内部原始平均荧光。任一区无效时留空。",read:(o,v)=>v.delta},
    {key:"status",title:"固定核心定量状态",section:"位置与质量",detail:true,channel:true,help:"查看核心有无饱和、取样不足或超出边界。",read:(o,v)=>v.status},
    {key:"wholeStatus",title:"全轮廓内定量状态",section:"位置与质量",detail:true,channel:true,region:true,whole:true,help:"查看全轮廓内有无饱和、轮廓缺失或越界。",read:(o,v)=>v.whole?.status},
    {key:"memStatus",title:"膜区定量状态",section:"位置与质量",detail:true,channel:true,region:true,help:"查看膜区有无饱和、重叠过多或越界。",read:(o,v)=>v.mem.status},
    {key:"inStatus",title:"内部定量状态",section:"位置与质量",detail:true,channel:true,region:true,help:"查看内部有无饱和或取样不足。",read:(o,v)=>v.inner.status},
    ...signals.map(({zone,area})=>({
      key:zone+"Pixels",title:labels.zones[zone]+"像素数",section:"取样与背景",detail:true,channel:true,region:zone!=="core",whole:zone==="whole",
      help:area+"记录该区取样像素数。若读数无效，请查看对应定量状态。",read:(o,v)=>(zone==="core"?v:v[zone])?.pixels
    })),
    {key:"background",title:"背景P20",section:"取样与背景",detail:true,unit:"signal",help:background+"四个区域使用相同的背景值。",read:(o,v)=>v.bg},
  ];
  const defaults={
    shape:["count","aspect","roundness","solidity","perimeter"],size:["count","diameter","area"],signal:["count","raw","net","whole","wholeNet"],
    regions:["count","mem","inside","difference"],quality:["detector","diameter","identity","status","wholeStatus","memStatus","inStatus"],
    counts:["detected","clear","count"],track:["diameter","area"]
  };
  const signal=m=>m.unit==="signal"||m.channel===true;
  const identity=c=>JSON.stringify([c.id,c.name]);
  const coverage=fields=>({regions:fields.some(f=>!!f.regionFluorescence),whole:fields.some(f=>f.regionFluorescence?.version>=3)});
  const available=(m,mode,scope)=>(!m.region||scope.regions)&&(!m.whole||scope.whole)&&(!m.frame||mode==="frame")&&(!m.detail||mode==="object");
  const channelSet=fields=>new Map(fields.flatMap(f=>f.channels.map(ch=>[identity(ch),ch])));
  function metricsFor(fields){
    const label=labels.labelFor(fields);
    return catalog.map(m=>m.unit==="signal"?{...m,title:label(m.title),help:label(m.help)}:m);
  }
  function plan(model,spec){
    const detail=spec.mode==="object",track=spec.mode==="track";
    const source=model.fields.filter(f=>!spec.field||f.key===spec.field);
    const scope=coverage(source);
    const chosen=m=>spec.columns.includes(m.key)&&available(m,spec.mode,scope);
    const byChannel=catalog.some(m=>chosen(m)&&signal(m));
    const channels=field=>!byChannel?[null]:field.channels.filter(c=>!spec.channel||identity(c)===spec.channel);
    const fields=source.filter(f=>channels(f).length);
    const metrics=metricsFor(fields).filter(chosen);
    const id=detail||track?spec.id:"";
    // Put constant units on the header. Mixed scales must retain their per-row units.
    const uses=u=>metrics.some(m=>m.unit===u);
    const unit=(f,u)=>u==="signal"?f.signalUnit:u==="area"?f.spatialUnit+"²":f.spatialUnit;
    const kinds=["length","area","signal"].filter(uses);
    const varied=kinds.filter(u=>new Set(fields.map(f=>unit(f,u))).size>1);
    const names={length:"长度单位",area:"面积单位",signal:"强度单位"};
    const suffix=u=>!u||!fields.length||varied.includes(u)?"":" ("+unit(fields[0],u)+")";
    const headers=["视野编号",...(spec.source?["数据源","视野"]:[]),
      ...(track?["GUV编号","首次入选帧","末次入选帧","入选帧数",...(spec.time?["首次时间(min)","末次时间(min)"]:[])]:
        ["原始帧",...(spec.time?["时间(min)"]:[]),...(detail?["GUV编号"]:[])]),
      ...(byChannel?["通道编号","通道名"]:[]),...varied.map(u=>names[u])];
    // Observation validity is paired for diameter and area (selection_model.observation).
    const sharedSize=metrics.some(m=>m.key==="diameter")&&metrics.some(m=>m.key==="area");
    const includeN=m=>spec.valid&&!(sharedSize&&m.key==="area");
    const hints=Array(headers.length).fill("");
    const population=track?"该编号的有效入选帧":"本帧读数有效的入选球";
    for(const m of metrics){
      const label=m.title.replace(/^实测/,"");
      if(detail||m.frame){
        headers.push(m.title+suffix(m.unit));hints.push(m.help);
      }else{
        headers.push(label+"均值"+suffix(m.unit));
        hints.push(m.help+"对"+population+"等权取平均。");
        if(includeN(m)){
          headers.push((sharedSize&&m.key==="diameter"?"尺寸":label)+"有效数");
          hints.push(population+"的数量。缺测与无效读数不计入。");
        }
        if(spec.sd){
          headers.push(label+"样本标准差"+suffix(m.unit));
          hints.push("按"+population+"计算样本标准差（分母 n − 1）。少于两项时留空。");
        }
      }
    }
    function* inRange(field){
      for(const group of model.selectedFrames(field)){
        const n=group.frame.n;
        if((spec.first==null||n>=spec.first)&&(spec.last==null||n<=spec.last))yield group;
      }
    }
    function* units(field){
      if(track){
        // Reuse actual selected observations in the original time window. Do
        // not interpolate gaps, count a rejection, or pool fields/channels.
        const tracks=new Map();
        for(const {frame} of inRange(field)){
          for(const o of frame.objects){
            if(o.provisional||(id&&o.id!==id))continue;
            if(!tracks.has(o.id))tracks.set(o.id,{first:frame,objects:[]});
            const t=tracks.get(o.id);
            t.last=frame;t.objects.push(o);
          }
        }
        for(const [number,t] of tracks){
          const cols=[number,t.first.n,t.last.n,t.objects.length,...(spec.time?[t.first.minute,t.last.minute]:[])];
          yield {cols,objects:t.objects};
        }
      }else{
        for(const group of inRange(field)){
          const {frame}=group;
          const cols=[frame.n,...(spec.time?[frame.minute]:[])];
          if(detail){
            for(const o of frame.objects)if(!id||o.id===id)yield {cols:[...cols,o.id],o};
          }else yield {cols,objects:frame.objects,group};
        }
      }
    }
    function* entries(){
      if(!metrics.length)return;
      for(const field of fields){
        const options=channels(field),labels=[field.key,...(spec.source?[field.source,field.label]:[])];
        const scales=varied.map(u=>unit(field,u));
        for(const {cols,objects,group,o} of units(field)){
          for(const c of options){
            const row=[...labels,...cols,...(c?[c.id+1,c.name]:[]),...scales];
            for(const m of metrics){
              if(m.frame){row.push(m.frame(group));continue;}
              const read=item=>m.read(item,signal(m)?item.signals[c.id]:null);
              if(detail){row.push(read(o)??null);continue;}
              const [n,mean,sd]=model.groupValues(objects,read);
              row.push(mean);
              if(includeN(m))row.push(n);
              if(spec.sd)row.push(sd);
            }
            yield row;
          }
        }
      }
    }
    function count(){
      if(!metrics.length)return 0;
      let n=0;
      for(const field of fields){
        const mult=channels(field).length;
        if(track){
          const seen=new Set();
          for(const {frame} of inRange(field))for(const o of frame.objects)if(!o.provisional&&(!id||o.id===id))seen.add(o.id);
          n+=mult*seen.size;
        }else{
          for(const {frame} of inRange(field)){
            n+=mult*(detail?(id?frame.objects.filter(o=>o.id===id).length:frame.objects.length):1);
          }
        }
      }
      return n;
    }
    return {headers,hints,entries,count,metrics,byChannel,skipped:source.length-fields.length,fields};
  }

  const memoryKey="guv.metric-export.columns.v1";
  const make=(tag,props={},text)=>{
    const el=document.createElement(tag);
    for(const [k,v] of Object.entries(props))el[k]=v;
    if(text!=null)el.textContent=String(text);
    return el;
  };
  const choices=[
    ["size","数量与大小"],["shape","形状"],["counts","清晰与入选"],["signal","核心与全轮廓"],["regions","膜区与内部"],["track","按编号汇总"],["quality","逐球质量"]
  ];
  const shell='<div class="mx-head"><div><h2>自定义简表</h2><div class="mx-sub" id="mx-source"></div></div><button id="mx-close" type="button">关闭</button></div>'+
    '<div class="mx-tabs" id="mx-presets"></div>'+
    '<div class="mx-grid"><div class="mx-left">'+
    '<div class="mx-line"><label>每一行<select id="mx-mode"><option value="frame">每帧的入选组汇总</option><option value="track">每个入选号的全程汇总</option><option value="object">每个入选球的当帧实测</option></select></label></div>'+
    '<div class="mx-line"><label>范围<select id="mx-field"></select></label></div>'+
    '<div class="mx-line" id="mx-channel-box"><label>信号通道<select id="mx-channel"></select></label></div>'+
    '<div class="mx-line" id="mx-id-box"><label>GUV 编号<select id="mx-id"></select></label></div>'+
    '<div class="mx-range" id="mx-range"><span>原始帧</span><input type="number" min="1" step="1" id="mx-first" aria-label="起始原始帧" placeholder="起始帧"><span>至</span><input type="number" min="1" step="1" id="mx-last" aria-label="结束原始帧" placeholder="结束帧"><button type="button" id="mx-range-reset" title="清除起止帧限制">全部</button></div>'+
    '<div id="mx-columns"></div><div class="mx-extra"><label><input type="checkbox" id="mx-time">时间 (min)</label><label><input type="checkbox" id="mx-names">数据源与视野名</label>'+
    '<label id="mx-n-option"><input type="checkbox" id="mx-n" checked>有效数</label><label id="mx-sd-option"><input type="checkbox" id="mx-sd">样本标准差</label></div>'+
    '</div><div class="mx-right"><div class="mx-spread"><h3 id="mx-title">预览</h3><button id="mx-empty" type="button">清空指标</button></div>'+
    '<p class="mx-sub" id="mx-summary" aria-live="polite"></p><div class="mx-view"><table id="mx-table"></table></div>'+
    '<div class="mx-sub" id="mx-note"></div><details class="mx-help"><summary>这些数据怎么算？</summary><dl id="mx-legend"></dl></details>'+
    '<details class="mx-help"><summary>还有哪些完整数据？</summary>'+
    '<dl><dt>检出与追踪</dt><dd>项目的 results 文件夹保留全量实测、多通道荧光、追踪编号与接回记录。</dd>'+
    '<dt>入选组</dt><dd>确认后，在「正式统计」中查看逐帧汇总、逐球观测、按编号轨迹、尺寸分布和通道明细。</dd>'+
    '<dt>选球与事件</dt><dd>启用优选或事件检测后，正式统计另附排名依据或大小事件表。</dd></dl>'+
    '<a id="mx-full" href="正式统计/index.html" target="_blank" rel="noopener" hidden>打开已确认的完整数据目录 ↗</a></details>'+
    '<details class="mx-help"><summary>复用或分享选列方案</summary><p>只保存列和汇总方式。视野、编号、通道和起止帧由每份项目单独选择。</p>'+
    '<div class="mx-tools"><button type="button" id="mx-template">保存方案文件</button><button type="button" id="mx-import">载入方案文件</button><button type="button" id="mx-forget">忘记已记住的选列</button>'+
    '<input hidden id="mx-open" type="file" accept=".json,application/json"></div></details>'+
    '</div></div><div class="mx-footer"><span id="mx-status" role="status"></span><button type="button" id="mx-remember">记住选列</button><button type="button" id="mx-save" class="mx-primary">下载简表 CSV</button></div>';
  function mount(root,model,context){
    root.classList.add("guv-mx");
    root.innerHTML=shell;
    const el=s=>root.querySelector("#mx-"+s);
    const title=model.savedOnly||context.saved?"已确认":"当前预览";
    el("source").textContent=title+" · "+context.study;
    el("full").hidden=!(model.savedOnly||context.saved);
    const blocked=()=>model.pending||context.blocked?.();
    let cols=new Set(defaults.size),building=false,chosen="",revision=0;
    const fieldList=()=>model.fields.filter(f=>!el("field").value||f.key===el("field").value);
    const fields=el("field");
    fields.replaceChildren(new Option("全部视野",""),...model.fields.map(f=>new Option(f.key+" · "+f.source+" / "+f.label,f.key)));
    if(context.field)fields.value=context.field;
    if(model.fields.length===1){fields.value=model.fields[0].key;fields.disabled=true;}
    const detail=()=>el("mode").value==="object";
    const track=()=>el("mode").value==="track";
    function series(){
      const fs=fieldList(),ch=el("channel"),prior=ch.value;
      const set=channelSet(fs);
      ch.replaceChildren(new Option("所有可用通道",""),...Array.from(set,([k,c])=>new Option((c.id+1)+" · "+c.name,k)));
      if(set.has(prior))ch.value=prior;
      if(set.size===1)ch.disabled=true;else ch.disabled=false;
      const idBox=el("id"),last=idBox.value;
      el("id-box").hidden=!(detail()||track())||fs.length!==1;
      idBox.replaceChildren(new Option("全部入选编号",""));
      if(!el("id-box").hidden){
        const ids=new Set();
        for(const {frame} of model.selectedFrames(fs[0]))for(const o of frame.objects)ids.add(o.id);
        const collator=new Intl.Collator("en",{numeric:true});
        const options=[...ids].sort(collator.compare).map(id=>new Option(id+(context.id===id?" · 当前选中":""),id));
        // Avoid argument limits on large all-frame projects.
        for(let i=0;i<options.length;i+=1000)idBox.append(...options.slice(i,i+1000));
        if(ids.has(last))idBox.value=last;
      }
      const scope=coverage(fs);
      const shown=ch.value?fs.filter(f=>f.channels.some(c=>identity(c)===ch.value)):fs;
      const label=labels.labelFor(shown);
      el("presets").querySelector('[data-metric="regions"]').hidden=!scope.regions;
      el("presets").querySelector('[data-metric="signal"]').textContent=scope.whole?"核心与全轮廓":label("固定核心荧光");
      const holder=el("columns");holder.replaceChildren();
      const lastSection=new Map();
      for(const m of metricsFor(shown).filter(m=>available(m,el("mode").value,scope))){
        let part=lastSection.get(m.section);
        if(!part){
          part=make("fieldset");part.append(make("legend",{},m.section==="荧光信号"?label("荧光")+"读数":m.section));holder.append(part);lastSection.set(m.section,part);
        }
        const row=make("label",{title:m.help,className:m.section==="荧光信号"?"mx-signal":""});
        const box=make("input",{type:"checkbox",value:m.key,checked:cols.has(m.key),id:"mx-m-"+m.key});
        box.onchange=()=>{chosen="";if(box.checked)cols.add(m.key);else cols.delete(m.key);render()};
        row.append(box,make("span",{},m.title));part.append(row);
      }
      el("range").hidden=!model.fields.some(f=>f.frames.length>1);
      el("range").title="按原始帧号截取现有入选观测。留空不限，不改变入选或追踪。";
      el("time").disabled=!fs.some(f=>f.frames.some(fr=>Number.isFinite(fr.minute)));
      el("time").parentElement.title=el("time").disabled?"没有有效时间标定。用原始帧号定位。":"按原始时间戳显示，缺失留空。";
      if(el("time").disabled)el("time").checked=false;
    }
    const spec=()=>({
      mode:el("mode").value,field:fields.value,channel:el("channel").value,id:el("id").value,
      columns:[...cols],source:el("names").checked,time:el("time").checked,
      valid:el("n").checked,sd:el("sd").checked,
      first:el("first").value===""?null:el("first").valueAsNumber,last:el("last").value===""?null:el("last").valueAsNumber
    });
    const info=s=>el("status").textContent=s;
    let current=null;
    function render(){
      const seq=++revision;
      for(const b of el("presets").children)b.setAttribute("aria-pressed",String(chosen===b.dataset.metric));
      el("save").disabled=true;el("template").disabled=el("remember").disabled=true;
      el("table").replaceChildren();el("legend").replaceChildren();el("note").textContent="";
      const cfg=spec(),set=plan(model,cfg);
      current=null;
      el("title").textContent="简表预览";
      el("channel-box").hidden=!set.byChannel;
      const stats=!detail()&&set.metrics.some(m=>!m.frame);
      el("n-option").hidden=el("sd-option").hidden=!stats;
      if(!el("first").validity.valid||!el("last").validity.valid||(cfg.first!=null&&cfg.last!=null&&cfg.first>cfg.last)){
        el("summary").textContent="原始帧号须为正整数，结束帧不能早于起始帧。";
        info("留空使用当前统计范围。");return;
      }
      if(blocked()||!set.metrics.length){
        el("summary").textContent=blocked()?"参数尚未更新，请回到复核完成更新或撤销修改。":"请勾选至少一个指标，或选上方常用组合。";
        info("完整 CSV 保留在原项目中。");return;
      }
      el("template").disabled=el("remember").disabled=false;
      el("summary").textContent="正在读取入选记录…";
      info(model.savedOnly||context.saved?"完整 CSV 保留在项目中，简表另存。":"简表按当前入选生成，确认后另存完整统计。");
      const generate=()=>{
        if(seq!==revision||!root.isConnected)return;
        try{
          const n=set.count(),preview=[];
          for(const row of set.entries()){preview.push(row);if(preview.length===8)break;}
          const head=make("thead"),tr=make("tr"),body=make("tbody");
          set.headers.forEach((name,i)=>tr.append(make("th",{scope:"col",title:set.hints[i],className:/平均(荧光|灰度|信号强度)/.test(name)?"mx-signal":""},name)));
          head.append(tr);
          for(const row of preview){
            const r=make("tr");
            for(const v of row){
              const text=v==null||v===""?"—":typeof v==="number"&&!Number.isInteger(v)?Number(v.toFixed(4)):v;
              r.append(make("td",{title:String(v??"缺测")},text));
            }
            body.append(r);
          }
          el("table").replaceChildren(head,body);
          el("title").textContent=track()?"按编号汇总":detail()?"逐球逐帧实测":"逐帧汇总";
          el("summary").textContent=(n?n.toLocaleString("zh-CN")+" 行 · "+set.headers.length+" 列 · 显示前 "+preview.length+" 行":"没有符合条件的入选记录")+
            (set.skipped?" · 已跳过没有此通道的 "+set.skipped+" 个视野":"");
          el("note").textContent=((cfg.first||cfg.last)?"按原始帧 "+(cfg.first||"起点")+" 至 "+(cfg.last||"末帧")+" 截取已入选记录。":"")+(set.byChannel?"各通道分行，跨通道的计数和尺寸不能相加。":"未按通道重复行。")+
            (detail()?"只列当帧入选的实测。":track()?"仅汇总入选且身份明确的帧。各指标分别计算，缺帧不插值。":"各指标按帧取平均，同一帧内每颗有有效读数的球权重相同。")+
            " 预览保留至多四位小数，CSV 保留原精度。缺测留空。";
          for(const m of set.metrics)el("legend").append(make("dt",{},m.title),make("dd",{},m.help));
          current={set,n,cfg};el("save").disabled=!n||blocked();
        }catch(e){
          info("简表暂时无法生成。");el("summary").textContent=String(e.message||e);
        }
      };
      if(set.fields.length>1)setTimeout(generate,20);else generate();
    }
    function preset(key){
      chosen=key;cols=new Set(defaults[key]);
      el("mode").value=key==="quality"?"object":key==="track"?"track":"frame";
      el("id").value="";el("n").checked=true;el("sd").checked=key==="track";
      series();render();
    }
    for(const [key,name] of choices){
      const b=make("button",{type:"button",onclick:()=>preset(key)},name);
      b.dataset.metric=key;el("presets").append(b);
    }
    el("mode").onchange=()=>{
      if(track()){el("n").checked=true;el("sd").checked=true;}
      const scope=coverage(fieldList());
      chosen="";if(cols.size&&![...cols].some(key=>catalog.some(m=>m.key===key&&available(m,el("mode").value,scope))))cols=new Set(defaults.size);
      series();render()
    };
    fields.onchange=()=>{el("id").value="";series();render()};
    el("channel").onchange=()=>{series();render()};
    for(const k of ["n","sd","names","time","id"])el(k).onchange=render;
    el("empty").onclick=()=>{chosen="";cols.clear();series();render()};
    for(const k of ["first","last"])el(k).oninput=render;
    el("range-reset").onclick=()=>{el("first").value=el("last").value="";render()};
    const settings=()=>{
      const {mode,valid,sd,source,time}=spec();
      const columns=plan(model,spec()).metrics.map(m=>m.key);
      return {mode,columns,valid,sd,source,time};
    };
    el("remember").onclick=()=>{
      try{
        localStorage.setItem(memoryKey,JSON.stringify(settings()));
        info("已在当前浏览器地址记住选列，不保存实验数据。");
      }catch{info("无法记住，下次需重新选择。仍可下载。")}
    };
    el("forget").onclick=()=>{
      try{localStorage.removeItem(memoryKey);info("已清除记忆，当前选列保持不变。")}
      catch{info("未能访问当前浏览器的存储。")}
    };
    el("template").onclick=()=>{
      const link=make("a",{download:"GUV-选列方案.json"});
      const json=JSON.stringify({format:memoryKey,settings:settings()},null,2);
      link.href=URL.createObjectURL(new Blob([json],{type:"application/json"}));
      link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      info("已请求保存选列方案，不含实验数据。");
    };
    el("import").onclick=()=>el("open").click();
    el("open").onchange=async()=>{
      const file=el("open").files?.[0],seq=revision;
      if(!file)return;
      el("open").value="";
      try{
        if(file.size>16384)throw Error();
        const obj=JSON.parse(await file.text());
        if(seq!==revision||building||!root.isConnected)return;
        if(obj?.format!==memoryKey||!useSettings(obj.settings,true))throw Error();
        info("已载入选列方案，请核对视野、帧号与通道。");
      }catch{info("请选择有效且与本项目兼容的 GUV 选列方案 JSON。")}
    };
    el("save").onclick=async()=>{
      if(!current||building||blocked())return;
      const {set,n,cfg}=current;
      building=true;
      const controls=[...root.querySelectorAll("button,input,select")].filter(b=>!b.disabled&&b!==el("close"));
      controls.forEach(b=>b.disabled=true);
      const seq=revision;
      try{
        const field=(cfg.field||"全部视野")+((cfg.first||cfg.last)?"_帧"+(cfg.first||"起点")+"-"+(cfg.last||"末帧"):"");
        const name=String(context.study||"项目").replace(/[\\/:*?"<>|\r\n]/g,"_").slice(-54);
        const {write,save}=model.csvFile([name,title,"简表",field,detail()?"逐球逐帧":track()?"按编号汇总":"逐帧"].join("_")+".csv");
        write(set.headers);
        let total=0;
        for(const r of set.entries()){
          write(r);total++;
          if(total%2500===0){
            info("正在整理 "+total+" / "+n+" 行…");
            await new Promise(resolve=>setTimeout(resolve,0));
            if(seq!==revision||!root.isConnected)return;
          }
        }
        if(total!==n||blocked())throw Error("名单已变动，请重新打开简表。");
        save();info("已请求下载 "+total+" 行。完整表未改动。");
      }catch(e){info(String(e.message||e))}
      finally{building=false;controls.forEach(b=>b.disabled=false)}
    };
    el("close").onclick=()=>{revision++;context.close()};
    root.addEventListener("keydown",e=>e.stopPropagation());
    let remembered=null;
    try{remembered=JSON.parse(localStorage.getItem(memoryKey))}catch{}
    function useSettings(data,strict=false){
      if(!data||!["object","frame","track"].includes(data.mode)||!Array.isArray(data.columns))return false;
      const scope=coverage(fieldList());
      const list=catalog.filter(m=>data.columns.includes(m.key)&&available(m,data.mode,scope));
      if(!list.length||(strict&&(list.length!==data.columns.length||!["sd","source","time","valid"].every(k=>typeof data[k]==="boolean"))))return false;
      cols=new Set(list.map(m=>m.key));chosen="";
      el("mode").value=data.mode;
      for(const [k,s] of [["valid","n"],["time","time"],["source","names"],["sd","sd"]])el(s).checked=data[k]===true;
      series();render();return true;
    }
    if(!useSettings(remembered))preset("size");
  }
  function open(model,options){
    if(model.pending||options.blocked?.())return;
    model.sync();
    const dialog=make("dialog",{id:"mx-dialog"});
    dialog.setAttribute("aria-label","自定义简表");
    document.body.append(dialog);
    const stale=()=>{
      if(dialog.open){dialog.close();dialog.remove()}
    };
    const changed=e=>{if(!e.key||e.key.startsWith("guv-review-settings:")||e.key.startsWith("guv-manual:"))stale()};
    dialog.onclose=()=>{removeEventListener("storage",changed);dialog.remove()};
    addEventListener("storage",changed);
    try{
      mount(dialog,model,{...options,close:stale});
      dialog.showModal();
    }catch(e){removeEventListener("storage",changed);dialog.remove();throw e}
  }
  return {catalog,plan,open,mount,identity};
})();

if(typeof document!=="undefined"&&document.getElementById("mx-confirmed")){
  const holder=document.getElementById("mx-confirmed"),data=window.GUV_STUDY;
  try{
    if(data?.simpleAnalysis?.stage!=="confirmed")throw Error("请从完整复核中打开「自定义简表」。确认后这里会显示已确认版本。");
    const flow=GUVReviewFlow(data);
    const sheet=GUVSelectionModel(data,flow,{savedOnly:true});
    GUVMetricExport.mount(holder,sheet,{study:data.study,close:()=>location.href="正式统计/index.html"});
    document.getElementById("mx-close").textContent="返回正式统计";
  }catch(e){holder.textContent="无法打开已确认简表。"+String(e.message||e)}
}