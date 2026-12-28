"""Run against a local manifest, keeping labels entirely outside the model's input."""
import argparse
import hashlib
import json
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import local

from guvstudio.records import client, convert, document, pdf


current = local()
post = client._post


def measured_post(*args):
    stats = current.stats
    stats["calls"] += 1
    response = post(*args)
    usage = response.get("usage", {})
    stats["input"] += (usage.get("input_tokens", usage.get("prompt_tokens", 0)) + usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0))
    stats["output"] += usage.get("output_tokens", usage.get("completion_tokens", 0))
    return response


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def run(case, root, out, mode):
    path = root / case["file"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != case["sha256"]:
        raise ValueError("PDF hash mismatch")
    folder = out / path.stem
    folder.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    stats = {"mode": mode, "calls": 0, "input": 0, "output": 0}
    current.stats = stats
    try:
        text = None
        if mode == "plain":
            if not pdf.extract_text(path)[0]:
                stats["status"] = "unreadable"
                return
        else:
            pages = document.read(path)
            save(folder / "document.json", pages)
            if not any(p["readable"] for p in pages):
                stats["status"] = "unreadable"
                return
            text = document.markdown(pages)
            (folder / "document.md").write_text(text, encoding="utf8")
        if mode in ("sdk", "compact"):
            from guvstudio.records.autonomous import extract
            doc = extract(path, pages=pages, stats=stats, compact=mode == "compact")
        else:
            doc = convert.convert_pdf(path, text=text)
        save(folder / "result.json", doc)
        stats["status"] = "ok"
    except Exception as exc:
        stats["status"] = type(exc).__name__
        if isinstance(exc, client.ApiError):
            print(str(exc)[:160], flush=True)
    finally:
        stats["seconds"] = round(time.monotonic() - start, 2)
        save(folder / "stats.json", stats)
        print(path.stem[:8], stats, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--pdf-dir", type=Path, help="Directory containing local PDFs")
    parser.add_argument("mode", choices=["sdk", "compact", "grid", "plain"])
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    cases = json.loads(args.manifest.read_text())
    root = args.pdf_dir or args.manifest.resolve().parent.parent / "inputs"
    client._post = measured_post
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda c: run(c, root, args.out, args.mode), cases))
