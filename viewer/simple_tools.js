"use strict";

// One source of truth in trial and review. The range is an input aid, not a
// second setting. In auto mode the thumb follows the saved field value.
window.GUVSensitivityControl=function(input){
  const host=document.createElement("div");
  host.className="sensitivity-control";
  const label=input.closest("label");
  label.before(host);
  host.append(label);
  const bar=document.createElement("input"),auto=document.createElement("button"),note=document.createElement("small");
  bar.type="range";bar.min=input.min;bar.max=input.max;bar.step="0.01";
  bar.id="sensitivity-bar";bar.setAttribute("aria-label","找球灵敏度滑杆");
  auto.id="sensitivity-auto";auto.type="button";auto.className="soft";auto.textContent="自动";
  auto.dataset.tip="恢复逐视野自动调节。";
  note.id="sensitivity-hint";note.setAttribute("translate","no");
  input.setAttribute("aria-describedby",note.id);bar.setAttribute("aria-describedby",note.id);
  host.append(bar,auto,note);
  let saved=null;
  function refresh(field){
    if(field)saved=field.smartTuning?.selected?.sensitivity;
    const en=window.GUVLocale?.language==="en",manual=input.value!=="",ok=input.validity.valid;
    const value=Number.isFinite(saved)?saved:null;
    const shown=value===null?"":value.toFixed(2);
    input.placeholder=shown||(en?"Auto":"自动");
    bar.disabled=auto.disabled=input.disabled;
    bar.value=manual&&ok?input.value:String(value??1);
    auto.setAttribute("aria-pressed",String(!manual&&ok));
    bar.setAttribute("aria-valuetext",manual&&ok?input.value:(en?"Auto":"自动")+(shown?" · "+shown:""));
    note.textContent=!ok?(en?"Enter 0.65–1.50, or select Auto.":"请输入 0.65–1.50，或选自动。"):
      (shown?(en?"Saved for this field ":"本视野已用 ")+shown+"  ·  ":"")+
      (en?"Higher detects fainter edges and may add noise.":"调高可多找弱边缘，也易误圈杂点。");
    host.classList.toggle("invalid",!ok);
  }
  function set(value){
    if(input.disabled)return;
    input.value=value;
    input.dispatchEvent(new Event("input",{bubbles:true}));
  }
  bar.addEventListener("input",()=>set(bar.value));
  auto.onclick=()=>set("");
  input.addEventListener("input",()=>refresh());
  window.addEventListener("guv-language",()=>refresh());
  refresh();
  return refresh;
};

window.GUVMountExpertControls=function(host,inline=false){
  if(!host)return;
  host.innerHTML=`<details id="relink-panel"><summary data-tip="接回不同编号时核对位移、直径和图像相似度。同一编号中间缺测时，在原图上逐帧找边界。">断轨接回条件 <span id="relink-badge"></span></summary>

<div class="toolRow"><label><input type="checkbox" id="relink-enabled"> 启用断轨接回</label><button id="relink-reset" type="button">使用推荐阈值</button></div>
<div class="toolRow"><label data-tip="相邻帧间怎样判断同一颗球。严格匹配优先减少串号，允许更大变化适用于位移或尺寸变化较明显的轨迹。断轨后的接回力度另设。">相邻帧匹配 <select id="fit"><option value="recommended">自动推荐</option><option value="conservative">严格</option><option value="adaptive">允许更大变化</option><option value="legacy">传统匹配</option></select></label></div><div class="relink-controls">
  <div><label data-tip="限制两个不同编号片段之间允许空几帧。补找同一编号缺失的原图由「同号补找」单独控制。">异号最长间隔<span><input id="relink-max_gap" type="number" min="0" max="12" step="1" required> 帧</span></label><input id="relink-max_gap-bar" aria-label="空帧上限滑杆" type="range" min="0" max="12" step="1"></div>
  <div><label>漂移校正后的最大位移<span><input id="relink-max_shift" type="number" min="0.1" max="1.5" step="any" required> 倍半径</span></label><input id="relink-max_shift-bar" aria-label="位移上限滑杆" type="range" min="0.1" max="1.5" step=".01"></div>
  <div><label>最大直径变化<span><input id="relink-max_size_change" type="number" min="5" max="80" step="any" required> %</span></label><input id="relink-max_size_change-bar" aria-label="直径变化上限滑杆" type="range" min="5" max="80" step=".1"></div>
  <div><label>最低图像相似度<span><input id="relink-min_similarity" type="number" min="40" max="98" step="any" required> %</span></label><input id="relink-min_similarity-bar" aria-label="图像相似度下限滑杆" type="range" min="40" max="98" step=".1"></div>
</div>
<div class="toolRow"><label data-tip="前后同号时，逐帧查原图。只延长补找范围，不放宽异号匹配。超过 12 帧仅查近静止的荧光圆球。">同号补找 <select id="relink-same-id">
  <option value="0">跟随接回力度</option><option value="6">最多 6 帧</option><option value="12">最多 12 帧</option><option value="90">最多 90 帧</option>
</select></label></div>
<p id="relink-status" class="hint" role="status"></p><button type="button" id="relink-baseline" hidden>切回已保存证据的追踪档</button>
<div id="relink-list" hidden><div class="toolRow"><label>查看候选 <select id="relink-filter"><option value="all">全部</option><option value="accepted">已接回</option><option value="rejected">未接回</option></select></label>
  <label>查找编号 <input id="relink-search" type="search" placeholder="例如 G126 或 G519"></label><label><input id="relink-current" type="checkbox"> 仅看片段含当前帧</label>
  <button type="button" id="relink-prev">上一页</button><span id="relink-page"></span><button type="button" id="relink-next">下一页</button></div>
  <div class="relink-table"><table><thead><tr><th>新编号 → 旧编号</th><th>原始帧</th><th>空帧</th><th>位移 / 半径</th><th>直径变化</th><th>相似度</th><th>当前判断</th></tr></thead><tbody id="relink-rows"></tbody></table></div></div>
</details>
<details id="advanced">
<summary>关键帧、入组对照帧与检测设置</summary>
<div class="toolGroup"><div class="toolRow"><label>跳到关键帧 <select id="keyJump" aria-label="跳到关键帧"></select></label><button id="keyGo" type="button">定位</button>
<button id="bookmark" type="button">收藏当前帧</button><button id="pinKey" type="button">将当前帧加入校准关键帧</button></div>
<div class="toolRow"><label>统计对象 <select id="cohortMode"><option value="all">逐帧检测全部球</option><option value="since">从指定帧起逐帧统计</option><option value="forward">从原图指定帧重新建号</option><option value="anchor">固定对照帧编号，只向后统计</option><option value="reference">按对照帧筛选全段</option></select></label>
<label id="cohortRefLabel" hidden>原始帧号 <input type="number" id="cohortFrame" list="cohortFrames" min="1" max="10000000" step="1"><datalist id="cohortFrames"></datalist></label><button id="useHere" type="button" hidden>使用当前帧</button></div>
<p id="cohortScope" class="hint"></p><p id="fitCacheHint" class="hint" hidden>这个旧项目没有保存本视野的全部追踪档。灰色档位需从桌面高级分析使用原图重算。</p></div>
<details class="subtools" id="strategyPanel"><summary>检测、轮廓与测量参数</summary>
<p class="hint" id="actualParams"></p><div class="strategyGrid">
<label data-tip="用这些原始帧比较找球策略。留空自动选择。">校准关键帧 <input id="keyframes" type="text" placeholder="自动，可输入 1,3,5" autocomplete="off"></label>
<label data-tip="「尽可能多」多查密集区域。「高质量」对异形的要求更严。">检测侧重 <select id="detection_policy"></select></label><label data-tip="圆球默认自动选方法。杆状或异形按实际轮廓查找。">目标形状 <select id="candidate_mode"></select></label>
<label data-tip="在已检出的候选上描边。下方指定测量边界时，面积和直径按指定边界重新测量。">初始描边 <select id="segmentation_strategy"></select></label>
<label data-tip="按这条边界算面积和等效直径。比较视野时请统一边界。">测量边界 <select id="area_boundary"></select></label>
<label data-tip="手动值用于所有视野。自动选法可能改变，数量不一定增加。">找球灵敏度 <input id="sensitivity" type="number" min="0.65" max="1.5" step="any" placeholder="自动（0.65–1.50）"></label>
<label>圆心定位 <select id="center_method"></select></label>
<label data-tip="用球半径的一定比例确定荧光取样区域。">荧光核心半径比例 <input id="core" type="number" min="0.15" max="0.8" step="any" placeholder="默认（0.15–0.80）"></label>
<label>用前后帧核对单帧缺口 <select id="smart_bridge"></select></label></div>
<div class="toolRow" id="motion-flags">
<label data-tip="尝试接回持续移动的轨迹。应用后重新追踪和测量，编号可能改变。"><input type="checkbox" id="drift_tracking"> 漂移追踪</label>
<label data-tip="在每个视野的全部已测轮廓中查找 1→2 变化。应用后查看候选，不改变入选名单。"><input type="checkbox" id="split_detection"> 分裂检测（1→2）</label>
</div>
<div class="toolRow"><button id="resetStrategy" type="button">恢复智能策略</button><span class="hint">这些参数用于下一次原图计算。</span></div></details>
<details id="legacyPanel" class="subtools"><summary>双帧对照、人工纠错与导出</summary>
<div class="toolRow"><label>浏览参考帧 <select id="compareFrame"></select></label><label>原项目 GUV 编号 <input id="baseTrack" list="baseIds" placeholder="可留空，例 G07"><datalist id="baseIds"></datalist></label></div>
<nav class="legacyLinks" aria-label="原项目复核工具">
<a id="openTracks" target="singleReviewTool" href="单球原图与轨迹.html">双帧对照与单球曲线</a>
<a id="openNote" target="singleReviewTool" href="单球原图与轨迹.html">标记错号、缺测或建议轮廓</a>
<a id="openHistory" target="singleReviewTool" href="单球原图与轨迹.html">复核记录与意见导入导出</a>
<a id="openAuto" target="singleReviewTool" href="自动复核.html">自动复核与寻回记录</a>
<a id="openAB" target="singleReviewTool" href="参数与追踪复核.html">A/B 同步回放</a>
<a id="openFilter" target="singleReviewTool" href="筛选后导出.html">按尺寸与形态筛选、导出 CSV</a>
<a id="openTables" target="singleReviewTool" href="单球原图与轨迹.html">原始数据与参考格式 CSV</a></nav>
<p class="hint" id="toolContext"></p>
<div id="legacyEmbed" hidden><div class="toolRow"><strong id="toolName"></strong><a id="toolTab" target="_blank" rel="noopener">新窗口打开</a><button type="button" id="closeTool">收起工具</button></div>
<iframe name="singleReviewTool" id="toolFrame" title="原项目复核工具"></iframe></div></details>
</details>
<p id="strategyPending" role="status" hidden></p>`;
  if(inline){
    host.querySelector("#relink-panel>summary").firstChild.nodeValue="接回条件 ";
    host.querySelector("#advanced>summary").textContent="关键帧与入组";
    host.querySelector("#core").id="expert-core";
    host.querySelector("#legacyPanel").remove();
    host.querySelector("#strategyPanel summary").textContent="校准、圆心与荧光测量";
    host.querySelector("#resetStrategy").textContent="恢复自动找球与测量";
    host.querySelector("#actualParams").hidden=true;
    host.querySelector("#advanced").open=false;
    host.querySelector("#strategyPanel").open=true;
    host.querySelector("#fitCacheHint").textContent="此追踪档缺少已保存的编号预览，更新后显示实际结果。";
  }
};
// Controls that are optional during a smart analysis. Browsing a key frame or a
// historical observation must not implicitly change the statistical cohort.
window.GUVAdvanced=function(study,api,draft){
  const el=api.element||(id=>document.getElementById(id)), cfg=study.simpleAnalysis;
  const choices={
    detection_policy:{quality:"高质量",quantity:"尽可能多"},
    candidate_mode:{free_outline:"含杆状或异形 · 按实际轮廓",multiscale:"多尺度找球",edge_circle:"原图边缘＋圆形约束",hybrid:"霍夫圆与阈值轮廓",hough:"霍夫圆",contour:"阈值轮廓"},
    segmentation_strategy:{free_outline:"原图闭合轮廓",best_circle:"最佳拟合圆",profile:"时序核对膜峰与轮廓",temporal:"时序锁定边缘",edge_circle:"原图边缘＋圆形约束",auto:"自适应原图轮廓",rim:"膜亮带峰位",inner_rim:"膜亮带内缘",disk:"外侧强度梯度",legacy:"初始检测轮廓（估计）"},
    area_boundary:{follow:"跟随描边（原有指定）",inner_rim:"膜亮带内缘",rim:"膜峰",disk:"外侧强度边缘"},
    center_method:{circle:"稳健圆拟合",centroid:"轮廓面积质心"},
    smart_bridge:{true:"启用",false:"关闭"}
  };
  const keys=[...Object.keys(choices),"sensitivity","core","keyframes"];
  const flags=["drift_tracking","split_detection"];
  const initial=cfg.strategy||{};
  const params=new URLSearchParams(location.search), invalid=[];
  const frameNumber=v=>Number.isSafeInteger(v)&&v>=1&&v<=10000000;
  const record=v=>v!==null&&typeof v==="object"&&!Array.isArray(v);
  function override(name,valid,fallback){
    if(!params.has(name))return fallback;
    try{const v=JSON.parse(params.get(name));if(record(v)&&valid(v))return v;}catch{}
    invalid.push(name==="strategy"?"高级策略":"对照帧");return fallback;
  }
  function validStrategy(v){
    return Object.entries(v).every(([k,x])=>{
      if(k==="keyframes")return Array.isArray(x)&&x.every(frameNumber);
      if(k==="sensitivity")return Number.isFinite(x)&&x>=.65&&x<=1.5;
      if(k==="core")return Number.isFinite(x)&&x>=.15&&x<=.8;
      if(k==="smart_bridge"||flags.includes(k))return typeof x==="boolean";
      return Object.hasOwn(choices,k)&&typeof x==="string"&&Object.hasOwn(choices[k],x);
    });
  }
  function validCohort(v){
    if(!["all","reference","forward","anchor","since"].includes(v.mode)||!record(v.frames)||Object.keys(v).some(k=>k!=="mode"&&k!=="frames"))return false;
    return Object.entries(v.frames).every(([key,t])=>{
      if(!/^[0-9]+_[0-9]+$/.test(key)||!frameNumber(t))return false;
      const f=study.fields.find(f=>f.key===key);
      return study.previewOnly||Boolean(f&&(f.trackingStartFrame||f.frames.some(fr=>fr.sourceFrame===t)));
    });
  }
  for(const [key,options] of Object.entries(choices)){
    const defaults={detection_policy:"均衡",candidate_mode:"圆球为主（自动）",area_boundary:"跟随描边"};
    const box=el(key);
    box.replaceChildren(new Option(defaults[key]||"自动（默认）",""));
    const groups=key==="candidate_mode"?[
      ["",["free_outline"]],["手动指定找球方法",["multiscale","edge_circle","hybrid","hough","contour"]]
    ]:key==="segmentation_strategy"?[
      ["按原图描边",["free_outline","rim","inner_rim","disk"]],
      ["按圆形拟合",["best_circle","edge_circle"]],
      ["其他方法",["profile","temporal","auto","legacy"]]
    ]:[["",Object.keys(options)]];
    for(const [title,values] of groups){
      const host=title?document.createElement("optgroup"):box;
      if(title){host.label=title;box.append(host);}
      for(const value of values){
        const option=new Option(options[value],value);
        if(key==="area_boundary"&&value==="follow")option.hidden=true;
        host.append(option);
      }
    }
  }
  const saved=override("cohort",validCohort,draft?.cohort||cfg.cohort||{mode:"all",frames:{}}), refs={...cfg.cohort?.frames,...saved.frames};
  for(const f of study.fields)if(!Object.hasOwn(refs,f.key))refs[f.key]=f.frames[0].sourceFrame;
  function showMode(mode){
    const box=el("cohortMode");

    box.value=mode;
  }
  showMode(saved.mode);
  const preferredViewRef=new Map();
  let marks=[];
  const markStore=window.GUVReviewMarks?.open("bookmarks",[],items=>{
    marks=items;if(api.context().frame){keyList();current();}
  },message=>{el("status").textContent=String(message);});
  el("bookmark").disabled=!markStore;
  function fillStrategy(value,resetMethods=false){
    if(!resetMethods)for(const key of flags)el(key).checked=value[key]===true;
    for(const key of keys)el(key).value=key==="keyframes"?(value[key]||[]).join(", "):String(value[key]??"");
  }
  function strategy(){
    const s={};
    for(const key of flags)if(el(key).checked)s[key]=true;
    for(const key of keys){
      const raw=el(key).value.trim();if(!raw)continue;
      if(key==="keyframes")s[key]=[...new Set(raw.split(/[\s,，;；]+/u).filter(Boolean).map(Number))].sort((a,b)=>a-b);
      else if(key==="sensitivity"||key==="core")s[key]=Number(raw);
      else if(key==="smart_bridge")s[key]=raw==="true";
      else s[key]=raw;
    }
    return s;
  }
  function cohort(){
    return el("cohortMode").value!=="all"?{mode:el("cohortMode").value,frames:{...refs}}:{mode:"all",frames:{}};
  }
  function refNumber(){return Number(el("cohortFrame").value);}
  function reference(){return el("cohortMode").value!=="all"?refNumber():null;}
  function sorted(v){return JSON.stringify(Object.fromEntries(Object.entries(v).sort(([a],[b])=>a.localeCompare(b))));}
  function pending(){
    const {field,alternate}=api.context(),s=strategy();
    const edited=keys.some(k=>JSON.stringify(initial[k])!==JSON.stringify(s[k]));
    const temporal=alternate&&["temporal","profile","best_circle"].includes(field?.outlineMethod);
    el("strategyPending").hidden=!(edited||temporal);
    if(edited)el("strategyPending").textContent=api.inline?"主图保留本版实测":"主图仍显示本版实测。可先预览局部原图，或按当前设置试跑。";
    else if(temporal)el("strategyPending").textContent="正在预看所选追踪档的编号；时序轮廓或拟合圆的尺寸与形态会在重新计算后更新。";
  }
  function validate(report=true){
    if(reference()!==null){
      const valid=el("cohortFrame").checkValidity();
      if(!valid){if(report){el("advanced").open=true;el("cohortFrame").reportValidity();}return false;}
    }
    const text=el("keyframes").value.trim();
    const num=strategy().keyframes||[];
    el("keyframes").setCustomValidity(text&&(!num.length||num.some(v=>!Number.isSafeInteger(v)||v<1||v>10000000))?"请输入有效的正整数原始帧号，用逗号分隔。":"");
    for(const key of ["keyframes","sensitivity","core"]){
      if(!el(key).checkValidity()){if(report){el("advanced").open=true;el("strategyPanel").open=true;el(key).reportValidity();}return false;}
    }
    return true;
  }
  function keyList(){
    const {field,frame,idFrames}=api.context();if(!field)return;
    const information=new Map(),last=new Map(),retained=Number(el("keyJump").value);
    const add=(t,label)=>{if(!information.has(t))information.set(t,[]);information.get(t).push(label);};
    for(const t of field.smartTuning?.representative_frames||[])add(t,"运行时校准");
    for(const t of strategy().keyframes||[])add(t,"指定校准");
    for(const m of marks)if(m.field===field.key)add(m.sourceFrame,"已收藏");
    for(const [i,fr] of field.frames.entries()){
      let tentative=0,recovered=0;
      for(const value of idFrames[i]||[]){
        if(value<0){tentative++;continue;}
        if(last.has(value)&&fr.sourceFrame-last.get(value)>1)recovered++;
        last.set(value,fr.sourceFrame);
      }
      if(tentative)add(fr.sourceFrame,"编号待定 "+tentative);
      if(recovered)add(fr.sourceFrame,"缺测后同号重现 "+recovered);
    }
    const options=[];
    for(const fr of field.frames){const labels=information.get(fr.sourceFrame);
      if(labels?.length)options.push(new Option("第 "+fr.sourceFrame+" 帧 · "+labels.join(" / "),String(fr.sourceFrame)));}
    el("keyJump").replaceChildren(...(options.length?options:[new Option("当前视野暂无已标关键帧","")]));
    const pick=[retained,frame?.sourceFrame].find(n=>options.some(o=>Number(o.value)===n));
    if(pick)el("keyJump").value=String(pick);el("keyGo").disabled=!options.length;
  }
  function fieldChanged(){
    const {field}=api.context(),f=field;
    el("cohortFrame").value=refs[f.key];el("cohortFrames").replaceChildren(...f.frames.map(r=>new Option(r.sourceFrame)));
    if(!api.inline){
    el("compareFrame").replaceChildren(...f.frames.map(r=>new Option(r.sourceFrame,String(r.sourceFrame))));
    el("compareFrame").value=String(preferredViewRef.get(f.key)||f.frames[0].sourceFrame);
    const ids=new Set(f.frames.flatMap(fr=>fr.objects.map(o=>o[0])));
    el("baseIds").replaceChildren(...Array.from(ids,id=>new Option(id)));
    el("baseTrack").value="";
    }
    el("actualParams").textContent="当前视野已算设置 · "+[f.candidateMode,f.outlineMethod,f.areaBoundary].map((v,i)=>
      choices[["candidate_mode","segmentation_strategy","area_boundary"][i]][v]||v).join(" / ")+
      "。已用校准帧 "+(f.smartTuning?.representative_frames||[]).join("、")+"。";
    setScope();keyList();pending();
  }
  function setScope(){
    const {field}=api.context();if(!field)return;
    const t=reference(),fixed=t!==null,exists=field.frames.some(f=>f.sourceFrame===t);
    el("cohortRefLabel").hidden=!fixed;el("useHere").hidden=!fixed;
    const needSelected=fixed&&(!Number.isSafeInteger(t)||t<1||t>10000000||(!exists&&!study.previewOnly&&!(field.trackingStartFrame&&el("cohortMode").value==="forward")));
    el("cohortFrame").setCustomValidity(needSelected?"请选择该视野中存在的原始帧号。":"");
    if(!fixed)el("cohortScope").textContent="全场模式每帧按当前大小和形态筛选。";
    else if(el("cohortMode").value==="since")el("cohortScope").textContent="从原始第 "+t+" 帧起逐帧选球，后续出现的球也可入选。";
    else if(el("cohortMode").value==="anchor")el("cohortScope").textContent="按原始第 "+t+" 帧的既有编号向后统计。";
    else if(el("cohortMode").value==="forward")el("cohortScope").textContent="原始第 "+t+" 帧建组，仅向后追踪。修改起点后应用参数，将重新读取原图并建立编号。";
    else if(!exists)el("cohortScope").textContent="当前结果未包含这个原始对照帧。请重新试跑或分析全段后查看该组编号。";
    else el("cohortScope").textContent="第 "+t+" 帧按大小及形态固定编号。其他帧沿用这批编号，逐帧检查形态，允许大小变化。"+(study.previewOnly?" 全段中首次出现的其他视野默认使用各自第一实际帧。":"");
  }
  function links(){
    if(api.inline)return;
    const {field,frame,selected,alternate,relinkChanged,range}=api.context();if(!field||!frame)return;
    const typed=el("baseTrack").value.trim(),number=/^G?(\d+)$/i.exec(typed);
    const requested=number?field.key+"_G"+number[1].padStart(2,"0"):typed;
    const identity=requested||selected?.o[0];
    const q=new URLSearchParams({field:field.key,frame:frame.sourceFrame,ref:el("compareFrame").value});
    if(identity)q.set("guv",identity);
    const detail="单球原图与轨迹.html?";
    for(const [id,target] of [["openTracks","compare"],["openNote","note"],["openHistory","reviews"],["openTables","figures"]]){
      const p=new URLSearchParams(q);p.set("tool",target);el(id).href=detail+p;
    }
    const c=reference(),s=new URLSearchParams(q);
    Object.entries({lo:range[0],hi:range[1],clear:el("clear").checked?1:0,clearStrictness:el("clear-strictness").value,mode:c===null?"per_frame":"reference",ref:c??frame.sourceFrame}).forEach(([k,v])=>s.set(k,v));
    el("openFilter").href="筛选后导出.html?"+s;
    el("openAB").href="参数与追踪复核.html?"+s;
    el("openAuto").hidden=!field.autoReview;
    el("toolContext").textContent=alternate||relinkChanged?"这些工具使用运行时保存的编号。选中当前观测后，可核对同位置的原编号；新追踪方案重算后可按新编号纠错。":
      "详细工具使用该项目已保存的原始测量与编号。浏览参考帧用于并排观察；统计按上方“统计对象”决定。";
  }
  function current(){
    const {field,frame}=api.context();if(!field||!frame)return;
    const marked=marks.some(m=>m.field===field.key&&m.sourceFrame===frame.sourceFrame);
    el("bookmark").textContent=marked?"取消收藏本帧":"收藏当前帧";el("bookmark").setAttribute("aria-pressed",String(marked));links();
  }
  fillStrategy(override("strategy",validStrategy,draft?.strategy||initial));
  el("keyGo").onclick=()=>{const t=Number(el("keyJump").value);if(t)api.jump(t);};
  el("bookmark").onclick=async()=>{
    const {field,frame}=api.context();if(!markStore||!frame)return;
    try{
      await markStore.ready;
      const id=field.key+"_"+frame.sourceFrame;
      const rest=marks.filter(m=>m.field!==field.key||m.sourceFrame!==frame.sourceFrame);
      if(rest.length===marks.length)rest.push({id,field:field.key,sourceFrame:frame.sourceFrame,updated:new Date().toISOString()});
      await markStore.save(rest);
    }catch(e){el("status").textContent="收藏保存失败："+e.message;}
  };
  el("pinKey").onclick=()=>{
    const {frame}=api.context();const list=strategy().keyframes||[];
    if(list.some(v=>!Number.isSafeInteger(v)||v<1)){el("strategyPanel").open=true;validate();return;}
    el("keyframes").value=[...new Set([...list,frame.sourceFrame])].sort((a,b)=>a-b).join(", ");
    el("strategyPanel").open=true;keyList();pending();
  };
  el("resetStrategy").onclick=()=>{fillStrategy({},true);el("keyframes").setCustomValidity("");keyList();pending();};
  for(const key of keys)el(key).addEventListener("input",()=>{if(key==="keyframes"){el(key).setCustomValidity("");keyList();}pending();});
  el("cohortMode").onchange=()=>{setScope();api.refresh();};
  el("cohortFrame").oninput=()=>{const t=refNumber();if(Number.isSafeInteger(t)&&t>0)refs[api.context().field.key]=t;setScope();api.refresh();};
  el("useHere").onclick=()=>{const {field,frame}=api.context();el("cohortFrame").value=refs[field.key]=frame.sourceFrame;setScope();api.refresh();};
  if(!api.inline){
  el("compareFrame").onchange=()=>{preferredViewRef.set(api.context().field.key,Number(el("compareFrame").value));links();};
  el("baseTrack").oninput=links;
  document.querySelector(".legacyLinks").onclick=e=>{
    const a=e.target.closest("a");if(!a||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
    el("legacyEmbed").hidden=false;el("toolName").textContent=a.textContent;el("toolTab").href=a.href;
  };
  el("closeTool").onclick=()=>{el("legacyEmbed").hidden=true;};
  }
  function sync(settings){
    if(sorted(strategy())!==sorted(settings.strategy))fillStrategy(settings.strategy);
    const mode=settings.cohort.mode, frame=api.context().field;
    showMode(mode);
    for(const f of study.fields)refs[f.key]=settings.cohort.frames[f.key]??f.frames[0].sourceFrame;
    if(frame)el("cohortFrame").value=refs[frame.key];
    setScope();validate(false);pending();
  }
  return {fieldChanged,current,keyList,pending,setScope,cohort,reference,strategy,validate,invalid,sync,
    lock(value){for(const id of [...keys,...flags,"cohortMode","cohortFrame","useHere","resetStrategy","pinKey"])el(id).disabled=value;}};
};

window.GUVTargetHelp=function(el,clear,edit){
  const byId=id=>document.getElementById(id);
  // Tie explanations to the existing strategy + selection controls. No second draft.
  const targetFix=byId("target-fix");
  function showTarget(s){
    const cfg=s.strategy||{},free=cfg.candidate_mode==="free_outline",edge=cfg.segmentation_strategy;
    const quality=el("detection_policy").querySelector('option[value="quality"]');
    if(quality){
      quality.hidden=!free&&cfg.detection_policy!=="quality";
      const label=free?"高质量":"高质量（与均衡同检出）";
      if((window.GUVLocale?.sourceText(quality)||quality.textContent)!==label)quality.textContent=label;
    }
    const override=(edge&&!["free_outline","auto"].includes(edge))||
      (cfg.area_boundary&&cfg.area_boundary!=="follow");
    const message=byId("target-text"),card=byId("target-hint");
    const output=byId("shape-option");
    let text="",action="",kind="";
    if(free&&s.clearOnly){
      text="已选含杆状或异形，但「只选清晰单球」可能把它们筛掉。";
      action="关闭清晰单球筛选";kind="include";
    }else if(!free&&edge==="free_outline"){
      text="只改描边不会补找杆状目标。要找异形，请同时改分析对象。";
      action="改为找杆状或异形";kind="find";
    }else if(free&&override){
      text="已选含杆状或异形，手动指定的描边或面积边界可能改变测量结果。";
      action="描边和面积跟随闭合轮廓";kind="follow";
    }else if(free){
      text="沿原图找闭合轮廓，保留非圆目标。";
      if(output&&!output.hidden&&el("shape-mode").value!=="cluster"){
        text+="需要长度和类别时，可添加到正式统计。";
        action="选择详细测量与分类";kind="export";
      }
    }else if(output&&!output.hidden&&el("shape-mode").value==="cluster"){
      text="分类只分析已有轮廓。想补找杆状或异形，请改「分析对象」。";
    }else if(edge==="best_circle"){
      text="用最佳拟合圆测量面积和直径，适合接近圆形的目标。";
    }
    card.hidden=!text;card.classList.toggle("target-conflict",!!action&&kind!=="export");
    message.textContent=text;targetFix.hidden=!action;
    targetFix.dataset.kind=kind;targetFix.textContent=action;
  }
  targetFix.onclick=()=>{
    if(targetFix.disabled||targetFix.hidden)return;
    const choice=targetFix.dataset.kind;
    if(choice==="export"){
      const select=el("shape-mode");
      if(!select||select.disabled||byId("shape-option").hidden)return;
      select.value="cluster";select.dispatchEvent(new Event("change",{bubbles:true}));
      select.focus({preventScroll:true});return;
    }
    if(choice==="include"){
      if(clear.checked)clear.click();
      return;
    }
    if(choice==="find")el("candidate_mode").value="free_outline";
    if(choice==="follow"){el("segmentation_strategy").value="";el("area_boundary").value="";}
    edit();
  };
  return showTarget;
};

window.GUVReviewExpert=function(study,flow,state,apply,locate){
  const byId=id=>document.getElementById(id), host=byId("review-expert");
  GUVMountExpertControls(byId("expert-controls"),true);
  const el=id=>byId(id==="core"?"expert-core":id==="status"?"flow-message":id);
  const selection=()=>flow.selection(state.field);
  const expert=GUVAdvanced(study,{
    inline:true,element:el,context:()=>({field:state.field,frame:state.field.frames[state.time],
      idFrames:selection().replay.ids,alternate:selection().identityPreview}),
    refresh:edit,jump:t=>locate(t)
  },flow.def);
  const links=GUVRelink.panel(flow.def.relink,edit,locate,()=>{
    el("fit").value=state.field.trackingProfile?.selected||"recommended";edit();
  },apply);
  // Keep one live control per setting, shared with preflight and the draft.
  const quick=byId("method-controls"),bar=byId("method-bar");
  const showTarget=window.GUVTargetHelp(el,byId("flow-clear"),edit);
  function showUsed(f){
    const t=f.smartTuning||{},pick=t.selected||{},profile=f.trackingProfile||{};
    const names=(id,value)=>{
      const opt=[...el(id).options].find(o=>o.value===value);
      return window.GUVLocale?.sourceText(opt)||opt?.textContent||value||"未记录";
    };
    const ch=f.smartLocator?.name||f.channels?.find(c=>String(c.id)===String(f.locator))?.name;
    const method=f.candidateMode||pick.candidate_mode,outline=f.outlineMethod||pick.segmentation_strategy;
    const edge=f.areaBoundary||pick.area_boundary;
    const short=(id,v)=>v?names(id,v):"未记录";
    const summary=[
      "定位 "+(ch||"未记录"),"找球 "+short("candidate_mode",method).replace(/找球$/,""),
      "灵敏度 "+(Number.isFinite(pick.sensitivity)?String(pick.sensitivity):"未记录"),
      "描边 "+short("segmentation_strategy",outline),
      "面积 "+(f.circleSize?"拟合圆":f.areaBoundaryLabel||(edge==="follow"?short("segmentation_strategy",outline):short("area_boundary",edge))),
      "追踪 "+(profile.selected==="legacy"?"基线匹配":short("fit",profile.selected))
    ];
    byId("method-used").textContent=summary.join("　·　");
    const box=byId("method-evidence");
    box.replaceChildren();
    function line(label,value){
      if(!value)return;
      const row=document.createElement("p"),title=document.createElement("strong");
      title.textContent=label+"　";row.append(title,String(value));box.append(row);
    }
    const manual=study.simpleAnalysis?.strategy||{};
    line("校准帧",t.representative_frames?.join("、")||"未记录");
    line("定位通道",f.smartLocator?.fixed?"已手动指定":f.smartLocator?.reason);
    line("找球与分割",t.reason);
    line("校准复用",t.reuse?.reason);
    const measured=new Set(study.fields.map(field=>field.circleSize?"拟合圆":field.areaBoundaryLabel||field.outlineMethod).filter(Boolean));
    if(measured.size>1)line("边界不同","此项目各视野使用了不同的测量边界。比较尺寸前请核对。");
    const retry=f.localRecovery?.boundaryRetry,ring=f.localRecovery?.ringGap;
    if(retry?.measured)line("补回尺寸",String(retry.measured)+" · 原编号保留，重新测量缺失的外缘。");
    const arcs=ring?.arcs;
    if(arcs?.missing){
      line("分区圆弧补测",arcs.added+" · 已对照前后轮廓并核对当帧原图。");
      if(arcs.multiFrame)line("其中多帧缺口",arcs.multiFrame+" · 按补回的球帧计数。");
      if(arcs.extended)line("其中延长搜索",arcs.extended+" · 仅延长同号补找范围。");
      if(arcs.ridgeAdded)line("亮膜定位",arcs.ridgeAdded+" · 外沿不清时，用亮膜两侧的亮度变化定位。");
      if(arcs.spotAdded)line("膜边有小亮点",arcs.spotAdded+" · 按整圈边缘核对，未更改小目标编号。");
      if(arcs.separated)line("邻球分界已核对",arcs.separated+" · 两颗球各有边缘，球心之间至少 5 条取样线能看到亮带。");
      if(arcs.longAdded)line("长缺口补测",arcs.longAdded+" · 只统计通过同号、位置和连续性核查的实测帧。");
      if(arcs.adjacent)line("其中邻球接触",arcs.adjacent+" · 仍需单独检查接触处的测量边界。");
      const failed=arcs.rejected||{},stats=document.createElement("details"),title=document.createElement("summary");
      title.textContent="哪些缺口没补上？";stats.append(title);
      const item=(label,n)=>{
        if(!n)return;
        const row=document.createElement("p"),name=document.createElement("span");
        name.textContent=label;row.append(name,"　"+n);stats.append(row);
      };
      const sum=(...keys)=>keys.reduce((n,k)=>n+(failed[k]||0),0);
      item("原模板检查后仍需核查的球帧",arcs.missing);
      item("超过同号补找帧数上限",sum("gap_limit"));
      item("帧序不连续或缺少图像",sum("timeline","missing_frame"));
      item("两端身份或边缘不可靠",sum("unverified","joined_endpoint","anchor_edge"));
      item("球太小或两端位移、尺寸差过大",sum("small","size","shift","anchor_size"));
      item("位置被占用或有其他编号竞争",sum("anchor_conflict","occupied")+(arcs.competing||0));
      item("长缺口的位置或连续性不符",sum("stationary")+(arcs.longUnsupported||0));
      item("当帧可见边缘不足",sum("edge","contact_arc"));
      item("位置、轮廓或周围纹理不符",sum("motion","profile","context","surroundings"));
      const note=document.createElement("p");
      note.textContent="按本视野保存结果统计。每颗球缺一帧计一次，只记第一个未通过的条件。多帧、延长和接触可同时发生。";
      stats.append(note);box.append(stats);
    }else if(arcs?.disabled==="brightfield")line("分区圆弧补测","定位通道为明场，未使用荧光圆弧补测。");
    if(ring?.added>(arcs?.added||0))line("原模板补测",String(ring.added-(arcs?.added||0)));
    line("追踪",profile.reason);
    line("圆心",f.centerLabel);
    const specified=Object.keys(manual).map(k=>({detection_policy:"找球策略",candidate_mode:"找球方法",
      segmentation_strategy:"分割方法",sensitivity:"灵敏度",area_boundary:"面积边界",center_method:"圆心",
      keyframes:"校准帧",smart_bridge:"单帧缺口核对",core:"核心半径比例",drift_tracking:"漂移追踪",split_detection:"分裂检测"}[k]||k));
    if(profile.requested&&profile.requested!=="recommended")specified.push("追踪匹配");
    byId("method-origin").textContent=!f.smartTuning?"实际方法":specified.length||f.smartLocator?.fixed?"实际方法（部分手选）":"本视野自动选择";
    if(specified.length)line("本版指定项",specified.join("、"));
    if(t.trials?.length||t.outline_trials?.length){
      line("代表帧比较","只展示已有评分，分数用于选择方案，不能当作识别准确率。");
      for(const [title,trials,key,id] of [["找球",t.trials,"candidate_mode","candidate_mode"],["分割",t.outline_trials,"method","segmentation_strategy"]]){
        if(!Array.isArray(trials))continue;
        const rows=trials.filter(x=>Number.isFinite(x.score)).map(x=>short(id,x[key])+
          (Number.isFinite(x.sensitivity)?" × "+x.sensitivity:"")+"　"+x.score.toFixed(1)+" 分");
        if(rows.length)line(title,rows.join("　/　"));
      }
    }
  }
  let lastShown;
  function showMethods(){
    if(lastShown===state.field||!state.field)return;
    lastShown=state.field;
    showUsed(state.field);
    bar.hidden=false;
  }
  let lastField,lastIds,lastReview,lastTime,lastSelection;
  function valid(report=false){return expert.validate(report)&&links.valid(report);}
  function edit(){
    if(valid()){
      flow.setStrategy(expert.strategy());flow.setScope(expert.cohort(),el("fit").value);
      flow.setTracking(flow.previewSettings().stability,links.settings());
    }
    apply();
  }
  function refresh(){
    syncSensitivity(state.field);
    showMethods();
    if(host.hidden)return;
    const field=state.field,pick=selection(),time=field.frames[state.time].sourceFrame;
    if(field!==lastField)expert.fieldChanged();
    else if(pick.replay.ids!==lastIds)expert.keyList();
    if(field!==lastField||pick.replay!==lastReview)links.update(field,pick.replay);
    if(field!==lastField||time!==lastTime){links.frame(time);expert.current();}
    if(lastSelection!==pick){
      expert.pending();
      el("fitCacheHint").hidden=!pick.missingProfile;
    }
    lastField=field;lastIds=pick.replay.ids;lastReview=pick.replay;lastTime=time;lastSelection=pick;
  }
  function open(show=true){
    host.hidden=!show;byId("flow-tune").setAttribute("aria-expanded",String(show));
    byId("main-filters").hidden=!show;
    byId("toggle-filters").setAttribute("aria-expanded",String(show));
    byId("filter-summary").setAttribute("aria-expanded",String(show));
    if(show){host.scrollTop=0;refresh();}
  }
  byId("flow-tune").onclick=()=>open(host.hidden);
  const close=byId("expert-close");
  if(close){
    close.onclick=()=>{
      open(false);
      const button=byId("toggle-filters");
      (button&&!button.disabled&&!button.closest("[hidden]")?button:byId("flow-tune")).focus({preventScroll:true});
    };
    document.addEventListener("keydown",e=>{
      if(e.key==="Escape"&&!host.hidden&&!document.querySelector("dialog[open]")&&!e.defaultPrevented)close.click();
    });
  }
  for(const input of byId("strategyPanel").querySelectorAll("input,select")){
    input.addEventListener(input.tagName==="SELECT"||input.type==="checkbox"?"change":"input",edit);
  }
  // Move after binding listeners so full and trial views follow the same path.
  // Use the exact same widgets and draft for both entry points.
  const filters=byId("main-filters");
  byId("filter-section").append(filters);
  byId("expert-offline").hidden=flow.online;
  for(const id of ["toggle-filters","filter-summary"])byId(id).setAttribute("aria-controls","review-expert");
  byId("toggle-filters").textContent="常用参数";
  byId("top-apply-link").onclick=e=>{
    e.preventDefault();open(false);
    const changes=byId("draft-changes");
    if(!changes.hidden)changes.open=true;
    byId("flow-panel").scrollIntoView({block:"start"});
    byId("flow-apply").focus({preventScroll:true});
  };
  const track=el("tracking-strength").closest("label");
  const oldRow=track.parentElement;
  for(const id of ["sensitivity","detection_policy","candidate_mode","relink-same-id","area_boundary"]){
    const label=el(id).closest("label"),row=label.parentElement;
    quick.append(label);
    if(!row.childElementCount)row.remove();
  }
  const syncSensitivity=GUVSensitivityControl(el("sensitivity"));
  // The field's saved value is already the auto input's placeholder. Keep
  // the longer explanation available on hover and to assistive technology.
  el("sensitivity-bar").dataset.tipSource="sensitivity-hint";
  el("relink-same-id").closest("label").before(track);
  oldRow.remove();
  el("relink-same-id").closest("label").after(el("relink-extended"));
  // The trial and full workspace edit one shared strategy, even when the
  // controls live beside their respective tools in the full review.
  const more=document.createElement("details");
  more.id="method-advanced";
  const title=document.createElement("summary");
  title.textContent="描边与匹配";
  title.dataset.tip="初始描边、相邻帧匹配与漂移";
  more.append(title);
  for(const id of ["segmentation_strategy","fit","drift_tracking"]){
    const label=el(id).closest("label"),row=label.parentElement;
    more.append(label);
    if(!row.childElementCount)row.remove();
  }
  quick.append(more);
  byId("event-toggle").after(el("split_detection").closest("label"));
  byId("motion-flags").remove();
  el("fit").onchange=edit;
  for(const id of ["resetStrategy","pinKey"])el(id).addEventListener("click",edit);
  const preflight=byId("expert-preflight");
  preflight.hidden=!flow.online;
  if(flow.online){
    const runOptions=document.createElement("details"),heading=document.createElement("summary");
    runOptions.id="run-options";
    heading.textContent="试跑与进程";
    runOptions.append(heading,preflight);
    byId("strategyPending").before(runOptions);
    // A completed result should stay reachable even after collapsing the
    // settings. Reveal an invalid worker count before native form validation.
    runOptions.after(byId("expert-result"));
    preflight.addEventListener("invalid",()=>{runOptions.open=true;},true);
  }
  const runtime=new URLSearchParams(location.search);
  byId("expert-frames").value=GUVWorkspace.parameter(runtime,"trialFrames",study.simpleAnalysis.trialFrames,3,10,3);
  byId("expert-workers").value=GUVWorkspace.parameter(runtime,"workers",study.simpleAnalysis.workers,1,32,10);
  byId("expert-frames").oninput=byId("expert-workers").oninput=()=>byId("expert-result").hidden=true;
  let lastSettings;
  function sync(s,unfinished,force=false){
    if(force||!unfinished){
      if(force||!flow.same(expert.strategy(),s.strategy)||!flow.same(expert.cohort(),s.cohort))expert.sync(s);
      if(force||!GUVRelink.equal(links.settings(),s.relink))links.set(s.relink);
      el("fit").value=s.trackingFit;
    }
    for(const id of ["detection_policy","sensitivity","candidate_mode","segmentation_strategy","area_boundary","fit","drift_tracking","split_detection"]){
      const key=id==="fit"?s.trackingFit:s.strategy?.[id],base=id==="fit"?flow.def.trackingFit:flow.def.strategy?.[id];
      el(id).closest("label").classList.toggle("method-edited",key!==base);
    }
    el("relink-same-id").closest("label").classList.toggle("method-edited",s.relink.same_id_gap!==flow.def.relink.same_id_gap);
    if(!flow.same(lastSettings,s))byId("expert-result").hidden=true;
    showTarget(s);
    lastSettings=s;
    refresh();
  }
  expert.sync(flow.def);
  if(["#review-expert","#relink-panel","#advanced","#strategyPanel"].includes(location.hash)){
    if(location.hash==="#relink-panel")el("relink-panel").open=true;
    if(["#advanced","#strategyPanel"].includes(location.hash))el("advanced").open=true;
    open();requestAnimationFrame(()=>host.scrollIntoView({block:"start"}));
  }
  return {valid,edit,sync,refresh,open,focus(){open();valid(true);},
    lock(locked){expert.lock(locked);syncSensitivity(state.field);links.lock(locked);for(const id of ["fit","expert-frames","expert-workers","expert-trial","target-fix"])el(id).disabled=locked;}};
};
