"""Isolated API runs, with no access to previous answers or gold labels as input."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from guvstudio.records import intake, submission


def run(path, out, ocr):
    folder = out / path.stem
    folder.mkdir(parents=True, exist_ok=False)
    text = intake.read_pdf(path)
    if not text and ocr:
        text = (ocr / (path.stem + ".txt")).read_text()
    (folder / "source.txt").write_text(text)
    def trace(i, doc):
        (folder / f"response-{i}.json").write_bytes(submission.encode(doc))
    result = intake.extract(path, text, trace)
    (folder / "result.json").write_bytes(submission.encode(result))
    print(path.stem[:8], "ok", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--ocr", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda p: run(p, args.out, args.ocr), sorted(args.inputs.rglob("*.pdf"))))
