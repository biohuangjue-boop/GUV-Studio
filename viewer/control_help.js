"use strict";

(() => {
  const el=id=>document.getElementById(id);
  // Keep long explanations out of the controls. Resolve dynamic values at hover time.
  const bubble=document.createElement("div");
  bubble.id="control-tip";
  bubble.hidden=true;
  bubble.setAttribute("role","tooltip");
  document.body.append(bubble);
  let owner;
  function hide(){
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
    owner=target;
    bubble.textContent=message;
    target.setAttribute("aria-describedby",bubble.id);
    bubble.hidden=false;
    const rect=target.getBoundingClientRect();
    bubble.style.left=Math.max(8,Math.min(innerWidth-bubble.offsetWidth-10,rect.left))+"px";
    bubble.style.top=(rect.bottom+bubble.offsetHeight+10<innerHeight?rect.bottom+7:Math.max(6,rect.top-bubble.offsetHeight-8))+"px";
  }
  document.addEventListener("pointerover",show);
  document.addEventListener("focusin",show);
  document.addEventListener("focusout",hide);
  document.addEventListener("pointerout",event=>{if(!(event.relatedTarget instanceof Node)||!owner?.contains(event.relatedTarget))hide();});
  document.addEventListener("keydown",event=>{if(event.key==="Escape")hide();});
  document.addEventListener("scroll",hide,true);
  window.addEventListener("resize",hide);

})();
