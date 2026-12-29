"use strict";
window.GUVReliable=(()=>{
  const {modes,value,valid,parse,ruleLabel,decide,labelFor,caption,ruleDetail}=window.GUVRankingRule;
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
    const geometry=q=>positive(q[23])&&Number.isFinite(q[1])&&Number.isFinite(q[2]);
    if(r.point&&positive(scale)&&t-r.last<=2&&geometry(r.point)&&geometry(o)){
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
    const frames=field.frames,totalFrames=frames.length,minimumFrames=Math.max(1,Math.ceil(totalFrames*quality.minimumCoverage/100));
    const rt=reference===null?-1:frames.findIndex(f=>f.sourceFrame===reference);
    const pending=reference!==null&&rt<0,anchor=reference===null?null:new Set(),refFailures=new Map();
    const {suspect,drift,scale,registered}=motion(field,ids);
    const shapeOK=o=>!clear||screen?.code?.(o)==="track_support"||
      (level==="standard"?o[24]?.keep===true:GUVStrict.evaluate(o[24],level).keep);
    function why(o,id){
      if(id<=0)return "跨帧身份待定";
      if(!shapeOK(o))return "未通过清晰单球筛选";
      return screen?.reason(o)||"";
    }
    if(rt>=0)frames[rt].objects.forEach((o,i)=>{
      const id=ids[rt][i];
      const reason=id<0?"reference_unresolved":!shapeOK(o)?"reference_shape":screen?.reason(o)?"reference_stability":
        screen?.code?.(o)==="track_support"?"reference_support":!sizeOK(o)?"reference_size":"";
      if(reason)refFailures.set(Math.abs(id),reason);else anchor.add(id);
    });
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
          rank:null,selected:false,eligible:false,reason:"",last:null,run:0,edges:0,gaps:0,edgeFrames:0,gapFrames:0,positive:0,shapeFrames:0,supported:0,first:fr.sourceFrame,firstGood:null,motionOutliers:0,
          lastSeen:null,point:null,oldSize:null,rates:[],span:0,pendingBridge:false,continuityRun:0,bridgedGaps:0});
        const r=records.get(id);r.seenFrames++;
        const previousSeen=r.lastSeen;r.lastSeen=fr.sourceFrame;
        if(signed<=0)return;
        r.positive++;r.motionOutliers+=Number(suspect.has(o));
        if(!shapeOK(o))return;
        r.shapeFrames++;if(screen?.reason(o))return;
        r.supported++;if(reference===null&&!sizeOK(o))return;
        const neighbor=r.last!==null&&fr.sourceFrame===r.last+1;
        const measured=diameter(o,field.circleSize);
        continuity(r,o,screen?.code?.(o)==="track_support"?null:measured,fr.sourceFrame,
          previousSeen,frames[t-1]?.sourceFrame,drift[t],drift[t-1],scale,registered);
        r.run=neighbor?r.run+1:1;r.longestRun=Math.max(r.longestRun,r.run);r.adjacentPairs+=Number(neighbor);
        r.last=fr.sourceFrame;r.firstGood??=fr.sourceFrame;r.goodFrames++;
        if(fraction(o[24]?.edgeCoverage)){r.edges+=Math.floor(o[24].edgeCoverage*1000+.5);r.edgeFrames++;}
        if(fraction(o[24]?.gapFraction)){r.gaps+=Math.floor(o[24].gapFraction*1000+.5);r.gapFrames++;}
        else r.gaps+=1000;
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
      if(totalFrames===1){
        r.baseIdentityScore=r.identityScore=r.legacyIdentityScore=0;
        r.score=r.legacyScore=r.boundaryScore;
      }
      r.reason=pending?"missing_reference":anchor&&!anchor.has(r.id)?(refFailures.get(r.id)||"no_reference"):
        !r.positive?"provisional":!r.shapeFrames?"shape":!r.supported?"stability":!r.goodFrames?"outside_size":
        r.goodFrames<minimumFrames?"short":!enoughMeasured?"measurement":"";
      r.eligible=!r.reason;
    }
    const rows=[...records.values()].sort((a,b)=>Number(b.eligible)-Number(a.eligible)||(a.eligible?
      b.score-a.score||b.identityScore-a.identityScore||b.boundaryScore-a.boundaryScore||b.goodFrames-a.goodFrames||
      b.longestRun-a.longestRun||b.adjacentPairs-a.adjacentPairs||b.measuredFrames-a.measuredFrames||b.edgePermille-a.edgePermille:0)||a.id-b.id);
    const candidates=rows.filter(r=>r.eligible),selected=[];
    const selectionRule=decide(n,candidates);
    candidates.forEach((r,i)=>{
      r.rank=i+1;
      r.selected=i<selectionRule.automatic;
      if(r.selected)selected.push(r.id);
      else r.outside=selectionRule.mode;
    });
    good.forEach((group,t)=>{for(const [id,i] of group)if(records.get(id).selected)kept[t].add(i);});
    function reason(o,id){
      if(!o)return "这一帧缺测";
      id??=signedIds.get(o);
      const cause=rowReason(o,id);if(cause)return cause;
      const r=records.get(Math.abs(id));return r?.selected?"":r?status(r,minimumFrames):"未入选固定队列";
    }
    const keptIds=kept.map((positions,t)=>new Set([...positions].map(i=>ids[t][i])));
    return {version:GUVQuality.version,automatic:selected.length,target:selectionRule.target,rule:n,selectionRule,quality,selected,eligible:candidates.length,minimumFrames,totalFrames,rows,records,kept,keptIds,pending,reason,anchor};
  }
  function status(row,minimum){
    if(row.manuallyAdded)return "复核时手动加入";
    if(row.manuallyRemoved)return "复核时手动移除";
    const reasons={missing_reference:"对照帧未载入",no_reference:"对照帧无此编号",reference_unresolved:"入组帧身份待定",
      reference_shape:"入组帧未通过清晰单球筛选",reference_size:"入组帧实测等效直径超出范围或缺测",
      reference_stability:"入组帧不满足连续帧要求",reference_support:"入组帧仅有前后帧支持的弱边缘观测",
      provisional:"所有帧身份待定",shape:"未通过清晰单球筛选",stability:"不满足连续帧要求或缺少稳定性证据",outside_size:"实测等效直径超出范围或缺测",
      measurement:"尺寸实测占比不足",short:"可用帧不足 "+minimum+" 帧"};
    return row.selected?"自动入选":row.eligible?(row.outside==="score"?"低于最低分":row.outside==="percent"?"超出排名比例":"名次超过目标数"):reasons[row.reason]||"未通过入组条件";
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
    add(heading,"h2",row?id+" · "+row.score+" 分":"质量评分与排名规则").id="score-guide-title";
    const close=add(heading,"button","关闭");
    close.type="button";close.onclick=()=>dialog.close();
    const body=add(dialog,"div");body.className="score-body";
    const active=r&&!r.pending,quality=GUVQuality.normalize(r?.quality),parts=GUVQuality.parts(quality);
    const evidence=add(body,"p",row?status(row,r.minimumFrames)+(row.rank?" · 本视野第 "+row.rank+" 名":" · 无自动名次"):
      active?ruleDetail(r):
      r?"指定的对照帧尚未载入。":"开启「按质量优选」才会排名。查看说明不会改变入选名单。");
    evidence.className="score-note";
    const single=r?.totalFrames===1;
    add(body,"h3",single?"单帧综合分 ＝ 边界分":"综合分 ＝ "+(row?.identityScore??"追踪分")+" × "+parts.t+"% ＋ "+(row?.boundaryScore??"边界分")+" × "+parts.b+"%");
    add(body,"p",single?"只有一帧，无法评价追踪连续性。按边缘和尺寸实测的相对权重排名。":GUVQuality.description(quality));
    add(body,"p","边界分由边缘和尺寸实测两项组成。边缘得分中，覆盖率占 75%，最长缺口以外的比例占 25%。缺少证据的分项计 0 分。");
    if(parts.b===0)add(body,"p","边界权重均为 0 时，按默认边界比例处理同分和单帧排名。");
    if(row)add(body,"p","可用帧 "+row.goodFrames+" / "+r.totalFrames+" · 边缘覆盖有记录 "+row.edgeFrames+" 帧 · 缺口有记录 "+row.gapFrames+" 帧");
    if(row&&row.goodFrames){
      // Show the two unrounded terms behind the score. The unfilled part is
      // simply the distance to 1000, never a minimum or a confidence interval.
      const total=quality.tracking+quality.edge+quality.measurement;
      const weight=single?0:quality.tracking/total;
      const points=[row.identityScore*weight,row.boundaryScore*(1-weight)];
      const chart=add(body,"figure");chart.className="score-contributions";
      const bar=add(chart,"div");bar.setAttribute("aria-hidden","true");
      const captions=add(chart,"figcaption");
      for(let i=0;i<2;i++){
        if((i===0&&weight===0)||(i===1&&weight===1))continue;
        const group=i===0?"identity":"boundary";
        const segment=add(bar,"span");segment.className=group;segment.style.width=points[i]/10+"%";
        const label=add(captions,"span",(i===0?"追踪贡献 ":"边界贡献 ")+Number(points[i].toFixed(2))+" 分");
        label.className=group;
      }
      add(captions,"span","合计取整 "+row.score+" / 1000");
    }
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
    if(!single)section("追踪基分",row?.baseIdentityScore,[
      ["合格帧占比",50,ratio(row?.goodFrames,r?.totalFrames)],
      ["相邻合格帧对占比",30,ratio(row?.adjacentPairs,r?.totalFrames-1)],
      ["可信连续段占比",20,ratio(row?.continuityRun,r?.totalFrames)]]);
    section("边界分",row?.boundaryScore,[
      ["平均边缘覆盖",parts.coverage,percent(row?.edgePermille)],
      ["1 − 平均最大缺口",parts.gap,percent(1000-row?.gapPermille)],
      ["尺寸实测占比",parts.size,ratio(row?.measuredFrames,row?.goodFrames)]]);
    add(body,"p","追踪分按窗口总帧数计算，相邻帧对的分母为总帧数减一。边界分只看合格帧，没有合格帧时为 0 分。比例换算成千分，各步四舍五入。分数用于比较轨迹质量，不能当作身份正确的概率。");
    if(row&&!single)add(body,"p","跨过 "+row.bridgedGaps+" 个单帧缺口 · 位置跳变 "+row.jumpCount+" 次 · 折返 "+row.motionOutliers+" 次。追踪分 = "+row.baseIdentityScore+" × "+(100-row.riskPermille/10)+"% = "+row.identityScore+"。");
    add(body,"h3","如何确定入选名单？");
    if(active&&row)add(body,"p",ruleDetail(r));
    if(active)add(body,"p",modes[r.selectionRule.mode].tip);
    if(r?.selectionRule?.boundaryTie)add(body,"p","名额处有同分，按下方同分规则确定先后。");
    add(body,"p","先按统计范围、直径、形态和帧数筛选。至少有一帧满足条件且编号明确，轨迹才能参加排名。");
    if(active){
      const limits=["统计时段 "+r.totalFrames+" 帧"];
      if(quality.minimumCoverage)limits.push("至少需要 "+r.minimumFrames+" 帧可用");
      if(quality.minimumMeasured)limits.push("其中尺寸实测 ≥ "+quality.minimumMeasured+"%");
      if(limits.length>1)add(body,"p",limits.join(" · "));
    }
    add(body,"p","当帧只统计名单内的可用记录，缺测留空。");
    const rule=add(body,"details");add(rule,"summary","漏检和位置跳变如何影响分数？");
    add(rule,"p","连续段允许跨单帧未检出。前后各至少两帧合格，缺口两端必须有直接实测，直径小值至少是大值的 80%，扣漂移后相距不超过 2 px 与较小检测直径的 25% 两者中较大者。只累计真实合格帧，不补值，也不增加相邻帧对。重叠或待定被筛掉的同号行不算漏检。");
    add(rule,"p","至少有 3 个可比较步时，用位移除以较小检测直径，3 px 以内记零。超过 55% 且超过本轨迹中位数 3 倍，记一次跳变。每次跳变降低追踪基分 16%，每次折返降低 8%，累计最多 50%。只比较可校正全场平移的相邻步。全窗都无法校正时比原位置，缺口两步校正不齐时也用原位置。折返只降低分数，保留原始观测和编号。");
    const details=add(body,"details");add(details,"summary","同分、缺帧和人工修改怎么处理？");
    add(details,"p","同分时依次比较追踪分、边界分、合格帧数、最长连续段、相邻合格帧对数、尺寸实测帧数和平均边缘覆盖。仍相同则取较小编号。数量和比例按名次截取，最低分保留全部达标轨迹。手动移除不递补，手动加入可改变最终数量。");
    add(details,"p","从指定帧起统计只在该时间窗内打分。试跑排名只看已算帧。优选调整不会改变接回力度或历史统计。完整依据可在启用优选的结果中查看「固定数量选球排名.csv」。");
    dialog.addEventListener("close",()=>dialog.remove(),{once:true});
    document.body.append(dialog);dialog.showModal();close.focus();
  }
  function controls(initial,onChange,onInvalid,profile){
    const enabled=document.getElementById("top-enabled"),input=document.getElementById("top-limit"),label=document.getElementById("top-limit-label");
    const inline=label.hasAttribute("data-inline-limit");
    const make=(tag,id,text)=>{
      const el=document.createElement(tag);el.id=id;
      if(text!=null)el.textContent=text;
      return el;
    };
    const buttons=make("div","top-modes"),amount=make("label","top-amount");
    buttons.setAttribute("role","group");buttons.setAttribute("aria-label","优选方式");
    const lead=make("span","top-prefix"),tail=make("span","top-unit"),slider=make("input","top-slider");
    const error=make("small","top-error");
    error.setAttribute("role","alert");error.hidden=true;
    slider.type="range";amount.append(lead,input,tail);
    label.replaceChildren(buttons,amount,slider,error);
    const memory=new Map(),switches=new Map();
    let mode="count",state=value(initial),locked=false,scheduled=0;
    const quality=GUVQuality.controls(profile,()=>changed());
    for(const [key,m] of Object.entries(modes)){
      const b=make("button","top-"+key,m.name);
      b.type="button";b.dataset.tip=m.tip;
      b.dataset.mode=key;
      b.onclick=()=>{
        if(locked||!enabled.checked||mode===key)return;
        configure(key,memory.get(key)??m.seed);
        changed();
      };
      switches.set(key,b);buttons.append(b);
    }
    function configure(key,v){
      mode=key;
      const m=modes[mode];
      for(const [k,b] of switches)b.setAttribute("aria-pressed",String(k===mode));
      for(const el of [input,slider]){
        el.min=m.min;el.max=m.max;el.step=m.step;
        el.setAttribute("aria-label",m.name+(key==="percent"?" (%)":key==="score"?" (0–1000)":""));
        if(el.valueAsNumber!==v)el.value=v;
      }
      slider.hidden=mode==="count";
      lead.textContent=m.prefix;tail.textContent=m.suffix;
      amount.dataset.tip=slider.dataset.tip=m.tip;
      memory.set(mode,v);
      clearError();
    }
    function clearError(){error.hidden=true;input.removeAttribute("aria-invalid");}
    function sync(){
      const on=enabled.checked;
      quality.lock(locked,on);
      label.hidden=!on;
      for(const b of switches.values())b.disabled=locked||!on;
      input.disabled=locked||(!inline&&!on);
      slider.disabled=locked||!on;
    }
    function set(n,p){
      if(p)quality.set(p);
      const next=value(n);
      if(next!==null){
        configure(next.mode||"count",next.value??next);
      }else if(state!==null||!memory.size){
        configure(mode,memory.get(mode)??modes[mode].seed);
      }
      state=next;enabled.checked=state!==null;clearError();sync();
    }
    function changed(){
      if(scheduled){cancelAnimationFrame(scheduled);scheduled=0;}
      sync();
      const v=input.valueAsNumber,rule=mode==="count"?v:{mode,value:v};
      if(enabled.checked&&(!input.checkValidity()||!valid(rule))){
        error.hidden=false;error.textContent=modes[mode].error;
        input.setAttribute("aria-invalid","true");onInvalid();return;
      }
      clearError();
      if(enabled.checked){memory.set(mode,v);slider.value=String(v);}
      state=enabled.checked?rule:null;onChange(state,quality.get());
    }
    enabled.onchange=changed;
    input.oninput=()=>{if(inline)enabled.checked=true;changed();};
    slider.oninput=()=>{
      input.value=slider.value;
      if(!scheduled)scheduled=requestAnimationFrame(()=>{scheduled=0;changed();});
    };
    slider.onchange=()=>{if(scheduled)changed();};
    set(state);
    return {get:()=>state,quality:quality.get,set,error:()=>modes[mode].error,
      valid:()=>!enabled.checked||input.reportValidity(),lock(v){locked=v;enabled.disabled=v;sync();}};
  }
  // The bars show automatic admission before manual edits. A bin can contain
  // tracks on both sides of the cutoff, including an exact tie in rank modes.
  function histogram(host,r){
    host.replaceChildren();
    host.hidden=!r||r.pending||!r.eligible;
    if(host.hidden)return;
    const bins=Array.from({length:20},()=>[0,0]);
    for(const row of r.rows){
      if(!row.eligible)continue;
      const bin=bins[Math.min(19,Math.floor(row.score/50))];
      bin[0]++;
      if(row.rank<=r.automatic)bin[1]++;
    }
    const max=Math.max(...bins.map(b=>b[0]));
    const title=document.createElement("div"),bars=document.createElement("div"),axis=document.createElement("div");
    title.className="score-legend";bars.className="score-bins";axis.className="score-axis";
    for(const s of ["综合分分布","自动入选","其余可排名轨迹"]){
      const label=document.createElement("span");label.textContent=s;title.append(label);
    }
    if(r.selectionRule.lowestSelectedScore!==null){
      const score=document.createElement("span");
      score.textContent="自动入选最低分 "+r.selectionRule.lowestSelectedScore;
      score.dataset.tip="自动入选轨迹中的最低实得分。手动调整名单不会改变此值。";
      title.append(score);
    }
    for(let i=0;i<20;i++){
      const [all,yes]=bins[i],bar=document.createElement("span"),part=document.createElement("i");
      const low=i*50,high=i===19?1000:low+49;
      bar.style.setProperty("--all",(100*all/max)+"%");
      bar.style.setProperty("--in",(100*yes/max)+"%");
      bar.dataset.tip=low+"–"+high+" 分 · 自动入选 "+yes+" / "+all;
      bar.setAttribute("aria-label",bar.dataset.tip);
      bar.setAttribute("role","img");
      if(all)bar.tabIndex=0;
      bar.append(part);bars.append(bar);
    }
    for(const tick of [0,250,500,750,1000]){
      const x=document.createElement("span");x.textContent=tick;axis.append(x);
    }
    host.append(title,bars,axis);
  }
  function table(locate){
    const node=document.getElementById("top-rank-content"), badge=document.getElementById("top-badge"),box=node.closest("details");
    const make=(tag,text)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;return el;};
    const description=make("p"),summary=make("p"),tools=make("div"),container=make("div"),table=make("table"),body=make("tbody");
    description.className="hint";summary.className="top-summary";tools.className="top-tools";container.className="top-table";
    const filter=make("select"),search=make("input"),prev=make("button","上一页"),next=make("button","下一页"),position=make("span");
    for(const [v,t] of [["chosen","入选编号"],["eligible","所有可排名编号"],["out","未入选及原因"],["all","所有编号"]])filter.add(new Option(t,v));
    filter.value="all";
    filter.setAttribute("aria-label","筛选排名");search.type="search";search.placeholder="查编号，例如 G118";search.setAttribute("aria-label","查找排名中的编号");
    const columns=make("button","显示全部列");
    columns.type="button";columns.id="rank-columns";
    columns.dataset.tip="展开连续帧、尺寸实测、边缘覆盖和位置跳变等指标。";
    columns.setAttribute("aria-pressed","false");
    columns.onclick=()=>{
      const expanded=container.classList.toggle("show-evidence");
      columns.setAttribute("aria-pressed",String(expanded));
      columns.textContent=expanded?"只看主要列":"显示全部列";
      container.scrollLeft=0;
    };
    prev.type=next.type="button";tools.append(filter,search,columns,prev,position,next);
    const tr=make("tr");for(const s of ["名次","GUV 编号","综合分 / 1000","追踪分","边界分","入选情况","可用帧","最长连续帧","相邻帧对","尺寸实测帧","边缘覆盖得分","折返疑点","位置跳变","跨过漏检"])tr.append(make("th",s));
    const distribution=make("div");distribution.className="rank-distribution";distribution.hidden=true;
    table.append(make("thead"),body);table.tHead.append(tr);container.append(table);node.append(summary,description,distribution,tools,container);
    let plotted=null;
    let ranking=null,field=null,context="",page=0;
    const help=document.getElementById("score-help");
    if(help)help.onclick=()=>scoreGuide(ranking,null,field);
    const overview=document.getElementById("rank-insight"),counts=document.getElementById("rank-counts");
    const active=document.getElementById("rank-current"),formula=document.getElementById("rank-formula");
    const shortage=document.getElementById("rank-short"),here=document.getElementById("rank-frame");
    const whyButton=document.getElementById("rank-why"),adjust=document.getElementById("rank-adjust");
    const detail=document.getElementById("rank-frame-detail");
    let missed=new Map(),frameNumber=null;
    if(detail)filter.add(new Option("名单中本帧未计入","frame"));
    function showRows(mode){
      search.value="";filter.value=mode;page=0;box.open=true;render();
      filter.focus();box.scrollIntoView?.({block:"nearest"});
    }
    if(whyButton)whyButton.onclick=()=>showRows(ranking.automatic===ranking.rows.length?"all":"out");
    if(detail)detail.onclick=()=>showRows("frame");
    function updateFrame(r,key,count,frame,pick){
      // Match the final (manually edited) roster to this frame only. A missing ID
      // is not evidence that the GUV physically disappeared.
      missed=new Map();
      detail.hidden=true;
      if(!r||r.pending||count==null||!frame||!pick){
        if(filter.value==="frame")filter.value="all";
        return;
      }
      const tally=new Map();
      for(const n of r.selected){
        const o=frame.lookup.get(key+"_G"+String(n).padStart(2,"0"));
        if(o&&pick.keep.has(o))continue;
        const reason=o?pick.reason(o):"本帧没有同号记录";
        const group=!o?reason:reason.startsWith("已有观测 · 清晰单球筛除")?"清晰单球筛除":reason;
        tally.set(group,(tally.get(group)||0)+1);
        missed.set(n,reason);
      }
      detail.hidden=missed.size===0;
      if(!detail.hidden){
        const reasons=[...tally].map(([k,n])=>k+" "+n+" 个");
        if(tally.size>1)reasons.unshift("本帧未计入 "+missed.size+" 个");
        detail.textContent=[...reasons,"查看编号"].join(" · ");
        detail.dataset.tip="只比较最终名单和当前帧。没有同号记录可能是漏检、编号变化或目标离开视野，不能据此判定球已消失。点击查看每个编号的原因。";
      }
    }
    if(adjust)adjust.onclick=()=>{
      if(document.getElementById("main-filters").hidden)document.getElementById("toggle-filters").click();
      if(ranking?.selectionRule.mode==="score"&&!ranking.automatic&&ranking.eligible){
        const input=document.getElementById("top-limit");input.focus();input.select();return;
      }
      const coverage=ranking.rows.some(x=>x.reason==="short");
      const measurement=ranking.rows.some(x=>x.reason==="measurement");
      if(coverage||measurement)document.getElementById("quality-controls").open=true;
      const focus=document.getElementById(coverage?"quality-minimumCoverage":
        measurement?"quality-minimumMeasured":
        ranking.rows.some(x=>["stability","reference_stability"].includes(x.reason))?"flow-admission":
        ranking.rows.some(x=>["outside_size","reference_size"].includes(x.reason))?"flow-low":"flow-clear");
      focus?.focus();focus?.scrollIntoView?.({block:"center"});
    };
    function explain(r){
      if(!r||r.pending)return "";
      const excluded=new Map();
      for(const x of r.rows)if(!x.eligible){
        const why=status({...x,manuallyAdded:false,manuallyRemoved:false,selected:false},r.minimumFrames);
        excluded.set(why,(excluded.get(why)||0)+1);
      }
      return [...excluded].map(([why,count])=>why+" "+count+" 个").join(" · ");
    }
    function render(){
      const r=ranking;
      badge.textContent=r?(r.pending?"等待入组帧":caption(r)):"关闭";
      if(overview)overview.hidden=!r;
      const totals=!r?"":r.pending?"指定的入组帧未载入。":(labelFor(r)+" · 可排名 "+r.eligible+" · 自动入选 "+r.automatic+
        " · 最终名单 "+r.selected.length);
      const reasons=explain(r);
      if(overview)badge.hidden=true;
      const scoring=!r?"":r.totalFrames===1?"单帧只按边界分排名":GUVQuality.description(r.quality);
      if(overview&&r){
        counts.textContent=totals;
        const indicator=document.getElementById("rank-indicator");
        const decision=r.selectionRule;
        const rankedBy=decision.mode;
        counts.dataset.tip=ruleDetail(r);
        if(indicator){
          const note=[];
          if(rankedBy==="percent")note.push(ruleDetail(r));
          if(rankedBy==="score"&&r.eligible>r.automatic)note.push("低于最低分 "+(r.eligible-r.automatic)+" 条");
          if(decision.boundaryTie)note.push("名额处有同分，按同分规则排序");
          indicator.textContent=note.join(" · ");
          indicator.hidden=r.pending||!note.length;
        }
        formula.textContent="评分规则 · "+scoring;
        formula.onclick=()=>scoreGuide(r,null,field);
        formula.dataset.tip="查看评分公式、权重和同分规则。调整权重会更新分数和名单，保留原轮廓与编号。";
        const lines=[];
        const short=rankedBy==="count"&&r.automatic<r.target&&!r.pending;
        const empty=!r.automatic&&!r.pending;
        const allEligible=r.automatic===r.rows.length;
        if(short&&allEligible){
          lines.push(r.automatic?"本视野共 "+r.automatic+" 条轨迹，已全部自动入选。":"本视野没有检出的轨迹。");
        }else if(short){
          lines.push("可排名编号少于目标 "+(r.target-r.automatic)+" 个");
          lines.push("共检出 "+r.rows.length+" 个编号");
          if(reasons)lines.push(reasons);
        }
        if(!short&&empty){
          if(!r.eligible)lines.push("没有可排名的轨迹",reasons);
          else lines.push("没有轨迹达到最低分","可排名最高分 "+r.rows[0].score);
        }
        const added=r.rows.filter(x=>x.manuallyAdded).length;
        const removed=r.rows.filter(x=>x.manuallyRemoved).length;
        if(added)lines.push("手动加入 "+added+" 条");
        if(removed)lines.push("手动移除 "+removed+" 条，未递补");
        whyButton.hidden=!(short||empty)||!r.rows.length;
        whyButton.textContent=allEligible?"查看所有编号":"查看未入选的编号";
        adjust.hidden=!(short||empty)||allEligible;
        if(empty&&r.eligible&&rankedBy==="score"){
          adjust.textContent="调整最低分";
        }else adjust.textContent="检查筛选条件";
        shortage.hidden=!lines.length;
        shortage.textContent=lines.join(" · ");
      }
      summary.textContent=r?[r.pending?"指定的入组帧未载入。":totals,context].filter(Boolean).join(" · "):"开启按质量优选后，各视野独立排名，缺测帧保持空白。";
      summary.hidden=!!overview;
      description.textContent=r&&!r.pending?[overview?"":scoring,overview?"":ruleDetail(r),reasons].filter(Boolean).join(" · "):"";
      description.hidden=!description.textContent;
      tools.hidden=container.hidden=!r||r.pending;
      if(!r||r.pending){distribution.hidden=true;plotted=null;return;}
      if(!box.open)return;
      if(plotted!==r){histogram(distribution,r);plotted=r;}
      const query=search.value.trim().toUpperCase(),which=filter.value,match=query.match(/^(?:(\d+_\d+)_)?G?(\d+)$/);
      const rows=r.rows.filter(x=>{
        if(which==="frame"&&!missed.has(x.id))return false;
        if(query&&(!match||(match[1]&&match[1]!==field)||Number(match[2])!==x.id))return false;
        return which==="all"||which==="frame"||which==="chosen"&&x.selected||which==="eligible"&&x.eligible||which==="out"&&!x.selected;
      });
      page=Math.max(0,Math.min(page,Math.ceil(rows.length/12)-1));prev.disabled=page===0;next.disabled=(page+1)*12>=rows.length;
      position.textContent=(page+1)+" / "+Math.max(1,Math.ceil(rows.length/12))+" 页 · "+rows.length+" 个编号";
      tr.cells[5].textContent=which==="frame"?"第 "+frameNumber+" 帧未计入原因":"入选情况";
      const view=document.createDocumentFragment();
      if(!rows.length){
        const elsewhere=match&&(!match[1]||field===match[1])&&r.records.has(Number(match[2]));
        const row=make("tr"),cell=make("td",elsewhere?"当前筛选中没有此编号，切换到「所有编号」查看。":query?"未找到这个编号":which==="frame"?"名单中的编号均已计入本帧":"没有符合条件的编号");
        cell.colSpan=tr.cells.length;row.append(cell);view.append(row);
      }
      for(const x of rows.slice(page*12,(page+1)*12)){
        const tr=make("tr"),id=field+"_G"+String(x.id).padStart(2,"0"),link=make("button",id),cell=make("td");
        link.type="button";
        if(detail)link.dataset.tip="定位到这颗球。当前帧没有同号记录时，跳到最近一次有记录的帧。只改变浏览范围，不会把它加入统计。";
        link.onclick=()=>locate(x.id,x.firstGood??x.first);cell.append(link);
        const score=make("button",x.score),scoreCell=make("td");
        score.className="score-link";score.type="button";score.setAttribute("aria-haspopup","dialog");
        score.setAttribute("aria-label",id+" 综合分 "+x.score+"，查看计算依据");
        score.onclick=()=>scoreGuide(r,x,field);scoreCell.append(score);
        tr.append(make("td",x.rank??"—"),cell,scoreCell,make("td",r.totalFrames===1?"—":x.identityScore),make("td",x.boundaryScore),make("td",which==="frame"?missed.get(x.id):status(x,r.minimumFrames)),
          make("td",x.goodFrames+" / "+r.totalFrames),make("td",x.longestRun),make("td",x.adjacentPairs),make("td",x.measuredFrames),
          make("td",x.goodFrames?Number((x.edgePermille/10).toFixed(1))+"%":"—"),make("td",x.motionOutliers),make("td",x.jumpCount),make("td",x.bridgedGaps));
        view.append(tr);
      }body.replaceChildren(view);
    }
    prev.onclick=()=>{page--;render();};next.onclick=()=>{page++;render();};filter.onchange=search.oninput=()=>{page=0;render();};box.addEventListener("toggle",render);
    return {update(r,key,note="",row=null,count=null,frame=null,pick=null){
      const frameChanged=frame?.sourceFrame!==frameNumber;
      if(overview){
        if(r!==ranking||frameChanged||field!==key){
          frameNumber=frame?.sourceFrame;
          updateFrame(r,key,count,frame,pick);
        }
        here.hidden=!!r&&!r.pending&&count===r.selected.length;
        here.textContent=count==null?"早于统计起点":r?.pending?"等待入组帧":"本帧计入 "+count+" / "+(r?.selected.length??0);
        here.dataset.tip="本帧只统计最终名单内有合格观测的编号。缺测、未通过筛选或手动排除的帧不计入。";
        active.hidden=!r||!row;
        if(!active.hidden){
          const id="G"+String(row.id).padStart(2,"0");
          active.textContent=[id,...(row.rank?["第 "+row.rank+" 名",row.score+" / 1000"]:["未参与排名"]),"查看分项"].join(" · ");
          active.onclick=()=>scoreGuide(r,row,key);
        }
      }
      if(r===ranking&&key===field&&note===context&&!(frameChanged&&filter.value==="frame"))return;
      if(key!==field){search.value="";page=0;}
      field=key;ranking=r;context=note;render();
    }};
  }
  return {value,valid,parse,ruleLabel,caption,diameter,area,inRange,rank,idsFrom,controls,table,status};
})();
