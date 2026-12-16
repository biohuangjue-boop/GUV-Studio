"""Make a short review of the selected source using the production tracking and measurements."""

import json
from dataclasses import replace
from pathlib import Path

from guvstudio.core import geometry
from guvstudio.pipeline import runner


def run(source, options, destination, source_number=1, progress=lambda *a: None, stopped=lambda: False):
    captured = []

    def capture(plan, frames, tracks):
        for t, frame in enumerate(frames):
            outlines = {}
            for i, track in enumerate(tracks):
                o = track.get(t)
                if o is None or o.get("poly") is None:
                    continue
                coordinates = o["poly"].flatten().astype(float).round(2).tolist()
                outlines[geometry.track_guv_id(plan, i)] = coordinates
            captured.append(dict(candidates=len(frame["objects"]), outlines=outlines))

    short = replace(options, scene_limit=1, frame_limit=min(3, options.frame_limit or 3))
    root = runner.run(
        [source],
        short,
        Path(destination) / "GUV三帧预检",
        progress,
        stopped,
        first_source_number=source_number,
        preflight_capture=capture,
        preview_window=True,
    )
    encoded = json.dumps(captured, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    (root / "data/preflight.js").write_text("window.GUV_PREFLIGHT=" + encoded + ";\n", encoding="utf8")
    page = root / "三帧对照.html"
    page.write_text(PAGE, encoding="utf8")
    return page


PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>GUV Studio · 连续三帧预检</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#edf3f4;color:#182f36;font:15px/1.5 "Microsoft YaHei UI",sans-serif}
header{background:#112d34;color:white;padding:14px 22px}header h1{font-size:23px;margin:0}header p{margin:3px 0 0;color:#d9eeee}
main{padding:14px 18px}.tools,.cards{display:flex;gap:12px;flex-wrap:wrap}.tools{align-items:center;margin-bottom:12px}
input,select,button,a{font:inherit}button,select,a{padding:4px 9px}a{color:#005c63}input[type=checkbox]{accent-color:#006c72}
.cards{flex-wrap:nowrap;overflow-x:auto}article{flex:1 0 230px;min-width:0;background:white;border:1px solid #cbdadb;padding:8px;border-radius:5px}
article h2{font-size:17px;margin:0}.stats,.detail{margin:3px 0;font-size:14px}.frame{display:block;width:100%;max-height:65vh;background:#131b1e;touch-action:manipulation}
.legend{font-weight:600}.loc{color:#006b75}.area{color:#995100}.tip{font-size:14px;color:#405c65;margin:8px 0}
svg text{paint-order:stroke;stroke:#12181b;stroke-width:2.2px;stroke-linejoin:round;fill:white}
</style></head><body><header><h1>连续三帧预检</h1><p id="source"></p></header><main>
<div class="tools"><label>对照编号 <select id="selected"><option value="">全视野</option></select></label>
<button type="button" id="reset">返回全视野</button>
<label class="legend loc"><input id="loc" type="checkbox" checked>定位轮廓（青色虚线）</label>
<label class="legend area"><input id="area" type="checkbox" checked>实测面积边界（橙色实线）</label>
<label><input id="labels" type="checkbox" checked>编号</label>
<a href="index.html">打开此次预检的完整复核页</a></div>
<p id="settings" class="tip"></p><section class="cards" id="cards"></section>
<p class="tip">点击轮廓或选择编号，可放大对照同一颗球。缺测帧沿用相邻已定位帧的观察窗口。返回软件可调参并再次预检。</p>
<p class="tip">预检只使用这里显示的帧。整段分析可利用更远的观测，关联结果可能随可用帧变化。</p>
</main><script src="data/study.js"></script><script src="data/preflight.js"></script><script>
'use strict';
const study=window.GUV_STUDY,field=study.fields[0],extra=window.GUV_PREFLIGHT,side=study.preview;
const openField=field.cohortMode==='all_frames', births=new Map();
if(openField)for(const identity of field.openIdentity)births.set(identity.id,field.frames[identity.first].sourceFrame);
const get=id=>document.getElementById(id);
const width=Math.max(1,Math.round(field.width*side/field.native)),height=Math.max(1,Math.round(field.height*side/field.native));
const factor=side/field.native, clamp=(value,low,high)=>Math.min(high,Math.max(low,value));
const linear=(v)=>(v+.5)*factor-.5;
function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
function svg(tag,attrs){const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
 Object.entries(attrs).forEach(([k,v])=>node.setAttribute(k,v));return node;}
function points(poly){return poly.reduce((s,v,i)=>s+(i%2?',':' ')+v,'').trim();}
function select(id){get('selected').value=id; render();}
function crop(t,id){
 if(!id)return [0,0,width,height];
 const order=field.frames.map((f,i)=>[Math.abs(t-i),f.objects.find(o=>o[0]===id)]).sort((a,b)=>a[0]-b[0]);
 const hit=order.find(v=>v[1]);if(!hit)return [0,0,width,height];
 const o=hit[1],poly=o[10]||[],xs=poly.filter((v,i)=>i%2===0),ys=poly.filter((v,i)=>i%2===1);
 const length=Math.min(Math.max(width,height),Math.max(44,2.4*(xs.length?Math.max(Math.max(...xs)-Math.min(...xs),Math.max(...ys)-Math.min(...ys)):20)));
 const w=Math.min(width,length),h=Math.min(height,length);
 return [clamp(linear(o[1])-w/2,0,width-w),clamp(linear(o[2])-h/2,0,height-h),w,h];}
function render(){
 const id=get('selected').value, list=get('cards');list.replaceChildren();
 field.frames.forEach((f,t)=>{
  const card=el('article');list.appendChild(card);
  const reference=!openField && (field.referenceIndex!=null?t===field.referenceIndex:f.sourceFrame===field.seedFrame);
  card.append(el('h2','原始第 '+f.sourceFrame+' 帧'+(reference?' · 对照帧':'') ));
  const areas=f.objects.filter(o=>o[11]!=null).length;
  const membership=openField?'　新编号 '+field.openFrameCounts[t].new+'　累计 '+[...births.values()].filter(n=>n<=f.sourceFrame).length:'　固定队列 '+field.cohort.length;
  card.append(el('p','候选 '+(f.candidates??extra[t].candidates)+membership+'　定位 '+f.objects.length+'　面积可测 '+areas,'stats'));
  const view=crop(t,id),picture=svg('svg',{class:'frame',viewBox:view.join(' '),role:'img','aria-label':'第 '+f.sourceFrame+' 帧的定位与面积轮廓'});
  card.append(picture);
  if(f.images.includes(field.locator))picture.append(svg('image',{href:'frames/'+field.key+'/'+String(t+1).padStart(2,'0')+'_c'+field.locator+'.webp',width:side,height:side}));
  else card.append(el('p','定位通道缺帧','detail'));
  const objects=id?f.objects.filter(o=>o[0]===id):f.objects;
  for(const o of objects){
   const group=svg('g',{'data-id':o[0],style:'cursor:pointer'});picture.append(group);group.addEventListener('click',()=>select(o[0]));
   const outline=(poly,color,dash)=>{if(!poly||poly.length<6)return;group.append(svg('polygon',{points:points(poly),fill:'transparent',stroke:color,'stroke-width':id?2:1.2,'stroke-dasharray':dash,'vector-effect':'non-scaling-stroke'}));};
   if(get('area').checked && o[11]!=null)outline(o[10],'#ffae45','none');
   if(get('loc').checked)outline(extra[t].outlines[o[0]],'#31e7ef','3 3');
   const x=linear(o[1]),y=linear(o[2]);
   group.append(svg('circle',{cx:x,cy:y,r:Math.max(1,view[2]*.007),fill:'transparent'}));
   if(get('labels').checked){
    const label=svg('text',{x,y:y-view[3]*.009,'text-anchor':'middle','font-size':view[2]*(id?.031:.019),'stroke-width':view[2]*.002});
    label.textContent=o[0].split('_').pop();group.append(label);
   }
  }
  if(id){const o=objects[0],missing=openField&&births.get(id)>f.sourceFrame?'尚未首次检出':'追踪缺测';
   card.append(el('p',o?id+' · '+o[9]+' · '+(o[11]==null?'面积缺测 · '+o[14]:'面积 '+Number(o[11].toPrecision(5))+' '+field.spatialUnit+'²'):id+' · '+missing,'detail'));}
 });
}
get('source').textContent=field.source+' · '+field.label+' · '+(openField?'逐帧全场找球':'固定对照帧 '+field.seedFrame)+' · 共 '+field.frames.length+' 帧';
get('settings').textContent='所选面积边界：'+field.areaBoundaryLabel+'　 定位与追踪：'+field.segmentationLabel;
for(const id of field.cohort){let option=el('option',id);option.value=id;get('selected').append(option);}
for(const key of ['selected','loc','area','labels'])get(key).addEventListener('change',render);
get('reset').addEventListener('click',()=>select(''));render();
</script></body></html>"""
