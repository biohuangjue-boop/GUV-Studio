"use strict";
window.GUVReliable=(()=>{
  const valid=n=>Number.isInteger(n)&&n>=1&&n<=500;
  const value=n=>valid(n)?n:null;
  const positive=v=>Number.isFinite(v)&&v>0;
  const fraction=v=>Number.isFinite(v)&&v>=0&&v<=1;
  const rounded=(num,den)=>den>0?Math.floor((2*num+den)/(2*den)):0;
  const perMille=(n,d)=>rounded(1000*n,d);
  // Use the same pair of calibrated measurements as the final statistics.
  // Slot 23 is the detector's scale for identity/geometry checks, never a size fallback.
  function measurement(o,circle,area){
    if(!o)return null;
    // Legacy contours predate slots 19–20. Only an original-image measurement counts.
    if(circle||o.length<=20)return typeof o[14]==="string"&&o[14].startsWith("原图")&&positive(o[4])&&positive(o[11])?o[area?11:4]:null;
    return positive(o[20])&&positive(o[19])?o[area?19:20]:null;
  }
  const diameter=(o,circle)=>measurement(o,circle,false);
  const area=(o,circle)=>measurement(o,circle,true);
  function inRange(o,circle,[lo,hi]){
    if(!lo&&!hi)return true;
    const d=diameter(o,circle);
    return d!==null&&(!lo||d>=lo)&&(!hi||d<=hi);
  }
  const qualityNames={overlap:"重叠",weak_edge:"弱边界",open_arc:"边界开口",nonround:"非圆形",irregular_outline:"轮廓不规则"};
  function evidence(o,id,onlyClear,level="standard"){
    if(id<=0)return "跨帧身份待定";
    if(!Number.isFinite(o[1])||!Number.isFinite(o[2])||!positive(o[23]))return "缺少有效圆心或检测直径";
    const q=o[24];
    if(!q||typeof q.keep!=="boolean"||!Array.isArray(q.reasons)||!fraction(q.edgeCoverage)||!fraction(q.gapFraction))return "缺少形态或边缘证据";
    const decision=onlyClear&&level!=="standard"?GUVStrict.evaluate(q,level):q;
    if(!(decision.keep&&decision.reasons.length===0)&&
       (onlyClear||decision.keep||!decision.reasons.length||decision.reasons.some(r=>r!=="nonround"&&r!=="irregular_outline")))
      return decision.reasons.map(r=>qualityNames[r]||r).join("、")||"未通过清晰单球筛选";
    if(q.edgeCoverage<.65)return "边缘覆盖率低于 65%";
    if(q.gapFraction>.25)return "边界缺口比例超过 25%";
    return "";
  }
  function idsFrom(field){
    const identity=new Map((field.openIdentity||[]).map(r=>[r.id,r]));
    return field.frames.map(fr=>fr.objects.map(o=>{
      const entry=identity.get(o[0]),n=entry?.number??Number(o[0].split("_G").at(-1));
      return n*(o[8]==="身份待定"||entry?.provisional?-1:1);
    }));
  }
  const motionCache=new WeakMap();
  function motion(field,ids){
    const out=new WeakSet(),frames=field.frames,scale=field.pixelScale||(field.spatialUnit==="px"?1:null);
    const prior=motionCache.get(ids);
    if(prior?.frames===frames&&prior.scale===scale)return prior;
    const pos=frames.map((fr,t)=>{
      const m=new Map();fr.objects.forEach((o,i)=>{if(!evidence(o,ids[t][i],false))m.set(ids[t][i],o);});return m;
    });
    function median(nums){nums.sort((a,b)=>a-b);const i=Math.floor(nums.length/2);return nums.length%2?nums[i]:(nums[i-1]+nums[i])/2;}
    const drift=pos.map((cur,t)=>{
      if(t===0||frames[t].sourceFrame!==frames[t-1].sourceFrame+1)return null;
      const dx=[],dy=[];for(const [id,o] of cur){const prev=pos[t-1].get(id);if(prev){dx.push(o[1]-prev[1]);dy.push(o[2]-prev[2]);}}
      return dx.length<5?null:[median(dx),median(dy)];
    });
    if(positive(scale))for(let t=1;t<frames.length-1;t++){
      const d1=drift[t],d2=drift[t+1];if(!d1||!d2)continue;
      for(const [id,o] of pos[t]){
        const a=pos[t-1].get(id),b=pos[t+1].get(id);if(!a||!b)continue;
        const x1=o[1]-a[1]-d1[0],y1=o[2]-a[2]-d1[1],x2=b[1]-o[1]-d2[0],y2=b[2]-o[2]-d2[1];
        const step=Math.min(Math.hypot(x1,y1),Math.hypot(x2,y2)),limit=Math.max(3,.8*Math.min(a[23],o[23],b[23])/scale);
        if(step>limit&&Math.hypot(x1+x2,y1+y2)<=.5*step)out.add(o);
      }
    }
    const result={suspect:out,drift,scale,frames,registered:drift.some(Boolean)};
    motionCache.set(ids,result);return result;
  }
  function continuity(r,o,size,t,previousSeen,previousFrame,d1,d2,scale,registered){
    const adjacent=r.last===t-1;
    let bridge=false;
    if(r.point&&positive(scale)&&t-r.last<=2){
      const a=r.point,dx=adjacent?(d1?.[0]||0):d1&&d2?d1[0]+d2[0]:0,dy=adjacent?(d1?.[1]||0):d1&&d2?d1[1]+d2[1]:0;
      const step=Math.hypot(o[1]-a[1]-dx,o[2]-a[2]-dy),width=Math.min(o[23],a[23])/scale;
      if(adjacent){
        if(!registered||d1)r.rates.push(step>3?Math.floor(1000*step/width+.5):0);
      }
      else if(previousFrame===t-1&&previousSeen===t-2&&r.run>=2&&size&&r.oldSize&&
        Math.min(size,r.oldSize)>=.8*Math.max(size,r.oldSize)&&step<=Math.max(2,.25*width))bridge=true;
    }
    r.point=o;r.oldSize=size;
    r.span=adjacent||bridge?r.span+1:1;
    if(adjacent&&r.pendingBridge)r.bridgedGaps++;
    r.pendingBridge=bridge;
    if(!bridge)r.continuityRun=Math.max(r.continuityRun,r.span);
  }
  function rank(field,ids,range,clear,reference,n,level="standard",screen=null,profile=null){
    if(!valid(n))return null;
    const quality=GUVQuality.normalize(profile);
    const sizeOK=o=>inRange(o,field.circleSize,range);
    const frames=field.frames,totalFrames=frames.length,minimumFrames=Math.max(2,Math.ceil(totalFrames*quality.minimumCoverage/100));
    const rt=reference===null?-1:frames.findIndex(f=>f.sourceFrame===reference);
    const pending=reference!==null&&rt<0,anchor=reference===null?null:new Set(),referenceIds=rt<0?null:new Set(ids[rt].map(Math.abs));
    const {suspect,drift,scale,registered}=motion(field,ids),why=(o,id)=>screen?.reason(o)||(screen?.code?.(o)==="track_support"?"":evidence(o,id,clear,level))||(suspect.has(o)?"漂移校正后出现急剧折返":"");
    if(rt>=0)frames[rt].objects.forEach((o,i)=>{const id=ids[rt][i];if(screen?.code?.(o)!=="track_support"&&!why(o,id)&&sizeOK(o))anchor.add(id);});
    const records=new Map(),signedIds=new WeakMap(),good=frames.map(()=>[]),kept=frames.map(()=>new Set());
    function rowReason(o,id){
      if(pending)return "对照帧未载入";
      if(anchor&&!anchor.has(Math.abs(id)))return "未在对照帧通过入组条件";
      return why(o,id)||(reference===null&&!sizeOK(o)?"实测等效直径超出范围或缺测":"");
    }
    for(let t=0;t<totalFrames;t++){
      const fr=frames[t];
      fr.objects.forEach((o,i)=>{
        const signed=ids[t][i],id=Math.abs(signed);
        signedIds.set(o,signed);
        if(!records.has(id))records.set(id,{id,seenFrames:0,goodFrames:0,longestRun:0,adjacentPairs:0,measuredFrames:0,edgePermille:0,
          rank:null,selected:false,eligible:false,reason:"",last:null,run:0,edges:0,gaps:0,positive:0,supported:0,first:fr.sourceFrame,firstGood:null,motionOutliers:0,
          lastSeen:null,point:null,oldSize:null,rates:[],span:0,pendingBridge:false,continuityRun:0,bridgedGaps:0});
        const r=records.get(id);r.seenFrames++;
        const previousSeen=r.lastSeen;r.lastSeen=fr.sourceFrame;
        r.positive+=Number(signed>0);r.motionOutliers+=Number(suspect.has(o));if(why(o,signed))return;
        r.supported++;if(reference===null&&!sizeOK(o))return;
        const neighbor=r.last!==null&&fr.sourceFrame===r.last+1;
        const measured=diameter(o,field.circleSize);
        continuity(r,o,screen?.code?.(o)==="track_support"?null:measured,fr.sourceFrame,
          previousSeen,frames[t-1]?.sourceFrame,drift[t],drift[t-1],scale,registered);
        r.run=neighbor?r.run+1:1;r.longestRun=Math.max(r.longestRun,r.run);r.adjacentPairs+=Number(neighbor);
        r.last=fr.sourceFrame;r.firstGood??=fr.sourceFrame;r.goodFrames++;r.edges+=Math.floor(o[24].edgeCoverage*1000+.5);r.gaps+=Math.floor(o[24].gapFraction*1000+.5);
        if(measured!==null)r.measuredFrames++;
        good[t].push([id,i]);
      });
    }
    for(const r of records.values()){
      r.edgePermille=rounded(r.edges,r.goodFrames);r.gapPermille=rounded(r.gaps,r.goodFrames);
      const tracking=run=>rounded(50*perMille(r.goodFrames,totalFrames)+30*perMille(r.adjacentPairs,totalFrames-1)+20*perMille(run,totalFrames),100);
      r.legacyIdentityScore=tracking(r.longestRun);
      r.baseIdentityScore=tracking(r.continuityRun);
      r.jumpCount=0;
      if(r.rates.length>=3&&r.rates.some(x=>x>550)){
        const a=r.rates.sort((x,y)=>x-y),i=Math.floor(a.length/2);
        const cutoff=Math.max(550,3*(a.length%2?a[i]:(a[i-1]+a[i])/2));
        r.jumpCount=a.filter(x=>x>cutoff).length;
      }
      r.rates=null;r.point=null;
      r.riskPermille=Math.min(500,160*r.jumpCount+80*r.motionOutliers);
      r.identityScore=rounded(r.baseIdentityScore*(1000-r.riskPermille),1000);
      GUVQuality.scores(quality,r,rounded);
      const enoughMeasured=r.measuredFrames*100>=quality.minimumMeasured*r.goodFrames;
      r.eligible=(!anchor||anchor.has(r.id))&&r.goodFrames>=minimumFrames&&r.adjacentPairs>0&&enoughMeasured;
      r.reason=pending?"missing_reference":anchor&&!referenceIds.has(r.id)?"no_reference":anchor&&!anchor.has(r.id)?"reference_rejected":
        !r.positive?"provisional":!r.supported?"no_supported":!r.goodFrames?"outside_size":
        r.goodFrames<minimumFrames?(totalFrames===1?"single_frame":"short"):!r.adjacentPairs?"no_adjacent":!enoughMeasured?"measurement":"";
    }
    const rows=[...records.values()].sort((a,b)=>Number(b.eligible)-Number(a.eligible)||(a.eligible?
      b.score-a.score||b.identityScore-a.identityScore||b.boundaryScore-a.boundaryScore||b.goodFrames-a.goodFrames||
      b.longestRun-a.longestRun||b.adjacentPairs-a.adjacentPairs||b.measuredFrames-a.measuredFrames||b.edgePermille-a.edgePermille:0)||a.id-b.id);
    const candidates=rows.filter(r=>r.eligible),selected=[];
    candidates.forEach((r,i)=>{r.rank=i+1;r.selected=i<n;if(r.selected)selected.push(r.id);});
    good.forEach((group,t)=>{for(const [id,i] of group)if(records.get(id).selected)kept[t].add(i);});
    function reason(o,id){
      if(!o)return "这一帧缺测";
      id??=signedIds.get(o);
      const cause=rowReason(o,id);if(cause)return cause;
      const r=records.get(Math.abs(id));return r?.selected?"":r?status(r,minimumFrames):"未入选固定队列";
    }
    const keptIds=kept.map((positions,t)=>new Set([...positions].map(i=>ids[t][i])));
    return {version:3,target:n,quality,selected,eligible:candidates.length,minimumFrames,totalFrames,rows,records,kept,keptIds,pending,reason,anchor};
  }
  function status(row,minimum){
    if(row.manuallyAdded)return "复核时手动加入";
    if(row.manuallyRemoved)return "复核时手动移除";
    const reasons={missing_reference:"对照帧未载入",no_reference:"对照帧无此编号",reference_rejected:"对照帧未通过大小或证据筛选",
      provisional:"所有帧身份待定",no_supported:"缺少可信观测",outside_size:"可信观测的等效直径均超出范围或缺测",
      measurement:"合格帧中尺寸实测占比不足",single_frame:"单帧无法评价连续性",short:"合格帧不足 "+minimum+" 帧",no_adjacent:"缺少相邻原始帧的连续观测"};
    return row.selected?"固定队列入选":row.eligible?"名次超过目标数":reasons[row.reason]||"未通过入组条件";
  }
  // Only render existing evidence. Opening this dialog must never enable
  // ranking, modify the roster, recompute a score, or write a project.
  function scoreGuide(r, row, key){
    const dialog=document.createElement("dialog");
    dialog.className="score-guide";
    dialog.setAttribute("aria-labelledby","score-guide-title");
    const add=(parent,tag,text)=>{
      const item=document.createElement(tag);
      if(text!==undefined)item.textContent=text;
      parent.append(item);
      return item;
    };
    const id=row?key+"_G"+String(row.id).padStart(2,"0"):"";
    const heading=add(dialog,"div");heading.className="score-head";
    add(heading,"h2",row?id+" · "+row.score+" 分":"按质量优选怎样打分？").id="score-guide-title";
    const close=add(heading,"button","关闭");
    close.type="button";close.onclick=()=>dialog.close();
    const body=add(dialog,"div");body.className="score-body";
    const active=r&&!r.pending,quality=GUVQuality.normalize(r?.quality),parts=GUVQuality.parts(quality);
    const evidence=add(body,"p",row?status(row,r.minimumFrames)+(row.rank?" · 本视野第 "+row.rank+" 名":" · 无自动名次"):
      active?"本视野有 "+r.eligible+" 个达标编号，目标 "+r.target+" 个。点排名表的综合分可查看每项依据。":
      r?"指定的对照帧尚未载入。":"开启「按质量优选」才会排名。查看说明不会改变入选名单。");
    evidence.className="score-note";
    add(body,"h3","哪些轨迹能参加排名？");
    add(body,"p",active?"本次窗口共 "+r.totalFrames+" 帧，至少需要 "+r.minimumFrames+" 个合格帧，且至少有一对原始帧号相邻。":
      "合格帧比例按窗口帧数向上取整，至少 2 帧且有一对合格帧相邻。单帧无法排名。");
    add(body,"p",GUVQuality.description(quality)+"。");
    add(body,"p","合格帧需编号明确、圆心和检测直径有效、边缘覆盖 ≥ 65%、最大连续缺口 ≤ 25%，还要通过当前形态、稳定性和异常折返检查。大小范围按正式统计的实测等效直径判断。固定编号只在入组帧判断，逐帧统计则每帧判断。设定任一限值时缺测不通过，均不限时保留缺测观测。");
    add(body,"h3","综合分 ＝ "+(row?.identityScore??"追踪分")+" × "+parts.t+"% ＋ "+(row?.boundaryScore??"边界分")+" × "+parts.b+"%");
    add(body,"p","边界分综合边缘和尺寸实测。边缘考虑 75% 覆盖与 25% 缺口补数。计算按原始权重归一化，显示的百分比取近似值。"+(parts.b===0?"边界分仅用作同分比较，按默认比例显示。":""));
    const values=add(body,"div");values.className="score-values";
    function section(label,total,entries){
      const part=add(values,"section");add(part,"strong",label+(row?"  "+total+" / 1000":""));
      for(const [name,weight,value] of entries){
        const line=add(part,"div");
        add(line,"span",name+" · "+weight+"%");
        if(row)add(line,"b",value);
      }
    }
    const ratio=(count,den)=>den>0?count+" / "+den:"—";
    const percent=n=>row?.goodFrames?(n/10).toFixed(1)+"%":"—";
    section("追踪基分",row?.baseIdentityScore,[
      ["合格帧占比",50,ratio(row?.goodFrames,r?.totalFrames)],
      ["相邻合格帧对占比",30,ratio(row?.adjacentPairs,r?.totalFrames-1)],
      ["可信连续段占比",20,ratio(row?.continuityRun,r?.totalFrames)]]);
    section("边界分",row?.boundaryScore,[
      ["平均边缘覆盖",parts.coverage,percent(row?.edgePermille)],
      ["1 − 平均最大缺口",parts.gap,percent(1000-row?.gapPermille)],
      ["尺寸实测占比",parts.size,ratio(row?.measuredFrames,row?.goodFrames)]]);
    add(body,"p","追踪分按窗口总帧数计算，相邻帧对的分母为总帧数减一。边界分只看合格帧，没有合格帧时为 0 分。比例换算成千分，各步四舍五入。分数用于比较轨迹质量，不能当作身份正确的概率。");
    if(row)add(body,"p","跨过 "+row.bridgedGaps+" 个单帧缺口 · 位置跳变 "+row.jumpCount+" 次 · 折返 "+row.motionOutliers+" 次。追踪分 = "+row.baseIdentityScore+" × "+(100-row.riskPermille/10)+"% = "+row.identityScore+"。同一批观测用旧公式的综合分为 "+row.legacyScore+"。");
    const rule=add(body,"details");add(rule,"summary","优选 v3 如何处理漏检和位置跳变？");
    add(rule,"p","连续段允许跨单帧未检出。前后各至少两帧合格，缺口两端必须有直接实测，直径小值至少是大值的 80%，扣漂移后相距不超过 2 px 与较小检测直径的 25% 两者中较大者。只累计真实合格帧，不补值，也不增加相邻帧对。重叠或待定被筛掉的同号行不算漏检。");
    add(rule,"p","至少有 3 个可比较步时，用位移除以较小检测直径，3 px 以内记零。超过 55% 且超过本轨迹中位数 3 倍，记一次跳变。每次跳变降低追踪基分 16%，每次折返降低 8%，累计最多 50%。只比较可校正全场平移的相邻步。全窗都无法校正时比原位置，缺口两步校正不齐时也用原位置。位置风险不等于串号，不修改编号。");
    const details=add(body,"details");add(details,"summary","同分、缺帧和人工修改怎么处理？");
    add(details,"p","同分时依次比较追踪分、边界分、合格帧数、最长连续段、相邻合格帧对数、尺寸实测帧数和平均边缘覆盖。仍相同则取较小编号。每视野最多选 N 个，数量不足不凑数。缺测或手动移除不递补，手动加入可超过 N。");
    add(details,"p","从指定帧起统计只在该时间窗内打分。试跑排名只看已算帧。优选调整不会改变接回力度或历史统计。完整依据可在启用优选的结果中查看「固定数量选球排名.csv」。");
    dialog.addEventListener("close",()=>dialog.remove(),{once:true});
    document.body.append(dialog);dialog.showModal();close.focus();
  }
  function controls(initial,onChange,onInvalid,profile){
    const enabled=document.getElementById("top-enabled"),input=document.getElementById("top-limit"),label=document.getElementById("top-limit-label");
    const inline=label.hasAttribute("data-inline-limit");
    let state=value(initial),locked=false;
    const quality=GUVQuality.controls(profile,()=>changed());
    function sync(){
      quality.lock(locked,enabled.checked);
      label.hidden=!inline&&!enabled.checked;
      input.disabled=locked||(!inline&&!enabled.checked);
    }
    function set(n,p){if(p)quality.set(p);state=value(n);enabled.checked=state!==null;input.value=state??70;sync();}
    function changed(){
      sync();
      if(enabled.checked&&!input.checkValidity()){onInvalid();return;}
      state=enabled.checked?input.valueAsNumber:null;onChange(state,quality.get());
    }
    enabled.onchange=changed;
    input.oninput=()=>{if(inline)enabled.checked=true;changed();};
    set(state);
    return {get:()=>state,quality:quality.get,set,valid:()=>!enabled.checked||input.reportValidity(),lock(v){locked=v;enabled.disabled=v;sync();}};
  }
  function table(locate){
    const node=document.getElementById("top-rank-content"), badge=document.getElementById("top-badge"),box=node.closest("details");
    const make=(tag,text)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;return el;};
    const description=make("p"),summary=make("p"),tools=make("div"),container=make("div"),table=make("table"),body=make("tbody");
    description.className="hint";summary.className="top-summary";tools.className="top-tools";container.className="top-table";
    const filter=make("select"),search=make("input"),prev=make("button","上一页"),next=make("button","下一页"),position=make("span");
    for(const [v,t] of [["chosen","固定队列"],["eligible","所有合格轨迹"],["out","未入选及原因"],["all","所有编号"]])filter.add(new Option(t,v));
    filter.setAttribute("aria-label","筛选排名");search.type="search";search.placeholder="查编号，例如 G118";search.setAttribute("aria-label","查找排名中的编号");
    prev.type=next.type="button";tools.append(filter,search,prev,position,next);
    const tr=make("tr");for(const s of ["名次","GUV 编号","综合分","追踪分","边界分","入选情况","合格帧","最长连续帧","相邻帧对","尺寸实测帧","边缘覆盖","折返疑点","位置跳变","跨过漏检"])tr.append(make("th",s));
    table.append(make("thead"),body);table.tHead.append(tr);container.append(table);node.append(summary,description,tools,container);
    let ranking=null,field=null,context="",page=0;
    const help=document.getElementById("score-help");
    if(help)help.onclick=()=>scoreGuide(ranking,null,field);
    function render(){
      const r=ranking;
      badge.textContent=r?(r.pending?"等待对照帧":"已选 "+r.selected.length+" / 目标 "+r.target):"关闭";
      summary.textContent=r?(r.pending?"当前项目未载入指定对照帧。请重新试跑或运行全段后查看队列。":
        "本视野有 "+r.eligible+" 个编号达到可靠度条件，固定入选 "+r.selected.length+" 个"+
          (r.selected.length<r.target?"，比目标少 "+(r.target-r.selected.length)+" 个。":"。"))+" "+context:
        "开启固定数量后，每个视野分别选一批编号，缺测或证据不足的帧不补入其他球。";
      description.textContent=r?"至少 "+r.minimumFrames+" 个合格帧，且至少有一对相邻原始帧。每个合格帧须编号明确、边缘覆盖至少 65%、边界缺口至多 25%，并通过形态与异常折返检查。"+
        GUVQuality.description(r.quality)+"。当前优选 v3，点综合分看漏检与跳变，点编号定位原图。历史结果以当次保存的排名表为准。":"";
      tools.hidden=container.hidden=!r||r.pending;
      if(!r||r.pending||!box.open)return;
      const query=search.value.trim().toUpperCase(),which=filter.value,match=query.match(/^(?:(\d+_\d+)_)?G?(\d+)$/);
      const rows=r.rows.filter(x=>{
        if(query)return !!match&&(!match[1]||match[1]===field)&&Number(match[2])===x.id;
        return which==="all"||which==="chosen"&&x.selected||which==="eligible"&&x.eligible||which==="out"&&!x.selected;
      });
      page=Math.max(0,Math.min(page,Math.ceil(rows.length/12)-1));prev.disabled=page===0;next.disabled=(page+1)*12>=rows.length;
      position.textContent=(page+1)+" / "+Math.max(1,Math.ceil(rows.length/12))+" 页 · "+rows.length+" 个编号";
      const view=document.createDocumentFragment();
      for(const x of rows.slice(page*12,(page+1)*12)){
        const tr=make("tr"),id=field+"_G"+String(x.id).padStart(2,"0"),link=make("button",id),cell=make("td");
        link.type="button";link.onclick=()=>locate(x.id,x.firstGood??x.first);cell.append(link);
        const score=make("button",x.score),scoreCell=make("td");
        score.className="score-link";score.type="button";score.setAttribute("aria-haspopup","dialog");
        score.setAttribute("aria-label",id+" 综合分 "+x.score+"，查看计算依据");
        score.onclick=()=>scoreGuide(r,x,field);scoreCell.append(score);
        tr.append(make("td",x.rank??"—"),cell,scoreCell,make("td",x.identityScore),make("td",x.boundaryScore),make("td",status(x,r.minimumFrames)),
          make("td",x.goodFrames+" / "+r.totalFrames),make("td",x.longestRun),make("td",x.adjacentPairs),make("td",x.measuredFrames),
          make("td",x.goodFrames?Number((x.edgePermille/10).toFixed(1))+"%":"—"),make("td",x.motionOutliers),make("td",x.jumpCount),make("td",x.bridgedGaps));
        view.append(tr);
      }body.replaceChildren(view);
    }
    prev.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};filter.onchange=search.oninput=()=>{page=0;render();};box.addEventListener("toggle",render);
    return {update(r,key,note=""){if(r===ranking&&key===field&&note===context)return;if(key!==field){search.value="";page=0;}
      field=key;ranking=r;context=note;render();}};
  }
  return {value,valid,diameter,area,inRange,rank,idsFrom,controls,table,status};
})();
