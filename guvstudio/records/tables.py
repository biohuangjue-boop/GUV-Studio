"""Recover structured measurements from labelled rows and transposed tables."""
import re
from collections import defaultdict

from guvstudio.records.schema import coerce, list_gaps, path_in_sections, walk_spec

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"


def unit(text):
    return text.replace("μ", "µ").replace("uL", "µL").replace("ul", "µL").replace("µl", "µL")


def measured(text, field):
    match = re.fullmatch(rf"({NUMBER})\s*(\S+)", text.strip())
    if not match or unit(match[2]) != field.get("unit"):
        return None
    return coerce("", match[1], field)[0]


def pages(text):
    for page in re.split(r"\f|【第\s*\d+\s*页】", text):
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        if lines:
            yield lines


def declarations(lines, spec, fields):
    """Gather name (value unit) declarations only in a labelled section."""
    active = False
    for line in lines:
        if line.rstrip(":： ").casefold() in spec["sections"]:
            active = True
            continue
        if active:
            match = re.fullmatch(r"([^\s()]+)\s*\(([^()]+)\)", line)
            if not match:
                active = False
                continue
            for key in spec.get("attributes", ()):
                value = measured(match[2], fields[key])
                if value is not None:
                    yield match[1], key, value, line


def cells(line):
    if "|" in line or "\t" in line:
        return [cell.strip() for cell in re.split(r"[|\t]", line.strip("|"))]
    return line.split()


def transposed(lines, spec, fields, anchors):
    """Only a single, complete series of explicit measurements is unambiguous."""
    key = spec.get("measure")
    if not key:
        return
    for i, line in enumerate(lines[:-1]):
        head, *names = cells(line)
        keys = [n.casefold() for n in names]
        if head.casefold() not in spec["axes"] or len(anchors.intersection(keys)) < 2:
            continue
        if not all(keys) or len(set(keys)) != len(keys):
            continue
        row = lines[i + 1]
        if i + 2 < len(lines) and re.match(r"^\S+[\s|]+[-+]?\d", lines[i + 2]):
            continue
        normalized = re.sub(r"(?<=\d)\s+(?=[µμu]?[a-zA-Z]+(?:\s|$))", "", row)
        label, *raw = cells(normalized)
        if not label:
            continue
        note = ""
        if raw and re.fullmatch(r"[x×X]\d+", raw[-1]):
            note = raw.pop()
        values = [measured(item, fields[key]) for item in raw]
        if len(names) != len(values) or None in values:
            continue
        yield names, key, values, line + "\n" + row, note


def labelled(lines, spec, fields):
    """Require unique known headings and explicit units (in the heading or cell)."""
    aliases = {alias.casefold(): key for key, names in spec["columns"].items() for alias in names}
    for i, line in enumerate(lines[:-1]):
        columns = []
        for cell in cells(line):
            match = re.fullmatch(r"([^()]+?)(?:\(([^()]+)\))?", cell)
            key = aliases.get(match[1].strip().casefold()) if match else None
            if not key or (match[2] and unit(match[2]) != fields[key].get("unit")):
                break
            columns.append((key, match[2]))
        else:
            keys = [key for key, _ in columns]
            if spec["id"] not in keys or len(keys) < 2 or len(set(keys)) != len(keys):
                continue
            for row in lines[i + 1:]:
                values = cells(row)
                if len(values) != len(columns) or not all(values):
                    break
                name = values[keys.index(spec["id"])]
                data = []
                for (key, declared), raw in zip(columns, values, strict=True):
                    if key == spec["id"]:
                        continue
                    value = measured(raw, fields[key])
                    if value is None and declared and re.fullmatch(NUMBER, raw):
                        value = coerce(key, raw, fields[key])[0]
                    if value is None:
                        break
                    data.append((name, key, value, line + "\n" + row))
                else:
                    yield from data
                    continue
                break


def reconcile(document, text, sections=None):
    """Resolve by schema identity, leaving competing observations for human review."""
    from guvstudio.records.convert import _dig, unproven

    sources = document.setdefault("sources", {})
    warnings = document.setdefault("warnings", [])
    blocks = list(pages(text))

    def warn(message):
        if message not in warnings:
            warnings.append(message)

    for prefix, node in walk_spec():
        spec = node.get("table")
        if not spec or (sections is not None and not path_in_sections(prefix, sections)):
            continue
        if sources.get(prefix, {}).get("from") == "manual" or prefix in document.get("not_applicable", {}):
            continue
        rows = _dig(document["record"], prefix)
        if not isinstance(rows, list):
            continue
        identity = spec["id"]
        fields = node["item"]["fields"]
        index = {str(row.get(identity) or "").casefold(): i for i, row in enumerate(rows)}
        if "" in index or len(index) != len(rows):
            continue
        observations = defaultdict(dict)
        attrs = [entry for block in blocks for entry in declarations(block, spec, fields)]
        anchors = set(index) | {entry[0].casefold() for entry in attrs}
        matrices = [m for block in blocks for m in transposed(block, spec, fields, anchors)]
        candidates = [entry for block in blocks for entry in labelled(block, spec, fields)]
        if len(matrices) == 1:
            names, key, values, quote, note = matrices[0]
            candidates.extend((n, key, v, quote) for n, v in zip(names, values, strict=True))
            if note:
                warn(f"{node['label']}表末列另记 {note}，保留原始数值，未乘除。")
        elif matrices:
            warn(f"{node['label']}有多张候选表，请核对对应关系。")
        found = set(index) | {entry[0].casefold() for entry in candidates}
        for name, key, value, quote in candidates + attrs:
            if name.casefold() in found:
                observations[name.casefold(), key][value] = (name, quote)
        for (token, key), choices in observations.items():
            if len(choices) != 1:
                warn(f"{prefix} · {token} 的 {key} 存在多个值，请核对原表。")
                continue
            value, (name, quote) = next(iter(choices.items()))
            if token not in index:
                index[token] = len(rows)
                rows.append({identity: name})
            pos = index[token]
            row = rows[pos]
            path = f"{prefix}[{pos}].{key}"
            if row.get(key) not in (None, "", value):
                warn(f"{path} 与原表不符，请核对：{quote}")
                continue
            if sources.get(path, {}).get("from") != "manual":
                row[key] = value
                evidence = {"from": "pdf", "quote": quote, "method": "table"}
                sources[path] = evidence
                sources.setdefault(f"{prefix}[{pos}].{identity}", evidence.copy())
    document["gaps"] = list_gaps(document)
    document["unverified"] = unproven(document)
