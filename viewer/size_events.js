"use strict";

// Offline counterpart of size_events.py. Work in calibrated lengths and source frame numbers.
window.GUVSizeEvents=(()=>{
  const headers=["视野编号","视野","事件类型","起始原始帧","结束原始帧","起始时间(min)","结束时间(min)","连续帧数","长度单位"];
  for(const side of ["A","B"]){
    for(const label of ["编号","起始直径","结束直径","直径变化(%)","起始截面积","结束截面积","截面积变化(%)"]){
      headers.push(side+label);
    }
  }
  headers.push("最小有符号边缘间距","最大有符号边缘间距","同步变化重合(%)","直径阈值(%)","邻近上限(%小球直径)","最少连续帧数","协同重合阈值(%)");
  const epsilon=1e-10;
  function excursions(run,limit,emit){
    let low=run[0],high=low,start,peak,direction=0;
    for(let i=1;i<run.length;i++){
      const p=run[i];
      if(!direction){
        if(p.d-low.d>=limit*low.d-epsilon){
          start=low;peak=p;direction=1;
        }else if(high.d-p.d>=limit*high.d-epsilon){
          start=high;peak=p;direction=-1;
        }
        if(p.d<=low.d)low=p;
        if(p.d>=high.d)high=p;
      }else if(direction*(p.d-peak.d)>0){
        peak=p;
      }else if(direction*(peak.d-p.d)>=limit*peak.d-epsilon){
        emit(start.frame,peak.frame,direction);
        start=peak;peak=p;direction=-direction;
      }
    }
    if(direction)emit(start.frame,peak.frame,direction);
  }

  function segments(track,limit,emit){
    let run=[];
    for(const [t,p] of track){
      const before=track.get(t-1),after=track.get(t+1);
      const spike=before&&after&&Math.abs(p.d-before.d)>=limit*before.d-epsilon&&
        Math.abs(after.d-before.d)<=.4*limit*before.d;
      const prev=run.at(-1);
      if(prev&&(spike||t!==prev.frame+1||Math.hypot(p.x-prev.x,p.y-prev.y)>.8*Math.max(p.d,prev.d))){
        excursions(run,limit,emit);
        run=[];
      }
      if(!spike)run.push(p);
    }
    if(run.length)excursions(run,limit,emit);
  }

  function paired(a,b,start,end,distances,limit,minFrames,threshold){
    if(end-start+1<minFrames)return;
    const progress=[];
    let assessable=true;
    for(const {track,direction} of [a,b]){
      const initial=track.get(start).d;
      if(direction*(track.get(end).d-initial)<limit*initial-epsilon)return;
      const steps=[];
      let total=0;
      for(let t=start+1;t<=end;t++){
        const step=Math.max(0,direction*(track.get(t).d-track.get(t-1).d));
        total+=step;
        steps.push(step);
      }
      if(steps.filter(v=>v>epsilon).length<2)assessable=false;
      if(assessable)progress.push(steps.map(v=>v/total));
    }
    const pair={start,end,a,b,small:distances.reduce((x,y)=>Math.min(x,y)),
      large:distances.reduce((x,y)=>Math.max(x,y))};
    if(!assessable){
      const direction=a.direction!==b.direction?"一大一小":a.direction>0?"变大":"变小";
      return {...pair,kind:"邻近"+direction+"（待核）",overlap:null};
    }
    const overlap=progress[0].reduce((sum,v,i)=>sum+Math.min(v,progress[1][i]),0);
    if(overlap<threshold-epsilon)return;
    const kind=a.direction!==b.direction?"一大一小":a.direction>0?"同步变大":"同步变小";
    return {...pair,kind,overlap:100*overlap};
  }

  function detect(field,view,config){
    const limit=config.change/100,gap=config.gap/100;
    const minFrames=config.minFrames??2,threshold=(config.overlap??25)/100;
    const events=[],active=new Map(),contacts=new Map();
    for(const item of view.tracks){
      if(item.removed||item.candidate)continue;
      const track=new Map();
      for(const [i,p] of item.rows){
        if(p.provisional||!(p.d>0&&p.area>0))continue;
        const {sourceFrame:frame,minute}=field.frames[i];
        track.set(frame,{frame,minute,d:p.d,area:p.area,x:p.nativeX*field.pixelScale,y:p.nativeY*field.pixelScale});
      }
      segments(track,limit,(start,end,direction)=>{
        if(end-start+1<minFrames)return;
        const a={id:item.id,track,direction,index:events.length};
        events.push({start,end,kind:direction>0?"变大":"变小",a});
        for(let t=start;t<=end;t++){
          if(!active.has(t))active.set(t,[]);
          active.get(t).push(a);
        }
      });
    }
    // Only changed trajectories enter the spatial sweep. Keep distinct excursions separate.
    for(const [t,entries] of active){
      entries.sort((a,b)=>a.track.get(t).x-b.track.get(t).x);
      const largest=entries.reduce((v,a)=>Math.max(v,a.track.get(t).d),0);
      entries.forEach((a,i)=>{
        const p=a.track.get(t);
        for(let j=i+1;j<entries.length;j++){
          const b=entries[j],q=b.track.get(t);
          if(q.x-p.x>(p.d+largest)/2+gap*p.d+epsilon)break;
          if(a.id===b.id)continue;
          const small=Math.min(p.d,q.d);
          const distance=Math.hypot(q.x-p.x,q.y-p.y)-(p.d+q.d)/2;
          if(distance<-.2*small-epsilon||distance>gap*small+epsilon)continue;
          const [left,right]=a.id<b.id?[a,b]:[b,a];
          const key=left.index+":"+right.index;
          if(!contacts.has(key))contacts.set(key,{left,right,samples:[]});
          contacts.get(key).samples.push([t,distance]);
        }
      });
    }
    for(const {left,right,samples} of contacts.values()){
      samples.sort((x,y)=>x[0]-y[0]);
      let i=0;
      while(i<samples.length){
        const start=samples[i][0],distances=[];
        while(i<samples.length&&samples[i][0]===start+distances.length)distances.push(samples[i++][1]);
        const event=paired(left,right,start,start+distances.length-1,distances,limit,minFrames,threshold);
        if(event)events.push(event);
      }
    }
    const cmp=(x,y)=>x===y?0:x<y?-1:1;
    return events.sort((x,y)=>x.start-y.start||x.end-y.end||cmp(x.a.id,y.a.id)||cmp(x.b?.id||"",y.b?.id||""));
  }

  function metrics(side,start,end){
    if(!side)return Array(7).fill("");
    const p=side.track.get(start),q=side.track.get(end);
    return [side.id,p.d,q.d,100*(q.d/p.d-1),p.area,q.area,100*(q.area/p.area-1)];
  }

  function row(field,event,config){
    const {start,end,kind,a,b,small,large,overlap}=event;
    return [field.key,field.label,kind,start,end,a.track.get(start).minute,a.track.get(end).minute,
      end-start+1,field.spatialUnit,...metrics(a,start,end),...metrics(b,start,end),
      small,large,overlap,config.change,config.gap,config.minFrames??2,config.overlap??25];
  }
  return {headers,detect,row,metrics};
})();
