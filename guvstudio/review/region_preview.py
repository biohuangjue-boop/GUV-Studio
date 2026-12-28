"""Read-only measurement of a selected observation using the review's draft widths."""

import threading

from guvstudio.measurement import region_signal


class RegionPreview:
    """Keep at most one project, one frame of masks, and one raw channel plane."""

    def __init__(self):
        self.lock = threading.Lock()
        self.project = None
        self.frame_key = None
        self.masks_key = None
        self.channel = None
        self.raw = None

    def read(self, root, request):
        return self._request(root, request, None)

    def profile(self, root, request):
        if (
            not isinstance(request, dict)
            or request.get("scope") not in ("single", "frame", "reference")
            or "widths" in request
        ):
            raise ValueError("请选择当前球或当前帧多球。")
        query = dict(request)
        mode = query.pop("scope")
        return self._request(root, dict(query, widths=region_signal.DEFAULT), mode)

    def _request(self, root, request, mode):
        expected = {"field", "frame", "id", "channel", "widths"}
        if not isinstance(request, dict) or set(request) != expected:
            raise ValueError("请选择视野、帧、编号、通道和膜区宽度。")
        key, number, track, channel = (request[k] for k in ("field", "frame", "id", "channel"))
        if (
            type(key) is not str
            or type(track) is not str
            or type(number) is not int
            or type(channel) is not int
            or number < 1
            or channel < 0
            or request["widths"] is None
        ):
            raise ValueError("本帧的预览参数无效。")
        widths = region_signal.normalize(request["widths"])
        with self.lock:
            return self._read(root, key, number, track, channel, widths, mode=mode)

    def _read(self, root, key, number, track, channel, widths, *, mode=None):
        from guvstudio.core import geometry
        from guvstudio.imaging import sources as source_io
        from guvstudio.project.originals import _attach, _restore_plan
        from guvstudio.selection.postselection import load_project

        if self.project is None or self.project.root != root:
            project = load_project(root)
            self.project = project
            self.frame_key = self.masks_key = self.channel = self.raw = None
        frame_key = (root, key, number)
        if self.frame_key != frame_key:
            field = next((f for f in self.project.fields if f["key"] == key), None)
            if field is None:
                raise ValueError("项目中没有该视野。")
            idx = next((i for i, f in enumerate(field["frames"]) if f["sourceFrame"] == number), None)
            if idx is None:
                raise ValueError("项目中没有该原始帧。")
            sources = _attach(self.project, None)
            inputs = dict(zip(dict.fromkeys(f["file"] for f in self.project.fields), sources, strict=True))
            plan = _restore_plan(self.project, field, inputs[field["file"]], lambda: None, verify_index=idx)
            rows = field["frames"][idx]["objects"]
            self.observations = {o[0]: o for o in rows}
            self.contours = region_signal.PreviewContours(
                rows, field["frames"][idx].get("neighbourOutlines", ()), plan, geometry.SIDE
            )
            self.plan, self.idx = plan, idx
            self.field = field
            self.frame_key = frame_key
            self.masks_key = self.channel = self.raw = None
        o = self.observations.get(track)
        if o is None or channel not in self.plan["channels"]:
            raise ValueError("该帧没有此编号或通道的观测。")
        if mode and (
            self.field.get("brightfield") == channel
            or getattr(self.plan["source"], "brightfield", None) == channel
        ):
            raise ValueError("明场的明暗边缘不能作为膜染料。请切换到能看到膜峰的荧光通道。")
        # 1.42 measured before rounding its display contours. Recover its exact
        # saved default values under the same rule as a full-project remeasurement.
        saved = None
        if widths == region_signal.DEFAULT and len(o) > 26 and isinstance(o[26], dict):
            saved = o[26].get(str(channel))
        if not mode and self.masks_key != (track, widths):
            self.aperture = self.contours.aperture(track, widths)
            self.masks_key = (track, widths)
        status = self.plan["availability"][self.idx][channel]
        if self.channel != channel:
            source = self.plan["source"]
            raw = (
                None
                if status
                else source_io.source_data(source).plane(
                    self.plan["scene"], source.z, self.plan["times"][self.idx], channel
                )
            )
            self.raw, self.channel = raw, channel
        if mode:
            from guvstudio.review.region_calibration import calibrate, coverage, different_fields

            if status or self.raw is None:
                raise ValueError("所选参考通道在当前帧没有可用原图。")
            name = next(
                (c["name"] for c in self.field.get("channels", []) if c["id"] == channel), str(channel)
            )
            result = calibrate(self.raw, self.contours, track, mode)
            if result["ok"]:
                result["coverage"] = coverage(self.raw, self.contours, self.observations, channel, result["widths"])
                result["differentFields"] = different_fields(self.project.fields, self.field)
            return dict(
                result,
                channelName=name,
                channel=channel,
                field=key,
                frame=number,
                id=track,
                study=self.project.study["study"],
            )
        return region_signal.measure(
            self.raw, self.aperture, o[13][str(channel)][2], status, saved_pair=saved
        )
