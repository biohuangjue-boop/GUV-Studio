"""Version-bound edits and field associations for the existing experiment record."""

import re

from guvstudio.agent.access import RequestError, checked, require
from guvstudio.library import store
from guvstudio.project.manifest import read_manifest


def changes_schema():
    """Use exactly the same field names and limits as Review and Library."""
    def obj(properties):
        return dict(type="object", properties=properties, additionalProperties=False)

    def text(limits):
        return {k: dict(type="string", maxLength=n) for k, n in limits.items()}

    def rows(limits):
        return dict(type="array", maxItems=500, items=obj(text(limits)))

    fields = text({**store._FIELDS, **store._NARRATIVE})
    fields["members"] = dict(type="array", maxItems=250, items=dict(type="string", maxLength=160))
    fields.update({k: rows(store._DETAIL) for k in ("conditions", "outcomes")})
    fields.update({k: rows(limits) for k, (limits, _) in store._LINKS.items()})
    fields["groups"]["description"] = "Name or sample required per row. Use comma-separated field keys."
    fields["sources"]["description"] = "Name or location required per row. Save citations, never file contents."
    fields["template"] = obj({
        "schema": {"type": "string", "enum": [store.TEMPLATE_SCHEMA]},
        "timing": obj(text(store._TIME)),
        **{k: rows(limits) for k, (_, limits) in store._TABLES.items()},
    })
    fields["template"]["description"] = (
        "Patch timing or individual tables. Use decimal strings with units, blank for unknowns."
    )
    return dict(
        **obj(fields), minProperties=1,
        description="Partial fields only. Supplied arrays replace that entire table. "
        "First save requires project, experiment and author. Use findings for observations, "
        "conclusion for interpretation and pending for unresolved questions.",
    )


def field_links(root, data):
    """Never infer a group from the position of a field or filename."""
    known = {f["field"]: [] for f in read_manifest(root).get("cohorts", [])}
    unknown = {}
    unlinked = []
    for index, group in enumerate(data.get("groups", []), 1):
        # Keep delimiter and trimming rules identical to the group editor.
        items = (item.strip() for item in re.split(r"[,，、;；\n]", group["fields"]))
        fields = list(dict.fromkeys(item for item in items if item))
        if not fields:
            unlinked.append(index)
        for key in fields:
            if key in known:
                known[key].append(index)
            else:
                unknown.setdefault(key, []).append(index)
    return dict(
        group_row_numbering="one-based",
        rows_by_field=known,
        ambiguous_fields=[k for k, v in known.items() if len(v) > 1],
        unknown_fields=unknown,
        rows_without_fields=unlinked,
    )


def _patch(current, changes):
    # Preserve hidden sections and partial timing data. An array is the unit of
    # replacement, never pair up rows by position across two collaborators.
    data = {**current, **changes}
    if "template" in changes:
        prior = current.get("template", {})
        update = changes["template"]
        require(isinstance(update, dict), "template 需为对象。")
        template = {"schema": store.TEMPLATE_SCHEMA, **prior, **update}
        if "timing" in update:
            require(isinstance(update["timing"], dict), "timing 需为对象。")
            template["timing"] = {**prior.get("timing", {}), **update["timing"]}
        data["template"] = template
    try:
        clean = store._normalize(data)
        store._check_size(clean, None)
        return clean
    except ValueError as exc:
        raise RequestError(str(exc)) from exc


def update(scope, project, base, changes, apply=False):
    """Validate a proposed patch by default. Explicit saves retain the existing history."""
    from guvstudio.library import experiment

    require(scope.edit_experiment == project, "仅允许修改指定项目的实验记录。")
    entry = scope.project(project)
    checked(entry.root, experiment.FILENAME, optional=True)
    current = experiment.load(entry.root)
    version = current["version"] if current else None
    stale = "记录已改变，请重新读取当前版本，核对差异后再提交。"
    require(base == (version or "new"), stale)
    previous = current["data"] if current else {}
    clean = _patch(previous, changes)
    changed = sorted(k for k in changes if clean[k] != previous.get(k))
    links = field_links(entry.root, clean)
    saved = bool(apply and changed)
    if saved:
        try:
            version = experiment.save(entry.root, clean, base=version)["version"]
        except experiment.StaleExperiment as exc:
            raise RequestError(stale) from exc
    return dict(
        project=project, base=base, version=version, saved=saved, changed=changed,
        proposed={k: clean[k] for k in changed}, field_links=links,
    )
