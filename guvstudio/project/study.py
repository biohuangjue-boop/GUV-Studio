"""Read and write the offline viewer's data without executing JavaScript."""

import json
import re


def read_study(path):
    body = path.read_text(encoding="utf-8-sig")
    header = re.match(r"\s*window\.GUV_STUDY\s*=\s*", body)
    if not header:
        raise ValueError("无法识别离线项目的数据格式")
    study, end = json.JSONDecoder().raw_decode(body, header.end())
    if body[end:].strip() not in ("", ";"):
        raise ValueError("离线项目数据末尾有无法识别的内容")
    return study


def write_study(path, study, check):
    """Emit the same compact JSON while only serializing one frame at a time."""
    if "confirmedRoster" in study and (study.get("simpleAnalysis") or {}).get("stage") != "confirmed":
        # Review copies can reuse the input data but never a prior confirmed selection.
        study = {k: v for k, v in study.items() if k != "confirmedRoster"}
    encode = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode
    with path.open("w", encoding="utf8") as output:

        def write_mapping(mapping, list_key, write_item):
            output.write("{")
            for index, (key, value) in enumerate(mapping.items()):
                if index:
                    output.write(",")
                output.write(encode(key))
                output.write(":")
                if key == list_key:
                    output.write("[")
                    for i, item in enumerate(value):
                        if i:
                            output.write(",")
                        write_item(item)
                    output.write("]")
                else:
                    output.write(encode(value))
            output.write("}")

        def write_frame(frame):
            check()
            output.write(encode(frame))

        output.write("window.GUV_STUDY=")
        write_mapping(study, "fields", lambda field: write_mapping(field, "frames", write_frame))
        output.write(";\n")
    if path.name == "study.js" and path.parent.name == "data":
        from guvstudio.project.offline import prepare_offline

        prepare_offline(path.parent.parent, check)
    if study.get("simpleAnalysis") and path.name == "study.js":
        from guvstudio.review.plan import save_context

        save_context(path, study)
