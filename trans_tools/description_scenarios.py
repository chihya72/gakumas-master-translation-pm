"""Read-only rule inspection, shared by the launcher and incremental merge."""
from collections import Counter
from pathlib import Path

from scripts import description_rules as rules
from scripts.description_rules import Matcher
from scripts.import_db_json import fill_back_translations
from trans_tools.description_display import Display


def _marks(hits):
    return [[rule["name"], i, len(rule["match"])] for i, rule in hits]


def _overlap(hits):
    return any(i + len(rule["match"]) > j for (i, rule), (j, _) in zip(hits, hits[1:]))


def _scan(root, records, config, overrides, warnings, previous=None, prior=None):
    display = Display(root, overrides)
    matcher = Matcher(config)
    indices = {id(rule): i for i, rule in enumerate(config["rules"])}
    old_matcher = Matcher(prior) if prior and prior["mode"] == "apply" and prior != config else None
    scenes = {}
    total = 0
    for table, row, key, field, jp, cn, _ in records:
        total += 1
        location = (table, key, field)
        found = matcher.find(cn, *location)
        # A new row may match the old runtime pattern but be excluded by the compiler,
        # for example when it is outside the source rule's allowed tables.
        old_matches = old_matcher.find(cn, *location) if old_matcher and table in overrides else []
        if not found and not old_matches and location not in (previous or {}):
            continue
        overlap = _overlap(found)
        if overlap:
            warnings.append(f"{table} {key} {field} 命中重叠，整段跳过")
        if jp is None:
            warnings.append(f"{table} {key} {field} 与当前日文未对齐，仅展示中文")
        applied = found if config["mode"] == "apply" and not overlap else []
        view = display.render(table, row, field, jp, cn, applied)
        excluded = [m for m in _marks(old_matches) if m not in _marks(found)]
        if excluded and not _overlap(old_matches):
            view["excluded"] = excluded
            view["prior_after"] = display.render(table, row, field, jp, cn, old_matches)["after"]
        scenes[location] = dict(table=table, key=key, field=field, name=row.get("name") or "",
                                patterns=[indices[id(rule)] for _, rule in found],
                                hits=_marks(found), **view)
    return scenes, total


def _changes(previous, current, touched):
    for location, scene in current.items():
        table, key, field = location
        old = previous.get(location)
        if scene.get("excluded") and not old:
            reason = "旧组合被排除"
        elif not old:
            reason = "新增命中"
        elif old["hits"] != scene["hits"]:
            reason = "命中变化" if scene["hits"] else "命中失效"
            scene["old_hits"] = old["hits"]
        elif any(scene.get(k) != old.get(k) for k in ("name", "before", "after", "audition")):
            reason = "描述变化"
        elif (key, field) in touched.get(table, ()):
            reason = "本轮命中"
        else:
            continue
        scene["reason"] = reason if table in touched else "关联表 · " + reason
        if old and old["after"] != scene["after"]:
            scene["old_after"] = old["after"]
    for location, old in previous.items():
        if location not in current:
            current[location] = dict(old, hits=[], patterns=[], old_hits=old["hits"], reason="原描述移除")


def inspect(root, overrides=None, touched=None, *, doc=None, extra_special=None, compiled=None):
    """No writes. An overlay produces the same configuration as a subsequent import."""
    doc = doc or rules.read(root / "description_rules.json")
    source = doc["rules"]
    saved = root / rules.OUTPUT
    warnings = []
    if saved.is_file():
        config = rules.read(saved)
    else:
        config = {"mode": "apply", "rules": []}
        warnings.append("未找到 descriptionOrder.json，当前没有已生成的组合")
    scenes, total = _scan(root, rules.pairs(root, preview=True), config, {}, warnings)
    if overrides is not None:
        if compiled is None:
            candidate, _, notes = rules.compile_rules(root, doc, rules.pairs(root, overrides, extra_special=extra_special))
        else:
            candidate, notes = compiled
        warnings.extend(notes)
        pending, total = _scan(root, rules.pairs(root, overrides, preview=True), candidate,
                               overrides, warnings, scenes, config)
        _changes(scenes, pending, touched or {t: set() for t in overrides})
        scenes, config = pending, candidate
    if config["mode"] != "apply":
        warnings.append(f"配置模式为 {config['mode']}，仅显示匹配位置，中文不调序")
    counts = Counter(rule["name"] for rule in config["rules"])
    names = dict.fromkeys([*source, *counts])
    for scene in scenes.values():
        if touched is not None:
            scene["touched"] = (scene["key"], scene["field"]) in touched.get(scene["table"], ())
        for name, _, _ in scene.get("old_hits", []) + scene.get("excluded", []):
            names.setdefault(name, None)
        for name, i, _ in scene["hits"]:
            recipe = source.get(name, {})
            if ("tables" in recipe and scene["table"] not in recipe["tables"]
                    or "ids" in recipe and scene["key"].split("|")[0] not in recipe["ids"]):
                warnings.append(f"{name} 在源规则范围外命中 {scene['table']} {scene['key']} {scene['field']}[{i}]")
    return dict(rules={n: source.get(n, {}) for n in names}, counts=dict(counts), patterns=config["rules"],
                sourceRequired=config.get("sourceRequired", False),
                mode=config["mode"], total=total, warnings=warnings, scenes=list(scenes.values()),
                merge=overrides is not None, tables=sorted(overrides or {}))


def pending_inputs(root, merged, new_keys):
    """Use exactly this run's resolved key/value maps, never stale files in merged."""
    overrides, touched = {}, {}
    for filename, translations in merged.items():
        table = Path(filename).stem
        path = root / "gakumasu-diff" / "json" / filename
        if not path.is_file():
            raise FileNotFoundError(path)
        old = root / "data" / filename
        if (table not in {"ProduceDescriptionLabel", "ProduceDescriptionExamEffect", "ProduceDescriptionSwap"}
                and b"ProduceDescriptionType_" not in path.read_bytes()
                and (not old.is_file() or b"ProduceDescriptionType_" not in old.read_bytes())):
            continue
        data = rules.read(path)
        primary = data["rules"]["primaryKeys"]
        for row in data["data"]:
            fill_back_translations(row, primary, translations, filename)
        overrides[table] = data
        if table in {"ProduceDescriptionSwap", "ProduceDescriptionExamEffect"}:
            continue
        # Only a key inside the actual array selects that field. A name change
        # must not pull in all descriptions that happen to share the same ID.
        supplied = set()
        for full in new_keys[filename]:
            key, _, field = full.rpartition("|")
            supplied.add((key, field.partition("[")[0]))
        old_data = rules.read(old) if old.is_file() else {"data": []}
        previous = {rules.base_key(row, primary): row for row in old_data["data"]}
        for row in data["data"]:
            key = rules.base_key(row, primary)
            for field, parts in row.items():
                if not (isinstance(parts, list) and len(parts) >= 2 and isinstance(parts[0], dict)
                        and "produceDescriptionType" in parts[0]):
                    continue
                # Also keep new or changed sentences made entirely of reused translations.
                if (key, field) in supplied or parts != previous.get(key, {}).get(field):
                    touched.setdefault(table, set()).add((key, field))
    return overrides, touched


def pending_report(root, merged, new_keys):
    overrides, touched = pending_inputs(root, merged, new_keys)
    if not touched:
        return None
    return inspect(root, overrides, touched)
