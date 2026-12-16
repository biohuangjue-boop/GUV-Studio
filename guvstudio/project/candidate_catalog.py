"""Immutable pre-association observations and versioned identity assignments in a project."""

import base64
import csv
import hashlib
import html
import json
import shutil
import sqlite3
import zlib
from collections import Counter
from pathlib import Path

import numpy as np

FILE = "GUV候选库.sqlite"
PAGE = "候选与版本.html"
SCHEMA = 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
 version TEXT PRIMARY KEY,field TEXT NOT NULL,label TEXT NOT NULL,parent TEXT,recipe TEXT NOT NULL,
 local_audit TEXT, replayed INTEGER NOT NULL DEFAULT 0,legacy INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS frames (
 version TEXT,frame INTEGER,raw_hash TEXT,report TEXT,in_scope INTEGER DEFAULT 1,PRIMARY KEY(version,frame));
CREATE TABLE IF NOT EXISTS observations (
 field TEXT,frame INTEGER,observation TEXT,origin TEXT,x REAL,y REAL,r REAL,diameter REAL,data BLOB,
 PRIMARY KEY(field,frame,observation));
CREATE TABLE IF NOT EXISTS membership (
 version TEXT,frame INTEGER,observation TEXT,ordinal INTEGER,track TEXT,state TEXT,evidence BLOB,
 PRIMARY KEY(version,frame,observation));
CREATE INDEX IF NOT EXISTS ordered_candidates ON membership(version,frame,ordinal);
"""


def _encode(obj):
    if isinstance(obj, np.ndarray):
        if obj.dtype.kind not in "biuf":
            raise ValueError("候选轮廓的数据类型无效")
        return {
            "array": base64.b64encode(obj.tobytes()).decode("ascii"),
            "type": obj.dtype.str,
            "shape": obj.shape,
        }
    if isinstance(obj, np.generic):
        return obj.item()
    raise TypeError(type(obj).__name__)


def _decode(obj):
    if "array" not in obj:
        return obj
    kind = np.dtype(obj["type"])
    if kind.kind not in "biuf":
        raise ValueError("候选库轮廓的数据类型无效")
    return (
        np.frombuffer(base64.b64decode(obj["array"], validate=True), dtype=kind).reshape(obj["shape"]).copy()
    )


def _json(v):
    return json.dumps(
        v, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=_encode, allow_nan=False
    )


def raw_digest(raw):
    if raw is None:
        return ""
    digest = hashlib.sha256(str((raw.shape, raw.dtype.str)).encode())
    digest.update(np.ascontiguousarray(raw).view(np.uint8))
    return digest.hexdigest()


def _token(origin, body, index):
    h = hashlib.sha256(origin.encode() + b"\0" + body).hexdigest()[:32]
    return h if index == 0 else h + "-" + str(index)


def recipe(plan, options):
    # These settings affect the detector or the reported per-frame outline choice.
    fields = (
        "candidate_mode",
        "multiscale_base",
        "sensitivity",
        "segmentation_strategy",
        "diameter",
        "diameter_min",
        "diameter_max",
        "size_filter",
        "pin_multiscale_base",
        "smart_analysis",
        "cohort_mode",
    )
    s = plan["source"]
    detector = 2 if options.detection_policy == "quantity" else 1
    if options.candidate_mode == "free_outline":
        detector = "free_outline/3/" + options.detection_policy
    return dict(
        detector=detector,
        source=Path(s.path).name,
        scene=plan["scene"],
        z=s.z,
        locator=plan["locator"],
        membrane=s.membrane,
        scale=s.pixel_um,
        width=plan["width"],
        height=plan["height"],
        options={k: getattr(options, k) for k in fields},
    )


def saved_digests(project, field):
    """Locator pixel fingerprints recorded before any measurement or ID change."""
    version = field.get("candidateVersion")
    path = project.root / "data" / FILE
    if not version or not path.is_file():
        return {}
    try:
        from contextlib import closing

        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            rows = db.execute(
                """SELECT f.frame,f.raw_hash FROM frames f JOIN revisions r ON f.version=r.version
                               WHERE f.version=? AND r.field=? AND f.in_scope=1""",
                (version, field["key"]),
            )
            return {n: d for n, d in rows if isinstance(d, str) and len(d) == 64}
    except sqlite3.Error:
        # Legacy projects can still be checked against the saved frame images.
        return {}


class Catalog:
    def __init__(self, stage, parent=None):
        self.stage = stage
        self.old = {}
        self.basis = {}
        path = stage / "data" / FILE
        parent_file = parent.root / "data" / FILE if parent else None
        if parent_file and parent_file.is_file():
            shutil.copy2(parent_file, path)
        elif parent and parent.study.get("candidateCatalog"):
            raise ValueError("缺少 data/GUV候选库.sqlite。请打开含完整候选库的项目目录。")
        self.db = sqlite3.connect(path)
        try:
            self.db.execute("PRAGMA trusted_schema=OFF")
            self.db.executescript(_SCHEMA)
            if "evidence" not in {r[1] for r in self.db.execute("PRAGMA table_info(membership)")}:
                self.db.execute("ALTER TABLE membership ADD COLUMN evidence BLOB")
            if "in_scope" not in {r[1] for r in self.db.execute("PRAGMA table_info(frames)")}:
                self.db.execute("ALTER TABLE frames ADD COLUMN in_scope INTEGER DEFAULT 1")
            if parent:
                for field in parent.fields:
                    key = field["key"]
                    ref = field.get("candidateVersion")
                    if (
                        ref
                        and self.db.execute(
                            "SELECT 1 FROM revisions WHERE version=? AND field=?", (ref, key)
                        ).fetchone()
                    ):
                        self.old[key] = ref
                    elif ref:
                        raise ValueError(f"候选库缺少视野 {key} 的指定版本")
                    else:
                        self.old[key] = self._legacy(parent.study["study"], field)
            self.db.commit()
        except BaseException:
            self.db.close()
            raise

    def _legacy(self, study, f):
        key = f["key"]
        v = study + "/" + key
        self.db.execute(
            "INSERT INTO revisions(version,field,label,recipe,legacy) VALUES(?,?,?,?,1)",
            (v, key, f["label"], "{}"),
        )
        for fr in f["frames"]:
            t = fr["sourceFrame"]
            self.db.execute(
                "INSERT INTO frames(version,frame,raw_hash,report) VALUES(?,?,?,?)", (v, t, None, None)
            )
            for j, row in enumerate(fr["objects"]):
                body = _json(row).encode()
                oid = _token("legacy", body, 0)
                self.db.execute(
                    "INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?,?,?,?,?)",
                    (key, t, oid, "旧项目已存实测", row[1], row[2], None, row[23], zlib.compress(body, 1)),
                )
                self.db.execute(
                    "INSERT INTO membership(version,frame,observation,ordinal,track,state) VALUES(?,?,?,?,?,?)",
                    (v, t, oid, j, row[0], "已有实测"),
                )
        return v

    def start(self, study, item, options):
        key = item["key"]
        v = study + "/" + key
        parent = self.old.get(key)
        signature = _json(recipe(item, options))
        matches = self.db.execute(
            "SELECT version FROM revisions WHERE field=? AND recipe=? ORDER BY (version=?) DESC,rowid DESC LIMIT 1",
            (key, signature, parent),
        ).fetchone()
        self.db.execute(
            "INSERT INTO revisions(version,field,label,parent,recipe) VALUES(?,?,?,?,?)",
            (v, key, item["label"], parent, signature),
        )
        return v, matches[0] if matches else None

    def load_frame(self, v, t):
        row = self.db.execute(
            "SELECT raw_hash,report FROM frames WHERE version=? AND frame=?", (v, t)
        ).fetchone()
        if not row or row[0] is None:
            return None
        return (row[0], self.objects(v, t, "初检"), json.loads(row[1]) if row[1] else None)

    def objects(self, v, t, origin):
        rows = self.db.execute(
            """SELECT COALESCE(m.evidence,o.data) FROM membership m JOIN revisions r ON r.version=m.version
         JOIN observations o ON (o.field,o.frame,o.observation)=(r.field,m.frame,m.observation)
         WHERE m.version=? AND m.frame=? AND o.origin IN (?,?) ORDER BY m.ordinal""",
            (v, t, origin, "位置补检" if origin == "局部补检" else origin),
        )
        return [json.loads(zlib.decompress(body), object_hook=_decode) for (body,) in rows]

    def restore_local(self, v, detected, times, require_position=False, *, outline_version=None):
        old_times = [
            r[0]
            for r in self.db.execute(
                "SELECT frame FROM frames WHERE version=? AND in_scope=1 ORDER BY frame", (v,)
            )
        ]
        row = self.db.execute("SELECT local_audit FROM revisions WHERE version=?", (v,)).fetchone()
        if not row or not row[0] or old_times != [t + 1 for t in times]:
            return None
        audit = json.loads(row[0])
        if outline_version is not None and audit.get("outlineSearch") != outline_version:
            return None
        if require_position:
            from guvstudio.tracking.position_search import VERSION

            if audit.get("positionSearch", {}).get("version") != VERSION:
                return None
        for t, fr in zip(times, detected, strict=True):
            fr["objects"].extend(self.objects(v, t + 1, "局部补检"))
        return audit

    def _add(self, v, key, t, obj, j, seen, origin, scale):
        clean = {k: value for k, value in obj.items() if k not in ("_catalog_key", "_review_index")}
        body = _json(clean).encode("utf8")
        geometry = _json([obj[k] for k in ("x", "y", "r", "d", "poly")]).encode("utf8")
        base = _token(self.basis[v, t] + origin, geometry, 0)
        n = seen[base]
        seen[base] += 1
        oid = base if not n else base + "-" + str(n)
        obj["_catalog_key"] = oid
        packed = zlib.compress(body, 1)
        inserted = self.db.execute(
            "INSERT OR IGNORE INTO observations VALUES(?,?,?,?,?,?,?,?,?)",
            (
                key,
                t,
                oid,
                origin,
                (obj["x"] + 0.5) * scale - 0.5,
                (obj["y"] + 0.5) * scale - 0.5,
                obj["r"] * scale,
                obj["d"],
                packed,
            ),
        ).rowcount
        evidence = None
        if not inserted:
            original = self.db.execute(
                "SELECT data FROM observations WHERE field=? AND frame=? AND observation=?", (key, t, oid)
            ).fetchone()[0]
            if original != packed:
                evidence = packed
        self.db.execute(
            "INSERT INTO membership VALUES(?,?,?,?,?,?,?)", (v, t, oid, j, None, "未分配", evidence)
        )
        return oid

    def snapshot(self, v, item, detected, check, *, before_start=False):
        from guvstudio.core.geometry import SIDE

        for t, fr in zip(item["times"], detected, strict=True):
            check()
            seen = Counter()
            self.basis[v, t + 1] = _json(
                [item["source"].z, item["scene"], item["locator"], item["size"], fr["rawDigest"]]
            )
            self.db.execute(
                "INSERT INTO frames VALUES(?,?,?,?,?)",
                (v, t + 1, fr["rawDigest"], _json(fr.get("selection")), int(not before_start)),
            )
            for j, obj in enumerate(fr["objects"]):
                evidence = obj.get("recovery_evidence")
                origin = (
                    "初检"
                    if evidence is None
                    else "位置补检"
                    if evidence.get("positionSearch")
                    else "局部补检"
                )
                self._add(v, item["key"], t + 1, obj, j, seen, origin, item["size"] / SIDE)
            if before_start:
                self.db.execute(
                    "UPDATE membership SET state='早于追踪起始帧' WHERE version=? AND frame=?", (v, t + 1)
                )
        local = item.get("localRecovery")
        self.db.execute(
            "UPDATE revisions SET local_audit=COALESCE(?,local_audit),replayed=replayed+? WHERE version=?",
            (_json(local) if local else None, sum(bool(fr.get("fromCatalog")) for fr in detected), v),
        )
        self.db.commit()

    def assign(self, v, item, detected, frames, order, check):
        from guvstudio.core.geometry import SIDE

        for t, (fr, out, indices) in enumerate(zip(detected, frames, order, strict=True)):
            check()
            n = out["sourceFrame"]
            keys = []
            seen = Counter()
            for j, o in enumerate(fr["objects"]):
                if "_catalog_key" not in o:
                    self._add(v, item["key"], n, o, j, seen, "双端补检", item["size"] / SIDE)
            for obj, j in zip(out["objects"], indices, strict=True):
                oid = fr["objects"][j]["_catalog_key"]
                keys.append(oid)
                self.db.execute(
                    "UPDATE membership SET track=?,state=? WHERE version=? AND frame=? AND observation=?",
                    (obj[0], obj[8], v, n, oid),
                )
            out["candidateKeys"] = keys
        self.db.commit()

    def publish(self, active, check):
        folder = self.stage / "results" / "候选版本"
        folder.mkdir(exist_ok=True)
        rows = []
        for v, field, label, parent, replayed, legacy, config in self.db.execute(
            "SELECT version,field,label,parent,replayed,legacy,recipe FROM revisions ORDER BY rowid"
        ):
            check()
            filename = hashlib.sha256(v.encode()).hexdigest()[:24] + ".csv"
            count = assigned = new = 0
            query = """SELECT m.frame,m.observation,o.origin,o.x,o.y,o.r,o.diameter,m.track,m.state,
                NOT EXISTS(SELECT 1 FROM membership p WHERE p.version=? AND p.frame=m.frame AND p.observation=m.observation)
                FROM membership m JOIN observations o ON (o.field,o.frame,o.observation)=(?,m.frame,m.observation)
                WHERE m.version=? ORDER BY m.frame,m.ordinal"""
            with (folder / filename).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(
                    [
                        "原始帧",
                        "候选号",
                        "来源",
                        "圆心 X(px)",
                        "圆心 Y(px)",
                        "检测半径(px)",
                        "检测等效直径（视野单位）",
                        "本版轨迹编号",
                        "关联状态",
                        "相对父版本新增",
                    ]
                )
                for row in self.db.execute(query, (parent, field, v)):
                    writer.writerow(row)
                    count += 1
                    assigned += bool(row[7])
                    new += row[-1]
            loc = json.loads(config).get("locator")
            rows.append(
                (
                    v,
                    field,
                    label,
                    "旧项目实测" if legacy else "当前" if v in active else "历史",
                    loc + 1 if loc is not None else "—",
                    count,
                    assigned,
                    new,
                    replayed,
                    filename,
                )
            )
        body = "".join(
            "<tr>"
            + "".join("<td>" + html.escape(str(x)) + "</td>" for x in r[:-1])
            + '<td><a href="results/候选版本/'
            + r[-1]
            + '">逐候选 CSV</a></td></tr>'
            for r in rows
        )
        (self.stage / PAGE).write_text(
            "<!doctype html><meta charset=utf-8><title>候选与版本</title><style>body{font:15px/1.6 system-ui;margin:32px;color:#193b42}table{border-collapse:collapse}td,th{border-bottom:1px solid #cdd;padding:7px;text-align:left}</style><h1>候选与版本</h1><p>候选按原始帧保存。单个候选可能尚未分配轨迹，也可能与同帧另一候选重复。旧项目只能导入已保存的实测。新增数按相对父版本的候选记录计算，轮廓变化也会产生新记录。</p><table><tr>"
            + "".join(
                "<th>" + s + "</th>"
                for s in (
                    "版本",
                    "视野号",
                    "视野",
                    "状态",
                    "定位通道",
                    "候选记录",
                    "关联观测",
                    "新增记录",
                    "复用初检帧数",
                    "下载",
                )
            )
            + "</tr>"
            + body
            + "</table>",
            "utf8",
        )

    def close(self):
        self.db.close()
