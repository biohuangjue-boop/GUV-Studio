"use strict";

// The translation layer owns captions only. It never rewrites study data, field values,
// filenames, selections or exports. Work on added nodes, not the whole study on every frame.
window.GUVLocale = (() => {
  const labels=Object.assign(Object.create(null),window.GUVWords,window.GUVReviewWords);
  const key="guv-studio.ui-language.v1";
  const seed=window.GUVLanguageDefault==="en"?"en":"zh";
  let locale=seed,wasEnglish=false;
  try {
    const saved=JSON.parse(localStorage.getItem(key));
    if(saved?.seed===seed && ["zh","en"].includes(saved.lang)) locale=saved.lang;
  } catch { /* Storage can be blocked on shared files. */ }
  const source=new WeakMap(), attributes=new WeakMap();
  const noText='[translate="no"],script,style,noscript,textarea,pre,code,[contenteditable],#selected,#study-name,#task-matches,'+
    '#review-rows td:not([colspan]):is(:first-child,:nth-child(3),:nth-child(5)),#member option:not([value=""]),#library-name,'+
    '#image-channel option[value^="c"],#studyName,.gex-line>span,.gex-line>small,#workspace table.compare td:not(:first-child),#trace-channel option,#channel option,#region-reference option,#window-channel option,#project-name';
  const ideogram=/[\u3400-\u9fff]/;
  // Translate whole structured messages, then their individual editable labels.
  // Captured names and values (file names, measured quantities, channel names) stay intact.
  const rules=[
    [/^按原图局部核查后续 (\d+) 帧，外观相似 (\d+) 帧。$/,"Checked $1 later image crops. Similar in $2 frames."],
    [/^本帧检出 (\d+)$/,"Detected $1"],
    [/^直径可测 (\d+)$/,"Diameter available $1"],
    [/^入选且直径可测 (\d+)$/,"Selected with diameter $1"],
    [/^补检 (\d+) 颗$/,"Recovered $1"],
    [/^本帧入选 (\d+) 颗$/,"Selected this frame $1"],
    [/^本帧未入选 (\d+) 颗（其中稳定性不足 (\d+) 颗）$/,"Unselected $1 (including $2 below stability requirement)"],
    [/^漂移追踪 · 额外接回 (\d+) 段$/,"Drift links · $1 additional"],
    [/^疑似分裂 · (\d+) 条候选$/,"Possible splits · $1"],
    [/^第 (\d+) 帧起连续两帧出现双峰间谷$/,"Dip between peaks in two successive frames starting at frame $1"],
    [/^面积比 ([\d.]+)$/,"Area ratio $1"],
    [/^质心偏差 ([\d.]+)%$/,"Centroid offset $1%"],
    [/^缺测 (\d+) 帧$/,"Missing frames $1"],
    [/^片段 (G\d+)$/,"Fragment $1"],
    [/^最终名单 (\d+)（对照第 (\d+) 帧）$/,"Final roster $1 (reference frame $2)"],
    [/^可用帧数占统计时段至少 (\d+)%$/,"At least $1% of frames must be usable"],
    [/^其中有尺寸实测的帧至少占 (\d+)%$/,"At least $1% of those frames need measured sizes"],
    [/^可用帧数占统计时段至少 (\d+)%[,，]其中有尺寸实测的帧至少占 (\d+)%$/,"At least $1% of frames must be usable and $2% of those need measured sizes"],
    [/^前 (\d+) 条$/,"Top $1"],
    [/^前 ([\d.]+)%$/,"Top $1%"],
    [/^综合分 ≥ (\d+) 分$/,"Score ≥ $1"],
    [/^(\d+) × ([\d.]+)% → (\d+) 条（向上取整）$/,"$1 × $2% → $3 tracks (rounded up)"],
    [/^低于最低分 (\d+) 条$/,"Below minimum $1"],
    [/^达标 (\d+) 条$/,"Qualified $1"],
    [/^可排名 (\d+) 条$/,"Eligible $1"],
    [/^自动入选 (\d+) 条$/,"Auto-selected $1"],
    [/^最终名单 (\d+) 条$/,"Final roster $1"],
    [/^可排名最高分 (\d+)$/,"Highest eligible score $1"],
    [/^自动入选最低分 (\d+)$/,"Lowest automatic score $1"],
    [/^(\d+)–(\d+) 分 · 自动入选 (\d+) \/ (\d+)$/,"$1–$2 points · Auto-selected $3 / $4"],
    [/^本视野共 (\d+) 条轨迹，已全部自动入选。$/,"All $1 tracks in this field were selected."],
    [/^本帧未入选 (\d+) 颗(.*)$/,([,n,rest],t)=>"Excluded in this frame "+n+t(rest)],
    [/^本帧计入 (\d+) \/ (\d+)$/,"In this frame $1 / $2"],
    [/^手动加入 (\d+) 条$/,"Added manually $1"],
    [/^手动移除 (\d+) 条，未递补$/,"Removed manually $1, no replacements"],
    [/^质量优选　(.+)$/,([,v],t)=>"Ranking　"+t(v)],
    [/^清晰单球筛除（(.+)）$/,([,why],t)=>"Failed clarity filter ("+why.split("、").map(t).join(", ")+")"],
    [/^(\d+) 帧$/,([,n])=>n+" frame"+(n==="1"?"":"s")],
    [/^第 (\d+) 帧$/,"Frame $1"],
    [/^第 (\d+) 名$/,"Rank $1"],
    [/^本视野第 (\d+) 名$/,"Field rank $1"],
    [/^第 (\d+) 帧入组 (\d+) 个编号$/,"Enrolled $2 IDs at frame $1"],
    [/^当前视野第 (\d+) 帧$/,"Frame $1 in this field"],
    [/^(CZI|TIFF?|原始|源帧) ?第? ?(\d+) 帧$/,([,unit,n],t)=>t(unit)+" frame "+n],
    [/^(\d+) \/ (\d+) 帧$/,"$1 / $2 frames"],
    [/^(\d+) \/ (\d+) 页$/,"Page $1 of $2"],
    [/^(\d+) 个编号$/,"$1 IDs"],
    [/^(\d+) 分$/,"$1 points"],
    [/^第 (\d+) 帧开始$/,"Start at frame $1"],
    [/^从第 (\d+) 帧起逐帧统计$/,"Per frame from frame $1"],
    [/^从第 (\d+) 帧起$/,"From frame $1"],
    [/^第 (\d+) 帧起重新建号$/,"Rebuild IDs from frame $1"],
    [/^第 (\d+) 帧入组$/,"Enroll at frame $1"],
    [/^未在对照第 (\d+) 帧通过入组条件$/,"Did not qualify at frame $1"],
    [/^本帧早于第 (\d+) 帧，不参与本组统计$/,"Before frame $1, outside this group"],
    [/^文件 (\d+) \/ (.+)$/,"File $1 / $2"],
    [/^检查提前(?:结束|消失的轨迹)（(\d+) 条）$/,"Check early endings ($1)"],
    [/^查看(?:缺口补测|补回的帧)（(\d+) 处）$/,"Recovered frames ($1)"],
    [/^待核对 (\d+) 条$/,"$1 to check"],
    [/^本视野全段入选 (\d+) 个编号$/,"$1 IDs selected across this field"],
    [/^窗口内入选 (\d+) 个编号$/,"$1 IDs selected in this window"],
    [/^(检出|入选|未入选|当帧清晰|稳定性不足|其中同号支持|弱边缘补检) (\d+|—) 颗$/,([,k,n],t)=>t(k)+" "+n],
    [/^(补检|稳定性不足) (\d+)$/,([,k,n],t)=>t(k)+" "+n],
    [/^(已选编号|已选|优选|固定队列) (\d+) \/ (?:目标 )?(\d+)(?:（对照第 (\d+) 帧）)?$/,([,,n,target,frame])=>"Roster "+n+" / "+target+(frame?" (reference frame "+frame+")":"")],
    [/^(追踪|边缘|尺寸实测|灵敏度) ([\d.]+%?)$/,([,k,v],t)=>t(k)+" "+v],
    [/^目标 (\d+)$/,"Target $1"],
    [/^可排名 (\d+)(?: 个)?$/,"Eligible $1"],
    [/^自动入选 (\d+)(?: 个)?$/,"Auto-selected $1"],
    [/^最终名单 (\d+)$/,"Final roster $1"],
    [/^本帧入选 (\d+) 个$/,"Selected in frame $1"],
    [/^可排名编号少于目标 (\d+) 个$/,"$1 short of target"],
    [/^共检出 (\d+) 个编号$/,"$1 distinct IDs detected"],
    [/^可用帧不足 (\d+) 帧$/,"Fewer than $1 usable frames"],
    [/^可用帧 (\d+) \/ (\d+)$/,"Usable frames $1 / $2"],
    [/^可用帧占比 ≥ (\d+)%$/,"Usable frames ≥ $1%"],
    [/^其中尺寸实测 ≥ (\d+)%$/,"Valid sizes ≥ $1%"],
    [/^边缘覆盖有记录 (\d+) 帧$/,"Edge coverage recorded in $1 frames"],
    [/^缺口有记录 (\d+) 帧$/,"Gap recorded in $1 frames"],
    [/^无自动名次$/,"Unranked"],
    [/^综合分 ＝ (\d+|追踪分) × ([\d.]+)% ＋ (\d+|边界分) × ([\d.]+)%$/,([,a,b,c,d],t)=> "Score = "+t(a)+" × "+b+"% + "+t(c)+" × "+d+"%"],
    [/^(追踪基分|边界分) +(\d+) \/ 1000$/,([,k,n],t)=>t(k)+" "+n+" / 1000"],
    [/^跨过 (\d+) 个单帧缺口$/,"Single-frame gaps bridged $1"],
    [/^位置跳变 (\d+) 次$/,"Jumps $1"],
    [/^折返 (\d+) 次。追踪分 = (.+)。$/,"Reversals $1. Tracking score = $2."],
    [/^统计时段 (\d+) 帧$/,"Window $1 frames"],
    [/^至少需要 (\d+) 帧可用$/,"Usable frames required $1"],
    [/^(\S+_G\d+) 综合分 (\d+)，查看计算依据$/,"$1 score $2, show calculation"],
    [/^(加入|恢复|移除) (G\d+)$/,([,action,id],t)=>t(action)+" "+id],
    [/^(移除|恢复)当前视野中 (\S+) 的入选帧$/,([,a,id],t)=>t(a)+" selected frames for "+id+" in this field"],
    [/^([^·]+) (\d+) 个$/,([,why,n],t)=>t(why)+" "+n],
    [/^(定位|找球|描边|面积|追踪|灵敏度|追踪匹配|绿色|洋红) (?!.*(?:个实测帧|的原始帧)$)([^·　]+)$/,([,label,v],t)=>t(label)+" "+(label==="定位"&&v!=="灰度"?v:t(v))],
    [/^实测等效直径 (.+) (µm|px)$/,"Equivalent diameter $1 $2"],
    [/^圆度 ([\d.]+)$/,"Circularity $1"],
    [/^长宽比 ([\d.]+)　单球形状 ↗$/,"Aspect ratio $1　Shape details ↗"],
    [/^时段 (\d+) 帧$/,"Window $1 frames"],
    [/^(有效读数|有效配对) (\d+) \/ (\d+) 次观测$/,([,k,n,d],t)=>t(k)+" "+n+" / "+d+" observations"],
    [/^(曝光时间|曝光|像素驻留|帧间隔|像素大小|空间标定|像素尺寸|激光功率|检测器增益|增益) ([^·]+)$/,([,k,v],t)=>t(k)+" "+t(v)],
    [/^(内|外|间隔) ([\d.]+)( px| µm)?$/,([,k,n,u])=>({内:"In",外:"Out",间隔:"Gap"}[k])+" "+n+(u||"")],
    [/^单球参考 (G\d+)$/,"Single GUV $1"],
    [/^取圆形中心区域，圆心跟随球移动。半径(?:（(.+)）)?由(首次观测帧|参考帧)确定，之后固定。$/,([,r,ref],t)=>"The sampling circle follows the center. Its radius"+(r?" ("+r+")":"")+" is set at the "+t(ref)+" and stays fixed."],
    [/^沿实测边界向内取 ([\d.]+) px、向外取 ([\d.]+) px，两侧合成一条膜带。$/,"Sample one membrane band extending $1 px inward and $2 px outward from the contour."],
    [/^从边界向内跳过 ([\d.]+) px 膜带和 ([\d.]+) px 间隔，只取距边界超过 ([\d.]+) px 的内部像素。$/,"Skip $1 px of membrane and a gap of $2 px. Measure only pixels more than $3 px inside the contour."],
    [/^本球间隔由 ([\d.]+) px 缩短到 ([\d.]+) px，可能混入膜信号。$/,"Gap reduced from $1 to $2 px for this GUV. Membrane signal may leak into the interior."],
    [/^本帧取样 (\d+) 像素$/,"Pixels sampled in this frame $1"],
    [/^本帧原始均值 (.*)$/,([,n],t)=>"Raw mean in this frame "+t(n)],
    [/^选择(明场灰度|荧光)取样区$/,([,k],t)=>"Sampling region for "+t(k)],
    [/^本视野标定为 ([\d.]+) µm\/px，直径以 µm 表示，面积以 µm² 表示。$/,"Calibration $1 µm/px. Diameter in µm and area in µm²."],
    [/^清空此项目已记住的 (\d+) 个视野方案？$/,"Clear saved choices for $1 fields?"],
    [/^正在准备 (\d+) 个视野的轨迹与读数。$/,"Preparing tracks and measurements for $1 fields."],
    [/^当前视野第 (\d+) 帧。统计模式对所有视野生效，其他视野沿用各自帧号，未设时使用第一帧。$/,"Frame $1 in this field. The mode applies across the project. Each other field uses its own saved reference or the first frame."],
    [/^原图支持位置覆盖门槛 ([\d.]+%)（最佳可信覆盖的 ([\d.]+%)）。综合分初选覆盖 ([\d.]+%)，最终覆盖 ([\d.]+%)。在合格方案中选取原图和时序综合分较高的配置。$/,"Detection coverage threshold $1 ($2 of the best reliable coverage). Coverage went from $3 to $4 after checking image and temporal evidence. This threshold compares detection methods, not track scores."],
    [/^([^·　]+?)( × [\d.]+)?　([\d.]+) 分$/,([,label,x,n],t)=>t(label)+(x||"")+"　"+n+" points"],
    [/^接回力度 (\d+)$/,"Linking $1"],
    [/^不限 (µm|px)$/,"No limits ($1)"],
    [/^备用内宽、外宽、间隔 (.+) px$/,"Fallback inward, outward and gap $1 px"],
    [/^最多空 (\d+) 帧，位移 ≤ ([\d.]+) 倍半径，直径变化 ≤ ([\d.]+)%，相似度 ≥ ([\d.]+)%$/,"Up to $1 missing frames, shift ≤ $2 radii, diameter change ≤ $3%, similarity ≥ $4%"],
    [/^最长可空 (\d+) 帧。请核对接回记录，留意邻球串号。$/,"Gaps up to $1 frames. Check for links to neighboring GUVs."],
    [/^对近圆目标，启用局部补找时最多检查 (\d+) 帧的原图边缘。$/,"For round objects, local recovery checks edges in up to $1 original frames."],
    [/^最后实测第 (\d+) 帧$/,"Last measurement at frame $1"],
    [/^对照第 (\d+) 和 (\d+) 帧$/,"Compare frames $1 and $2"],
    [/^(.+)。缺少可比较的图像证据，请对照原图。$/,([,v],t)=>t(v)+". Check the original images as the evidence is insufficient."],
    [/^本帧实测 (\d+) 颗（含原图局部补找 (\d+) 颗）$/,"$1 observations here ($2 recovered locally)"],
    [/^本帧实测 (\d+) 颗$/,"$1 observations here"],
    [/^(首次观测|重现|身份待定|当前通道核心有效|缺测后同号重现|编号待定) (\d+)$/,([,k,n],t)=>t(k)+" "+n],
    [/^按正式统计的实测等效直径筛选。固定编号只看入组帧，逐帧模式逐帧判断。设定范围时，缺测不通过。填 0 不限(上限|下限)，画面缩放不影响数值。$/,([,k],t)=>"Use the same equivalent diameter as final results. Check each frame, or only the enrollment frame for a fixed group. Missing sizes fail a bounded range. Zero removes the "+t(k)+". Zoom has no effect."],
    [/^各原始帧的单球(荧光|明场灰度)，点击数据点跳帧$/,([,k],t)=>t(k)+" by frame. Select a point to view that frame."],
    [/^第 (\d+) 帧，(.+)$/,([,n,v],t)=>"Frame "+n+", "+t(v)],
    [/^第 (\d+)–(\d+) 帧$/,"Frames $1–$2"],
    [/^原号第 (\d+) 帧$/,"Original ID at frame $1"],
    [/^(\d+) 段接回$/,"$1 linked segments"],
    [/^本视野共 (\d+) 对候选编号。按当前设置接回 (\d+) 对，未接回 (\d+) 对。点击编号可定位该段的原始帧。$/,"$1 possible ID pairs in this field. $2 linked and $3 unlinked. Select an ID to inspect the original frame."],
    [/^(\d+) 个$/,"$1 total"],
    [/^定位 (\d+) 个实测帧$/,"Locate $1 measured frames"],
    [/^(\d+) 个实测帧$/,"$1 measured frames"],
    [/^定位 (\S+) 的原始帧$/,"Locate the source frame for $1"],
    [/^通道 (\d+)$/,"Channel $1"],
    [/^(.+)。已用校准帧 ([、\d]+)。$/,([,k,n],t)=>t(k)+". Calibration frames "+n.replaceAll("、",", ")+"."],
    [/^查看各视野$/,"Fields"],
    [/^多球 (\d+) \/ 单球 (\d+) \/ 备用 (\d+)$/,"Multi $1 / Single $2 / Fallback $3"],
    [/^多球 (\d+)\/(\d+)$/,"Agreed $1/$2"],
    [/^单球 (G\d+)$/,"Single $1"],
    [/^代表剖面 (\S+)$/,"Sample profile $1"],
    [/^核对参考球 (\S+)$/,"Inspect reference $1"],
    [/^(-[\d.]+) 外$/,"$1 out"],
    [/^内 \+([\d.]+)$/,"In +$1"],
    [/^橙色膜区 ([\d.+-]+) 至 ([\d.+-]+) px$/,"Orange band $1 to $2 px"],
    [/^青色内部 > ([\d.]+) px$/,"Teal interior > $1 px"],
    [/^峰位 ([\d.-]+) px$/,"Peak $1 px"],
    [/^外侧基线 (.+)$/,"Outer baseline $1"],
    [/^内侧基线 (.+)$/,"Inner baseline $1"],
    [/^扇区支持 (\d+\/\d+)$/,"Sector support $1"],
    [/^内部距边界 > ([\d.]+) px$/,"Interior > $1 px from edge"],
    [/^(\d+) 个?像素$/,"$1 pixels"],
    [/^间隔 ([\d.]+) px。应用时优先恢复已保存读数。$/,"Gap $1 px. Use saved readings when available."],
    [/^(.+?) 内宽 \/ 外宽 \/ 基础间隔。点击查看此视野。$/,([,s],t)=>t(s)+" Widths are inward / outward / base gap. Select to view the field."],
    [/^([^·　]+?)（(µm²?|px²?)）$/,([,k,u],t)=>t(k)+" ("+u+")"],
    [/^(向内|向外|与内部间隔) \((µm|px)\)$/,([,k,u],t)=>t(k)+" ("+u+")"],
    [/^获选前 (\d+)$/,"Top $1"],
    [/^优选数　(.+)$/,([,v],t)=>"Top N　"+t(v)],
    [/^首个视野时间跨度 (.+) min$/,"Time span in the first field $1 min"],
    [/^＋ 添加 *(脂质|染料|DNA|渗透条件)$/,([,k],t)=>"+ Add "+t(k)],
    [/^加入在统计范围内的其余 (\d+) 个实测帧。可超过自动筛选条件和数量上限，保留手动排除的帧，缺测不补值。$/,"Add $1 available frames within the analysis range. Overrides the filters and quota. Manual frame exclusions and missing values are preserved."],
    [/^补入其余 (\d+) 帧$/,"Include $1 more frames"],
    [/^这组宽度来自一个视野，应用后全部 (\d+) 个视野和所有通道都将使用相同的原图像素距离。其中 (\d+) 个视野的边界方法或标定不同，可能漏掉亮环。继续？$/,"Apply these pixel widths to all $1 fields and channels? $2 fields have different boundaries or calibration and could miss the fluorescent ring."],
    [/^这组宽度来自一个视野，应用后全部 (\d+) 个视野和所有通道都将使用相同的原图像素距离。请确认各视野的标定和成像条件可比。继续？$/,"Use these widths for all $1 fields and channels? Check that calibration and acquisition conditions are comparable."],
    [/^(\S+) \*$/,([,k],t)=>t(k)+" *"],
    [/^(\d+) 条候选$/,"$1 candidates"],
    [/^全段新增 (\d+) 条实测$/,"$1 new observations"],
    [/^查看外缘复测（(\d+) 处）$/,"Inspect rim remeasurements ($1)"],
    [/^同号缺口最多检查 (\d+) 帧。$/,"Same-ID search up to $1 missing frames."],
    [/^下一处换号提示（(\d+)\/(\d+)）$/,"Next ID alert ($1/$2)"],
    [/^核对可疑轮廓（(\d+) 处）$/,"Inspect uncertain outlines ($1)"],
    [/^查看补回的帧（(\d+) 处）$/,"Review recovered observations ($1)"],
    [/^其中环边双端补测 (\d+) 条实测$/,"including $1 remeasured using both ends of a gap"],
    [/^(\d+) 个球帧$/,"$1 observations"],
    [/^每视野最多 (\d+) 颗。 (.+)$/,([,n,k],t)=>"Up to "+n+" per field. "+t(k)],
    [/^相邻帧稳定 (\d+)$/,"Stable between frames $1"],
    [/^(.+?) · 全段运行将沿用当前设置$/,([,k])=>k+" · The full run will use these settings"],
    [/^第 (\d+) 帧未计入原因$/,"Why excluded in frame $1"],
    [/^([\d,]+) 行 · (\d+) 列 · 显示前 (\d+) 行$/,"$1 rows · $2 columns · first $3 rows"],
    [/^已跳过没有此通道的 (\d+) 个视野$/,"Skipped $1 fields without the channel"],
    [/^按原始帧 (起点|\d+) 至 (末帧|\d+) 截取已入选记录。$/,([,a,b],t)=>"Selected observations from "+t(a)+" to "+t(b)+"."],
    [/^对(本帧读数有效的入选球|该编号的有效入选帧)等权取平均。$/,([,k],t)=>"Equal-weight mean across "+t(k)+"."],
    [/^(本帧读数有效的入选球|该编号的有效入选帧)的数量。$/,([,k],t)=>"Number of "+t(k)+"."],
    [/^按(本帧读数有效的入选球|该编号的有效入选帧)计算样本标准差（分母 n − 1）。$/,([,k],t)=>"Sample SD (n − 1) across "+t(k)+"."],
    [/^(.{1,30})(均值|有效数|样本标准差)( \([^()]+\))?$/,([,k,kind,u],t)=>t(k)+" · "+t(kind)+(u||"")],
    [/^(.{1,36}) \((µm²?|px²?|ADU|a\.u\.|ms|min)\)$/,([,k,u],t)=>t(k)+" ("+u+")"],
    [/^(固定核心|全轮廓内|膜区|内部)平均(荧光|灰度|信号强度)（(扣背景|原始)）$/,([,k,metric,r],t)=>t(k)+" · "+t("平均"+metric)+" "+t("（"+r+"）")],
    [/^(固定核心|全轮廓内|膜区|内部)像素数$/,([,k],t)=>t(k)+" pixels"],
    [/^(.+)。只使用实测轮廓。$/,([,k],t)=>t(k+"。")+" Measured outlines only."],
    [/^清晰单球（(.+?)）(与同号支持实测)?$/,([,level,m],t)=>"Clear single GUVs ("+t(level)+")"+(m?" and supported measurements":"")],
    [/^设置标识 ([a-f0-9]+)。$/,"Settings ID $1."],
    [/^稳定性筛选为(.+?)。$/,([,a],t)=>"Continuity filter · "+t(a)+"."],
    [/^追踪、边缘和尺寸实测的权重为 (\d+) ∶ (\d+) ∶ (\d+)。$/,"Tracking, edges and measured size are weighted $1 : $2 : $3."],
    [/^膜区沿实测轮廓向内 ([\d.]+)、向外 ([\d.]+) 个原图像素。$/,"The measured membrane extends $1 original pixels inward and $2 outward."],
    [/^向内再留 ([\d.]+) 像素间隔，内部距轮廓超过 ([\d.]+) 像素。$/,"A gap of $1 px puts the interior more than $2 px inside the outline."],
    [/^优选 (\d+)\/(\d+) 个固定编号（合格 (\d+) 个）$/,"Selected $1 of $2 requested IDs ($3 eligible)"],
    [/^对照第 (\d+) 帧$/,"Reference frame $1"],
    [/^第 (\d+) 帧固定编号，向后统计$/,"Fixed IDs from frame $1"],
    [/^从第 (\d+) 帧向后$/,"From frame $1"],
    [/^视野 (\d+)$/,"Field $1"],
    [/^([≥\d.]+(?:–[\d.]+)?|不限) (µm|px)$/,([,n,u],t)=>t(n)+" "+u],
    [/^手动(移除|加入) (\d+) 个编号$/,([,a,n])=>(a==="加入"?"Manually included ":"Manually removed ")+n+" IDs"],
    [/^当前视野第 (\d+) 帧。$/,"Frame $1 in this field."],
    [/^只要清晰单球（(.+)）$/,([,k],t)=>"Clear singles ("+t(k)+")"],
    [/^对照帧 (\S+) 第(\d+)帧$/,"Reference $1 frame $2"],
    [/^内宽、外宽、间隔 ([\d.]+) \/ ([\d.]+) \/ ([\d.]+) px$/,"Inner, outer and gap $1 / $2 / $3 px"],
    [/^分析对象 ([^·]+)，检测偏好 ([^·]+)$/,([,a,b],t)=>t(a)+" · Priority "+t(b)],
    [/^每视野固定最多 (\d+) 颗可靠轨迹$/,"Up to $1 tracks per field"],
    [/^第 (\d+) 帧按大小及形态固定编号。$/,"IDs locked by size and shape at frame $1."],
    [/^帧 (\d+)$/,"Frame $1"],
    [/^实际取样 内 ([\d.]+)$/,"Sampling · Inner $1"],
    [/^间隔 ([\d.]+) px。?$/,"Gap $1 px"],
    [/^膜区总宽 ([\d.]+) px，内部距轮廓超过 ([\d.]+) px。$/,"Membrane $1 px. Interior starts more than $2 px inside."],
    [/^([\d.−-]+) 像素值$/,"$1 pixel units"],
    [/^(\d+) 颗$/,"$1 GUVs"],
    [/^有效 (\d+) \/ (\d+) 颗$/,"Valid $1 / $2"],
    [/^样本标准差 ([\d.−-]+|—)(.*)$/,([,x,u],t)=>"Sample SD "+x+t(u)],
    [/^(.{1,34})，点击跳帧$/,([,k],t)=>t(k)+", click to jump to frame"],
    [/^(µm|px)，最大 0 不限$/,"$1, max 0 = no limit"],
    [/^已入选中追踪身份待定 (\d+)$/,"Unresolved IDs in selection $1"],
    [/^入选 (\d+) \/ 定位 (\d+)$/,"Selected $1 / detected $2"],
    [/^位置对应 (\d+) 对$/,"Matched $1 pairs"],
    [/^(仅左|仅右|配对编号变化|大小入围|形态排除|有效观测) (\d+)。?$/,([,k,n],t)=>t(k)+" "+n],
    [/^待定（左 \/ 右）(\d+) \/ (\d+)$/,"Uncertain (left / right) $1 / $2"],
    [/^(左侧|右侧)(最小|最大)等效直径滑杆$/,([,a,b],t)=>t(a)+" "+(b==="最小"?"minimum":"maximum")+" diameter slider"],
    [/^(左侧|右侧)方案的原图和定位轮廓$/,([,k],t)=>t(k)+" image and detection outlines"],
    [/^查看原始第 (\d+) 帧$/,"View source frame $1"],
    [/^当前视野 (\d+) 帧。$/,"Current field, $1 frames."],
    [/^(当帧已观测|选中且有定位) (\d+) 颗$/,([,k,n])=>(k==="当帧已观测"?"Detected ":"Selected and detected ")+n],
    [/^(.{2,3})档合格 (\d+)$/,([,k,n],t)=>t(k)+" · passed "+n],
    [/^当帧实测等效直径 ([\d.]+|—) (px|µm)$/,"Equivalent diameter $1 $2"],
    [/^(\d+) 个项目$/,"Projects $1"],
    [/^(\d+) 条实验$/,"Experiments $1"],
    [/^库编号 (\w+)$/,"Library ID $1"],
    [/^匹配 (\d+) 个当前版本$/,"$1 matching versions"],
    [/^‹ (.+)$/,([,k],t)=>"‹ "+t(k)],
    [/^实验 ([a-f0-9]+)$/,"Experiment $1"],
    [/^第 (\d+) 次保存 · (.+)$/,([,n,user])=>"Version "+n+" · "+user],
    [/^实验日期 (\d{4}-\d{2}-\d{2})$/,"Experiment date $1"],
    [/^追踪贡献 ([\d.]+) 分$/,"Tracking $1 pts"],
    [/^边界贡献 ([\d.]+) 分$/,"Boundary $1 pts"],
    [/^合计取整 (\d+) \/ 1000$/,"Rounded total $1 / 1000"],
    [/^原图支持位置覆盖门槛 ([\d.]+%)（最佳可信覆盖的 ([\d.]+%)）。$/,"Detection method threshold $1 ($2 of the best supported coverage)."],
    [/^综合分初选覆盖 ([\d.]+%)，最终覆盖 ([\d.]+%)。$/,"Initial coverage $1, final coverage $2."],
    [/^所选方法覆盖代表帧内约 ([\d.]+%) 的图像支持位置，建议重点核对漏检。$/,"This method covered about $1 of supported positions in representative frames. Check for missed detections."],
    [/^本帧入选 (\d+) 颗。?$/,"Selected in this frame $1"],
    [/^(G\d+) 本帧没有该编号的实测记录，最近实测在第 (\d+) 帧。$/,"$1 is absent in this frame. Nearest recorded frame $2."],
    [/^当前显示 (G\d+)$/,"Showing $1"],
    [/^对照第 (\d+) 帧的 (G\d+)$/,"Compare with $2 in frame $1"],
    [/^加入 (G\d+) 在统计范围内的其余 (\d+) 个实测帧。$/,"Include the remaining $2 measured frames of $1 in range."],
    [/^可超过自动筛选条件和数量上限，保留手动排除的帧，缺测不补值。$/,"Overrides filters and quota. Manual frame exclusions stay in effect and missing values remain blank."],
    [/^已有观测 · 清晰单球筛除（(.+)）$/,([,why],t)=>"Detected, failed clarity filter ("+why.split("、").map(t).join(", ")+")"],
    [/^清晰的原图边缘方位不足$/,"insufficient coverage of image edges"],
    [/^原图边缘有较长的连续缺口$/,"long gap in the image edge"],
    [/^按定位预览图核查后续 (\d+) 帧，外观相似 (\d+) 帧。$/,"Checked $1 later detection previews. Similar in $2 frames."],
    // Additional patterns
  ];
  const localized=new Map();
  function translate(value){
    if(typeof value!=="string" || locale!=="en" || !ideogram.test(value))return value;
    if(labels[value]!==undefined)return labels[value];
    if(localized.has(value))return localized.get(value);
    const bare=value.trim();
    const replacement=render(bare);
    const output=value.slice(0,value.indexOf(bare))+replacement+value.slice(value.indexOf(bare)+bare.length);
    if(localized.size>=1400)localized.clear();
    if(value.length<=360)localized.set(value,output);
    return output;
  }
  function render(s){
    if(labels[s]!==undefined)return labels[s];
    if(s.includes("\n"))return s.split("\n").map(translate).join("\n");
    for(const [re,to] of rules){
      const match=s.match(re);
      if(match)return typeof to==="function"?to(match,translate):s.replace(re,to);
    }
    const chunks=s.split(/(\s+·\s+|　·　|　\/　|　{2,}|\s+→\s+)/);
    if(chunks.length>1)return chunks.map(x=>ideogram.test(x)?translate(x):x).join("");
    if(s.includes("　"))return s.split("　").map(translate).join("　");
    if(/ \/ (?!\d)/.test(s))return s.split(" / ").map(translate).join(" / ");
    // Metric definitions combine a region, measurement and aggregation sentence.
    if(s.includes("。")){
      const parts=s.match(/[^。]+。?/g);
      if(parts?.length>1)return parts.map(x=>translate(x.trim())).join(" ");
    }
    if(s.endsWith("。")){
      const part=translate(s.slice(0,-1));
      if(!ideogram.test(part))return part+".";
    }
    return s;
  }
  function original(node) {
    const saved=source.get(node);
    return saved && saved.text===node.data ? saved.raw : node.data;
  }
  function localize(node){
    const host=node.parentElement;
    if(!host || !node.data || (!source.has(node) && !ideogram.test(node.data)))return;
    if(host.closest(noText))return;
    const raw=original(node);
    if(typeof raw!=="string"||!raw)return;
    let text=translate(raw);
    if(locale==="en"&&host.id==="top-prefix"&&raw==="前")text="Top";
    if(locale==="en"&&host.id==="top-count")text="Count";
    if(host.closest(".metrics")&&locale==="en"&&raw.trim()==="帧")text="frames";
    if(host.tagName==="OPTION"){
      // HTML without an explicit value uses the label as its data. Freeze the source
      // value before changing it (event filters, review forms and saved notes).
      if(!host.hasAttribute("value") && text!==raw)host.value=host.value;
    }else if(locale==="en" && raw.trim()==="关闭" && host.matches("button,a,summary"))text="Close";
    if(text!==node.data){
      source.set(node,{raw,text});
      node.data=text;
    }
  }
  const attrNames=["title","aria-label","aria-valuetext","placeholder","label","alt"];
  function attribute(el,name){
    const value=el.getAttribute(name);
    if(!value || el.id==="ui-language" || (el.getAttribute("translate")==="no"&&name==="title"))return;
    const record=attributes.get(el)||{};
    const raw=record[name]?.text===value?record[name].raw:value;
    const text=translate(raw);
    if(text===value)return;
    record[name]={raw,text};
    attributes.set(el,record);
    el.setAttribute(name,text);
  }
  const hasCaptions=attrNames.map(name=>"["+name+"]").join(",");
  function visit(el){
    if(el.nodeType===Node.TEXT_NODE){localize(el);return;}
    if(el.nodeType!==Node.ELEMENT_NODE||el.matches("script,style,noscript"))return;
    for(const name of attrNames)if(el.hasAttribute(name))attribute(el,name);
    for(const node of el.querySelectorAll(hasCaptions)){
      for(const name of attrNames)if(node.hasAttribute(name))attribute(node,name);
    }
    const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
    let node;
    while((node=walker.nextNode()))localize(node);
  }
  const observer=new MutationObserver(changes=>{
    const roots=new Set();
    for(const change of changes){
      if(!change.target.isConnected)continue;
      if(change.type==="childList"){
        for(const child of change.addedNodes)if(child.isConnected)roots.add(child);
      }else if(change.type==="characterData"){
        if(change.target.data!==source.get(change.target)?.text)roots.add(change.target);
      }else attribute(change.target,change.attributeName);
    }
    for(const el of roots)if(!roots.has(el.parentNode))visit(el);
  });
  const button=document.getElementById("ui-language");
  function paint(){
    observer.disconnect();
    const en=locale==="en";
    document.documentElement.lang=en?"en":"zh-CN";
    if(button){
      button.textContent=en?"中文":"English";
      button.lang=en?"zh-CN":"en";
      button.setAttribute("aria-label",en?"切换到中文":"Switch to English");
      button.title=en?"切换到中文，保留当前修改":"Switch to English and keep your edits";
    }
    visit(document.documentElement);
    for(const manual of document.querySelectorAll('a[href^="使用说明.html"],a[href^="Guide.html"]')){
      manual.setAttribute("href",(en?"Guide.html":"使用说明.html") + manual.hash);
    }
    wasEnglish ||= en;
    // A filtered-out roster row can be reinserted after switching back to Chinese.
    if(wasEnglish)observer.observe(document.documentElement,{subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:attrNames});
  }
  function select(lang) {
    if(!["en","zh"].includes(lang)||lang===locale)return;
    locale=lang;
    try{localStorage.setItem(key,JSON.stringify({lang,seed}));}catch{/* Keep the current view usable. */}
    paint();
    window.dispatchEvent(new CustomEvent("guv-language",{detail:locale}));
  }
  if(button)button.onclick=()=>select(locale==="en"?"zh":"en");
  paint();
  return {translate,select,get language(){return locale;},
          sourceText:el=>el?.firstChild?.nodeType===Node.TEXT_NODE?original(el.firstChild):el?.textContent};
})();
