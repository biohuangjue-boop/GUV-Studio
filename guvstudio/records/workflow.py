"""Version 2 JSON storage. The editor and provenance paths remain compatible with v1."""
import copy
import re
import unicodedata

from . import schema

MIX = re.compile(r"^\s*mix\s*(?:(\d+)\s*(?:tubes?|管))?\s*[:：]\s*(.+)$", re.I)
PART = re.compile(r"(.+?)\s*\(\s*(\d+(?:\.\d+)?)\s*[uµμ]l\s*\)", re.I)


def hydrate(doc, text=""):
    """Recover explicitly labelled batch recipes only. Never infer amounts per tube."""
    inner = doc["record"]["inner_phase"]
    inner.setdefault("proteins", [])
    inner.setdefault("mix_components", [])
    sources = doc.setdefault("sources", {})
    path = "inner_phase.mix_components"
    if inner["mix_components"] or any(
        k.startswith(path) and v.get("from") == "manual" for k, v in sources.items()
    ):
        return doc
    lines = (inner.get("mix_note") or "").splitlines() or (text or "").splitlines()
    candidates = [m for line in lines if (m := MIX.fullmatch(unicodedata.normalize("NFKC", line)))]
    if len(candidates) != 1:
        return doc
    match = candidates[0]
    parts = [PART.fullmatch(s.strip()) for s in match[2].split("+")]
    if not all(parts):
        return doc
    info = sources.get("inner_phase.mix_note") or {"from":"pdf", "quote":match[0]}
    if not inner.get("mix_note"):
        inner["mix_note"] = match[0]
        sources["inner_phase.mix_note"] = info.copy()
    if match[1] and inner.get("mix_tubes") is None and "inner_phase.mix_tubes" not in sources:
        inner["mix_tubes"] = int(match[1])
        sources["inner_phase.mix_tubes"] = info.copy()
    inner["mix_components"] = [{"name": p[1].strip(), "volume_ul": float(p[2])} for p in parts]
    sources[path] = info.copy()
    return doc


def key(name):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", name or "").casefold())


def pack(doc):
    """Store quantities on process inputs; identifiers are local to one revision."""
    if doc.get("schema_version") == 2:
        return copy.deepcopy(doc)
    data = hydrate(copy.deepcopy(doc))
    r = data.pop("record")
    inner, membrane = r["inner_phase"], r["membrane"].copy()
    ingredients = {}

    fixed_names = {"bsa": "BSA", "atp": "ATP", "water": "水"}

    def register(kind, row):
        ref = f"{kind}-{len(ingredients)+1}"
        ingredients[ref] = dict(kind=kind, **row)
        if kind in fixed_names:
            ingredients[ref]["name"] = fixed_names[kind]
        return ref

    def lookup(name, kinds):
        matches = [ref for ref, item in ingredients.items() if item["kind"] in kinds
                   and key(name) and key(name) == key(item.get("name"))]
        return matches[0] if len(matches) == 1 else None

    def dose(ref, value):
        return dict(ingredient=ref, n=value, unit="µL")

    def named_dose(ref, value, name):
        item = dose(ref, value)
        if ingredients[ref].get("name") != name:
            item["source_name"] = name
        return item

    def material(kind, row):
        props = row.copy()
        amount = props.pop("volume_ul", None)
        return dose(register(kind, props), amount)

    lipids = [material("lipid", row) for row in inner["lipids"]]
    stocks = [material("dna", row) for row in inner["scaffolds"]]
    for kind in ("protein", "crowder", "bsa", "atp"):
        if any(v is not None for v in inner[kind].values()):
            stocks.append(material(kind, inner[kind]))
    stocks.extend(material("extra_protein", row) for row in inner["proteins"])
    mix = []
    for row in inner["mix_components"]:
        name = row.get("name")
        ref = lookup(name, ("protein", "extra_protein", "crowder", "component", "bsa", "atp", "dna"))
        if not ref:
            ref = register("component", {"name":name})
        mix.append(named_dose(ref, row.get("volume_ul"), name))
    groups = []
    for row in r["groups"]:
        tube = {"name":row.get("name"), "note":row.get("note"), "no_enzyme":row.get("no_enzyme"), "inputs":[]}
        for kind in ("mix", "scaffold", "protein", "bsa", "atp", "water"):
            amount = row.get(kind+"_ul")
            name = row.get(kind+"_name")
            if amount is None and not name:
                continue
            if kind == "mix":
                ref = "mix"
            elif kind in ("scaffold", "protein"):
                kinds = ("dna",) if kind == "scaffold" else ("protein", "extra_protein")
                ref = lookup(name, (*kinds, "group_"+kind)) or register("group_"+kind, {"name":name})
            else:
                ref = next((k for k,v in ingredients.items() if v["kind"] == kind), None)
                if not ref:
                    ref = register(kind, {})
            item = named_dose(ref, amount, name) if kind in ("protein", "scaffold") else dose(ref, amount)
            tube["inputs"].append(dict(item, role=kind))
        groups.append(tube)
    process = dict(
        lipid_preparation=dict(mode="separate" if any(x.get("layer") for x in inner["lipids"]) else "shared",
                               inputs=lipids, **{k:membrane.pop(k, None) for k in (
                                   "lipid_solvent","lipid_solvent_ul","mineral_oil_ul","agitation","dissolution_note")}),
        mix=dict(id="mix", tubes=inner.get("mix_tubes"), inputs=mix, source=inner.get("mix_note")),
        dispensing=dict(tubes=groups, taken_ul=inner.get("taken_ul"), water_volume_ul=inner.get("water_volume_ul")),
        emulsification=dict(note=membrane.pop("emulsification", None)),
        centrifugation={k:membrane.pop(k, None) for k in ("centrifugation_rcf_g","centrifugation_min","pellet_handling")},
        incubation=r["incubation"], other_membrane=membrane, source_steps=r.get("steps", []))
    data.update(schema_version=2, meta=r["meta"], ingredients=ingredients, recorded_amounts=stocks,
                work_process=process, imaging=r["imaging"], analysis=r["analysis"], raw_notes=r.get("raw_notes"))
    return data


def unpack(data):
    if data.get("schema_version") != 2 or "recorded_amounts" not in data:
        return data
    try:
        return _unpack(copy.deepcopy(data))
    except (KeyError, AttributeError, TypeError, IndexError) as exc:
        raise ValueError("记录 v2 的结构或原料引用无效") from exc


def _unpack(data):
    r = schema.blank_record()
    inner = r["inner_phase"]
    p = data.pop("work_process")
    ingredients = data.pop("ingredients")

    def resolve(item):
        if item["unit"] != "µL":
            raise ValueError("用量单位必须是 µL")
        row = ingredients[item["ingredient"]].copy()
        kind = row.pop("kind")
        return kind, row

    for item in p["lipid_preparation"]["inputs"] + data.pop("recorded_amounts"):
        kind, row = resolve(item)
        row["volume_ul"] = item["n"]
        if kind in ("lipid", "dna", "extra_protein"):
            inner[{"lipid":"lipids", "dna":"scaffolds", "extra_protein":"proteins"}[kind]].append(row)
        else:
            if kind in ("bsa", "atp"):
                row.pop("name", None)
            inner[kind] = row
    inner.update(mix_note=p["mix"]["source"], mix_tubes=p["mix"]["tubes"],
                 taken_ul=p["dispensing"]["taken_ul"], water_volume_ul=p["dispensing"]["water_volume_ul"])
    for item in p["mix"]["inputs"]:
        _, row = resolve(item)
        inner["mix_components"].append(dict(name=item.get("source_name", row.get("name")), volume_ul=item["n"]))
    for tube in p["dispensing"]["tubes"]:
        row = {k:tube.get(k) for k in ("name","note","no_enzyme")}
        for item in tube["inputs"]:
            role = item["role"]
            if role+"_ul" in row or role not in ("mix","scaffold","protein","bsa","atp","water"):
                raise ValueError("分组用量重复或未知")
            if role == "mix":
                if item["ingredient"] != p["mix"]["id"] or item["unit"] != "µL":
                    raise ValueError("Mix 引用或单位无效")
            else:
                _, props = resolve(item)
                if role in ("protein","scaffold"):
                    row[role+"_name"] = item.get("source_name", props.get("name"))
            row[role+"_ul"] = item["n"]
        r["groups"].append(row)
    r["membrane"].update(p["other_membrane"], **p["centrifugation"], emulsification=p["emulsification"]["note"])
    r["membrane"].update({k:v for k,v in p["lipid_preparation"].items() if k not in ("inputs","mode")})
    r.update(steps=p["source_steps"], incubation=p["incubation"])
    for k in ("meta","imaging","analysis","raw_notes"):
        r[k] = data.pop(k)
    data.update(schema_version=schema.SCHEMA_VERSION, record=r)
    return data
