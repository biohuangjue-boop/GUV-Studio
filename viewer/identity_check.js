"use strict";

// A review aid over saved observations only. No candidate generation, relabeling,
// interpolation into measurements, or change to the user's inclusion decisions.
window.GUVIdentityCheck=(()=>{
  const dist=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y);
  function median(values){
    values.sort((a,b)=>a-b);
    return (values[Math.floor(values.length/2)]+values[Math.floor((values.length-1)/2)])/2;
  }
  function inspect(field){
    const pending=new Set((field.openIdentity||[]).filter(q=>q.provisional).map(q=>q.id));
    const scale=field.pixelScale, recent=new Map(),last=new Map(),alerts=[];
    if(!(scale>0)||field.frames.length<2)return [];
    let prev=new Map(),dx=0,dy=0;
    for(const [i,frame] of field.frames.entries()){
      const t=frame.sourceFrame,here=new Map(),vx=[],vy=[];
      for(const o of frame.objects){
        const [id,x,y]=o,r=o[23]/(2*scale),recovered=o[9]?.includes("双端实测");
        if(!Number.isFinite(x)||!Number.isFinite(y)||!Number.isFinite(r)||r<=0||pending.has(id)||o[8]==="身份待定")continue;
        const point={x,y,r,id,i,t,o,recovered};
        here.set(id,point);
        const old=prev.get(id);
        if(old&&!recovered&&!old.recovered&&old.r>=8&&r/old.r>.9&&r/old.r<1/.9){
          vx.push(x-old.x);vy.push(y-old.y);
        }
      }
      if(vx.length>=5){dx+=median(vx);dy+=median(vy);}
      for(const [id,end] of here){
        const start=last.get(id);
        end.dx=dx;end.dy=dy;last.set(id,end);
        if(!start)continue;
        const prior={x:start.x+dx-start.dx,y:start.y+dy-start.dy};
        const r=Math.min(start.r,end.r),move=dist(prior,end);
        // A comparable-size neighbour is materially closer to the previous center.
        if(move>=.35*r){
          let closest=null,best=move-.2*r;
          for(const [key,v] of here){
            if(key===id||v.r/start.r<=.75||v.r/start.r>=1/.75)continue;
            const d=dist(prior,v);
            if(d<best){closest=v;best=d;}
          }
          if(closest)alerts.push({start,end,other:closest,kind:"nearer"});
        }
        // A / B / A over one to three missing frames. Never guess among neighbours
        // or conflate two coexisting rings. The estimate only locates a review frame.
        if(t-start.t<2||t-start.t>4||move>.8*r||r<.8*Math.max(start.r,end.r))continue;
        const first=recent.get(start.t);
        if(!first)continue;
        for(let u=start.t+1;u<t;u++){
          const middle=recent.get(u);
          if(!middle)continue;
          const a=(u-start.t)/(t-start.t);
          const location={x:prior.x+a*(end.x-prior.x)+middle.dx-dx,y:prior.y+a*(end.y-prior.y)+middle.dy-dy};
          let match=null;
          for(const candidate of middle.objects.values()){
            if(candidate.r<.8*r||candidate.r>1.25*r||dist(candidate,location)>Math.max(.4*r,7))continue;
            if(match){match=null;break;}
            match=candidate;
          }
          if(!match||first.objects.has(match.id)||here.has(match.id)||dist(match,location)>1.5*r)continue;
          alerts.push({start,end,other:match,kind:"between"});
          break;
        }
      }
      for(const u of recent.keys())if(t-u>=4)recent.delete(u);
      recent.set(t,{dx,dy,objects:here});prev=here;
    }
    return alerts;
  }
  function mount(jump){
    const el=id=>document.getElementById(id);
    const button=el("inspect-identity"),box=el("identity-neighbours");
    const cache=new WeakMap();
    let index=-1,field=null;
    function show(f,disabled){
      if(f!==field){field=f;index=-1;box.hidden=true;button.textContent="核对可能换号";}
      button.hidden=!field||field.frames.length<2||!field.pixelScale||disabled;
      if(button.hidden)box.hidden=true;
    }
    button.onclick=()=>{
      if(button.hidden)return;
      if(!cache.has(field))cache.set(field,inspect(field));
      const rows=cache.get(field);
      box.hidden=false;box.replaceChildren();
      if(!rows.length){
        box.textContent="本视野未触发邻号检查。仍需核对长时间缺测或交叉的轨迹。";
        return;
      }
      index=(index+1)%rows.length;
      const {start,end,other,kind}=rows[index];
      const label=document.createElement("span"),buttons=document.createElement("div");
      label.textContent=kind==="between"?"同号缺口内出现另一编号。仅提示，未合并。":"另一编号更靠近原位置。请查看前后帧。";
      button.textContent="下一处换号提示（"+(index+1)+"/"+rows.length+"）";
      box.append(label,buttons);
      for(const point of [start,other,end]){
        const b=document.createElement("button");
        b.type="button";b.className="soft";
        b.textContent="F"+point.t+" · "+String(point.id).split("_").pop();
        b.onclick=()=>jump(point.i,point.o);
        buttons.append(b);
      }
      jump(other.i,other.o);
    };
    return {show};
  }
  return {inspect,mount};
})();
