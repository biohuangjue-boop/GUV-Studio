"use strict";

(() => {
  const el = id => document.getElementById(id);
  const format = (value, digits = 2) => Number.isFinite(value) ? value.toFixed(digits) : "—";
  const shortName = id => id.slice(id.lastIndexOf("_") + 1);

  window.GUVRoster=function(model,state,{go,select,setField,refresh,stop}){
    let field,view,frameIndex,selected,locked=false,saving=false,query="";
    let activeTab="kept",listButtons=new Map(),plots=[],explicitPick=false;
    const rowCache=new WeakMap();
    const tabs=["kept","candidates","removed"];
    const tabOf=track=>track.removed?"removed":track.candidate?"candidates":"kept";
    const scope=el("open-filter");
    scope.prepend(new Option("全部帧的编号","roster"),new Option("只看本帧有记录的编号","roster-frame"));
    scope.value="roster";
    const currentOnly=()=>scope.value==="selected"||scope.value==="roster-frame";
    const inList=()=>currentOnly()||scope.value==="roster";
    let lastScope=null;
    const panel=el("details");
    el("kept").dataset.tip="本视野全段至少有一帧入选的编号。深色圆点表示本帧入选。";
    el("candidates").dataset.tip="本视野全段未入选的编号。手动加入统计范围内的实测帧，保留已排除的单帧。";
    el("removed").dataset.tip="手动移除的自动入选编号。恢复后，原入选记录会重新计入。";
    panel.hidden=el("undo").hidden=el("download").hidden=el("download-single").hidden=false;
    el("viewer").classList.add("unified");
    function matches(track) {
      return tabOf(track) === activeTab && (!currentOnly() || track.rows.has(frameIndex)) &&
        (!query || track.id.toUpperCase().includes(query));
    }

    function renderList() {
      const list = el("tracks");
      const items = document.createDocumentFragment();
      const scroll=list.scrollTop;
      listButtons = new Map();
      for (const track of view.tracks) {
        if (!matches(track)) continue;
        const cached=rowCache.get(track);
        if(cached&&cached.locked===locked){
          cached.line.classList.toggle("absent",!track.rows.has(frameIndex));
          cached.line.classList.remove("active");
          cached.line.firstChild.removeAttribute("aria-current");
          items.append(cached.line);
          listButtons.set(track.id,cached.line);
          continue;
        }
        const line = document.createElement("div");
        line.className = "track";
        line.classList.toggle("absent",!track.rows.has(frameIndex));
        line.dataset.id = track.id;
        const pick = document.createElement("button");
        pick.type = "button";
        pick.className = "pick";
        pick.title = track.id;
        const name = document.createElement("b");
        name.textContent = shortName(track.id);
        const info = document.createElement("small");
        info.textContent = track.added ? "手动加入" : track.removable || track.candidate ? track.count + " 帧" : "身份待定";
        if(track.qualityRank && !track.added){
          info.textContent="#"+track.qualityRank+" · "+track.qualityScore+" 分";
          pick.dataset.tip="本视野第 "+track.qualityRank+" 名 · "+track.qualityScore+" / 1000 · "+track.count+" 帧";
        }
        if (track.added) info.className = "added";
        pick.append(name, info);
        const change = document.createElement("button");
        change.type = "button";
        change.className = track.removed ? "change restore" : track.candidate ? "change include" : "change";
        change.textContent = track.removed ? "恢复" : track.candidate ? "加入" : "移除";
        change.setAttribute("aria-label", change.textContent + " " + shortName(track.id));
        const blocked = track.candidate ? track.addBlock : !track.removable ? "身份待定，无法按编号整段移除" : "";
        if(track.candidate&&(blocked||locked)){
          info.textContent=locked?(saving?"保存中":"先处理参数修改"):blocked;
          info.title=info.textContent;
        }
        change.disabled = !!blocked || locked;
        change.title = locked ? lockReason() : blocked || (track.candidate ? includeHint(track) :
          track.added && !track.automatic ? "移除后，该编号将回到未入选" : change.textContent + "当前视野中 " + track.id + " 的入选帧");
        line.append(pick, change);
        rowCache.set(track,{line,locked});
        items.append(line);
        listButtons.set(track.id, line);
      }
      if (!items.childElementCount) {
        const empty = document.createElement("p");
        empty.className = "empty";
        empty.textContent = query ? "没有匹配的编号。" : currentOnly() ? "这一帧没有匹配的编号。" :
          activeTab === "removed" ? "目前没有移除的编号。" : activeTab === "candidates" ?
          "当前视野没有未入选的编号。" : "当前视野没有入选球。";
        items.append(empty);
      }
      list.replaceChildren(items);
      list.scrollTop=scroll;
      highlightTrack(false);
    }

    function reveal(container, item) {
      const rect = item.getBoundingClientRect();
      const bounds = container.getBoundingClientRect();
      if (rect.top < bounds.top) container.scrollTop += rect.top - bounds.top;
      else if (rect.bottom > bounds.bottom) container.scrollTop += rect.bottom - bounds.bottom;
    }

    function highlightTrack(scroll) {
      const old = el("tracks").querySelector(".active");
      if (old) {
        old.classList.remove("active");
        old.firstChild.removeAttribute("aria-current");
      }
      const active = listButtons.get(selected?.id);
      el("roster-scope").textContent=(currentOnly()?"第 "+view.frames[frameIndex].n+" 帧":"全段")+
        (query?" · 匹配 ":" · ")+listButtons.size+" 个编号"+
        (active&&selected.added?" · "+shortName(selected.id)+" 已加入 "+selected.count+" 帧":"");
      if (!active) return;
      active.classList.add("active");
      active.firstChild.setAttribute("aria-current","true");
      if (scroll) reveal(el("tracks"),active);
    }

    const queryArgs=new URLSearchParams(location.search);
    let zone=["mem","inner","whole","both"].includes(queryArgs.get("zone"))?queryArgs.get("zone"):"core";
    let lastZone=zone==="both"?"mem":zone;
    if(queryArgs.get("reading")==="net")el("reading").value="net";
    const buttons=[...el("zones").querySelectorAll("button")];
    const regionName={core:"固定核心",whole:"全轮廓内",mem:"膜区",inner:"内部",both:"膜区 − 内部"};
    function currentSignal(o,key){
      const core=o?.signals[el("channel").value];
      return key==="core"?core:core?.[key];
    }
    function valueOf(o,key){return currentSignal(o,key)?.[el("reading").value];}
    function focusParams(){
      const p={field:field.key,frame:field.frames[frameIndex].sourceFrame,channel:Number(el("channel").value)+1,reading:el("reading").value,zone};
      if(selected)p.guv=selected.id;
      return p;
    }
    function linkGroup(){
      const p=focusParams();
      p.metric=zone==="both"?"delta":zone==="core"?(p.reading==="net"?"net":"raw"):zone+(p.reading==="net"?"Net":"Raw");
      el("group").href="正式统计/入选组趋势.html?"+new URLSearchParams(p);
      el("track-stats-link").href="正式统计/单球统计.html?"+new URLSearchParams(p);
    }
    for(const button of buttons)button.onclick=()=>{
      if(button.getAttribute("aria-disabled")==="true")return;
      zone=lastZone=button.dataset.zone;
      renderMeasurements();
    };
    el("pair").onclick=()=>{zone=zone==="both"?lastZone:"both";renderMeasurements();};
    function showShape(tab){
      if(locked||!view)return;
      stop();
      GUVShapes.open({field,view,frameIndex,tab,id:selected?.id,
        reason:(t,o)=>model.excludedFrame(field,t,o.id)?"手动排除本帧":model.reason(field,t,o.id),
        jump(t,key){go(t);if(key)select(key,true);}
      });
    }
    el("shape-group").onclick=()=>showShape(0);
    el("shape-single").onclick=()=>showShape(1);
    function reason(t) {
      const o = selected.rows.get(t);
      if (!o) return view.pick ? view.pick.reason(field.frames[t].lookup.get(selected.id)) : model.reason(field,t,selected.id);
      const notes = [];
      if (!Number.isFinite(o.d) || !Number.isFinite(o.area)) notes.push("本帧缺少有效尺寸");
      for(const key of zone==="both"?["mem","inner"]:[zone]){
        const signal=currentSignal(o,key);
        if(!Number.isFinite(valueOf(o,key))){
          const why=signal?.status==="实测"?"背景不足，无法扣背景":signal?.status||"该通道读数缺测";
          notes.push(regionName[key]+" · "+why);
        }
      }
      if (o.source?.includes("补找")) notes.push(o.source.includes("双端") ? "前后帧核对补测" : o.source.includes("全段位置")?"按已知位置补找":"原图局部补找");
      if(o.source?.includes("弱边缘补检"))notes.push("弱边缘补检");
      if(o.source?.includes("外缘复测"))notes.push("外缘复测");
      return notes.join(" · ");
    }

    function signalOf(o){
      if(zone!=="both")return valueOf(o,zone);
      if(!Number.isFinite(valueOf(o,"mem"))||!Number.isFinite(valueOf(o,"inner")))return null;
      return o?.signals[el("channel").value]?.delta;
    }

    function svgNode(tag, attrs, label) {
      const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
      for (const [key,value] of Object.entries(attrs)) node.setAttribute(key,value);
      if (label != null) node.textContent = label;
      return node;
    }

    function verticalScale(values, height) {
      let lo = Infinity, hi = -Infinity;
      for (const v of values) {
        if (!Number.isFinite(v)) continue;
        lo = Math.min(lo,v);
        hi = Math.max(hi,v);
      }
      if (!Number.isFinite(lo)) return null;
      const span = hi-lo || Math.max(Math.abs(lo)*.04,.1);
      const target = span / Math.max(2,Math.min(5,Math.floor(height/36)));
      const base = 10 ** Math.floor(Math.log10(target));
      const step = [1,2,2.5,5,10].find(n => n*base >= target) * base;
      const bottom = Math.floor((lo-span*.06)/step);
      const top = Math.ceil((hi+span*.06)/step);
      const ticks = [];
      for (let i=0; i<=top-bottom; i++) {
        const v = (bottom+i)*step;
        ticks.push({v,label:String(Number(v.toPrecision(9)))});
      }
      return {min:bottom*step, max:top*step, ticks};
    }

    function drawScatter(plot, left) {
      const {chart, values, scale, unit} = plot;
      const width = chart.clientWidth, height = chart.clientHeight;
      const first = view.frames[0].n, last = view.frames.at(-1).n;
      const right = width - Math.max(16, String(last).length*4);
      const top = 23, bottom = height-28;
      const x = i => first === last ? (left+right)/2 :
        left+(right-left)*(view.frames[i].n-first)/(last-first);
      const nodes = document.createDocumentFragment();
      const points = new Map();
      chart.replaceChildren();
      if (bottom<=top || right<=left) return;
      if (!scale) {
        chart.append(svgNode("text",{x:width/2,y:height/2,"text-anchor":"middle",class:"no-values"},"暂无有效读数"));
        return;
      }
      const y = v => bottom-(bottom-top)*(v-scale.min)/(scale.max-scale.min);
      for (const tick of scale.ticks) {
        const py = y(tick.v);
        nodes.append(svgNode("line",{x1:left,x2:right,y1:py,y2:py,class:"grid"}),
          svgNode("text",{x:left-9,y:py+4,"text-anchor":"end"},tick.label));
      }
      const spacing = Math.max(29, String(last).length*7+12);
      let previous = -Infinity;
      for (let i=0; i<values.length; i++) {
        const px = x(i);
        if (i>0 && i<values.length-1 && (px-previous<spacing || right-px<spacing)) continue;
        nodes.append(svgNode("text",{x:px,y:height-8,"text-anchor":"middle"},view.frames[i].n));
        previous = px;
      }
      nodes.append(svgNode("text",{x:left-9,y:height-8,"text-anchor":"end"},"帧"));
      const cursor = svgNode("line",{y1:top,y2:bottom,class:"cursor"});
      const label = svgNode("text",{y:14,class:"frame-label","text-anchor":"middle"});
      const radius = Math.max(1.8,Math.min(4.6,(right-left)/Math.max(1,last-first)*.35));
      const positions = [];
      const lines=plot.other?[["mem",values],["inner",plot.other]]:[["single",values]];
      for(const [key,sequence] of lines){
        const group=svgNode("g",{"data-series":key});
        const series=svgNode("path",{class:"series","aria-hidden":"true"});
        group.append(series);
        const segments=[];
        let firstPoint=true;
        sequence.forEach((value,i)=>{
          if(!Number.isFinite(value))return;
          const cx=x(i),cy=y(value);
          const adjacent=Number.isFinite(sequence[i-1])&&view.frames[i].n-view.frames[i-1].n===1;
          segments.push((adjacent?"L":"M")+cx+" "+cy);
          positions.push({cx,cy,i});
          const point=svgNode("circle",{cx,cy,r:radius,"data-index":i,role:"button",
            "aria-label":(regionName[key]||"")+"第 "+view.frames[i].n+" 帧，"+format(value)+" "+unit,
            tabindex:firstPoint?0:-1});
          firstPoint=false;
          group.append(point);
          if(!points.has(i))points.set(i,[]);
          points.get(i).push(point);
        });
        series.setAttribute("d",segments.join(" "));
        nodes.append(group);
      }
      if(plot.other)positions.sort((a,b)=>a.cx-b.cx);
      nodes.append(cursor,label);
      chart.append(nodes);
      // Neighbouring points can overlap in long recordings. Pick the closest centre.
      plot.nearest = event => {
        const rect = chart.getBoundingClientRect();
        const px = event.clientX-rect.left, py = event.clientY-rect.top;
        let best = 10, index = null;
        let lo=0,hi=positions.length;
        while(lo<hi){
          const mid=(lo+hi)>>>1;
          if(positions[mid].cx<px-best)lo=mid+1;else hi=mid;
        }
        for (let i=lo;i<positions.length;i++) {
          const pos=positions[i];
          if (pos.cx>px+best) break;
          if (pos.cx<px-best) continue;
          const distance = Math.hypot(px-pos.cx,py-pos.cy);
          if (distance<best) {
            best = distance;
            index = pos.i;
          }
        }
        return index;
      };
      let active=[];
      plot.mark = i => {
        for(const p of active){p.classList.remove("active");p.setAttribute("r",radius);}
        const px = x(i);
        cursor.setAttribute("x1",px);
        cursor.setAttribute("x2",px);
        label.textContent = "第 "+view.frames[i].n+" 帧";
        label.setAttribute("x",Math.max(34,Math.min(width-34,px)));
        active=points.get(i)||[];
        for(const p of active){p.classList.add("active");p.setAttribute("r",radius+2);}
      };
    }

    function zoneTip(o,key,i){
      const net=el("reading").value==="net",info=field.regionFluorescence||{};
      const [a,b,gap]=GUVSignalColumns.widths(field,field.frames[i],o?.raw?.[0]??o?.id);
      const signal=currentSignal(o,key),core=currentSignal(o,"core");
      const unit=field.signalUnit?" "+field.signalUnit:"";
      const r=o?.raw?.[3];
      const lines=[GUVSignalColumns.name(key,el("reading").value,field)+" · 第 "+view.frames[i].n+" 帧"];
      if(key==="whole"&&!(info.version>=3))return lines[0]+"\n旧项目没有保存全轮廓读数。请用原图重新分析，无法从另外三个均值推算。";
      if(key==="core"){
        const radius=Number.isFinite(r)?"（"+format(r)+" "+field.spatialUnit+"）":"";
        lines.push("取圆形中心区域，圆心跟随球移动。半径"+radius+"由"+(field.cohortMode==="all_frames"?"首次观测帧":"参考帧")+"确定，之后固定。");
        lines.push("中心较暗时，读数可以低于膜区和内部。");
      }else if(key==="whole"){
        lines.push("取实测轮廓上及轮廓内的全部像素，包含内侧膜带、间隔和邻球重叠部分。");
        lines.push("不含外侧膜带。调节膜宽不会改变此值。");
      }else if(key==="mem"){
        lines.push("沿实测边界向内取 "+a+" px、向外取 "+b+" px，两侧合成一条膜带。");
        lines.push("剔除与邻球重叠的像素。外侧较暗时，增加外宽会拉低均值。");
      }else{
        lines.push("从边界向内跳过 "+a+" px 膜带和 "+gap+" px 间隔，只取距边界超过 "+(a+gap)+" px 的内部像素。");
        if(gap<info.gapPx)lines.push("本球间隔由 "+info.gapPx+" px 缩短到 "+gap+" px，可能混入膜信号。");
        lines.push("剔除与邻球重叠的像素。球越小，剩余像素可能越少。");
      }
      if(!o)return [...lines,"本帧没有可用观测，缺测留空。"].join("\n");
      if(Number.isFinite(signal?.pixels))lines.push("本帧取样 "+signal.pixels+" 像素");
      if(!Number.isFinite(signal?.mean)){
        const why=signal?.status||"该通道缺测";
        lines.push(why.startsWith("未保存")?"项目未保存此项，请用原图重新分析。":"读数留空 · "+why);
      }else{
        lines.push("原始均值 = 区内像素强度之和 ÷ 像素数");
        if(!net)lines.push("本帧原始均值 "+format(signal.mean)+unit);
        else if(Number.isFinite(signal.net)){
          lines.push("减去球外采样强度的第 20 百分位数（背景 P20）");
          lines.push(format(signal.mean)+" − "+format(core.bg)+" ≈ "+format(signal.net)+unit);
        }else lines.push("球外背景样本不足，扣背景值留空。");
      }
      return lines.join("\n");
    }

    function markMeasurements(i) {
      if (!selected) return;
      const o = selected.rows.get(i);
      el("signalValue").textContent = format(signalOf(o));
      for(const b of buttons){
        const key=b.dataset.zone;
        b.setAttribute("aria-pressed",String(key===zone||zone==="both"&&(key==="mem"||key==="inner")));
        b.querySelector("b").textContent=format(valueOf(o,key));
        b.dataset.tip=zoneTip(o,key,i);
        if(key===zone)el("regionHeading").dataset.tip=b.dataset.tip;
      }
      if(zone==="both")el("regionHeading").dataset.tip=el("pair").dataset.tip;
      el("diameterValue").textContent = format(o?.d);
      const summary = ["第 "+view.frames[i].n+" 帧"];
      if (Number.isFinite(o?.area)) summary.push("面积 "+format(o.area)+" "+field.spatialUnit+"²");
      if (o) summary.push(Number.isFinite(o.d)?"实测等效直径 "+format(o.d)+" "+field.spatialUnit:"实测等效直径缺测");
      summary.push(reason(i));
      el("reason").textContent = summary.filter(Boolean).join(" · ");
      for (const plot of plots) plot.mark?.(i);
    }

    const statRows=el("track-stats-values"),statNote=el("track-stats-note");
    function trackStats(){
      const box=el("track-stats");
      box.hidden=!selected;
      if(!selected)return;
      const entries=Array.from(selected.rows.values()).filter(o=>!o.provisional);
      el("track-stats-link").hidden=!model.hasTrackSummary||el("group").hidden||
        selected.candidate||selected.removed||!entries.length;
      const note=locked?"参数更新后显示单球统计":selected.removed||selected.candidate?"此编号未入选，不计入单球统计":
        !entries.length?"身份待定，保留逐帧读数，不合并为单球统计":entries.length<selected.rows.size?"已排除身份待定的帧":"";
      statNote.textContent=note;statNote.hidden=!note;
      statRows.replaceChildren();
      statRows.closest("table").hidden=locked||selected.removed||selected.candidate||!entries.length;
      if(statRows.closest("table").hidden)return;
      function append(name,unit,get){
        const [n,mean,sd]=model.groupValues(entries,get),row=statRows.insertRow();
        const key=row.insertCell();
        key.append(Object.assign(document.createElement("span"),{textContent:name}));
        if(unit)key.append(Object.assign(document.createElement("small"),{textContent:" "+unit}));
        for(const v of [mean,sd]){
          const cell=row.insertCell();
          cell.textContent=v==null?"—":String(Number(v.toPrecision(5)));
          if(v!=null)cell.dataset.tip=String(v);
        }
        row.insertCell().textContent=n;
      }
      append("实测等效直径",field.spatialUnit,o=>o.d);
      append("实测截面积",field.spatialUnit+"²",o=>o.area);
      for(const key of zone==="both"?["mem","inner"]:[zone]){
        append(GUVSignalColumns.name(key,el("reading").value,field),field.signalUnit,o=>valueOf(o,key));
      }
      if(zone==="both")append("膜区 − 内部",field.signalUnit,o=>o.signals[el("channel").value]?.delta);
    }
    function renderMeasurements() {
      if (!selected) return;
      linkGroup();
      trackStats();
      const paired=zone==="both";
      el("pair").setAttribute("aria-pressed",String(paired));
      el("zones").classList.toggle("paired",paired);
      el("regionHeading").textContent=paired?"膜区 − 内部":GUVSignalColumns.name(zone,null,field);
      plots = [
        {chart:el("signalChart"), unit:field.signalUnit || "", read:paired?o=>valueOf(o,"mem"):signalOf,
          other:paired?view.frames.map((_,i)=>valueOf(selected.rows.get(i),"inner")):null},
        {chart:el("diameterChart"), unit:field.spatialUnit, read:o=>o?.d}
      ];
      const valid=Array.from(selected.rows.values()).filter(o=>Number.isFinite(signalOf(o))).length;
      const span=view.frames.filter(fr=>fr.count!==null).length;
      el("signalCoverage").textContent=(paired?"有效配对 ":"有效读数 ")+valid+" / "+selected.rows.size+" 次观测 · 时段 "+span+" 帧";
      el("signalCoverage").dataset.tip="前两项为当前编号的有效读数和显示的观测次数。统计时段包含未检出或被筛掉的帧。配对要求同一帧两区都有有效读数。";
      let left = 36;
      for (const plot of plots) {
        plot.values = view.frames.map((_,i)=>plot.read(selected.rows.get(i)));
        plot.scale = verticalScale(plot.other?plot.values.concat(plot.other):plot.values,plot.chart.clientHeight-51);
        for (const tick of plot.scale?.ticks || []) left = Math.max(left,tick.label.length*7+12);
      }
      for (const plot of plots) drawScatter(plot,left);
      markMeasurements(frameIndex);
    }

    function bindPlot(chart) {
      let pressed;
      function hit(event) {
        return plots.find(plot=>plot.chart===chart)?.nearest?.(event);
      }
      // Click coordinates are rounded to whole pixels in some browsers.
      // Preserve the precise pointer position where dense points overlap.
      chart.onpointerdown = event => { pressed = hit(event); };
      chart.onpointercancel = () => { pressed = undefined; };
      chart.onpointermove = event => {
        const index = hit(event);
        chart.style.cursor = index == null ? "" : "pointer";
        markMeasurements(index ?? frameIndex);
      };
      chart.addEventListener("focusin",event=>{
        if(event.target.dataset.index!=null)markMeasurements(Number(event.target.dataset.index));
      });
      chart.onpointerleave=()=>markMeasurements(frameIndex);
      chart.addEventListener("focusout",()=>markMeasurements(frameIndex));
      chart.onclick = event => {
        const index = event.detail ? pressed ?? hit(event) : Number(event.target.dataset.index);
        pressed = undefined;
        if (Number.isInteger(index)) go(index);
      };
      chart.onkeydown = event => {
        const point = event.target;
        if (point.dataset.index == null) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          go(Number(point.dataset.index));
        }
        if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
          event.preventDefault();
          const next = event.key === "ArrowRight" ? point.nextElementSibling : point.previousElementSibling;
          if (next?.dataset.index != null) next.focus();
        }
      };
    }

    function drawCounts() {
      const chart = el("countChart");
      const ratio = window.devicePixelRatio || 1;
      const width = chart.clientWidth, height = chart.clientHeight;
      if (!width || !height) return;
      chart.width = Math.round(width*ratio);
      chart.height = Math.round(height*ratio);
      const g = chart.getContext("2d");
      g.scale(ratio,ratio);
      const values = view.frames.map(f => f.count);
      const measured=values.filter(Number.isFinite);
      if(!measured.length)return;
      const lo = Math.min(...measured), hi = Math.max(...measured);
      const x = i => values.length === 1 ? width/2 : 7+(width-14)*i/(values.length-1);
      const y = v => lo === hi ? height/2 : height-7-(height-14)*(v-lo)/(hi-lo);
      g.strokeStyle = "#b9cec0";
      g.beginPath();
      g.moveTo(x(frameIndex),0);
      g.lineTo(x(frameIndex),height);
      g.stroke();
      g.strokeStyle = "#116d57";
      g.lineWidth = 1.7;
      g.beginPath();
      values.forEach((v,i) => {
        if(!Number.isFinite(v))return;
        if (i && Number.isFinite(values[i-1])) g.lineTo(x(i),y(v));
        else g.moveTo(x(i),y(v));
      });
      g.stroke();
      values.forEach((v,i) => {
        if (!Number.isFinite(v)||(i!==frameIndex && values.length>36)) return;
        g.beginPath();
        g.arc(x(i),y(v),i===frameIndex ? 4.3 : 2,0,Math.PI*2);
        g.fillStyle = "#116d57";
        g.fill();
      });
    }


    function choose(track,jump,changed=false){
      stop();
      state.id=track?.id||null;
      if(jump&&track&&!track.rows.has(state.time)&&track.count){
        const closest=[...track.rows.keys()].reduce((a,b)=>Math.abs(a-state.time)<=Math.abs(b-state.time)?a:b);
        go(closest);
      }
      if(track&&!changed)select(track.id,true);
      else refresh();
    }
    function toggle(tab){
      activeTab=tab;
      listButtons.clear();
      query=el("lookup").value="";
      if(!inList())scope.value="roster";
      if(scope.value==="selected"&&tab!=="kept")scope.value="roster-frame";
      const candidates=view.tracks.filter(matches);
      const current=selected&&matches(selected)?selected:null;
      choose(current||candidates.find(t=>t.rows.has(frameIndex))||candidates[0],true);
    }
    function lockReason(){
      return saving?"正在保存，请稍候。":"请先应用或撤销参数修改，再调整名单。";
    }
    function includeHint(track){
      return "加入 "+shortName(track.id)+" 在统计范围内的其余 "+track.extra+
        " 个实测帧。可超过自动筛选条件和数量上限，保留手动排除的帧，缺测不补值。";
    }
    function addToRoster(track){
      if(locked||!track||track.addBlock&&!track.removed)return;
      stop();
      const changed=track.removed?model.restore(field,track.id):model.include(field,track.id);
      if(!changed)return;
      // Follow this ID into the kept list, including when a different row was
      // selected. Changing the inspected frame would hide missing observations.
      state.id=track.id;
      explicitPick=true;
      query="";
      el("lookup").value=track.id;
      el("search-status").textContent="";
      const updated=model.view(field).byId.get(track.id);
      if(!inList()||currentOnly()&&!updated.rows.has(frameIndex))scope.value="roster";
      refresh();
    }
    function change(track){
      if(locked||!track)return;
      if(track.candidate||track.removed)return addToRoster(track);
      stop();
      const ids=[...listButtons.keys()],i=ids.indexOf(track.id);
      model.remove(field,track.id);
      if(track===selected)state.id=ids[i+1]||ids[i-1]||track.id;
      if(ids.length===1)query=el("lookup").value="";
      refresh();
    }
    for(const tab of tabs)el(tab).onclick=()=>toggle(tab);
    el("tracks").onclick=event=>{
      const row=event.target.closest("[data-id]");
      if(!row||!event.target.closest("button"))return;
      const track=view.byId.get(row.dataset.id);
      if(event.target.closest(".change"))change(track);
      else choose(track,true);
    };
    el("lookup").addEventListener("input",()=>{
      query=el("lookup").value.trim().toUpperCase();
      if(inList())renderList();
    });
    el("include-track").onclick=()=>addToRoster(selected);
    el("mask-frame").onclick=()=>{
      if(!selected||locked)return;
      model.toggleFrame(field,frameIndex,selected.id);
      refresh();
    };
    el("undo").onclick=()=>{
      if(locked)return;
      const undo=model.undo();
      if(!undo)return;
      if(undo.fieldKey!==field.key)setField(undo.fieldKey);
      scope.value="roster";
      query=el("lookup").value="";
      explicitPick=true;
      // Undo changes the membership as well as the focused ID. Refresh the
      // confirmation banner, charts and exports in one pass.
      choose(model.view(state.field).byId.get(undo.id),false,true);
    };
    el("channel").onchange=()=>{
      el("trace-channel").value=el("channel").value;
      refresh();
      renderMeasurements();
    };
    el("reading").onchange=renderMeasurements;
    for(const id of ["diameterChart","signalChart"])bindPlot(el(id));
    el("countChart").onclick=event=>{
      const rect=event.currentTarget.getBoundingClientRect();
      go(Math.round((event.clientX-rect.left-7)/Math.max(1,rect.width-14)*(view.frames.length-1)));
    };
    const notice=document.createElement("p");
    notice.id="roster-warning";
    notice.className="hint";
    notice.setAttribute("role","status");
    notice.hidden=true;
    el("flow-message").parentElement.after(notice);
    function showNotice(){
      const issue=locked?"":model.rosterNotice(field);
      notice.hidden=!issue;
      const english=window.GUVLocale?.language==="en";
      notice.textContent=!issue?"":issue==="invalid"?
        (english?"Saved selection does not match this timeline. Check the original CSV.":
          "确认记录与原图观测不匹配，请核对本版完整 CSV。"):
        (english?"This field’s preview differs from its confirmed selection. CSV exports use the confirmed selection until you edit the filters or roster.":
          "本视野的筛选预览与确认名单不同。CSV 按已确认名单导出，修改筛选或名单后改用当前预览。");
    }
    window.addEventListener("guv-language",showNotice);
    const custom=el("custom-export");
    if(custom&&window.GUVMetricExport){
      custom.hidden=false;
      custom.onclick=()=>{
        if(locked||model.pending)return;
        stop();
        model.sync();
        const sheet=model.sheetForExport();
        window.GUVMetricExport.open(sheet,{
          field:field.key,id:selected?.id,study:window.GUV_STUDY.study,saved:sheet.savedOnly,
          blocked:()=>locked||model.pending,
        });
      };
    }
    function exportCSV(save){
      if(locked||model.pending)return;
      model.sync();
      try{save();}
      catch(error){el("flow-message").textContent=error.message;}
    }
    el("download").onclick=()=>exportCSV(model.download);
    el("primary").onclick=()=>exportCSV(model.downloadGroup);
    el("download-single").onclick=()=>{if(selected)exportCSV(()=>model.downloadSingle(field,selected.id));};
    new ResizeObserver(()=>{
      if(view&&panel.clientWidth){renderMeasurements();drawCounts();}
    }).observe(panel);
    function renderActions(){
      const add=el("include-track"),mask=el("mask-frame"),info=el("trackInfo");
      const masked=selected&&model.excludedFrame(field,frameIndex,selected.id);
      const present=selected?.all.has(frameIndex);
      const partial=selected?.extra>0&&!selected.candidate;
      const blocked=locked?lockReason():selected?.addBlock||"";
      add.hidden=!(selected?.candidate||selected?.removed||partial);
      add.disabled=add.hidden||locked||!!(selected.candidate&&blocked);
      if(!add.hidden){
        add.textContent=selected.removed?"恢复入选":partial?"补入其余 "+selected.extra+" 帧":"加入整条轨迹";
        add.title=blocked||(selected.removed?"恢复原来自动入选的帧。":includeHint(selected));
      }
      mask.hidden=!selected||!masked&&(selected.candidate||selected.removed);
      mask.disabled=locked||!present||!masked&&(mask.hidden||!selected.rows.has(frameIndex));
      mask.textContent=masked?"恢复本帧":"排除本帧";
      let status="";
      if(selected){
        const total=view.frames.filter(fr=>fr.count!==null).length;
        status=selected.removed?"已移除 · 原入选帧":selected.candidate?"未入选 · "+(blocked||"当前显示候选轨迹"):
          (selected.added?"手动加入":"入选")+" · "+selected.count+" / "+total+" 帧";
        if(view.frames[frameIndex].count===null)status+=" · 统计前";
        else if(!present)status+=" · 本帧缺测";
        else if(masked)status+=" · 本帧已排除";
        else if(partial&&!selected.rows.has(frameIndex))status+=" · 本帧未入选";
      }
      if(info.textContent!==status)info.textContent=status;
      info.dataset.tip=selected?.candidate?(blocked||selected.explanation):"图中的点是单球实测值。悬停读数，点击跳到对应原始帧，缺测处断开。";
    }
    function update(pick,pending){
      const previous=selected,oldView=view,oldFrame=frameIndex,wasLocked=locked,tab=activeTab;
      const changedField=field!==state.field;
      field=state.field;
      frameIndex=state.time;
      locked=saving||pending;
      view=pending?model.preview(field,pick):model.view(field);
      showNotice();
      selected=view.byId.get(state.id);
      if(changedField){
        query="";
        const gray=GUVSignalColumns.brightfieldOnly(field);
        const kind=gray?"明场灰度":"荧光";
        el("channel-label").textContent=gray?"明场通道":"荧光通道";
        el("reading").setAttribute("aria-label",kind+"读数");
        el("zones").setAttribute("aria-label","选择"+kind+"取样区");
        el("signalChart").setAttribute("aria-label","各原始帧的单球"+kind+"，点击数据点跳帧");
        for(const b of buttons)b.firstChild.textContent=GUVSignalColumns.name(b.dataset.zone,null,field);
        el("pairBar").hidden=el("zones").hidden=!field.regionFluorescence;
        const hasWhole=field.regionFluorescence?.version>=3;
        buttons.find(b=>b.dataset.zone==="whole").setAttribute("aria-disabled",String(!hasWhole));
        if(!field.regionFluorescence||(!hasWhole&&zone==="whole"))zone=lastZone="core";
        if(!hasWhole&&lastZone==="whole")lastZone="core";
        el("channel").replaceChildren(...field.channels.map(c=>new Option(c.name,c.id)));
        el("signalUnit").textContent=field.signalUnit||"";
        el("diameterUnit").textContent=field.spatialUnit;
        el("channel").disabled=field.channels.length<2;
      }
      const changedChannel=el("channel").value!==el("trace-channel").value;
      el("channel").value=el("trace-channel").value;
      // If a filter drops the inspected ID, keep its explanation on screen
      // without silently changing the roster from remove to add.
      const retainKept=activeTab==="kept"&&!changedField&&selected?.candidate&&previous?.id===selected.id&&
        !explicitPick&&!query&&model.filtersEdited&&inList();
      if(retainKept&&view.scope!==oldView?.scope&&!locked){
        const next=view.frames[frameIndex].objects[0]??view.tracks.find(tr=>!tr.candidate&&!tr.removed&&tr.count);
        if(next){
          state.id=next.id;
          selected=view.byId.get(next.id);
        }
      }
      if(scope.value==="selected")activeTab="kept";
      else if(selected&&!retainKept)activeTab=tabOf(selected);
      explicitPick=false;
      const clearQuery=query&&el("lookup").value===state.id;
      if(clearQuery)query="";
      if(previous!==selected&&document.activeElement!==el("lookup")&&!query)el("lookup").value=state.id||"";
      el("tracks").dataset.tab=activeTab;
      el("track-list").hidden=inList();
      el("tracks").hidden=!inList();
      document.querySelector(".list-legend").hidden=inList();
      el("roster").hidden=false;
      el("roster-scope").hidden=!inList();
      if(view!==oldView||lastScope!==scope.value||currentOnly()&&frameIndex!==oldFrame){
        const counts={kept:0,candidates:0,removed:0};
        for(const track of view.tracks)if(!currentOnly()||track.rows.has(frameIndex))counts[tabOf(track)]++;
        for(const key of tabs)el(key).querySelector("b").textContent=counts[key];
      }
      for(const key of tabs)el(key).setAttribute("aria-pressed",String(inList()&&key===activeTab));
      if(inList()){
        if(lastScope!==scope.value||clearQuery||view!==oldView||tab!==activeTab||locked!==wasLocked||currentOnly()&&frameIndex!==oldFrame||
          !listButtons.size||selected&&!listButtons.has(selected.id)){
          renderList();
        }else if(frameIndex!==oldFrame){
          for(const [id,row] of listButtons)row.classList.toggle("absent",!view.byId.get(id).rows.has(frameIndex));
        }
        highlightTrack(previous!==selected);
      }else listButtons.clear();
      lastScope=scope.value;
      el("undo").disabled=locked||!model.canUndo;
      el("download").disabled=el("primary").disabled=locked;
      el("download-single").disabled=locked||!selected;
      el("shape-group").disabled=locked;
      el("shape-single").disabled=locked||!selected;
      if(custom)custom.disabled=locked;
      el("primary").hidden=false;
      el("group").hidden=!model.hasGroup||!model.confirmed||model.dirty||model.filtersEdited||locked;
      if(el("group").hidden)el("track-stats-link").hidden=true;
      linkGroup();
      el("selected").textContent=selected?.id||"请选择编号";
      el("measurement").hidden=!selected;
      el("shape-group").hidden=false;
      el("shape-single").hidden=!selected;
      const shape=selected?.all.get(frameIndex)?.raw[27];
      el("shape-single").textContent=shape?"圆度 "+format(shape[4],3)+" · 长宽比 "+format(shape[3],2)+"　单球形状 ↗":"单球形状 ↗ · 本帧无有效轮廓";
      renderActions();
      el("count").textContent=pick.pending?"—":(view.frames[frameIndex].count??"未入组");
      if(previous!==selected||view!==oldView||changedChannel||wasLocked!==locked)renderMeasurements();
      else markMeasurements(frameIndex);
      drawCounts();
    }
    return {update,focusParams,followPick(){explicitPick=true;},lock(value){
      saving=value;
      locked=value||model.pending;
      el("undo").disabled=locked||!model.canUndo;
      el("download").disabled=el("primary").disabled=locked;
      el("download-single").disabled=locked||!selected;
      el("shape-group").disabled=locked;
      el("shape-single").disabled=locked||!selected;
      if(custom)custom.disabled=locked;
      if(view)renderActions();
      if(view&&inList())renderList();
    }};
  };
})();
