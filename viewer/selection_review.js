"use strict";

(() => {
  const el = id => document.getElementById(id);
  const format = (value, digits = 2) => Number.isFinite(value) ? value.toFixed(digits) : "—";
  const shortName = id => id.slice(id.lastIndexOf("_") + 1);

  window.GUVRoster=function(model,state,{go,select,setField,refresh,stop}){
    let field,view,frameIndex,selected,locked=false,saving=false,query="";
    let activeTab="kept",listButtons=new Map(),plots=[];
    const rowCache=new WeakMap();
    const tabs=["kept","candidates","removed"];
    const tabOf=track=>track.removed?"removed":track.candidate?"candidates":"kept";
    const scope=el("open-filter");
    scope.prepend(new Option("全段编号","roster"),new Option("名单内当帧有记录","roster-frame"));
    scope.value="roster";
    const currentOnly=()=>scope.value==="selected"||scope.value==="roster-frame";
    const inList=()=>currentOnly()||scope.value==="roster";
    let lastScope=null;
    const panel=el("details");
    el("kept").dataset.tip="本视野全段至少有一帧入选的编号。深色圆点表示本帧入选。";
    el("candidates").dataset.tip="本视野全段未入选的编号。加入会纳入该编号的全部实测帧。";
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
        if(track.qualityRank && !track.added)info.textContent="第 "+track.qualityRank+" 名 · "+info.textContent;
        if (track.added) info.className = "added";
        pick.append(name, info);
        const change = document.createElement("button");
        change.type = "button";
        change.className = track.removed ? "change restore" : track.candidate ? "change include" : "change";
        change.textContent = track.removed ? "恢复" : track.candidate ? "加入" : "移除";
        change.setAttribute("aria-label", change.textContent + " " + shortName(track.id));
        const blocked = track.candidate ? track.addBlock : !track.removable ? "身份待定，无法按编号整段移除" : "";
        change.disabled = !!blocked || locked;
        change.title = locked ? "请先应用或撤销参数修改" : blocked || (track.candidate ? "加入该编号的全部实测帧，可超过自动入选上限" :
          track.added ? "移除后，该编号将回到未入选" : change.textContent + "当前视野中 " + track.id + " 的入选帧");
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
      el("roster-scope").textContent=(currentOnly()?"第 "+view.frames[frameIndex].n+" 帧":"全段")+
        (query?" · 匹配 "+listButtons.size+" 个编号":" · "+listButtons.size+" 个编号");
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
      if (!active) return;
      active.classList.add("active");
      active.firstChild.setAttribute("aria-current","true");
      if (scroll) reveal(el("tracks"),active);
    }

    const queryArgs=new URLSearchParams(location.search);
    let zone=["mem","inner","both"].includes(queryArgs.get("zone"))?queryArgs.get("zone"):"core";
    let lastZone=zone==="both"?"mem":zone;
    if(queryArgs.get("reading")==="net")el("reading").value="net";
    const buttons=[...el("zones").querySelectorAll("button")];
    const regionName={core:"固定核心",mem:"膜区",inner:"内部",both:"膜区 − 内部"};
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
    }
    for(const button of buttons)button.onclick=()=>{
      zone=lastZone=button.dataset.zone;
      renderMeasurements();
    };
    el("pair").onclick=()=>{zone=zone==="both"?lastZone:"both";renderMeasurements();};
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

    function markMeasurements(i) {
      if (!selected) return;
      const o = selected.rows.get(i);
      el("signalValue").textContent = format(signalOf(o));
      if(field.regionFluorescence)for(const b of buttons){
        const key=b.dataset.zone;
        b.setAttribute("aria-pressed",String(key===zone||zone==="both"&&key!=="core"));
        b.querySelector("b").textContent=format(valueOf(o,key));
        const signal=currentSignal(o,key),pixels=signal?.pixels;
        b.dataset.tip=(key==="core"?"首次观测确定半径，随球心移动。":field.regionFluorescence.description)+
          (Number.isFinite(pixels)?" 本帧取样 "+pixels+" 像素。":"")+(signal?.status&&signal.status!=="实测"?signal.status:"");
      }
      el("diameterValue").textContent = format(o?.d);
      const summary = ["第 "+view.frames[i].n+" 帧"];
      if (Number.isFinite(o?.area)) summary.push("面积 "+format(o.area)+" "+field.spatialUnit+"²");
      summary.push(reason(i));
      el("reason").textContent = summary.filter(Boolean).join(" · ");
      for (const plot of plots) plot.mark?.(i);
    }

    function renderMeasurements() {
      if (!selected) return;
      linkGroup();
      const paired=zone==="both";
      el("pair").setAttribute("aria-pressed",String(paired));
      el("zones").classList.toggle("paired",paired);
      el("regionHeading").textContent=paired?regionName[zone]:regionName[zone]+"荧光";
      el("regionHeading").dataset.tip=field.regionFluorescence?.description||"此项目仅保存固定核心读数。请用原图重新分析以区分膜区与内部。";
      plots = [
        {chart:el("signalChart"), unit:field.signalUnit || "", read:paired?o=>valueOf(o,"mem"):signalOf,
          other:paired?view.frames.map((_,i)=>valueOf(selected.rows.get(i),"inner")):null},
        {chart:el("diameterChart"), unit:field.spatialUnit, read:o=>o?.d}
      ];
      const valid=Array.from(selected.rows.values()).filter(o=>Number.isFinite(signalOf(o))).length;
      el("signalCoverage").textContent=(paired?"配对 ":"有效 ")+valid+" / "+selected.rows.size+" 帧";
      el("signalCoverage").dataset.tip="分母为当前编号在本名单中的观测帧数。配对要求同一帧两区都有有效读数。";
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


    function choose(track,jump){
      stop();
      state.id=track?.id||null;
      if(jump&&track&&!track.rows.has(state.time)&&track.count){
        const closest=[...track.rows.keys()].reduce((a,b)=>Math.abs(a-state.time)<=Math.abs(b-state.time)?a:b);
        go(closest);
      }
      if(track)select(track.id,true);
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
    function change(track){
      if(locked||!track)return;
      stop();
      const ids=[...listButtons.keys()],i=ids.indexOf(track.id);
      if(track.candidate)model.include(field,track.id);
      else if(track.removed)model.restore(field,track.id);
      else model.remove(field,track.id);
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
      query="";
      choose(model.view(state.field).byId.get(undo.id),true);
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
    el("download").onclick=model.download;
    el("primary").onclick=model.downloadGroup;
    el("download-single").onclick=()=>{if(!locked&&selected)model.downloadSingle(field,selected.id);};
    new ResizeObserver(()=>{
      if(view&&panel.clientWidth){renderMeasurements();drawCounts();}
    }).observe(panel);
    function update(pick,pending){
      const previous=selected,oldView=view,oldFrame=frameIndex,wasLocked=locked,tab=activeTab;
      const changedField=field!==state.field;
      field=state.field;
      frameIndex=state.time;
      locked=saving||pending;
      view=pending?model.preview(field,pick):model.view(field);
      selected=view.byId.get(state.id);
      if(changedField){
        query="";
        el("pairBar").hidden=el("zones").hidden=!field.regionFluorescence;
        if(!field.regionFluorescence)zone=lastZone="core";
        el("channel").replaceChildren(...field.channels.map(c=>new Option(c.name,c.id)));
        el("signalUnit").textContent=field.signalUnit||"";
        el("diameterUnit").textContent=field.spatialUnit;
        el("channel").disabled=field.channels.length<2;
      }
      const changedChannel=el("channel").value!==el("trace-channel").value;
      el("channel").value=el("trace-channel").value;
      if(scope.value==="selected")activeTab="kept";
      else if(selected)activeTab=tabOf(selected);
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
      el("primary").hidden=false;
      el("group").hidden=!model.hasGroup||!model.confirmed||model.dirty||model.filtersEdited||locked;
      linkGroup();
      el("selected").textContent=selected?.id||"请选择编号";
      el("measurement").hidden=!selected;
      const masked=selected&&model.excludedFrame(field,frameIndex,selected.id);
      el("mask-frame").hidden=!selected;
      el("mask-frame").disabled=locked||!selected?.all.has(frameIndex)||!masked&&(selected.candidate||selected.removed||!selected.rows.has(frameIndex));
      el("mask-frame").textContent=masked?"恢复本帧":"排除本帧";
      el("trackInfo").textContent=!selected?"":selected.removed?"已移除 · 原入选帧":
        selected.candidate?"未入选":(selected.added?"手动加入":"入选")+" · "+selected.count+" / "+view.frames.length+" 帧";
      el("trackInfo").dataset.tip=selected?.candidate?(selected.addBlock||selected.explanation):"图中的点是单球实测值。悬停读数，点击跳到对应原始帧，缺测处断开。";
      el("count").textContent=pick.pending?"—":(view.frames[frameIndex].count??"未入组");
      if(previous!==selected||view!==oldView||changedChannel)renderMeasurements();
      else markMeasurements(frameIndex);
      drawCounts();
    }
    return {update,focusParams,lock(value){
      saving=value;
      locked=value||model.pending;
      el("undo").disabled=locked||!model.canUndo;
      el("download").disabled=el("primary").disabled=locked;
      el("download-single").disabled=locked||!selected;
      if(view&&inList())renderList();
    }};
  };
})();
