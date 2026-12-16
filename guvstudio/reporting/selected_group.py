"""Summarise only the confirmed rows, preserving each field's time axis and units."""

import csv
import json
import math
from dataclasses import dataclass


@dataclass
class Moments:
    n: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def add(self, text):
        if not text:
            return
        value = float(text)
        if not math.isfinite(value):
            return
        self.n += 1
        delta = value - self.mean
        self.mean += delta / self.n
        self.m2 += delta * (value - self.mean)

    def results(self):
        sd = math.sqrt(max(0.0, self.m2) / (self.n - 1)) if self.n > 1 else None
        return [self.n, self.mean if self.n else None, sd]


def write_group(stage, check, fields):
    from guvstudio.measurement.region_signal import DELTA, WIDTH_HEADERS, saved_widths
    from guvstudio.reporting.statistics import FILES

    # One size observation per ball, independently of how many channels were measured.
    metrics = [("raw", "原始均值", "原始荧光"), ("net", "扣背景均值", "扣背景荧光")]
    regions = any(f.get("regionFluorescence") for f in fields)
    if regions:
        for prefix, zone in [("mem", "膜区"), ("inner", "内部")]:
            metrics.extend(
                [
                    (prefix + "Raw", zone + "原始均值", zone + "原始荧光"),
                    (prefix + "Net", zone + "扣背景均值", zone + "扣背景荧光"),
                ]
            )
        metrics.append(("delta", DELTA, DELTA))
    counts, sizes, signals = {}, {}, {}
    for field in fields:
        for frame in field["frames"]:
            key = field["key"], frame["sourceFrame"]
            counts[key] = 0
            sizes[key] = Moments(), Moments()
            for ch in field["channels"]:
                signals[key, ch["id"] + 1] = [Moments() for _ in metrics]
    for table in ("observations", "signals"):
        with (stage / FILES[table]).open(encoding="utf-8-sig", newline="") as source:
            for i, row in enumerate(csv.DictReader(source)):
                if i % 2048 == 0:
                    check()
                key = row["视野编号"], int(row["原始帧"])
                if table == "observations":
                    counts[key] += 1
                    diameter, area = sizes[key]
                    diameter.add(row["实测等效直径"])
                    area.add(row["实测截面积"])
                else:
                    for moment, (_, column, _) in zip(
                        signals[key, int(row["通道编号"])], metrics, strict=True
                    ):
                        moment.add(row[column])

    headers = [
        "视野编号",
        "视野",
        "原始帧",
        "时间(min)",
        "通道编号",
        "通道名",
        "入选数",
        "长度单位",
        "面积单位",
        "强度单位",
    ]
    for name in ("等效直径", "截面积", *(metric[2] for metric in metrics)):
        headers.extend([name + "有效数", name + "均值", name + "样本标准差"])
    if regions:
        headers.extend(WIDTH_HEADERS)
    series = []
    with (stage / "入选组逐帧汇总.csv").open("x", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(headers)
        for field in fields:
            unit = field["spatialUnit"]
            widths = saved_widths(field) if regions else []
            data = dict(
                key=field["key"],
                label=field["label"],
                unit=unit,
                signal=field["signalUnit"],
                channels=[dict(name=c["name"], id=c["id"] + 1) for c in field["channels"]],
                widths=widths,
                regions=bool(field.get("regionFluorescence")),
                primary=field["primary"] + 1,
                frames=[],
            )
            for frame in field["frames"]:
                check()
                t = frame["sourceFrame"]
                key = field["key"], t
                diameter, area = [s.results() for s in sizes[key]]
                item = dict(
                    t=t,
                    time=frame.get("minute"),
                    count=counts[key],
                    diameter=diameter,
                    area=area,
                    channels={},
                )
                for ch in data["channels"]:
                    values = [s.results() for s in signals[key, ch["id"]]]
                    item["channels"][ch["id"]] = dict(zip((m[0] for m in metrics), values, strict=True))
                    writer.writerow(
                        [
                            field["key"],
                            field["label"],
                            t,
                            item["time"],
                            ch["id"],
                            ch["name"],
                            counts[key],
                            unit,
                            unit + "²",
                            field["signalUnit"],
                            *diameter,
                            *area,
                            *(v for group in values for v in group),
                            *widths,
                        ]
                    )
                data["frames"].append(item)
            series.append(data)
    payload = json.dumps(series, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    (stage / "入选组趋势.html").write_text(PAGE.replace("__DATA__", payload), encoding="utf8")


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>入选组趋势 · GUV Studio</title>
<style>
*{box-sizing:border-box}body{background:#f0f3ec;color:#193b33;font:14px/1.5 "Microsoft YaHei UI",sans-serif;margin:0}
main{max-width:1200px;margin:auto;padding:20px}nav,header,.tools,.axis,.caption{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
header,.caption{justify-content:space-between}a{color:#096652;text-decoration:none}a:hover{text-decoration:underline}
h1{font-size:26px;margin:8px 0}h2{font-size:15px;margin:0}p,small{color:#51695e}p{margin:10px 0}
select,article,.axis{background:#fffef9;border:1px solid #cedbce;border-radius:9px}select{padding:7px;max-width:100%;font:inherit;color:inherit}
section{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}article{padding:14px 16px 8px}
.axis{margin:14px 0;padding:10px 16px}input{accent-color:#096652;flex:1;min-width:90px;cursor:pointer}
canvas{width:100%;height:clamp(146px,23vh,265px);display:block;cursor:crosshair}b{font-size:18px}
small{font-size:12px}#frame{min-width:105px;font-weight:bold}.caption{gap:4px}
@media(max-width:760px){section{grid-template-columns:1fr}main{padding:12px}.tools{gap:8px}}
</style></head><body><main>
<header><h1>入选组趋势</h1><nav><a href="../单球原图与轨迹.html" id="review">返回复核</a>
<a href="index.html">正式统计</a><a href="入选组逐帧汇总.csv" download>下载入选组逐帧汇总 CSV</a></nav></header>
<div class="tools"><select id="field" aria-label="视野"></select><select id="channel" aria-label="荧光通道"></select>
<select id="metric" aria-label="荧光读数"><option value="raw">固定核心 · 原始</option><option value="net">固定核心 · 扣背景</option><option value="memRaw">膜区 · 原始</option><option value="memNet">膜区 · 扣背景</option><option value="innerRaw">内部 · 原始</option><option value="innerNet">内部 · 扣背景</option><option value="delta">膜区 − 内部 · 配对差值</option></select><small id="widths"></small></div>
<div class="axis"><span id="frame"></span><input id="rail" type="range" min="0" value="0" aria-label="查看各帧"><span id="time"></span></div>
<section id="charts"></section>
<p>每个点代表该视野在对应原始帧的入选组。每颗球权重相同，尺寸和各通道荧光分别按有效读数计算。缺测留空，饱和荧光不参与均值。样本标准差至少需要两颗球。膜区和内部按各自有效的球数计算。配对差值只使用两区都有有效读数的球，先对同球同帧同通道的原始均值相减，再按球取平均。两区共用同一背景。</p>
<p>汇总表每个视野、每帧、每通道一行。同一帧的入选数和尺寸在各通道重复列出，按帧统计时只取一次。</p>
</main><script>
"use strict";
const data=__DATA__;
const el=id=>document.getElementById(id);
let field, frames;
const plots=[
  {key:"count",name:"入选数量",color:"#176855"},
  {key:"light",name:"平均荧光强度",color:"#15758c"},
  {key:"diameter",name:"平均等效直径",color:"#a24f22"},
  {key:"area",name:"平均截面积",color:"#7c6090"}
];
function make(parent,tag,label){
  const node=document.createElement(tag);
  if(label)node.textContent=label;
  parent.append(node);
  return node;
}
function render(plot,index){
  const {canvas,values,color,unit}=plot;
  const w=canvas.clientWidth,h=canvas.clientHeight,r=window.devicePixelRatio||1;
  const [n,avg,sd]=values[index];
  const count=plot.key==="count";
  plot.value.textContent=avg==null?"—":(count?avg:avg.toFixed(2))+" "+unit;
  plot.info.textContent=count?"当前帧实测入选":((plot.key==="light"&&el("metric").value==="delta"?"配对 ":"有效 ")+n+" / "+frames[index].count+" 颗 · 样本标准差 "+(sd==null?"—":sd.toFixed(2)));
  canvas.width=Math.round(w*r);canvas.height=Math.round(h*r);
  const c=canvas.getContext("2d");
  c.scale(r,r);c.font='12px "Microsoft YaHei UI",sans-serif';c.fillStyle="#587165";
  const left=65,right=w-22,top=15,bottom=h-28;
  const x=i=>frames.length===1?(left+right)/2:left+(right-left)*(frames[i].t-frames[0].t)/(frames.at(-1).t-frames[0].t);
  const y=v=>bottom-(bottom-top)*(v-plot.min)/plot.range;
  c.textAlign="right";c.textBaseline="middle";
  if(!plot.valid){c.textAlign="center";c.fillText("暂无有效读数",w/2,h/2);return;}
  for(let j=0;j<=plot.divisions;j++){
    const v=plot.min+plot.range*j/plot.divisions;
    c.strokeStyle="#dfe6dc";c.beginPath();c.moveTo(left,y(v));c.lineTo(right,y(v));c.stroke();
    c.fillText(String(Number(v.toPrecision(5))),left-8,y(v),left-10);
  }
  c.fillText("原始帧",left-15,h-10);c.textAlign="center";
  let prev=-Infinity;
  frames.forEach((f,i)=>{
    if(i&&i<frames.length-1&&(x(i)-prev<46||right-x(i)<46))return;
    c.fillText(f.t,x(i),h-10);prev=x(i);
  });
  c.strokeStyle="#90ab9d";c.beginPath();c.moveTo(x(index),top);c.lineTo(x(index),bottom);c.stroke();
  c.strokeStyle=c.fillStyle=color;c.lineWidth=1.7;c.beginPath();
  values.forEach((v,i)=>{
    if(v[1]==null)return;
    if(i&&values[i-1][1]!=null&&frames[i-1].t+1===frames[i].t)c.lineTo(x(i),y(v[1]));
    else c.moveTo(x(i),y(v[1]));
  });
  c.stroke();
  values.forEach((v,i)=>{
    if(v[1]==null)return;
    c.beginPath();c.arc(x(i),y(v[1]),i===index?5:frames.length>60?1.8:3.2,0,Math.PI*2);c.fill();
  });
  canvas.onclick=e=>{
    const px=e.clientX-canvas.getBoundingClientRect().left;
    let best=0;
    for(let i=1;i<frames.length;i++)if(Math.abs(x(i)-px)<Math.abs(x(best)-px))best=i;
    el("rail").value=best;draw();
  };
}
function draw(){
  const i=Number(el("rail").value),fr=frames[i];
  el("frame").textContent="第 "+fr.t+" 帧";
  el("time").textContent=Number.isFinite(fr.time)?fr.time.toFixed(2)+" min":"";
  const metric=el("metric").value;
  const q=new URLSearchParams({field:field.key,frame:fr.t,channel:el("channel").value,
    zone:metric==="delta"?"both":metric.startsWith("mem")?"mem":metric.startsWith("inner")?"inner":"core",
    reading:/net$/i.test(metric)||metric==="delta"&&params.get("reading")==="net"?"net":"mean"});
  if(params.get("field")===field.key&&params.has("guv"))q.set("guv",params.get("guv"));
  el("review").href="../单球原图与轨迹.html?"+q;
  for(const p of plots)render(p,i);
}
function loadSeries(){
  const delta=el("metric").value==="delta",light=plots.find(p=>p.key==="light");
  light.heading.textContent=delta?"膜区 − 内部":"平均荧光强度";
  el("widths").textContent=field.regions && el("metric").selectedIndex>=2?"内 "+field.widths[0]+" · 外 "+field.widths[1]+" · 间隔 "+field.widths[2]+" px":"";
  const units={count:"颗",light:field.signal,diameter:field.unit,area:field.unit+"²"};
  for(const p of plots){
    p.unit=units[p.key];
    p.values=frames.map(f=>p.key==="count"?[f.count,f.count,null]:
      p.key==="light"?f.channels[el("channel").value][el("metric").value]:f[p.key]);
    const vs=p.values.map(v=>v[1]).filter(Number.isFinite);
    p.valid=vs.length>0;
    if(!p.valid)continue;
    const lo=Math.min(...vs),hi=Math.max(...vs),span=hi-lo||Math.max(.1,Math.abs(lo)*.05);
    const base=10**Math.floor(Math.log10(span/4));
    const step=p.key==="count"?Math.max(1,Math.ceil(span/4)):
      [1,2,2.5,5,10].find(x=>x*base>=span/4)*base;
    const pad=hi===lo?span*.4:span*.03;
    const floor=Math.floor((lo-pad)/step);
    const start=p.key==="count"?Math.max(0,floor):floor;
    p.min=start*step;
    p.divisions=Math.max(2,Math.ceil((hi+pad)/step)-start);
    p.range=p.divisions*step;
  }
  draw();
}
function loadField(){
  field=data[el("field").selectedIndex];frames=field.frames;
  for (const option of Array.from(el("metric").options).slice(2)) option.disabled=option.hidden=!field.regions;
  if(!field.regions && el("metric").selectedIndex>1) el("metric").value="raw";
  el("channel").replaceChildren(...field.channels.map(c=>new Option(c.name,c.id,false,c.id===field.primary)));
  el("rail").max=frames.length-1;el("rail").value=0;
  loadSeries();
}
for(const p of plots){
  const card=make(el("charts"),"article"),head=make(card,"div");head.className="caption";
  p.heading=make(head,"h2",p.name);p.value=make(head,"b");p.value.style.color=p.color;
  p.info=make(card,"small");p.canvas=make(card,"canvas");p.canvas.setAttribute("aria-label",p.name+"，点击跳帧");
}
el("field").replaceChildren(...data.map(f=>new Option(f.label+" · "+f.key,f.key)));
el("field").onchange=loadField;el("channel").onchange=el("metric").onchange=loadSeries;
el("rail").oninput=draw;
const params=new URLSearchParams(location.search);
if(data.some(f=>f.key===params.get("field")))el("field").value=params.get("field");
loadField();
const initial=frames.findIndex(f=>f.t===Number(params.get("frame")));
if(initial>=0)el("rail").value=initial;
if(field.channels.some(c=>c.id===Number(params.get("channel"))))el("channel").value=params.get("channel");
if(Array.from(el("metric").options).some(o=>!o.disabled&&o.value===params.get("metric")))el("metric").value=params.get("metric");
loadSeries();new ResizeObserver(draw).observe(el("charts"));
</script></body></html>"""
