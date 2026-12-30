"""GUV Agent command line. All machine output is UTF-8 JSON, diagnostics go to stderr."""

import argparse
import sys
from pathlib import Path

from guvstudio import __version__
from guvstudio.agent import API_VERSION, jobs
from guvstudio.agent.access import Scope
from guvstudio.agent.guide import guide
from guvstudio.agent.protocol import LIMIT, decode, encode, serve
from guvstudio.agent.tools import call, catalog


def main(argv=None):
    parser = argparse.ArgumentParser(prog="GUV Agent", description=__doc__)
    parser.add_argument(
        "--version", action="version", version=f"GUV Studio {__version__} / agent API {API_VERSION}"
    )
    parser.add_argument(
        "--projects",
        type=Path,
        default=Path.home() / "Documents" / "GUV分析结果",
        help="Parent folder of GUV projects. Defaults to Documents/GUV分析结果.",
    )
    parser.add_argument(
        "--inputs", type=Path, help="Optional authorized image root for inspection and analysis"
    )
    parser.add_argument(
        "--allow-run", action="store_true", help="Allow new local jobs under the specified roots"
    )
    parser.add_argument(
        "--max-workers", type=int, default=4, help="Upper limit for each new analysis (1 to 32)"
    )
    parser.add_argument(
        "--only-project",
        action="append",
        default=[],
        metavar="NAME",
        help="Read only this project under --projects. Repeat for multiple projects. Disables jobs and inputs.",
    )
    parser.add_argument(
        "--edit-experiment",
        metavar="NAME",
        help="Allow record edits for this one project only. No analysis jobs, inputs or other projects.",
    )
    actions = parser.add_subparsers(dest="action", required=True, metavar="{guide,tools,call,mcp}")
    actions.add_parser("guide", help="Show scope-aware examples and measurement conventions as JSON")
    actions.add_parser("tools", help="Print available tools and their JSON schemas")
    operation = actions.add_parser("call", help="Call a single tool")
    operation.add_argument("name")
    params = operation.add_mutually_exclusive_group()
    params.add_argument("--json", help="Arguments as JSON. Default is an empty object.")
    params.add_argument("--stdin", action="store_true", help="Read a UTF-8 argument object from stdin")
    params.add_argument("--file", type=Path, help="Read a local UTF-8 JSON argument file")
    actions.add_parser("mcp", help="Start an MCP stdio server. No network listener.")
    actions.add_parser("worker").add_argument("job")
    options = parser.parse_args(argv)
    try:
        scope = Scope(
            options.projects,
            options.inputs,
            options.allow_run,
            options.max_workers,
            tuple(options.only_project),
            options.edit_experiment,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if options.action == "worker":
        return jobs.worker(scope, options.job)
    if sys.stdout is None:
        raise SystemExit("Use GUV Agent.exe for console commands.")
    if options.action == "mcp":
        return serve(scope, sys.stdin.buffer, sys.stdout.buffer)
    try:
        if options.action == "guide":
            value = guide(scope)
        elif options.action == "tools":
            value = dict(ok=True, **catalog(scope))
        else:
            if options.file is not None:
                with options.file.open("rb") as stream:
                    raw = stream.read(LIMIT + 1)
            elif options.stdin:
                raw = sys.stdin.buffer.read(LIMIT + 1)
            else:
                raw = (options.json if options.json is not None else "{}").encode("utf8")
            value = call(scope, options.name, decode(raw))
        response = encode(value)
    except (OSError, UnicodeError, ValueError, RecursionError):
        value = dict(
            ok=False,
            api_version=API_VERSION,
            error=dict(code="bad_data", message="无效的 UTF-8 JSON 参数、输入文件或结果。"),
        )
        response = encode(value)
    sys.stdout.buffer.write(response)
    sys.stdout.buffer.flush()
    return 0 if value.get("ok") else 1
