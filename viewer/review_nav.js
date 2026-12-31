"use strict";

// Navigation only. No input events, draft writes or analysis commands.
(() => {
  const byId = id => document.getElementById(id);
  const dialog = byId("task-guide"), query = byId("task-query"), list = byId("task-matches");
  if (!dialog) return;
  const topics = [
    ["flow-low", "filters", "按大小或清晰度筛选", "设等效直径范围。要保留杆状或异形目标，请取消「只选清晰单球」。",
      "Filter by size or clarity", "Set equivalent diameter limits. Clear the roundness filter to keep rods and irregular objects.", "直径 圆度 排除 清晰单球 单球 个数 diameter shape exclude"],
    ["scope-menu","scope","跟踪同一批球","先切到入组帧。选择只向后统计或查看全段，可恢复逐帧选球。",
      "Follow the same GUVs","Go to the enrollment frame, then choose forward only or the whole series. You can return to per-frame selection.", "入组 固定 对照 统计时间 起点 关键帧 cohort reference"],
    ["tracking-strength","filters","找回中断的轨迹","调高接回力度后，核对缺口两侧的编号。相邻球可能被误接。",
      "Reconnect interrupted tracks","Increase gap linking, then compare IDs before and after a gap. Nearby GUVs can be linked in error.", "追踪 串号 断轨 漏检 消失 tracking missing gaps lost ID"],
    ["flow-admission","filters","同一编号至少要出现几帧？","选择「单帧合格即可」可保留短轨迹。选「连续 2 帧」可排除只出现一次的目标。原始记录保留。",
      "Set the minimum number of frames","Choose 1 frame is enough to keep short tracks, or 2 in a row to exclude isolated detections. Original measurements are retained.", "连续 稳定性 短轨迹 排除只出现一帧的球 exclude one-frame detections stable support"],
    ["top-enabled","filters","按数量、比例或最低分选球","勾选「按质量优选」，选择数量、比例或最低分。各视野独立排名。",
      "Select by count, percentage or minimum score","Enable Rank by quality. Choose a count, percentage or minimum score for each field.", "70 优选 排名 评分 打分 固定数量 阈值 threshold top quality score rank"],
    ["top-percent","filters","按排名比例选球","点「比例」，填要保留的百分比。每个视野按可排名数计算，向上取整。",
      "Select a percentage","Choose Percentage and enter the share to keep. Each field rounds up separately.", "比例 百分比 前20% 排名前 top percent percentage share"],
    ["top-score","filters","按最低分选球","点「最低分」，填 0–1000 分。恰好达标的轨迹也入选。",
      "Set a minimum score","Choose Min score and enter a value from 0 to 1000. Ties at the minimum all qualify.", "阈值 分数线 最低分 分数门槛 score cutoff minimum score threshold"],
    ["top-count","filters","按名次选前 N 条","点「数量」，填每个视野要保留的条数。可排名轨迹不足时全部保留。",
      "Select a fixed count","Choose Count and enter how many tracks to keep per field. Keep all eligible tracks if there are fewer.", "排名数量 前几名 固定数量 count top n"],
    ["rank-formula","rank","查看评分公式和每个编号的得分","先开启优选。点分数核对打分，展开全部排名可看未入选原因。",
      "Check a score or formula","Select a score for its components. Open the full ranking for excluded IDs.", "评分 评分系统 权重 算法 阈值 入选少 为什么 threshold formula score ranking"],
    ["rank-why","rank","为什么整段入选数少于目标？","比较目标数和可排名数。点击「查看未入选的编号」逐条核对限制条件，放宽筛选前可先查原因。",
      "Why is the roster smaller than the target?","Compare eligible IDs with the target. Check the reasons for exclusion before changing a filter.", "选不满 少于目标 阈值 shortfall eligible"],
    ["top-review","rank","核对整段名单和每条轨迹的分数","切换到「所有编号」可查看排名与未入选原因。点编号定位原图，点分数看明细。",
      "See the full roster and track scores","Choose All IDs to check ranks and exclusions. Select an ID for the image or a score for its breakdown.", "名单 评分明细 轨迹分数 未入选 结果 roster ranking details"],
    ["rank-frame-detail","rank","为什么本帧入选数比整段名单少？","查看没有同号记录和被筛选排除的数量，点击查看编号。",
      "See why a frame has fewer GUVs","Separate missing IDs from filtered observations. Select a row to inspect the track.", "只有3个 三个 70 帧数量不够 入选少 缺测 各帧 计数 遗漏 fewer missing"],
    ["drift_tracking","expert","开启漂移追踪","应用后重新追踪，复核本视野额外接回的片段。",
      "Track drifting GUVs","Apply to update tracks, then check the extra links in each field.", "漂移 追踪 移动 drift movement tracking"],
    ["split_detection","extra","检测疑似分裂","在全部实测轮廓中检查 1→2 变化。应用后可对照前后帧。",
      "Find possible splits","Check all measured outlines for 1→2 changes. Apply to compare the frames.", "分裂 一变二 一分为二 1→2 split division fission"],
    ["scheme-open","expert","在原图上对比找球方案","选择一个备选方案。只计算当前帧和相邻帧，左右同步缩放。采用后再决定是否保存更新。",
      "Compare detection on the original image","Choose one alternative. Only the current and adjacent frames are recomputed. Adoption updates your draft.", "并排 方案 策略 对照 检测 试跑 compare detection trial side by side"],
    ["sensitivity","expert","找球太少或噪点太多","漏球时调高，杂点多时调低。点「对比找球方案」查看效果。",
      "Missing or noisy detections","Leave blank for automatic tuning or adjust 0.65–1.50. Compare your manual settings first.", "灵敏度 太少 噪点 漏球 sensitivity detector"],
    ["relink-same-id","expert","同一编号中间缺了几帧","延长同号补找范围。不同编号的接回条件保持不变，应用时再逐帧查看原图。",
      "Look for an ID inside a gap","Search longer gaps between observations of one ID. Conditions for joining different IDs remain unchanged.", "同号 断点 补找 同一个球 缺口 same ID gap"],
    ["inspect-identity","gaps","怀疑两颗球换了编号","只检查相近位置的不同编号。点前、中、后三个帧号看原图，编号不会自动合并。",
      "Inspect possible ID changes","Check a nearby ID in context. Use the frame links to inspect the original images. This never merges IDs.", "编号交替 串号 换号 ID change confusion"],
    ["inspect-tail","gaps","查一条轨迹为什么提前结束","对照最后有记录的帧和后续原图，判断有无漏检或换号。",
      "Check why a track ended","Compare the last observation with later images for missed detections or ID changes.", "断轨 丢球 换号 跟丢 丢失 消失 突然 漏检 lost ID switch"],
    ["inspect-bracket","gaps","查看程序找回的帧","逐个查看已补测的轮廓，在前后帧核对同一编号。",
      "Inspect recovered frames","Check each recovered outline against the same ID in adjacent frames.", "找回 补检 漏掉 追踪 中断 recovery recovered"],
    ["flow-recover","gaps","从原图重新检查漏检","按已保存的设置检查，先阅读按钮提示中的范围。保存为独立版本。",
      "Recheck original images","Use saved settings. Check the scope in the tooltip before saving a new version.", "重新找球 重新检测 漏检 补测 找不到 recovery detect again"],
    ["sync-review","gaps","比较两套参数的追踪效果","左右同步回放，核对轨迹和编号差异。",
      "Compare two tracking setups","Play both sides in sync and check for differences in track IDs.", "左右对照 方案 AB 对比 播放 side by side compare replay"],
    ["open-filter","viewer","只看本帧入选的球","左侧显示范围只改变列表。要修改名单，请用加入或移除。",
      "List selected IDs in this frame","This changes only the list. Use Add or Remove to edit the sample.", "当前帧 编号 加入 删除 恢复 手工 roster add remove"],
    ["add-contour","viewer","补画新球","整段都没有编号时用「画新球」。已有编号缺了一帧，请选中原编号再补画。",
      "Draw a new GUV","Use a new ID only for a previously untracked object. For a gap, select the existing ID first.", "新建 手动画球 新增 没有编号 add draw new GUV"],
    ["selected","viewer","加入或移除整球","点轮廓或编号，再选「加入整球」或「移除整球」。只去掉一帧用「排除本帧」。",
      "Add or remove a GUV","Pick an outline or ID. Use Exclude frame to omit just one observation.", "删除 加入 恢复 剔除 remove add exclude restore"],
    ["edit-contour","viewer","补画或修正一个轮廓","先选编号和帧，再修正轮廓。可沿用上一帧或自动贴边，保存后重测。",
      "Draw or correct an outline","Choose an ID and a frame first. Reuse the previous outline or snap to the edge. Save to remeasure.", "漏检 手画 补画 描边 人工 修改 edit missing contour"],
    ["region-settings","details","区分膜和内部荧光","选参考通道，或手动设膜内宽、外宽和间隔。先核对当前帧，再应用到全段。",
      "Separate membrane and interior signal","Select a reference channel or set the band widths and gap. Check this frame before applying to the series.", "GFP Cy5 膜区 自动 分界 内外宽 取样 fluorescence membrane boundary"],
    ["channel","details","查看单球荧光和直径","选择定量通道和取样区。点曲线上的数据点可回到对应帧。",
      "Inspect a single GUV","Choose the measurement channel and region. Select a point on a trace to return to its frame.", "GFP Cy5 曲线 强度 扣背景 信号 data intensity fluorescence"],
    ["acquisition-panel","details","查曝光时间和比例尺","展开成像参数，按通道核对文件记录。未记录的参数无法推算。",
      "Check exposure and scale","Inspect the recorded acquisition settings for each channel. Missing values are not inferred.", "成像 标定 像素 exposure metadata calibration"],
    ["candidate_mode","expert","更改检测和分割方法","先核对当前视野用过的方法。更换方法可能改变轮廓和编号，应用前先看计算范围。",
      "Change detection or segmentation","Check what was used for this field. Changes can alter outlines and IDs. Read the recalculation notice before applying.", "异形球 杆状 漏检 检测 轮廓 匹配 边界 分割 追踪 detection segmentation method match"],
    ["shape-mode","extra","查看形状或检测大小变化","选择基础指标或详细测量与分类。要查变大、变小或邻球同步变化，勾选检测直径变化。",
      "Analyze shapes or size changes","Choose basic metrics or classification. Enable diameter events to check growth, shrinkage or simultaneous changes in neighbors.", "长宽比 长度 杆状 异形 事件 变大 变小 morphology event growth paired"],
    ["compare","viewer","并排对照两帧","只比较图像，不改变统计名单。需要固定一组编号时用「统计范围」。",
      "Compare two frames","Compare images without changing selection. To follow a fixed cohort, use Analysis range.", "参考帧 同时播放 before after images"],
    ["custom-export","export","只导出需要的几列","选择按帧、按编号或逐球逐帧，再勾选指标。完整 CSV 仍保留。",
      "Export selected columns","Choose a row per frame, per ID or per observation, then select metrics. Full CSV files are retained.", "CSV 自定义 简表 下载 表格 筛选 数据 export table"],
    ["flow-confirm","viewer","生成正式统计","核对名单，确认后另存统计版本。开启优选后，结果含「固定数量选球排名.csv」。请先应用或撤销待计算的修改。",
      "Generate final results","Check the selection and save a results version. With ranking enabled, it includes a ranking CSV. Apply or undo pending changes first.", "汇总 结果 保存 输出 统计 final save report"],
    ["tables-tab","tab","查看每帧数量和尺寸分布","在图表页查看当前选择的变化，点击帧号返回原图。",
      "Inspect counts and size distributions","Review trends for the current selection. Choose a frame number to return to the image.", "总数 趋势 图表 每帧 直径 数量 count charts"],
    ["experiment-tab","tab","记录实验条件","查看或填写人员、时间、脂质、DNA、染料和渗透条件。",
      "Record experimental conditions","Review or enter members, time, lipids, DNA, dyes and osmotic conditions.", "项目库 实验记录 归档 NAS template library"]
  ];
  let back;
  const visibleTopic = ([id,panel]) => {
    const el = byId(id);
    if (!el || el.hidden) return false;
    if (["top-count","top-percent","top-score"].includes(id) && !byId("top-enabled")?.checked) return false;
    if (panel === "rank") return !byId("rank-insight").hidden;
    if (panel === "filters") return !byId("selection-review").hidden;
    if (panel === "expert") return !byId("flow-tune").hidden;
    if (panel === "extra") return id==="split_detection"?!byId("extra-menu").hidden:!byId("shape-option").hidden;
    if (panel === "scope") return !byId("flow-panel").hidden || byId("viewer").hidden;
    if (id==="add-contour") return !el.disabled;
    if (["edit-contour","channel","region-settings"].includes(id)) return !byId("details").hidden;
    return true;
  };
  function go([id,panel]) {
    dialog.close();
    if (panel === "tab") { byId(id).click(); return; }
    if (byId("viewer").hidden) document.querySelector('[data-page="viewer"]').click();
    const item = byId(id);
    let target = item;
    if (panel === "filters" && byId("main-filters").hidden) byId("toggle-filters").click();
    if (panel === "expert" && byId("review-expert").hidden) byId("flow-tune").click();
    if (panel === "extra") byId("extra-menu").open=true;
    if (panel === "export") byId("export-menu").open=true;
    if (panel === "gaps") byId("gap-tools").open=true;
    for(let ancestor=item.parentElement;ancestor;ancestor=ancestor.parentElement){
      if(ancestor.tagName==="DETAILS")ancestor.open=true;
    }
    if (item.tagName === "DETAILS") {
      item.open=true;
      target=item.querySelector("summary");
    }
    requestAnimationFrame(() => {
      target.scrollIntoView({block:"center",inline:"nearest"});
      target.focus({preventScroll:true});
      const mark = target.closest("label") || target;
      mark.classList.add("ui-point");
      setTimeout(()=>mark.classList.remove("ui-point"),2800);
    });
  }
  // A first-time user may describe the symptom rather than know the label.
  // Route only to visible controls. Never enable ranking or loosen a filter here.
  function suggested(text){
    const ids=[];
    const q=text.replace(/\s+/g,"");
    if(/分裂|一变二|一分为二|1(?:→|->|到)2|split|division|fission/.test(q))ids.push("split_detection");
    if(/对比找球|找球方案|不同策略|试跑对比|comparedetection/.test(q))ids.push("scheme-open");
    if(/换号|串号|编号交替|idswitch/.test(q))ids.push("inspect-identity");
    if(/同号|同一编号|同一个球|sameid/.test(q))ids.push("relink-same-id");
    if(/灵敏度|sensitivity/.test(q))ids.push("sensitivity");
    if(/漂移|drift/.test(q))ids.push("drift_tracking");
    const frame=/这一?帧|这张|本帧|当前帧|每帧|当帧|单帧|第\d+帧|\bframe\b/.test(text);
    const short=/不够|不足|只剩|才剩|只选(?:了|出|到)|只入选|只挑|为何少|没满|没选满|凑不|达不到|未选满|差额|未计入|未入选|被筛|少于|变少|数量少|怎么少|只[有得]?(?:[0-9一二三四五六七八九十两]+|几)[个颗条]?|仅[有剩]?\d+/.test(q) ||
      /\b(?:only (?:got |see |selected )?\d+|fewer|too few|not enough|less than|not selected|missing from|shortfall|not counted|excluded)\b/.test(text);
    const score=/综合分|评分|打分|得分|质量分|分数|算分|分怎么算|门槛|阈值|权重/.test(q) ||
      /\b(?:scores?|scoring|thresholds?|weights?|cutoffs?)\b/.test(text);
    if(/(?:保存|导出|下载).*(?:排名|评分)|(?:排名|评分).*(?:保存|导出|下载)|export.*(?:rank|score)/.test(text))ids.push("flow-confirm");
    if(/排名表|排名列表|全部排名|所有编号|完整名单|full (?:ranking|roster)|all (?:ids|scores)/.test(text))ids.push("top-review","top-enabled");
    if(short){
      ids.push(...(frame?["rank-frame-detail","rank-why"]:["rank-why","rank-frame-detail"]),
        "top-review","top-enabled","flow-admission");
    }
    if(/比例|百分比|百分之|[%％]|percent(?:age)?/.test(q))ids.push("top-percent","top-enabled");
    if(/最低分|分数线|分数阈值|评分阈值|按分数|得分筛选|至少\d+分|(?:minimum|min)score|score(?:cutoff|threshold)/.test(q))ids.push("top-score","top-enabled");
    if(/按数量|排名数量|固定数量|按名次|前几名|topn|fixedcount/.test(q))ids.push("top-count","top-enabled");
    if(score)ids.push("rank-formula","top-enabled");
    if(/^\d+$|[选前要取挑留](?:出|择)?\d+|(?:最好|最优)的?\d+|优选|固定数量|排[名序]/.test(q)||
       /\b(?:top|rank|ranking|best|select|keep)\b/.test(text)&&/\d+|\b(?:rank|ranking)\b/.test(text)){
      ids.push("top-enabled","top-review");
    }
    if(!ids.length){
      for(const [re,id] of [
        [/膜区|膜上|膜和内部|膜信号|内外宽度|membrane|interior signal/,"region-settings"],
        [/曝光|像素尺寸|比例尺|像素大小|标定|exposure|pixel size|calibration/,"acquisition-panel"],
        [/关键帧|入组帧|同一批|固定一批|参考帧开始|cohort|reference frame/,"scope-menu"],
        [/新球|画一个球|没有编号|手动画球|新建编号|draw (?:a )?new|new guv/,"add-contour"],
        [/手动加入|整球|删球|删除一个球|移除球|排除本帧|remove guv|exclude frame/,"selected"],
        [/漏检|丢球|消失|跟丢|找不到球|lost .*track|disappear|missed detection/,"inspect-tail"],
        [/接回|断轨|换号|串号|relink|reconnect|gap linking/,"tracking-strength"],
        [/补画|手画|改轮廓|画轮廓|贴边|edit (?:a |the )?(?:mask|outline|contour)/,"edit-contour"],
        [/导出|表格|简表|csv|spreadsheet|export/,"custom-export"],
        [/直径范围|按大小|大小范围|筛选大小|清晰单球|只要球|filter by size|size range/,"flow-low"],
        [/分割方法|分割策略|分割算法|检测方法|segmentation/,"candidate_mode"],
        [/形状|杆状|形态|事件|直径变化|变大|变小|长宽比|morphology|\bevents?\b|aspect ratio/,"shape-mode"],
        [/保存结果|正式统计|确认结果|完整统计|final results/,"flow-confirm"],
        [/单球荧光|荧光曲线|荧光变化|荧光强度|fluorescence/,"channel"]
      ])if(re.test(text))ids.push(id);
    }
    return ids;
  }
  function results() {
    const en = document.documentElement.lang==="en";
    const text=query.value.normalize("NFKC").toLowerCase().trim().replace(/[，,。?？!！]/g," ").trim();
    const words=text.split(/\s+/);
    const visible=topics.filter(visibleTopic);
    const exact=visible.filter(t=>words.every(w=>t.slice(2).join(" ").toLowerCase().includes(w)));
    const suggestions=suggested(text);
    const suggestedTopics=suggestions.map(id=>visible.find(t=>t[0]===id)).filter(Boolean);
    const matches=[...new Set([...suggestedTopics,...exact])];
    list.replaceChildren();
    for (const topic of matches) {
      const row=document.createElement("button"), title=document.createElement("strong"), help=document.createElement("span");
      row.type="button";
      title.textContent=topic[en?4:2];
      help.textContent=topic[en?5:3];
      row.append(title,help);
      // The document's outside-click listener would otherwise close the menu
      // just opened by this search result before the target receives focus.
      row.onclick=event=>{event.stopPropagation();go(topic);};
      list.append(row);
    }
    const empty=byId("task-empty");
    empty.hidden=matches.length>0;
    if(!empty.hidden){
      const missing=byId(suggestions[0])&&!suggestedTopics.length;
      if(missing && suggestions[0]==="acquisition-panel"){
        empty.textContent=en?"No acquisition settings were saved for this field. Check the original image metadata.":
          "当前视野没有保存成像参数。请在原图的文件信息里核对曝光时间和像素尺寸。";
      }else if(missing){
        empty.textContent=en?"This tool is unavailable in this view. Open the full project in GUV Studio to check the available tools.":
          "当前页面无法使用这个功能。请在 GUV Studio 中打开完整项目，查看可用工具。";
      }else{
        empty.textContent=en?"No matches. Try tracking, outline or export.":"没有找到这个词。可以试试「追踪」「轮廓」或「导出」。";
      }
    }
    list.scrollTop=0;
  }
  function show() {
    if (document.querySelector("dialog[open]")) return;
    back=document.activeElement;
    query.value="";
    results();
    dialog.showModal();
    query.focus();
  }
  byId("task-finder").onclick=show;
  byId("task-close").onclick=()=>{dialog.close();back?.focus();};
  query.oninput=results;
  query.onkeydown=e=>{
    if(e.key==="Enter"&&!e.isComposing){e.preventDefault();e.stopPropagation();list.firstElementChild?.click();}
    if(e.key==="ArrowDown"){e.preventDefault();list.firstElementChild?.focus();}
  };
  document.addEventListener("keydown",e=>{
    if(e.key==="?" && !e.ctrlKey && !e.altKey && !e.metaKey && !e.target.closest?.("input,select,textarea,[contenteditable]")) {
      e.preventDefault();show();
    }
  });
})();
