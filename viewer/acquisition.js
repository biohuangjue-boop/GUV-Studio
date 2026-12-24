// The acquisition belongs to a plane, including frames without detected objects.
(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const groups = [
    ["采集", [
      ["exposure_ms","曝光时间","ms"],["exposure_source","曝光记录来源"],
      ["dwell_us","像素驻留时间","µs"],["scan_frame_s","扫描帧耗时","s"],
      ["averaging","平均次数"],["gain","增益","gain_unit"],["digital_gain","数字增益"],
      ["voltage_v","检测器电压","V"],["offset","偏移"],["binning","像素合并"],
      ["bit_depth","位深","bit"],["acquisition_mode","采集模式"],["detector","检测器"]
    ]],
    ["光路", [
      ["laser_line_nm","激光线","nm"],["transmission_pct","透射率","%"],
      ["laser_power","激光功率","laser_power_unit"],["light_intensity","光源强度","light_intensity_unit"],
      ["excitation_nm","激发波长","nm"],["emission_nm","发射波长","nm"],
      ["detection_range_nm","检测波段","nm"],["pinhole_airy","针孔","AU"],
      ["objective","物镜"],["magnification","物镜倍率","×"],["numerical_aperture","数值孔径 (NA)"],
      ["immersion","浸液类型"]
    ]],
    ["标定与时间", [
      ["pixel_um_x","文件标定 X","µm/px"],["pixel_um_y","文件标定 Y","µm/px"],
      ["scale_source","标定来源"],["acquired_at","文件记录时间"],["acquired_at_source","文件时间来源"],
      ["delta_s","文件相对时间","s"],["delta_source","相对时间来源"],["source","成像参数来源"],["note","说明"]
    ]]
  ];
  function make(tag, text) {
    const el = document.createElement(tag);
    if (text != null) el.textContent = text;
    return el;
  }
  function format(v) {
    return typeof v === "number" ? String(Number(v.toPrecision(7))) : v;
  }
  function value(record,key,unit) {
    if (record[key] == null) return key === "exposure_ms" ? "未记录可用曝光" : "—";
    let suffix = unit?.endsWith("_unit") ? record[unit] || "单位未注明" : unit;
    if (key === "acquisition_mode" && record[key] === "LaserScanningConfocalMicroscopy") return "激光扫描共聚焦";
    return format(record[key]) + (suffix ? " "+suffix : "");
  }
  function summary(r) {
    if (r.exposure_ms != null) return "曝光 "+value(r,"exposure_ms","ms")+
      (r.exposure_source?.includes("RGB") ? "（RGB 共用）" : "");
    if (r.dwell_us != null) return "像素驻留 "+value(r,"dwell_us","µs");
    return "未记录可用曝光";
  }
  function scale(field,records) {
    const applied = field.spatialUnit === "px" ? null : field.pixelUm || field.pixelScale;
    const file = records.find(r=>r.pixel_um_x || r.pixel_um_y);
    let msg = applied ? "分析采用 "+format(applied)+" µm/px。" : "分析尺寸用原图像素 px。";
    if (file) {
      const x=file.pixel_um_x, y=file.pixel_um_y;
      if (x && y && Math.abs(x/y-1) > 0.01) msg += "文件的 X 与 Y 标定不同，请核对实际尺寸。";
      else if (!applied) msg += "此帧文件有标定，本次未采用。请核对整组是否一致。重新导入时可双击数据源，查看「通道与空间标定」。";
      else if (Math.abs((x || y)/applied-1) > 1e-4) msg += "本次分析采用的像素大小与文件记录不同，请核对。";
    }
    return msg;
  }
  let last;
  function update(field,frame,channel,choose) {
    const panel=$("acquisition-panel");
    if (!panel) return;
    panel.hidden = !(field.acquisition && frame.acquisition && field.channels?.length);
    if (panel.hidden) {
      last=null;
      $("acquisition-content").replaceChildren();
      $("acquisition-current").textContent="";
      return;
    }
    const available=field.imageChannels||field.channels;
    const active=available.find(c=>String(c.id)===String(channel)) || field.channels[0];
    const record=c=>frame.acquisition[String(c.id)] || {};
    if (last?.field===field && last.frame===frame && last.active===active && last.open===panel.open) return;
    last={field,frame,active,open:panel.open};
    panel.ontoggle=()=>update(field,frame,active.id,choose);
    $("acquisition-current").textContent="第 "+frame.sourceFrame+" 帧 · Z"+field.acquisition.z+
      " · "+active.name+" · "+summary(record(active));
    if (!panel.open) return;
    const records=available.map(record);
    const table=make("table");
    table.setAttribute("aria-label","当前帧各通道的成像参数");
    const head=table.createTHead().insertRow();
    head.append(make("th","参数"));
    for(const c of available) {
      const th=make("th");
      th.scope="col";
      const button=make("button", c.name);
      button.type="button";
      button.dataset.channel=String(c.id);
      button.setAttribute("aria-pressed",String(c===active));
      button.title="查看 "+c.name+" 的成像参数";
      button.onclick=()=>{
        const pos=$("acquisition-content").scrollTop;
        choose(c.id);
        $("acquisition-content").scrollTop=pos;
        $("acquisition-content").querySelector("button[aria-pressed=true]")?.focus({preventScroll:true});
      };
      th.append(button);
      head.append(th);
    }
    for(const [group,props] of groups) {
      const body=table.createTBody();
      body.setAttribute("aria-label",group);
      for(const [key,label,unit] of props) {
        if(key!=="exposure_ms" && !records.some(r=>r[key]!=null)) continue;
        const tr=body.insertRow();
        tr.dataset.param=key;
        const th=make("th",label);
        th.scope="row";
        tr.append(th);
        records.forEach((r,i)=>{
          const cell=tr.insertCell();
          cell.textContent=value(r,key,unit);
          if(available[i]===active) cell.className="acq-active";
        });
      }
    }
    $("acquisition-scale").textContent=scale(field,records);
    $("acquisition-content").replaceChildren(table);
  }
  window.GUVAcquisition={update};
})();
