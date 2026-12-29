"""Verify a macOS application bundle or the Windows installer and portable copy.

The test installs only to a newly created scratch directory. It never registers
a system-wide application or starts a desktop window.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import tifffile
from verify_project import check, validate

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guvstudio.updates import _lock_installer
from package_setup import (
    AGENT_ENTRY,
    ENTRY,
    check_distribution,
    digest,
    members,
    release_version,
    verify_installer,
)


def call(args, work, *, timeout=240, data=None):
    env = dict(os.environ)
    for name in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "TCL_LIBRARY", "TK_LIBRARY"):
        env.pop(name, None)
    env.update(LOCALAPPDATA=str(work / "profile"), MPLCONFIGDIR=str(work / "mpl"))
    return subprocess.run(
        [str(x) for x in args],
        env=env,
        cwd=work,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        capture_output=True,
        input=data,
    )


def batch(executable, work, name, payload, *, timeout=240):
    t0 = time.monotonic()
    spec, report = work / (name + ".input.json"), work / (name + ".status.json")
    check(not spec.exists() and not report.exists(), f"Duplicate job {name}")
    spec.write_text(json.dumps(dict(payload, report=str(report)), ensure_ascii=False), "utf8")
    job = call([executable, "--batch", spec], work, timeout=timeout)
    if not report.is_file():
        raise RuntimeError(f"No result for {name}, return code {job.returncode}: {job.stderr[-300:]!r}")
    result = json.loads(report.read_text("utf-8-sig"))
    check(job.returncode == 0 and result.get("ok"), str(result))
    path = Path(result["output"]).resolve()
    check(path.is_relative_to(work) and path.is_dir(), f"Job wrote outside test directory: {path}")
    print(f"{name} · {time.monotonic() - t0:.2f} s · {path.name}", flush=True)
    return path


def verify_agent(installed, portable, work, microscopy, formal):
    def run(exe, args, payload=None):
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf8")
        response = call([exe, *args], work, data=data)
        check(response.returncode == 0, f"Agent failed: {response.stdout[:500]!r} {response.stderr[:200]!r}")
        value = json.loads(response.stdout)
        check(value.get("ok") is True, "Unexpected agent reply.")
        return value

    args = ["--projects", formal.parent, "--only-project", formal.name]
    guide = run(installed, [*args, "guide"])
    tools = run(installed, [*args, "tools"])
    check(guide["restricted_projects"] and not guide["allow_run"], "Unexpected Agent manual scope")
    check(guide["available_tools"] == [t["name"] for t in tools["tools"]], "Tool guidance mismatch")
    check(guide["instructions"] == tools["instructions"], "Inconsistent guide")
    expected_readers = {
        "guv_projects", "guv_project", "guv_experiment", "guv_frames", "guv_tracks",
        "guv_frame", "guv_track", "guv_acquisition", "guv_diagnose", "guv_motion",
    }
    check(
        tools["app_version"] == release_version()
        and len(tools["tools"]) == len(expected_readers)
        and set(guide["available_tools"]) == expected_readers
        and not tools["allow_run"],
        "Agent scope",
    )
    check(all(t["annotations"]["readOnlyHint"] for t in tools["tools"]), "Unexpected compute access")

    def rpc(ident, method, **params):
        return dict(jsonrpc="2.0", id=ident, method=method, params=params)

    calls = [
        rpc(
            1,
            "initialize",
            protocolVersion="2025-11-25",
            capabilities={},
            clientInfo=dict(name="test", version="1"),
        ),
        dict(jsonrpc="2.0", method="notifications/initialized"),
        rpc(2, "tools/list"),
        rpc(3, "tools/call", name="guv_projects", arguments={}),
        rpc(4, "tools/call", name="guv_frames", arguments={"project": formal.name}),
    ]
    stream = b"".join(json.dumps(row, ensure_ascii=False).encode("utf8") + b"\n" for row in calls)
    process = call([portable, *args, "mcp"], work, data=stream)
    reply = [json.loads(line) for line in process.stdout.splitlines()]
    check(process.returncode == 0 and [i["id"] for i in reply] == [1, 2, 3, 4], "MCP stdio")
    check(reply[1]["result"]["tools"] == tools["tools"], "CLI and MCP disagree")
    check(guide["instructions"] == reply[0]["result"]["instructions"], "CLI and MCP guidance differ")
    projects = reply[2]["result"]["structuredContent"]["result"]
    check(
        projects["total"] == 1 and projects["items"][0]["project"] == formal.name,
        "Unexpected project disclosure",
    )
    result = reply[3]["result"]["structuredContent"]["result"]
    check(
        result["confirmed"] and result["total"] == 5 and result["items"][0]["selected_count"] is not None,
        "MCP counters",
    )

    # Follow the shipped read-only examples with actual IDs. Do not infer IDs from fixture names.
    variables = {}
    for example in guide["examples"]:
        name = example["tool"]
        params = {k: variables.get(v, v) for k, v in example["arguments"].items()}
        result = run(installed, [*args, "call", name, "--stdin"], params)["result"]
        if name == "guv_projects":
            variables["<project>"] = result["items"][0]["project"]
        elif name == "guv_project":
            variables["<field>"] = result["field_page"]["items"][0]["field"]
        elif name == "guv_tracks":
            variables["<track>"] = result["items"][0]["track"]
        elif name == "guv_track":
            check(result["total"] == 5, "Guide missed track frames")
            check("formal_summary" in result, "Agent missing per-GUV summary field")
            summary = result["formal_summary"]
            if summary:
                check(len(summary["channels"]) == 2 and summary["sd_method"] == "sample_n_minus_1",
                      "Invalid per-GUV summary")
            measurements = [x["measurement"] for x in result["items"] if x["observed"]]
            check(measurements and len(measurements[0]["signals"]) == 2, "Missing signals")
    print(
        "Read-only manual examples resolved project, field, track and two-channel measurements.", flush=True
    )

    destination = work / "agent-results"
    roots = ["--projects", destination, "--inputs", work, "--allow-run", "--max-workers", "2"]

    def tool(name, **params):
        return run(installed, [*roots, "call", name, "--stdin"], params)["result"]

    source = tool("guv_inspect", source=microscopy.name)
    check(source["frames_first_field"] == 5 and source["primary_channel"] == 2, "Agent source")
    job = dict(
        request_id="sample-trial",
        source=microscopy.name,
        locator_channel=1,
        primary_channel=2,
        pixel_um=0.2,
        candidate_mode="free_outline",
        detection_policy="quantity",
        clear_only=False,
        drift_tracking=True,
        split_detection=True,
    )
    ticket = tool("guv_analyze", **job)
    again = tool("guv_analyze", **job)
    check(ticket["job"] == again["job"] and again["reused"], "Job replay")

    def wait(ticket, length):
        end = time.monotonic() + 180
        while time.monotonic() < end:
            reply = tool("guv_job", job=ticket["job"])
            if reply["status"] not in {"queued", "running", "cancelling"}:
                check(reply["status"] == "succeeded", str(reply))
                folder = destination / reply["project"]
                check(
                    folder.resolve().is_relative_to(destination)
                    and validate(folder)["totals"]["frames"] == length,
                    "Agent analysis",
                )
                check(not (folder / "正式统计").exists(), "Agent unexpectedly confirmed statistics")
                return folder
            time.sleep(0.5)
        raise TimeoutError(ticket["job"])

    trial = wait(ticket, 3)
    full = wait(tool("guv_extend_trial", project=trial.name, request_id="sample-full"), 5)
    check(trial.exists() and full != trial, "Original trial replaced")
    for kind, minimum in (("links", 4), ("splits", 6)):
        audit = tool("guv_motion", project=full.name, kind=kind)
        check(
            audit["enabled"] and audit["available"] and audit["minimum_frames"] == minimum
            and bool(audit["fields_too_short"]) == (minimum > 5)
            and audit["total"] == 0,
            f"Unexpected {kind} audit on a stable 5-frame sequence",
        )
    for table in ("逐帧GUV实测明细.csv", "多通道荧光实测.csv", "逐球初步统计.csv"):
        check(
            digest(full / "results" / table) == digest(formal / "results" / table),
            "Agent and desktop disagree: " + table,
        )
    print("Verified Agent CLI, MCP, read-only scope, trial, retry and full analysis.", flush=True)


def verify_interrupted_install(setup, install, work):
    """The actual installer must reject a running Agent and restore the old app on metadata failure."""
    app = install / "app"
    prior_id = app.stat().st_ino
    report = work / "upgrade-guard.txt"
    cmd = [setup, "--quiet", "--target", install, "--report", report]
    env = dict(os.environ, LOCALAPPDATA=str(work / "profile"), MPLCONFIGDIR=str(work / "mpl"))
    with subprocess.Popen(
        [str(app / AGENT_ENTRY), "--projects", str(work), "mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=work,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as agent:
        try:
            refusal = call(cmd, work)
            check(
                agent.poll() is None and refusal.returncode and "GUV Agent" in report.read_text("utf-8-sig"),
                "Installer did not detect a running local Agent",
            )
        finally:
            agent.communicate(timeout=60)
    marker = install / ".guv-studio-install"
    before = marker.read_bytes()
    with _lock_installer(marker):
        failed = call(cmd, work)
    check(
        failed.returncode and "Replace" in report.read_text("utf-8-sig"), "Failed to simulate a locked marker"
    )
    check(
        app.stat().st_ino == prior_id
        and marker.read_bytes() == before
        and not [p for p in install.glob(".guv-*") if p != marker],
        "Rollback did not restore the prior installation",
    )
    print("Running Agent guard and locked-marker rollback passed.", flush=True)


def verify_guides(bundle, resources):
    for name in ("使用说明.html", "Guide.html", "给AI的说明.md", "GUV-Agent-Quickstart.md"):
        original = Path(__file__).resolve().parents[1] / "viewer" / name
        check(digest(original) == digest(resources / "viewer" / name), "Stale in-app guide")
        if bundle is not None:
            check(digest(original) == digest(bundle / name), "Stale top-level guide")
    print("Verified bundled offline manual and AI instructions.", flush=True)


def verify(release, work, previous=None):
    if sys.platform == "darwin" and release.suffix == ".app":
        if previous:
            raise ValueError("--previous applies only to Windows installers")
        verify_guides(None, release / "Contents" / "Resources")
        executables = release / "Contents" / "MacOS"
        desktop, agent = executables / "GUV Studio", executables / "GUV Agent"
        audit = verify_analysis(work, desktop, desktop, agent, agent)
        print("Verified macOS application bundle", audit, flush=True)
        return
    version = release_version()
    stem = "GUVStudio-" + version
    new = release / (stem + "-Setup-x64.exe")
    zipped = release / (stem + "-Portable-x64.zip")
    names = {}
    for line in (release / (stem + "-SHA256.txt")).read_text("ascii").splitlines():
        value, name = line.split("  ", 1)
        check(Path(name).name == name and name not in names, "Invalid checksum entry")
        names[name] = value
        check(digest(release / name) == value, "Checksum mismatch: " + name)
    alias = "GUVStudio-Setup-x64.exe"
    check(
        set(names) == {new.name, zipped.name, alias} and names[alias] == names[new.name], "Unexpected release"
    )
    verify_installer(new)
    portable = work / "便携版"
    with ZipFile(zipped) as archive:
        check(
            archive.testzip() is None
            and all((portable / n).resolve().is_relative_to(portable) for n in archive.namelist()),
            "Invalid portable archive",
        )
        archive.extractall(portable)
    verify_guides(portable, portable / "_internal")
    check_distribution(portable)
    verify_installer(new, portable)
    # Verify both a new installation or upgrade and a rejection of unrelated directories.
    other = work / "未注册的目录"
    (other / "app").mkdir(parents=True)
    sentinel = other / "app" / "keep.txt"
    sentinel.write_bytes(b"preserve")
    refusal = call([new, "--quiet", "--target", other, "--report", work / "refused.txt"], work)
    check(
        refusal.returncode and sentinel.read_bytes() == b"preserve" and not (other / "app" / ENTRY).exists(),
        "Unrelated app directory was modified",
    )
    install = work / "独立安装"
    install.mkdir()
    keep = install / "keep.txt"
    keep.write_bytes(b"outside-the-application")
    for i, exe in enumerate(([previous] if previous else []) + [new]):
        report = work / f"install-{i}.txt"
        cmd = [exe, "--quiet", "--target", install, "--report", report]
        if i and exe == new:
            with subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(1.2)"],
                creationflags=subprocess.CREATE_NO_WINDOW,
            ) as parent:
                started = time.monotonic()
                command = call([*cmd, "--update-from", parent.pid], work)
                check(
                    parent.poll() is not None and time.monotonic() - started >= 1.0,
                    "Did not wait for previous version",
                )
        else:
            command = call(cmd, work)
        check(
            command.returncode == 0
            and report.read_text("utf-8-sig") == "OK"
            and (install / "app" / ENTRY).is_file(),
            f"Installer failed {exe.name} with {command.returncode}",
        )
        check(
            keep.read_bytes() == b"outside-the-application"
            and not [p for p in install.glob(".guv-*") if p.name != ".guv-studio-install"],
            "Upgrade cleanup failed",
        )
        print("Installed", (install / ".guv-studio-install").read_text("utf-8-sig"), flush=True)
    check(
        (install / ".guv-studio-install").read_text("utf-8-sig").strip() == "GUVStudio " + version,
        "Wrong version",
    )
    marker = install / ".guv-studio-install"
    saved_marker = marker.read_bytes()
    try:
        for older in ("GUVStudio 9999.99.99", "not an installation"):
            marker.write_text(older, "utf-8-sig")
            refused = call(
                [new, "--quiet", "--target", install, "--report", work / "refused-upgrade.txt"], work
            )
            check(
                refused.returncode and marker.read_text("utf-8-sig") == older, "Invalid upgrade was accepted"
            )
    finally:
        marker.write_bytes(saved_marker)
    check(keep.read_bytes() == b"outside-the-application", "User files changed")
    verify_guides(install / "app", install / "app/_internal")
    verify_interrupted_install(new, install, work)
    copies = members(install / "app")
    expected = members(portable)
    check(
        copies.keys() == expected.keys() and all(digest(p) == digest(copies[k]) for k, p in expected.items()),
        "Installed files differ from portable",
    )
    audit = verify_analysis(
        work, install / "app" / ENTRY, portable / ENTRY, install / "app" / AGENT_ENTRY, portable / AGENT_ENTRY
    )
    print("Verified installed and portable copies", len(copies), "files", audit, flush=True)


def verify_analysis(work, desktop, portable_desktop, agent, portable_agent):
    # This exercises the actual frozen worker entry point and TIFF decoder.
    microscopy = work / "样例.ome.tif"
    y, x = np.indices((204, 300))
    images = np.full((5, 2, 204, 300), 100, np.uint16)
    for t, (rim, inside) in enumerate(images):
        for xc, yc, radius in [(60, 70, 28), (165, 89, 25), (245, 136, 33)]:
            dist = np.hypot(x - xc - t // 2, y - yc)
            rim += np.rint(3900 * np.exp(-0.5 * ((dist - radius) / 1.4) ** 2)).astype(np.uint16)
            inside[dist < radius - 3] = 3000 - 500 * t
    tifffile.imwrite(
        microscopy,
        images,
        metadata={"axes": "TCYX", "Channel": {"Name": ["At647", "EGFP"]}},
        photometric="minisblack",
        ome=True,
        compression="lzw",
    )
    source = dict(path=str(microscopy), egfp=1, membrane=0, locator_channel=0, z=0, pixel_um=0.2)
    strategy = dict(candidate_mode="free_outline", detection_policy="quantity")
    ranges = {"µm": [0, 0]}
    trial = batch(
        desktop,
        work,
        "trial",
        dict(
            task="simple_smart",
            sources=[source],
            destination=str(work / "results"),
            workers=2,
            trial_frames=3,
            strategy=strategy,
            ranges=ranges,
            clear_only=False,
        ),
    )
    check(validate(trial)["totals"]["frames"] == 3, "Preview length")
    full = batch(
        portable_desktop,
        work,
        "full",
        dict(
            task="simple_apply",
            project=str(trial),
            settings=dict(
                action="full",
                ranges=ranges,
                clearOnly=False,
                trackingFit="recommended",
                trialFrames=None,
                workers=2,
            ),
        ),
    )
    check(validate(full)["totals"]["frames"] == 5, "Full project length")
    same = batch(
        desktop,
        work,
        "reuse",
        dict(
            task="simple_apply",
            project=str(full),
            settings=dict(
                action="full",
                ranges=ranges,
                clearOnly=False,
                trackingFit="recommended",
                trialFrames=None,
                workers=2,
            ),
        ),
    )
    check(same == full, "Duplicate unchanged project created")
    formal = batch(desktop, work, "confirm", dict(task="simple_confirm", project=str(full)))
    audit = validate(formal)
    check(audit["totals"]["selected"] > 0 and not (full / "正式统计").exists(), "Unexpected confirmation")
    check((formal / "review_data.js").is_file(), "Missing review script")
    for folder in (trial, full, formal):
        for name in ("使用说明.html", "Guide.html", "给AI的说明.md", "数据简表.html",
                     "metric_export.js", "metric_export.css", "ui_locale.js", "review_nav.js",
                     "ui_words.js", "review_words.js", "workspace_ui.css"):
            original = Path(__file__).resolve().parents[1] / "viewer" / name
            check(digest(original) == digest(folder / name), "Missing offline project help")
    check("../数据简表.html" in (formal / "正式统计/index.html").read_text("utf8"), "Missing metrics link")
    check("单球统计.html" in (formal / "正式统计/index.html").read_text("utf8"), "Missing per-track summary link")
    check("track-stats" in (formal / "单球原图与轨迹.html").read_text("utf8"), "Missing track statistics")
    check("custom-export" in (full / "单球原图与轨迹.html").read_text("utf8"), "Missing custom export")
    verify_agent(agent, portable_agent, work, microscopy, formal)
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--previous", type=Path, help="Earlier compatible installer")
    parser.add_argument("--keep-in", type=Path, help="New test directory. Do not remove on success.")
    options = parser.parse_args()
    earlier = options.previous.resolve() if options.previous else None
    if options.keep_in:
        folder = options.keep_in.resolve()
        folder.mkdir(parents=True, exist_ok=False)
        verify(options.release.resolve(), folder, earlier)
    else:
        with tempfile.TemporaryDirectory(prefix="guv-release-") as scratch:
            verify(options.release.resolve(), Path(scratch).resolve(), earlier)
