// One topic at a time. Without scripting, section links and print still work.
const get = id => document.getElementById(id);
const query = get("query"), main = document.querySelector("main");
const chapters = Array.from(main.querySelectorAll("section"));
const nav = Array.from(document.querySelectorAll("nav a"));
const topics = new Map(chapters.map((ch,i)=>[ch.id,{ch,link:nav[i]}]));
const heading = ch => ch.querySelector("h2").textContent;
const textOf = ch => Array.from(ch.querySelectorAll("h2,h3,p,tr,li,figcaption,output,.lead,.shortcuts a"), e=>e.tagName==="TR"?Array.from(e.cells,c=>c.textContent.trim()).join(" · "):e.textContent.trim()).filter(Boolean);
const plain = chapters.map(ch=>textOf(ch));
let current;
function showTopic(focus=false) {
  const target=topics.get(location.hash.slice(1)) || topics.get("workflow");
  current=target.ch;
  main.classList.remove("searching");
  for(const {ch,link} of topics.values()){
    ch.classList.toggle("here",ch===current);
    if (ch===current) link.setAttribute("aria-current","page");
    else link.removeAttribute("aria-current");
  }
  get("crumb").textContent=current.dataset.group;
  get("route-home").hidden=current.id==="workflow";
  get("topic").textContent=target.link.textContent;
  document.title=heading(current)+" · GUV Studio 使用说明";
  const side=document.querySelector("aside");
  if (window.innerWidth>760){
    const rect=target.link.getBoundingClientRect(), box=side.getBoundingClientRect();
    if(rect.bottom>box.bottom || rect.top<box.top) side.scrollTop+=rect.top-box.top-80;
  }
  get("menu").setAttribute("aria-expanded","false");
  document.body.classList.remove("open-nav");
  if(focus)current.focus({preventScroll:true});
  window.scrollTo(0,0);
}
function search(){
  const normalized=query.value.trim().toLowerCase().replace(/粘连/g,"黏连")
    .replace(/scale\s*bar/g,"比例尺").replace(/μm/g,"µm").replace(/微米/g,"µm").replace(/tracking/g,"追踪");
  const terms = normalized.split(/\s+/).filter(Boolean);
  const result=get("matches");
  result.replaceChildren();
  get("clear-query").hidden=!query.value;
  let count=0;
  const ranked=[];
  const rx=terms.length?new RegExp("("+terms.map(t=>t.replace(/[.*+?^$\x7b\x7d()|[\]\\]/g,"\\$&")).join("|")+")","gi"):null;
  for(const [i,ch] of chapters.entries()){
    for(const m of ch.querySelectorAll("mark")){
      const parent=m.parentNode;
      m.replaceWith(document.createTextNode(m.textContent));
      parent.normalize();
    }
    const words=(plain[i].join(" ")+" "+nav[i].textContent).toLowerCase();
    const visible=terms.every(w=>words.includes(w));
    ch.hidden=nav[i].hidden=!visible;
    if(!visible||!rx)continue;
    count++;
    const hit=document.createElement("a"),label=document.createElement("b"),excerpt=document.createElement("span");
    hit.href="#"+ch.id;
    label.textContent=heading(ch);
    const candidates=plain[i].slice(1);
    const line=candidates.find(x=>terms.every(w=>x.toLowerCase().includes(w))) ||
      candidates.find(x=>terms.some(w=>x.toLowerCase().includes(w))) || candidates[0] || heading(ch);
    const start=Math.max(0,line.search(rx)-23);
    excerpt.textContent=(start?"…":"")+line.slice(start,start+90)+(line.length>start+90?"…":"");
    hit.append(label,excerpt);
    const title=(heading(ch)+" "+nav[i].textContent).toLowerCase();
    const score=terms.reduce((n,w)=>n+(title.includes(w)?10:0)+(candidates[0]?.toLowerCase().includes(w)?2:0),0);
    ranked.push({score,hit});
    const walker=document.createTreeWalker(ch,NodeFilter.SHOW_TEXT);
    const matches=[];
    while(walker.nextNode()){
      const n=walker.currentNode;
      if(!n.parentElement.closest("a,button,pre,#prompt,#copied,svg,select,.practice-live,output") && n.data.search(rx)>=0)matches.push(n);
    }
    for(const n of matches){
      n.replaceWith(...n.data.split(rx).map((part,k)=>{
        if(!(k%2))return part;
        const mark=document.createElement("mark");mark.textContent=part;return mark;
      }));
    }
  }
  ranked.sort((a,b)=>b.score-a.score);
  result.replaceChildren(...ranked.map(x=>x.hit));
  get("count").textContent=terms.length?"找到 "+count+" 个相关主题":"";
  get("empty").hidden=!terms.length||!!count;
  get("search-pane").hidden=!terms.length;
  main.classList.toggle("searching",!!terms.length);
  for(const group of document.querySelectorAll("nav strong"))group.hidden=!!terms.length;
  get("route-home").hidden=!!terms.length||current?.id==="workflow";
  if(terms.length){
    document.body.classList.remove("open-nav");
    get("menu").setAttribute("aria-expanded","false");
  }
  window.scrollTo(0,0);
}
function reset(){query.value="";search();}
document.documentElement.classList.add("guided");
get("reset").onclick=get("clear-query").onclick=()=>{reset();query.focus();};
get("menu").onclick=()=>{
  get("menu").setAttribute("aria-expanded",String(document.body.classList.toggle("open-nav")));
};
document.addEventListener("keydown",e=>{
  if(e.key==="/" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.target.closest("input,textarea,select")){
    e.preventDefault();query.focus();query.select();
  }
  if(e.key==="Escape"){reset();showTopic();}
});
query.addEventListener("input",search);
query.addEventListener("keydown",e=>{
  if(e.key==="Enter")get("matches").querySelector("a")?.click();
});
document.addEventListener("click",e=>{
  const a=e.target.closest('a[href^="#"]');
  if(!a || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey)return;
  if(query.value)reset();
  if(a.hash===location.hash){e.preventDefault();showTopic(true);}
});
window.addEventListener("hashchange",()=>{if(query.value)reset();showTopic(true);});
if("scrollRestoration" in history)history.scrollRestoration="manual";
showTopic();
