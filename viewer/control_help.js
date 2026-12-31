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
    if(owner && owner.getAttribute("aria-describedby")===bubble.id)owner.removeAttribute("aria-describedby");
    owner=null;
    bubble.hidden=true;
    if(bubble.parentElement!==document.body)document.body.append(bubble);
  }
  function show(event){
    const target=event.target.closest("[data-tip],[data-tip-source]");
    if(!target||target.matches("details[open] > summary")){hide();return;}
    const message=target.dataset.tip || (target.dataset.tipSource||"").split(" ")
      .map(id=>el(id)).filter(Boolean).map(node=>[node.textContent,node.title].filter(Boolean).join(" ")).join(" ");
    if(!message.trim()){hide();return;}
    hide();
    // A modal dialog is above the document, regardless of the tooltip z-index.
    const layer=target.closest("dialog[open]")||document.body;
    if(bubble.parentElement!==layer)layer.append(bubble);
    owner=target;ownerMessage=message;
    const lines=(window.GUVLocale?.translate(message)||message).split("\n");
    if(lines.length>1){
      const title=document.createElement("strong");
      title.textContent=lines.shift();
      bubble.replaceChildren(title,...lines.map(line=>{
        const row=document.createElement("div");
        row.textContent=line;
        if(line.startsWith("本帧取样"))row.className="tip-sample";
        return row;
      }));
    }else bubble.textContent=lines[0];
    if(target.dataset.tip)changes.observe(target,{attributes:true,attributeFilter:["data-tip"]});
    if(!target.hasAttribute("aria-describedby"))target.setAttribute("aria-describedby",bubble.id);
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
  let wait;
  const dismiss=()=>{clearTimeout(wait);hide();};
  window.addEventListener("guv-language",dismiss);
  document.addEventListener("close",e=>{if(e.target.contains(owner))dismiss();},true);
  document.addEventListener("pointerover",event=>{
    clearTimeout(wait);
    const target=event.target.closest("[data-tip],[data-tip-source]");
    if(!target)return hide();
    if(target===owner)return;
    // Use an intentional hover for forms, preserve immediate per-frame sample feedback.
    if(target.closest("#zones,#regionHeading")||target.matches("button.help"))show(event);
    else wait=setTimeout(()=>{if(target.isConnected)show({target});},300);
  });
  document.addEventListener("focusin",show);
  document.addEventListener("focusout",hide);
  document.addEventListener("pointerout",event=>{if(!(event.relatedTarget instanceof Node)||!owner?.contains(event.relatedTarget))dismiss();});
  document.addEventListener("pointerdown",dismiss);
  document.addEventListener("toggle",e=>{
    if(e.target.open&&owner?.matches("summary")&&owner.parentElement===e.target)dismiss();
  },true);
  document.addEventListener("keydown",event=>{if(event.key==="Escape")dismiss();});
  document.addEventListener("scroll",()=>{
    // Focusing a card on a narrow screen may scroll it into view after focusin.
    if(!owner?.closest("#zones,#regionHeading")||!owner.matches(":hover,:focus-visible")){hide();return;}
    const rect=owner.getBoundingClientRect();
    if(rect.bottom<=0||rect.top>=innerHeight)hide();
    else place(owner);
  },true);
  window.addEventListener("resize",hide);

})();
