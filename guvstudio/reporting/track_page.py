"""Self-contained, offline table and interval plots for one confirmed version."""

TEMPLATE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>单球跨帧统计 · GUV Studio</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f6f6;color:#163832;font:15px/1.55 "Segoe UI","Microsoft YaHei UI",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1420px;margin:auto;padding:16px 3vw}header,nav,.filters,.row,.pager{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
header,.row,.pager{justify-content:space-between}header{margin:4px 0 14px}nav{column-gap:16px}
h1,h2,h3,p{margin:0}h1{font-size:25px}h2{font-size:18px}h3{font-size:15px}
small,.muted{color:#536d69;font-size:13px}a,summary{color:#096959;text-underline-offset:3px}
select,input,button{font:inherit;color:inherit;background:#fff;padding:7px 10px;border:1px solid #b8caca;border-radius:7px;min-width:0;max-width:100%}
input{max-width:142px}button,summary,select{cursor:pointer}button:disabled{opacity:.42;cursor:default}button:hover:enabled,tbody tr:hover{background:#e6f4ef}
button:focus-visible,input:focus-visible,select:focus-visible,a:focus-visible{outline:3px solid #ce8538;outline-offset:1px}
button.primary{background:#00695a;color:white;border-color:#00695a}button.primary:hover:enabled{background:#0b594e}
section,article,aside{background:white;border:1px solid #dce6e3;box-shadow:0 2px 6px #1a3a3106;padding:16px;border-radius:12px;min-width:0}
.filters{align-items:end}label{display:grid;gap:4px;font-size:13px;color:#4e6762;max-width:100%}label>*{font-size:14px;color:#183b35}
#field{width:224px}#metric{width:220px}#channel{width:160px}#min{width:96px}.navlinks{margin-top:12px;padding-top:10px;border-top:1px solid #deebe6}
.layout{display:grid;grid-template-columns:minmax(0,1.65fr) minmax(350px,1fr);gap:14px;margin:14px 0;align-items:start}
aside{position:sticky;top:8px}.scroll{overflow:auto;max-height:65vh;margin:10px 0}
table{border-collapse:separate;border-spacing:0;white-space:nowrap;width:100%;text-align:right;font-size:14px}
td,th{border-bottom:1px solid #e5eceb;padding:7px 8px}th{background:#f3f7f6;color:#3d5a55;font-size:13px;position:sticky;top:0;z-index:1}
td:first-child,th:first-child{text-align:left}tbody tr.active{background:#dff3ec;box-shadow:inset 3px 0 #107461}
#body tr,#values tr{cursor:pointer}tr button{padding:1px 0;border:0;background:none;text-align:left;color:#00695a;font-weight:600;white-space:normal}
#body tr button{white-space:nowrap}.trackbar{min-width:110px;width:29%}.line{height:18px;background:linear-gradient(#d6e3df,#d6e3df) center/100% 1px no-repeat;position:relative}
.line i,.line b{position:absolute;top:8px;height:3px;background:#4d9b90;border-radius:5px}.line b{top:5px;width:9px;height:9px;border-radius:50%;background:#075b52;transform:translateX(-50%)}
.tinted{background:#edf7f4;border-left:3px solid #148573;padding:9px 12px;border-radius:4px;margin-top:8px}
#readout{font-size:20px;font-weight:600;overflow-wrap:anywhere}#legend{margin:6px 0 0}
#condition{margin:6px 0 0;color:#526662;font-size:13px}#condition.warn{color:#8b4c16;padding:5px 9px;background:#fff3de;border-left:3px solid #be771f}
#availability{display:flex;align-items:center;flex-wrap:wrap;gap:4px 11px;margin:8px 0 4px;font-size:13px;color:#45635d}
#eligible{font-size:13px;padding:3px 9px;color:#066855;border-color:#a4c7bd;border-radius:16px}#eligible[aria-pressed=true]{background:#076457;color:white}
#source{overflow-wrap:anywhere}details p{margin-top:8px}#status{margin-top:10px}.pager button{font-size:13px;padding:5px 10px}
#values td{font-size:13px;padding:6px}#values td:first-child{min-width:140px;white-space:normal}#values button{font-weight:400}
[hidden]{display:none!important}@media(max-width:1100px){.layout{grid-template-columns:1fr}aside{position:static}main{padding:12px}.scroll{max-height:48vh}}
@media(max-width:660px){body{font-size:14px}h1{font-size:21px}article,aside,section{padding:10px}nav{gap:9px}.filters label{flex:1 0 140px}.filters label>*{width:100%!important;max-width:100%}td,th{padding:6px 5px}.trackbar{display:none}main{padding:7px}.layout{margin:8px 0;gap:8px}}
</style></head>
<body><main>
<header><div><small>GUV STUDIO　 /　 <span data-en="Confirmed results">正式统计</span></small><h1 data-en="Per-GUV statistics over time">单球跨帧统计</h1></div>
<nav><a href="index.html" data-en="Results">统计首页</a><a id="group" href="入选组趋势.html" data-en="Group by frame">入选组逐帧趋势</a><button id="lang">English</button></nav></header>
<section><div class="filters">
<label><span data-en="Field">视野</span><select id="field"></select></label>
<label><span data-en="Channel for intensities">强度通道</span><select id="channel"></select></label>
<label><span data-en="Compare">比较指标</span><select id="metric"></select></label>
<label><span data-en="Find GUV ID">查找编号</span><input id="search" type="search" placeholder="G07"></label>
<label><span data-en="Min. valid frames">最少有效帧</span><input type="number" id="min" min="0" step="1" value="0"></label>
<label><span data-en="Order">排序</span><select id="order"><option value="n" data-en="Most valid frames">有效帧数从多到少</option><option value="id" data-en="GUV ID">按编号</option><option value="avg" data-en="Highest mean">均值从高到低</option><option value="sd" data-en="Largest SD">SD 从大到小</option></select></label>
</div>
<div id="status" class="row"><span id="source" class="muted"></span><button id="reset" data-en="Reset display">重置显示</button></div>
<p id="condition" hidden><span id="condition-text"></span> <a id="check" href="采集与读数检查.csv" data-en="Acquisition checks CSV">采集与读数检查 CSV</a></p>
</section>
<div class="layout"><article>
<div class="row"><h2 id="title"></h2><nav><button id="csv" data-en="Export this metric">导出当前指标</button><button class="primary" id="brief" data-en="Short CSV">导出单球简表</button></nav></div>
<div id="availability"><span id="valid"></span><span id="single"></span><span id="missing"></span><button id="eligible" aria-controls="list" type="button"></button></div>
<p id="legend" class="muted"></p><small id="short-spec"></small>
<div class="scroll" id="list"><table><thead><tr><th data-en="ID">球号</th><th data-en="First–last">首末帧</th><th data-en="Valid n">有效帧</th><th data-en="Mean">均值</th><th>SD</th><th class="trackbar" data-en="Mean ± SD">均值 ± SD</th></tr></thead><tbody id="body"></tbody></table></div>
<p id="empty"></p>
<div class="pager"><small id="page"></small><nav><button id="prev" data-en="Previous">上一页</button><button id="next" data-en="Next">下一页</button></nav></div>
</article>
<aside id="detail"><div class="row"><h2 id="name"></h2><a id="review" data-en="Open track ↗">查看原图和曲线 ↗</a></div>
<div class="tinted"><div id="readout"></div><small id="subtitle"></small></div>
<div class="scroll"><table><thead><tr><th data-en="Metric · unit">指标 · 单位</th><th data-en="Valid n">有效帧</th><th data-en="Mean">均值</th><th>SD</th></tr></thead><tbody id="values"></tbody></table></div>
<button id="one" data-en="Export this GUV, all channels">导出本球全部通道 CSV</button></aside>
</div>
<section>
<h2 data-en="All selected tracks">全部入选轨迹</h2>
<p class="muted" id="scope"></p>
<nav class="navlinks"><a id="sizes" data-en="Size and track CSV">尺寸与轨迹 CSV</a><a id="lights" data-en="Channel statistics CSV">通道统计 CSV</a><a id="shapes" href="入选按编号形状.csv" data-en="Shape statistics CSV">形状统计 CSV</a><a id="detail-link" href="入选逐球观测.csv" data-en="Individual observations CSV">逐帧观测 CSV</a></nav>
<details><summary data-en="How to interpret mean, SD and n">均值、SD 和有效帧怎样读</summary>
<p data-en="For each field and GUV ID, only selected frames with resolved identity contribute. Each valid frame has equal weight, independent of duration and pixel count. Gaps are never filled. Separate IDs are not merged.">在同一视野和编号内，仅统计入选且身份明确的观测。每个有效帧权重相同，采样间隔和像素数不改变权重。缺测不补零，不合并不同编号。</p>
<p data-en="The dot marks the mean and the line spans one sample SD on either side. SD uses n−1 and is blank for n below two. With no valid frames, both values are blank. Gaps in the frame range are possible.">点表示均值，线段表示均值上下各一个样本标准差。SD 的分母为 n−1，少于两帧时留空。没有有效帧时均值也留空。帧段标出首末入选帧，中间可能有缺测。</p>
<p data-en="Signal statistics use each frame’s valid pixel mean within its region. Channels, regions, raw and background-corrected readings each have their own n. The membrane minus interior difference requires a valid pair in the same frame.">信号先计算单帧区域内的像素平均值，再跨帧统计。各通道、取样区、原始值和扣背景值分别计数。膜区减内部仅使用同帧、同通道两区都有效的配对值。</p>
<p data-en="Size uses the selected measurement boundary. Shape uses the independent closed outline. A time series can change systematically, so SD alone cannot quantify noise or independent replication. See the track for its time course.">尺寸按选定的面积边界计算，形状使用独立闭合轮廓。持续变大、变小或荧光衰减也会增大 SD。不能把 SD 直接当作测量噪声，也不能把有效帧数当作独立实验次数。</p>
</details></section>
</main>
<script>
"use strict";
const spec=__TRACK_PAYLOAD__;
const $=id=>document.getElementById(id),query=new URLSearchParams(location.search);
let en=false;
try{en=JSON.parse(localStorage.getItem('guv-studio.ui-language.v1'))?.lang==='en'}catch{}
const tr=(zh,us)=>en?us:zh;
const info={zh:[...spec.sizes,...spec.light],en:[
  ...['Equivalent diameter','Cross-sectional area','Closed contour area','Perimeter','Box length','Box width','Aspect ratio','Circularity','Solidity'].slice(0,spec.sizes.length),
  ...['Core · raw','Core · corrected','Whole · raw','Whole · corrected','Membrane · raw','Membrane · corrected','Interior · raw','Interior · corrected','Membrane − interior'].slice(0,spec.light.length)
]};
let field=fields.find(f=>f.key===query.get('field'))||fields[0],ch=0,index=0,page=0,focus=query.get('guv'),filtered=[],span;
const limit=60,S=spec.sizes.length;
const unit=i=>i<2?[field.unit,field.unit+'²'][i]:i>=S?field.signalUnit:i===2?field.unit+'²':i<=5?field.unit:'';
const isBF=()=>field.channels[ch]?.[2];
function metric(i){
 const v=info[en?'en':'zh'][i];
 return i<S?v:isBF()?v.replaceAll('荧光','灰度')+tr('',' · BF'):v
}
function reading(t,i=index,c=ch){return i<S?t[4][i]:t[5][c]?.[i-S]||[0,null,null]}
const show=(v,digits=5)=>v==null?'—':Number(v.toPrecision(digits)).toString();
const short=t=>t[0].split('_').at(-1);
const shortMetric=()=>index>=S?index:S;
const add=(tag,parent,text)=>{let el=document.createElement(tag);el.textContent=text;parent.appendChild(el);return el};
const option=(parent,key,caption)=>{const el=add('option',$(parent),caption);el.value=key;return el};
const scope=()=>spec.legacy?tr('清晰且身份明确','clear, resolved IDs'):tr('入选且身份明确','selected, resolved IDs');
function translate(){
 document.documentElement.lang=en?'en':'zh-CN';
 for(const el of document.querySelectorAll('[data-en]')){el.dataset.zh??=el.textContent;el.textContent=en?el.dataset.en:el.dataset.zh}
 $('lang').textContent=tr('English','简体中文');document.title=tr('单球跨帧统计','Per-GUV statistics')+' · GUV Studio'
}
function listFields(){
 $('field').replaceChildren();
 for(const f of fields)option('field',f.key,f.key+' · '+[f.source,f.name].filter(Boolean).join(' / '));
 $('field').value=field.key;
 $('channel').replaceChildren();
 for(const c of field.channels)option('channel',c[0],'C'+c[0]+' · '+c[1]+(c[2]?tr('（明场）',' (BF)'):''));
 $('channel').disabled=!field.channels.length;
 if(field.channels.length)$('channel').value=field.channels[ch][0];
 $('metric').replaceChildren();
 for(let i=0;i<S+(field.channels.length?spec.light.length:0);i++)option('metric',i,metric(i));
 if(index>=S&&!field.channels.length)index=0;
 $('metric').value=index;
}
function setChannel(n){
 let a=field.channels.findIndex(c=>c[0]===n),b=field.channels.findIndex(c=>c[0]===field.primary+1);
 ch=a>=0?a:Math.max(0,b)
}
function sortView(keep=false){
 const txt=$('search').value.trim().toLowerCase(),threshold=Math.max(0,Math.ceil(Number($('min').value)||0));
 const bins=[0,0,0];
 filtered=field.rows.filter(t=>{
  const n=reading(t)[0];bins[Math.min(2,n)]++;
  return t[0].toLowerCase().includes(txt)&&n>=threshold
 });
 $('valid').textContent=tr('本视野可算 SD ','SD available in field · ')+bins[2];
 $('single').textContent=tr('仅一帧 ','One valid frame · ')+bins[1];
 $('missing').textContent=tr('无有效值 ','No valid readings · ')+bins[0];
 $('eligible').textContent=threshold>=2?tr('不限有效帧','Clear frame minimum'):tr('只看可算 SD','Show IDs with SD');
 $('eligible').disabled=threshold<2&&!bins[2];$('eligible').setAttribute('aria-pressed',String(threshold>=2));
 const col={n:0,avg:1,sd:2}[$('order').value],collator=new Intl.Collator('en',{numeric:true});
 filtered.sort((a,b)=>{
  if(col!=null){
   const d=(reading(b)[col]??-Infinity)-(reading(a)[col]??-Infinity);if(d)return d;
  }
  return collator.compare(a[0],b[0]);
 });
 let lo=Infinity,hi=-Infinity;
 for(const t of filtered){
  const [n,m,s]=reading(t);if(!n)continue;
  lo=Math.min(lo,m-(s??0));hi=Math.max(hi,m+(s??0))
 }
 span=[lo,hi];
 const pos=keep?filtered.findIndex(t=>t[0]===focus):-1;page=pos>=0?Math.floor(pos/limit):0;
 focus=filtered[pos>=0?pos:0]?.[0];render()
}
function plot(cell,values){
 const [n,m,s]=values;cell.className='trackbar';if(!n)return;
 const [lo,hi]=span,left=v=>lo===hi?50:4+(v-lo)/(hi-lo)*92,bar=add('div',cell,'');bar.className='line';
 if(s!==null){let line=add('i',bar,'');line.style.left=left(m-s)+'%';line.style.width=(left(m+s)-left(m-s))+'%'}
 add('b',bar,'').style.left=left(m)+'%';bar.title=show(m,10)+(s===null?'':' ± '+show(s,10))
}
function numeric(r,v){
 let td=r.insertCell();td.textContent=show(v);td.title=v==null?'':String(v);
}
function condition(){
 const a=field.acquisition[ch],box=$('condition');
 box.hidden=!a||field.frames<2;
 if(box.hidden)return;
 const names={exposure_ms:'exposure',gain:'gain',digital_gain:'digital gain',laser_power:'laser power',light_intensity:'light intensity',binning:'binning',averaging:'averaging',voltage:'voltage',dwell_us:'pixel dwell time'};
 const changed=a.changes.map(k=>en?names[k]:spec.conditions[k]).join(tr('、',', '));
 const missing=a.exposures<field.frames;
 box.classList.toggle('warn',Boolean(changed));
 const msg=[];
 if(changed)msg.push(tr('本视野此通道的'+changed+'有变化，可能影响强度均值和 SD。','Recorded settings vary in this field and channel ('+changed+'). Intensity means and SD may be affected.'));
 if(missing)msg.push(a.exposures?tr('部分帧缺少曝光时间。','Exposure time is missing in some frames.'):tr('没有逐帧曝光记录。','Exposure times are unavailable.'));
 msg.push(tr('强度按保存的读数汇总，未按曝光时间归一化。','Intensities use the recorded readings without exposure normalization.'));
 $('condition-text').textContent=msg.join(tr('',' '))
}
function render(){
 condition();
 const size=filtered.length,j=page*limit;
 $('title').textContent=metric(index)+(unit(index)?' · '+unit(index):'');
 $('source').textContent=tr('当前显示 ','Showing ')+size+' / '+field.rows.length+tr(' 个编号 · 时段 ',' IDs · ')+field.frames+tr(' 帧 · 另有 ',' frames · ')+field.uncertain+tr(' 条身份待定观测未计入',' unresolved observations excluded');
 const range=Number.isFinite(span[0])&&span[0]!==span[1]?tr(' · 横轴范围 ',' · Shared scale ')+show(span[0])+' – '+show(span[1])+' '+unit(index):'';
 $('legend').textContent=tr('点为均值，横线为 ±1 SD。点击球号查看详情。','Dot = mean, line = ±1 SD. Choose an ID for details.')+range;
 const signal=field.channels[ch]?tr('、',' and ')+field.channels[ch][1]+' '+metric(shortMetric()):'';
 $('short-spec').textContent=tr('简表每球一行，含直径、截面积','Short CSV · One row per ID with diameter, area')+signal+tr('。','.');
 $('brief').disabled=!size;
 $('scope').textContent=scope()+tr('，按视野和编号分别汇总。下方文件包含全部视野，不受本页显示条件影响。',' · Summarized by field and ID. The files below include all fields regardless of display filters.');
 $('page').textContent=tr('显示 ','Showing ')+(size?j+1:0)+'–'+Math.min(j+limit,size)+' / '+size+tr(' 个编号',' IDs');
 $('prev').disabled=!page;$('next').disabled=j+limit>=size;$('csv').disabled=!size;
 $('empty').textContent=size?'':field.rows.length?tr('没有符合显示条件的编号。','No matching IDs.'):tr('本视野没有符合条件且身份明确的观测。','No selected observations with resolved identity in this field.');
 $('body').replaceChildren();
 for(const t of filtered.slice(j,j+limit)){
  const r=$('body').insertRow(),v=reading(t);r.dataset.key=t[0];const b=add('button',r.insertCell(),short(t));b.title=t[0];
  r.insertCell().textContent=t[1]===t[2]?t[1]:t[1]+'–'+t[2];r.insertCell().textContent=v[0];
  numeric(r,v[1]);numeric(r,v[2]);plot(r.insertCell(),v);
  r.onclick=()=>{focus=t[0];detail();if(innerWidth<1100)$('detail').scrollIntoView({block:'nearest'})};
 }
 $('list').scrollTop=0;detail();
 if(focus){let selected=$('body').querySelector('.active');if(selected&&selected.offsetTop>$('list').clientHeight)$('list').scrollTop=selected.offsetTop-85}
}
function detail(){
 const t=filtered.find(r=>r[0]===focus);$('detail').hidden=!t;
 for(const r of $('body').rows)r.classList.toggle('active',r.dataset.key===focus);
 if(!t)return;
 $('name').textContent=t[0];const [n,m,s]=reading(t);
 $('readout').textContent=show(m)+(s==null?'':' ± '+show(s))+(n?' '+unit(index):'');
 $('subtitle').textContent=metric(index)+' · '+tr('有效 ','Valid ')+n+tr(' 帧 · 身份明确 ',' · Resolved ')+t[3]+tr(' 帧',' frames')+(n===1?tr(' · SD 需至少两帧',' · SD needs ≥2 frames'):n===0?tr(' · 此指标缺测',' · No valid measurement'):'');
 const args={field:field.key,guv:t[0],frame:t[1]};
 if(field.channels[ch])args.channel=field.channels[ch][0];
 if(index>=S){const z=index-S;args.zone=['core','whole','mem','inner','both'][Math.floor(z/2)];args.reading=z%2?'net':'mean'}
 $('review').href='../单球原图与轨迹.html?'+new URLSearchParams(args);
 const key=args.zone==='both'?'delta':!args.zone||args.zone==='core'?(args.reading==='net'?'net':'raw'):args.zone+(args.reading==='net'?'Net':'Raw');
 $('group').href='入选组趋势.html?'+new URLSearchParams({...args,metric:key});
 $('values').replaceChildren();
 const order=[0,1,...Array.from({length:$('metric').options.length-S},(_,j)=>S+j),...Array.from({length:S-2},(_,j)=>j+2)];
 for(const i of order){
  const r=$('values').insertRow(),v=reading(t,i);
  add('button',r.insertCell(),metric(i)+(unit(i)?' · '+unit(i):''));
  r.insertCell().textContent=v[0];numeric(r,v[1]);numeric(r,v[2]);
  r.classList.toggle('active',i===index);r.onclick=()=>{index=i;$('metric').value=i;$('min').value='0';sortView(true)}
 }
}
function shortCsv(){
 const metrics=[0,1,...(field.channels[ch]?[shortMetric()]:[])];
 const headers=['视野编号','源文件','视野','GUV编号','首次入选原始帧','末次入选原始帧','入选身份明确帧数','长度单位','面积单位','通道编号','通道名','强度单位'];
 const c=field.channels[ch];
 for(const i of metrics){
  const label=c?.[2]?info.zh[i].replaceAll('荧光','灰度'):info.zh[i];
  for(const suffix of ['均值','样本标准差','有效帧数'])headers.push(label+suffix)
 }
 const rows=[headers];
 for(const t of filtered){
  const row=[field.key,field.source,field.name,...t.slice(0,4),field.unit,field.unit+'²',c?.[0],c?.[1],field.signalUnit];
  for(const i of metrics){const [n,mean,sd]=reading(t,i);row.push(mean,sd,n)}
  rows.push(row)
 }
 saveCsv(rows,field.key+(c?'_C'+c[0]:'')+'_单球简表.csv')
}
function csv(single){
 const cols=['视野编号','源文件','视野','GUV编号','首次入选原始帧','末次入选原始帧','入选身份明确帧数','通道编号','通道名','指标','单位','有效帧数','均值','样本标准差'];
 const rows=[cols];
 for(const t of filtered){
  if(single&&t[0]!==focus)continue;
  for(let i=single?0:index;i<(single?S+spec.light.length:index+1);i++){
   const channels=i<S?[-1]:single?field.channels.map((c,j)=>j):[ch];
   for(const c of channels){
    const id=field.channels[c],label=info.zh[i];
    rows.push([field.key,field.source,field.name,...t.slice(0,4),id?.[0],id?.[1],id?.[2]?label.replaceAll('荧光','灰度'):label,unit(i),...reading(t,i,c)])
   }
  }
 }
 saveCsv(rows,(single?focus:field.key+'_'+metric(index))+'_单球统计.csv')
}
function saveCsv(rows,name){
 const quote=v=>'"'+((typeof v==='string'&&/^\s*[=+@-]/.test(v))?"'":'')+String(v??'').replaceAll('"','""')+'"';
 const data=rows.map(r=>r.map(quote).join(',')+'\r\n');
 const url=URL.createObjectURL(new Blob(['\ufeff',...data],{type:'text/csv;charset=utf-8'}));
 const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),30000)
}
$('brief').onclick=shortCsv;$('one').onclick=()=>csv(true);$('csv').onclick=()=>csv(false);
$('field').onchange=()=>{field=fields.find(f=>f.key===$('field').value);setChannel(null);$('search').value='';listFields();sortView()};
$('channel').onchange=()=>{setChannel(+$('channel').value);listFields();sortView(true)};
$('metric').onchange=()=>{index=+$('metric').value;sortView(true)};
$('eligible').onclick=()=>{$('min').value=Math.ceil(Number($('min').value))>=2?0:2;sortView(true)};
$('min').oninput=$('search').oninput=$('order').onchange=()=>sortView();
$('reset').onclick=()=>{$('search').value='';$('min').value=0;$('order').value='n';index=0;setChannel(null);listFields();sortView()};
for(const [btn,step] of [['prev',-1],['next',1]])$(btn).onclick=()=>{page+=step;focus=filtered[page*limit][0];render()};
$('sizes').href=spec.sizeFile;$('lights').href=spec.lightFile;
$('check').hidden=$('review').hidden=$('group').hidden=spec.legacy;$('shapes').hidden=S===2;if(spec.legacy)$('detail-link').href='有效清晰单球观测.csv';
$('lang').onclick=()=>{en=!en;translate();listFields();sortView(true)};
translate();setChannel(Number(query.get('channel')));
const zone=['core','whole','mem','inner','both'].indexOf(query.get('zone'));
if(zone>=0&&spec.light.length>zone*2)index=S+zone*2+Number(zone!==4&&query.get('reading')==='net');
listFields();sortView(true);
</script></body></html>"""
