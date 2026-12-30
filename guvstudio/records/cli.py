"""实验记录 Agent 命令行。人读的输出走 stdout，异常走标准错误并返回非零。"""

import argparse
import json
import sys
from pathlib import Path

from guvstudio.records import client, convert, schema, submission, workflow
from guvstudio.records.schema import SPEC, leaf_index, spec_prompt

RECORD_FILE = "实验记录.json"


def main(argv=None):
    try:
        return execute(argv)
    except (client.ApiError, OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        print("未完成：" + str(exc), file=sys.stderr)
        return 1


def execute(argv=None):
    parser = argparse.ArgumentParser(prog="guvstudio.records", description=__doc__)
    parser.add_argument("--model", help=f"模型名，默认取环境变量或 {client.DEFAULT_MODEL}")
    parser.add_argument("--timeout", type=int, default=40, help="单次请求超时秒数")
    actions = parser.add_subparsers(dest="action", required=True)

    make = actions.add_parser("convert", help="读 PDF 并生成实验记录 JSON")
    make.add_argument("pdf", type=Path)
    make.add_argument("-o", "--out", type=Path, help="输出路径，默认与 PDF 同名 .json")
    make.add_argument("--sdk", action="store_true", help="使用 Claude Agent SDK 自主读取表格")
    make.add_argument("--verify", action="store_true", help="再跑一轮自检，代价是多一次调用")
    make.add_argument(
        "--only",
        nargs="+",
        metavar="小节",
        help="只重抽这几节，例如 --only 内相 成像。小节名见 convert 的进度输出",
    )
    make.add_argument("--into", type=Path, help="把这次抽到的内容并进已有记录，保留已手工填写的字段")
    make.add_argument("--quiet", action="store_true", help="只打印输出路径")

    protocol = actions.add_parser("protocol", help="从记录 JSON 导出可读 Markdown 核对稿")
    protocol.add_argument("record", type=Path)
    protocol.add_argument("-o", "--out", type=Path)
    protocol.add_argument("--sdk", action="store_true", help="将结构化记录、疑点和补充发送至 Anthropic 兼容接口撰写整篇 Markdown")

    actions.add_parser("fields", help="打印字段清单")

    gaps = actions.add_parser("gaps", help="列出还缺哪些必填条件")
    gaps.add_argument("record", type=Path)
    gaps.add_argument("--json", action="store_true", help="按 JSON 输出，便于程序读取")

    exempt = actions.add_parser("exempt", help="填写不适用原因，传入空字符串可撤回")
    exempt.add_argument("record", type=Path)
    exempt.add_argument("path", choices=sorted(submission.OPTIONAL))
    exempt.add_argument("reason")

    put = actions.add_parser("set", help="手工补条件，路径写成 groups[2].atp_ul")
    put.add_argument("record", type=Path)
    put.add_argument("updates", nargs="+", metavar="路径=取值")

    show = actions.add_parser("show", help="按可读格式打印记录")
    show.add_argument("record", type=Path)
    show.add_argument("--json", action="store_true")

    draft = actions.add_parser("draft", help="从 PDF 创建离线草稿")
    draft.add_argument("pdf", type=Path)
    draft.add_argument("-o", "--out", type=Path, required=True)
    submit = actions.add_parser("submit", help="确认记录并绑定原图")
    submit.add_argument("record", type=Path)
    submit.add_argument("--pdf", type=Path, required=True)
    submit.add_argument("--input", action="append", required=True, type=Path)
    submit.add_argument("--group", action="append", required=True)
    submit.add_argument("--confirm", action="store_true", required=True)
    bind = actions.add_parser("attach", help="凭已提交的版本号补录有原图登记的旧项目")
    bind.add_argument("record_id")
    bind.add_argument("project", type=Path)

    options = parser.parse_args(argv)
    if options.action == "draft":
        convert.save(submission.draft(options.pdf), options.out)
        print(options.out)
        return 0
    if options.action == "attach":
        submission.attach(options.project, options.record_id)
        print(options.project)
        return 0
    if options.action == "fields":
        print(spec_prompt())
        return 0
    if options.action == "convert":
        into = workflow.unpack(json.loads(options.into.read_text(encoding="utf-8-sig"))) if options.into else None
        if into and "record" not in into:
            raise ValueError("新版记录请在桌面编辑器中修改，禁止使用旧版覆盖。")
        if options.sdk:
            from guvstudio.records.autonomous import extract
            if options.verify or options.only:
                raise ValueError("--sdk 独立处理整份记录，不支持 --only 或 --verify")
            document = extract(options.pdf, model=options.model, into=into,
                               on_chunk=None if options.quiet else lambda t: print(t, file=sys.stderr))
        else:
            document = convert.convert_pdf(
                options.pdf,
                model=options.model,
                timeout=options.timeout,
                verify=options.verify,
                on_chunk=(None if options.quiet else (lambda title: print("抽取中：" + title, file=sys.stderr))),
                only=options.only,
                into=into,
            )
        out = options.out or options.into or options.pdf.with_suffix(".实验记录.json")
        saved, backup = convert.save(document, out)
        if options.quiet:
            print(saved)
        else:
            _report(document, saved)
            if backup.exists():
                print(f"上一版已备份为 {backup.name}")
        return 0
    document = workflow.unpack(json.loads(options.record.read_text(encoding="utf-8-sig")))
    if "record" not in document and options.action != "submit":
        from .native import check
        if options.action == "show":
            print(json.dumps(document, ensure_ascii=False, indent=2))
            return 0
        if options.action == "gaps":
            try:
                check(document, complete=True)
                gaps = []
            except ValueError as exc:
                gaps = [str(exc)]
            print(json.dumps(dict(ok=True, gaps=gaps), ensure_ascii=False) if options.json else "\n".join(gaps))
            return 2 if gaps else 0
        if options.action == "protocol" and options.sdk:
            import asyncio
            from .reverse import generate
            endpoint = next(c for c in client.endpoints(options.model) if c["dialect"] == "anthropic")
            md, _ = asyncio.run(generate(document, endpoint))
            out = options.out or options.record.with_suffix(".protocol.md")
            with out.open("x", encoding="utf-8") as stream:
                stream.write(md)
            print(out)
            return 0
        raise ValueError("新版记录请在桌面编辑器中补录，导出 Protocol 请用 --sdk。")
    if options.action == "protocol":
        from guvstudio.records import narrative
        out = options.out or options.record.with_suffix(".protocol.md")
        checks = narrative.write(document, out, sdk=options.sdk, model=options.model)
        for warning in checks:
            print("待核对 " + warning, file=sys.stderr)
        print(out)
        return 0
    if options.action == "submit":
        from guvstudio.imaging.intake import inspect_inputs
        from guvstudio.imaging.media import IMAGE_EXTENSIONS

        sources = []
        for item in options.input:
            files = [p for p in item.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS] if item.is_dir() else [item]
            rows, errors = inspect_inputs(files, series=item.is_dir())
            if errors or len(rows) != 1:
                raise ValueError("无法确定输入图像或序列。")
            sources.append(rows[0].source)
        print(submission.submit(document, options.pdf, sources, options.group, confirmed=options.confirm))
        return 0
    submission.check_shape(document)
    document["gaps"] = schema.list_gaps(document)
    if options.action == "exempt":
        reasons = document.setdefault("not_applicable", {})
        if options.reason.strip():
            if convert._dig(document["record"], options.path) not in (None, []):
                raise ValueError("已有取值，请先核对。")
            reasons[options.path] = options.reason.strip()
        else:
            reasons.pop(options.path, None)
        document["gaps"] = schema.list_gaps(document)
        convert.save(document, options.record)
        _print_gaps(document["gaps"])
        return 2 if document["gaps"] else 0
    if options.action == "gaps":
        gaps = document["gaps"]
        if options.json:
            print(json.dumps(dict(ok=True, gaps=gaps), ensure_ascii=False))
        else:
            _print_gaps(gaps)
        return 0 if not gaps else 2
    if options.action == "set":
        updates = {}
        for item in options.updates:
            if "=" not in item:
                parser.error(f"缺少等号：{item}")
            path, value = item.split("=", 1)
            updates[path.strip()] = value
        problems = convert.apply_manual(document, updates)
        if problems:
            raise ValueError("；".join(problems))
        saved, backup = convert.save(document, options.record)
        remaining = document.get("gaps") or []
        print(f"已写入 {saved}，还缺 {len(remaining)} 项必填条件。")
        if backup.exists():
            print(f"上一版已备份为 {backup.name}")
        _print_gaps(remaining)
        return 0 if not remaining else 2
    if options.action == "show":
        print(
            json.dumps(document, ensure_ascii=False, indent=2)
            if options.json
            else render_markdown(document)
        )
        return 0
    return 1


def _report(document, out):
    record = document.get("record") or {}
    filled = len(document.get("sources") or {})
    gaps = document.get("gaps") or []
    print(f"已写入 {out}")
    print(f"来源：{document.get('origin', {}).get('file')}（读取方式 {document.get('origin', {}).get('mode')}）")
    print(f"回填字段 {filled} 项，待手工补充 {len(gaps)} 项。")
    title = (record.get("meta") or {}).get("title")
    if title:
        print(f"标题：{title}")
    _print_gaps(gaps)
    for path in document.get("unverified") or []:
        print(f"没有原文支撑，请核对：{path}")
    for item in document.get("ambiguities") or []:
        print(f"待确认 {item.get('path')}：{item.get('reason')}")
    for warning in document.get("warnings") or []:
        print("提示：" + warning, file=sys.stderr)


def _print_gaps(gaps):
    if not gaps:
        print("必填条件已齐。")
        return
    print("需要手工补充：")
    for gap in gaps:
        unit = f"（{gap['unit']}）" if gap.get("unit") else ""
        rows = f" 行 {gap['rows']}" if gap.get("rows") else ""
        print(f"- {gap['path']}{unit} {gap.get('label')}{rows}")
        if gap.get("hint"):
            print(f"    说明：{gap['hint']}")
    print("补齐示例：python -m guvstudio.records set 记录.json incubation.temperature_c=37")


def render_markdown(document):
    record = document.get("record") or {}
    index = leaf_index()
    out = ["# 实验记录", ""]
    for section, node in SPEC.items():
        body = record.get(section)
        if node.get("type") == "list":
            out.append(f"## {node['label']}")
            for row_index, row in enumerate(body or []):
                out.append(f"- 第 {row_index} 组")
                for key, value in row.items():
                    label = node["item"]["fields"].get(key, {}).get("label", key)
                    if value not in (None, ""):
                        out.append(f"  - {label}：{_value(value, f'{section}[].{key}', index)}")
            out.append("")
            continue
        if not isinstance(body, dict):
            if body not in (None, ""):
                out.append(f"## {node['label']}\n{body}\n")
            continue
        lines = []
        for key, value in body.items():
            child = node["fields"].get(key, {})
            path = f"{section}.{key}"
            if child.get("type") == "list":
                if value:
                    lines.append(f"- {child['label']}")
                    for row in value:
                        cells = [
                            f"{child['item']['fields'].get(k, {}).get('label', k)}={_value(v, f'{path}[].{k}', index)}"
                            for k, v in row.items()
                            if v not in (None, "")
                        ]
                        lines.append("  - " + "，".join(cells))
                continue
            if isinstance(child, dict) and "fields" in child:
                if isinstance(value, dict):
                    cells = [
                        f"{sub['label']}={_value(value.get(k), f'{path}.{k}', index)}"
                        for k, sub in child["fields"].items()
                        if value.get(k) not in (None, "")
                    ]
                    if cells:
                        lines.append(f"- {child['label']}：" + "，".join(cells))
                continue
            if value not in (None, ""):
                lines.append(f"- {child.get('label', key)}：{_value(value, path, index)}")
        if lines:
            out.append(f"## {node['label']}")
            out.extend(lines)
            out.append("")
    gaps = document.get("gaps") or []
    if gaps:
        out.append("## 待补充")
        out.extend(f"- {gap.get('label')}（{gap.get('path')}）" for gap in gaps)
    for item in document.get("ambiguities") or []:
        out.append(f"- 待确认 {item.get('path')}：{item.get('reason')}")
    return "\n".join(out).rstrip() + "\n"


def _value(value, path, index):
    unit = index.get(path, {}).get("unit")
    if isinstance(value, list):
        return "；".join(str(row) for row in value)
    if isinstance(value, dict):
        return "，".join(f"{k}={v}" for k, v in value.items() if v not in (None, ""))
    if isinstance(value, bool):
        return "是" if value else "否"
    return f"{value} {unit}" if unit else str(value)


if __name__ == "__main__":
    raise SystemExit(main())
