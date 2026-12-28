"""Read-only measurement of a selected observation using the review's draft widths."""

import threading

from guvstudio.measurement import region_signal


class RegionPreview:
    """Keep at most one project, one frame of masks, and one raw channel plane."""

    def __init__(self):
        self.lock = threading.Lock()
        self.project = None
        self.stamp = None
        self.activity = None
        self.frame_key = None
        self.masks_key = None
        self.channel = None
        self.raw = None

    def read(self, root, request):
        return self._request(root, request, None)

    @staticmethod
    def _stamp(root):
        def identity(path):
            try:
                stat = path.stat()
            except FileNotFoundError:
                return None
            return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

        return root, identity(root / "data/study.js"), identity(root / "分析参数.json")

    def take(self, root):
        """Transfer an unchanged, read-only preview to exactly one writer."""
        with self.lock:
            project, stamp = self.project, self.stamp
            self.project = self.stamp = self.frame_key = self.masks_key = self.channel = self.raw = None
            self.contours = self.plan = self.field = self.observations = self.aperture = None
            if project is not None and root == project.root and stamp == self._stamp(root):
                return project
            return None

    def progress(self, root):
        current = self.activity
        return current[1] if current and current[0] == root else {}

    def profile(self, root, request):
        if isinstance(request, dict) and request.get("scope") == "fields":
            from guvstudio.review.region_calibration import profile_fields

            if (
                set(request) != {"field", "channel", "scope", "fallback", "adaptive"}
                or type(request["field"]) is not str
                or type(request["channel"]) is not int
                or request["channel"] < 0
                or request["fallback"] is None
                or type(request["adaptive"]) is not bool
            ):
                raise ValueError("请选择逐视野分界的参考通道和备用宽度。")
            fallback = region_signal.normalize(request["fallback"])
            with self.lock:

                def update(index=0, total=0, label=""):
                    self.activity = (root, dict(current=index, total=total, label=label))

                update()
                try:
                    self._load(root)
                    return profile_fields(
                        self.project,
                        request["field"],
                        request["channel"],
                        fallback,
                        request["adaptive"],
                        progress=update,
                    )
                finally:
                    self.activity = None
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
        details = not mode and isinstance(request, dict) and "adaptive" in request
        if isinstance(request, dict) and "adaptive" in request:
            request = dict(request)
            adaptive = request.pop("adaptive")
            if type(adaptive) is not bool:
                raise ValueError("请选择是否自适应内部间隔。")
        else:
            adaptive = False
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
            value = self._read(root, key, number, track, channel, widths, mode=mode, adaptive=adaptive)
            if details:
                return dict(values=value, widths=[*widths[:2], self.gaps.get(track, widths[2])])
            return value

    def _load(self, root):
        from guvstudio.selection.postselection import load_project

        stamp = self._stamp(root)
        if self.project is None or self.stamp != stamp:
            self.project = self.contours = self.plan = self.field = self.observations = self.aperture = None
            project = load_project(root)
            if stamp != self._stamp(root):
                raise ValueError("项目已更新，请重新打开复核页。")
            self.project = project
            self.stamp = stamp
            self.frame_key = self.masks_key = self.channel = self.raw = None

    def _read(self, root, key, number, track, channel, widths, *, mode=None, adaptive=False):
        from guvstudio.core import geometry
        from guvstudio.imaging import sources as source_io
        from guvstudio.project.originals import _attach, _restore_plan

        self._load(root)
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
        if not adaptive and widths == region_signal.DEFAULT and len(o) > 26 and isinstance(o[26], dict):
            saved = o[26].get(str(channel))
        if not mode and self.masks_key != (track, widths, adaptive):
            self.gaps = {}
            self.aperture = self.contours.aperture(track, widths, gaps=self.gaps if adaptive else None)
            self.masks_key = (track, widths, adaptive)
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
                result["coverage"] = coverage(
                    self.raw, self.contours, self.observations, channel, result["widths"], adaptive=adaptive
                )
                result["coverageAdaptive"] = adaptive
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
