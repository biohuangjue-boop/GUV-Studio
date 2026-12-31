"use strict";

// One decision for the row button and the selected-GUV panel. Editing a
// measurement is a separate workflow and must never change the roster here.
window.GUVRosterActions=(()=>{
  const el=id=>document.getElementById(id);
  const short=id=>id.slice(id.lastIndexOf("_")+1);
  const lockReason=saving=>saving?"正在保存，请稍候。":"请先应用或撤销参数修改，再调整名单。";
  const includeHint=track=>"加入 "+short(track.id)+" 在统计范围内的其余 "+track.extra+
    " 个实测帧。可超过自动筛选条件和数量上限，保留手动排除的帧，缺测不补值。";

  function decision(track,locked,saving){
    const {candidate,removed,removable,automatic,addBlock}=track;
    const action=removed?"restore":candidate?"include":"remove";
    const label=removed?"恢复":candidate?"加入":"移除";
    const needsInclusion=candidate||(removed&&!automatic);
    const blocked=locked?lockReason(saving):
      needsInclusion?addBlock:!removable?"身份待定，无法按编号整段移除":"";
    const description=blocked||(candidate?includeHint(track):removed?
      (automatic?"恢复原来自动入选的帧。":"重新加入统计范围内的实测帧，保留单帧排除。"):
      "从统计名单移除整条轨迹。原始测量保留，可在「已移除」中恢复。");
    return {action,label,blocked,description};
  }
  function row(track,locked,saving,info){
    const {action,label,blocked,description}=decision(track,locked,saving);
    const button=document.createElement("button");
    button.type="button";
    button.className="change "+(action==="remove"?"remove-track":action);
    button.disabled=!!blocked;
    button.setAttribute("aria-label",label+" "+short(track.id));
    button.dataset.tip=description;
    if(track.candidate&&blocked){
      info.textContent=locked?(saving?"保存中":"先处理参数修改"):blocked;
      info.title=info.textContent;
    }
    if(action==="remove"){
      const text=document.createElement("span");
      text.className="sr-only";
      text.textContent=label;
      button.append(text);
    }else{
      button.textContent=label;
      button.title=description;
    }
    return button;
  }

  function bind({model,context,change,fill,mask,replay}){
    const add=el("include-track"),remove=el("remove-track"),single=el("mask-frame"),info=el("trackInfo");
    add.onclick=fill;
    remove.onclick=()=>change(context().selected,true);
    single.onclick=mask;
    for(const id of ["undo","redo"]){
      el(id).hidden=false;
      el(id).onclick=()=>replay(id);
    }
    document.addEventListener("keydown",event=>{
      if(event.defaultPrevented||event.isComposing||event.altKey||!(event.ctrlKey||event.metaKey)||
        el("viewer").hidden||document.querySelector("dialog[open]")||
        event.target.closest?.("input,select,textarea,[contenteditable],[role=textbox]"))return;
      const key=event.key.toLowerCase();
      if(!["z","y"].includes(key))return;
      const button=el(key==="y"||event.shiftKey?"redo":"undo");
      if(button.disabled)return;
      event.preventDefault();
      button.click();
    });
    return function render(){
      const {selected:track,field,view,frameIndex:t,locked,saving}=context();
      el("undo").disabled=locked||!model.canUndo;
      el("redo").disabled=locked||!model.canRedo;
      if(!track){
        add.hidden=remove.hidden=single.hidden=true;
        info.textContent="";
        delete info.dataset.tip;
        return;
      }
      const {action,blocked,description}=decision(track,locked,saving);
      const partial=action==="remove"&&track.extra>0;
      // Only an already included track offers "include remaining frames".
      // Keep that action beside the frame edits instead of wrapping the ID row.
      const parent=partial?single.parentElement:remove.parentElement;
      if(add.parentElement!==parent)parent.append(add);
      remove.hidden=action!=="remove";
      remove.disabled=remove.hidden||!!blocked;
      remove.dataset.tip=description;
      add.hidden=action==="remove"&&!partial;
      add.disabled=add.hidden||!!blocked;
      if(!add.hidden){
        add.textContent=partial?"补入其余 "+track.extra+" 帧":track.removed?"恢复入选":"加入整球";
        add.dataset.tip=partial&&!blocked?includeHint(track):description;
        add.title=add.dataset.tip;
      }
      const masked=model.excludedFrame(field,t,track.id);
      const present=track.all.has(t);
      single.hidden=!masked&&(track.candidate||track.removed||!track.rows.has(t));
      single.disabled=locked||!present||single.hidden;
      single.textContent=masked?"恢复本帧":"排除本帧";
      const total=view.frames.filter(fr=>fr.count!==null).length;
      let status=track.removed?"已移除":track.candidate?"未入选 · "+(blocked||"当前显示候选轨迹"):
        (track.added?"手动加入":"入选")+" · "+track.count+" / "+total+" 帧";
      if(view.frames[t].count===null)status+=" · 统计前";
      else if(!present)status+=" · 本帧缺测";
      else if(masked)status+=" · 本帧已排除";
      else if(partial&&!track.rows.has(t))status+=" · 本帧未入选";
      info.textContent=status;
      info.dataset.tip=track.candidate?(blocked||track.explanation):
        "图中的点是单球实测值。悬停读数，点击跳到对应原始帧，缺测处断开。";
    };
  }
  return {row,decision,bind};
})();
