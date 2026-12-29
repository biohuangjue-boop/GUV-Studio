"""Repeatable Windows source, GUI and optional release checks. Nothing is written to real user settings."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("--cache", type=Path, default=root.parent / ".guv_build")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--skip-ui", action="store_true")
    parser.add_argument("--bench", action="store_true")
    args = parser.parse_args()
    if args.previous and not args.release:
        parser.error("--previous requires --release")
    with tempfile.TemporaryDirectory(prefix="guv-tests-") as temp:
        env = dict(os.environ)
        for key in ("PYTHONHOME", "PYTHONPATH", "GUV_REVIEW_SOURCE", "GUV_REVIEW_BENCH"):
            env.pop(key, None)
        env.update(
            LOCALAPPDATA=temp,
            MPLCONFIGDIR=str(Path(temp) / "mpl"),
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            NODE_PATH=str(args.cache.resolve() / "review_ui_deps/node_modules"),
        )
        if args.bench:
            env["GUV_REVIEW_BENCH"] = "1"

        def run(*argv):
            print("+", subprocess.list2cmdline(list(map(str, argv))), flush=True)
            subprocess.run(argv, env=env, cwd=root, check=True)

        python = [sys.executable, "-B", "-X", "utf8"]
        run(*python, "-m", "unittest", "discover", "-s", "tests", "-p", "test*.py")
        run(*python, "tests/start_e2e.py")
        run(*python, "tests/start_recovery.py")
        if not args.skip_ui:
            run("node", "--max-old-space-size=64", "--test", "tests/review_data.test.cjs")
            run(
                "node", "--test", "tests/review_ui_workspace.test.cjs", "tests/manual.test.cjs",
                "tests/contour_editor.test.cjs", "tests/library_ui.test.cjs",
                "tests/template_ui.test.cjs", "tests/experiment_review.test.cjs",
                "tests/membrane_profile.test.cjs", "tests/motion_ui.test.cjs",
                "tests/review_drafts.test.cjs", "tests/signal_exports.test.cjs", "tests/review_stream.test.cjs",
                "tests/shape_report.test.cjs", "tests/fixed_shape.test.cjs", "tests/morphometry.test.cjs",
            )
        if args.project:
            run(*python, "tests/verify_project.py", args.project.resolve())
        if args.release:
            previous = ["--previous", args.previous.resolve()] if args.previous else []
            run(*python, "tests/verify_release.py", args.release.resolve(), *previous)
    print("GUV Studio checks passed.", flush=True)


if __name__ == "__main__":
    main()
