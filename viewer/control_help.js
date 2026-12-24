"use strict";

(() => {
  const el=id=>document.getElementById(id);
  // Keep long explanations out of the controls. Resolve dynamic values at hover time.
  const bubble=document.createElement("div");
  bubble.id="control-tip";
  bubble.hidden=true;
  bubble.setAttribute("role","tooltip");
  document.body.append(bubble);
  let owner,ownerMessage;
  // Keep frame-specific counts and background values current during playback.
  const changes=new MutationObserver(()=>{
    if(owner&&owner.dataset.tip!==ownerMessage)show({target:owner});
  });
  function hide(){
    changes.disconnect();
    owner?.removeAttribute("aria-describedby");
    owner=null;
    bubble.hidden=true;
  }
  function show(event){
    const target=event.target.closest("[data-tip],[data-tip-source]");
    if(!target){hide();return;}
    const message=target.dataset.tip || (target.dataset.tipSource||"").split(" ")
      .map(id=>el(id)).filter(Boolean).map(node=>[node.textContent,node.title].filter(Boolean).join(" ")).join(" ");
    if(!message.trim()){hide();return;}
    hide();
    owner=target;ownerMessage=message;
    const lines=message.split("\n");
    if(lines.length>1){
      const title=document.createElement("strong");
      title.textContent=lines.shift();
      bubble.replaceChildren(title,...lines.map(line=>{
        const row=document.createElement("div");
        row.textContent=line;
        if(line.startsWith("本帧取样"))row.className="tip-sample";
        return row;
      }));
    }else bubble.textContent=message;
    if(target.dataset.tip)changes.observe(target,{attributes:true,attributeFilter:["data-tip"]});
    target.setAttribute("aria-describedby",bubble.id);
    bubble.hidden=false;
    place(target);
  }
  function place(target){
    const rect=target.getBoundingClientRect();
    const anchor=target.closest("#zones,#regionHeading")?.getBoundingClientRect();
    if(anchor&&anchor.left>bubble.offsetWidth+18){
      bubble.style.left=(anchor.left-bubble.offsetWidth-10)+"px";
      bubble.style.top=Math.max(6,Math.min(rect.top-5,innerHeight-bubble.offsetHeight-8))+"px";
      return;
    }
    bubble.style.left=Math.max(8,Math.min(innerWidth-bubble.offsetWidth-10,rect.left))+"px";
    const ref=anchor&&(anchor.bottom+bubble.offsetHeight+10<innerHeight||anchor.top>bubble.offsetHeight+14)?anchor:rect;
    bubble.style.top=(ref.bottom+bubble.offsetHeight+10<innerHeight?ref.bottom+7:Math.max(6,ref.top-bubble.offsetHeight-8))+"px";
  }
  document.addEventListener("pointerover",show);
  document.addEventListener("focusin",show);
  document.addEventListener("focusout",hide);
  document.addEventListener("pointerout",event=>{if(!(event.relatedTarget instanceof Node)||!owner?.contains(event.relatedTarget))hide();});
  document.addEventListener("keydown",event=>{if(event.key==="Escape")hide();});
  document.addEventListener("scroll",()=>{
    // Focusing a card on a narrow screen may scroll it into view after focusin.
    if(!owner?.closest("#zones,#regionHeading")||!owner.matches(":hover,:focus-visible")){hide();return;}
    const rect=owner.getBoundingClientRect();
    if(rect.bottom<=0||rect.top>=innerHeight)hide();
    else place(owner);
  },true);
  window.addEventListener("resize",hide);

})();
