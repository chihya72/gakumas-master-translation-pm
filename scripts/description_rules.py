"""Compile Japanese phrase rules against aligned Master rows. No game or network needed."""
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("gakumas-local") / "local-files" / "descriptionOrder.json"
ENUMS = dict(type="produceDescriptionType", effect="examEffectType", exam="examDescriptionType",
             category="produceCardCategory", position="produceCardMovePositionType", step="produceStepType")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def base_key(row, keys):
    # 与导出和回填脚本使用相同的主键，任务描述按数组下标定位。
    parts = []
    for key in keys:
        if key.startswith("examMissionProduceDescriptions."):
            continue
        parent, _, child = key.partition(".")
        value = row.get(parent, "")
        if child:
            if isinstance(value, list):
                value = value[0] if value else {}
            value = value.get(child, "") if isinstance(value, dict) else ""
        parts.append(str(value))
    return "|".join(parts)


def signature(part):
    """Exactly the attributes accessible at the DMM display hook. Never match reference captions."""
    result = {}
    for key, field in ENUMS.items():
        name = part.get(field, "").partition("_")[2]
        if name and name != "Unknown":
            result[key] = name
    if part.get("targetId"):
        result["target"] = part["targetId"]
    if result.get("type") == "PlainText":
        result["text"] = part.get("text", "")
    return result


def pairs(root, overrides=None, *, preview=False, tables=None, extra_special=None):
    """编译时严格对齐。查看已生成的配置时，日文更新过的旧行仍可按中文匹配。"""
    overrides = overrides or {}
    paths = set((root / "data").glob("*.json"))
    paths.update(root / "data" / (table + ".json") for table in overrides)
    for path in sorted(paths):
        if tables is not None and path.stem not in tables:
            continue
        if path.stem in overrides:
            cn = overrides[path.stem]
        else:
            if b"ProduceDescriptionType_" not in path.read_bytes():
                continue
            cn = read(path)
        jp_path = root / "gakumasu-diff" / "json" / path.name
        jp = read(jp_path) if not preview or jp_path.is_file() else None
        keys = cn["rules"]["primaryKeys"]
        if preview and (not jp or keys != jp["rules"]["primaryKeys"]):
            jp = {"data": [], "rules": cn["rules"]}
        if keys != jp["rules"]["primaryKeys"]:
            raise ValueError(f"{path.stem} 主键定义不一致")
        def pk(row):
            return tuple(row[k] for k in keys if "." not in k)
        source = {pk(r): r for r in jp["data"]}
        if len(source) != len(jp["data"]):
            raise ValueError(f"{path.stem} 日文主键重复")
        special = set((extra_special or {}).get(path.stem, ()))
        for p in (root / "special_mapping" / path.stem).glob("*.json"):
            special.update(read(p))
        for r in cn["data"]:
            original = source.get(pk(r))
            if original is None and not preview:
                continue
            for field, a in r.items():
                if not isinstance(a, list) or not a or not isinstance(a[0], dict) or "produceDescriptionType" not in a[0]:
                    continue
                j = (original or {}).get(field, [])
                key = base_key(original or r, keys)
                if len(a) != len(j) or any(any(x.get(k) != y.get(k) for k in (*ENUMS.values(), "targetId"))
                                            for x, y in zip(a, j)):
                    if preview:
                        yield path.stem, r, base_key(r, keys), field, None, a, set()
                        continue
                    raise ValueError(f"{path.stem} {key} {field} 片段未对齐")
                custom = {i for i in range(len(a)) if f"{key}|{field}[{i}].text" in special}
                yield path.stem, r, key, field, j, a, custom


@lru_cache(maxsize=None)
def numeric_pattern(text):
    return re.compile(r"([0-9]+)".join(map(re.escape, text.split("{N}"))))


def expand(rule, original):
    """A captured number belongs to this JP occurrence, not to the DLL."""
    numbers = set()
    for selector, part in zip(rule["match"], original):
        text = selector if isinstance(selector, str) else selector.get("jp")
        if isinstance(text, str) and "{N}" in text:
            numbers.update(numeric_pattern(text).fullmatch(part["text"]).groups())
    def literal(value):
        if "{N}" not in value:
            return value
        if len(numbers) != 1:
            raise ValueError("输出中的 {N} 必须有唯一的日文数字来源")
        return value.replace("{N}", next(iter(numbers)))
    return [literal(op) if isinstance(op,str) else dict(op,text=literal(op["text"]))
            if isinstance(op,dict) else op for op in rule["emit"]]


def match(selector, part, attr):
    if isinstance(selector, str):
        selector = {"jp": selector, "type": "PlainText"}
    for key, expected in selector.items():
        actual = part.get("text", "") if key == "jp" else attr.get(key, "")
        if isinstance(expected, list):
            if actual not in expected:
                return False
        elif actual != expected and not (key == "jp" and "{N}" in expected and
                                         numeric_pattern(expected).fullmatch(actual)):
            return False
    return True


def validate(recipe, pattern):
    """Numbers keep original objects, literals insert, replace clones an editable plain object."""
    preserved, used = [], set()
    for item in recipe:
        if isinstance(item, str):
            if not item:
                raise ValueError("空白片段应省略")
            continue
        if isinstance(item, dict):
            index = item["replace"]
            if not isinstance(item["text"], str) or not item["text"]:
                raise ValueError("替换文字为空")
        else:
            index = item
        if type(index) is not int or not 0 <= index < len(pattern) or index in used:
            raise ValueError(f"索引重复或越界 {index}")
        used.add(index)
        if pattern[index]["type"] != "PlainText":
            if isinstance(item, dict):
                raise ValueError("不能改写特殊引用")
            preserved.append(index)
    if preserved != [i for i, x in enumerate(pattern) if x["type"] != "PlainText"]:
        raise ValueError("特殊引用必须各保留一次且相对顺序不变")
    def tags(seq):
        return re.findall(r"</?nobr>", "".join(s.get("text","") for s in seq))
    if tags(pattern) != tags(project(pattern,0,len(pattern),recipe)):
        raise ValueError("nobr 标签序列变化")


SCOPE_PRIORITY = {"table": 1, "item": 2, "scene": 3}


def source_recipe(doc, name):
    """A local override inherits its parent selectors, never its output."""
    rule = doc["rules"][name]
    if "base" not in rule:
        return rule
    parent = doc["rules"][rule["base"]]
    if "base" in parent or "scope" not in rule or "match" in rule:
        raise ValueError("局部规则须直接引用共用规则")
    return dict(rule, match=parent["match"], special=parent.get("special", False))


def checked_sources(doc, warnings):
    for name, rule in doc["rules"].items():
        try:
            if not isinstance(rule, dict) or not set(rule) <= {
                    "match", "emit", "tables", "ids", "special", "scope", "base", "key", "field", "start", "anchor"}:
                raise ValueError("未知选项")
            rule = source_recipe(doc, name)
            if "scope" in rule:
                scope = rule["scope"]
                if scope not in SCOPE_PRIORITY or len(rule.get("tables", [])) != 1:
                    raise ValueError("局部规则须指定一个表和有效范围")
                if scope == "item" and len(rule.get("ids", [])) != 1:
                    raise ValueError("条目规则须指定一个 ID")
                if scope == "scene" and (not rule.get("key") or not rule.get("field")
                                         or type(rule.get("start")) is not int or rule["start"] < 0):
                    raise ValueError("单条描述须指定完整主键、字段及片段位置")
            if rule.get("scope") != "scene" and any(k in rule for k in ("key", "field", "start", "anchor")):
                raise ValueError("只有单条描述可以指定主键、字段及位置")
            if "anchor" in rule:
                anchor = rule["anchor"]
                if (not isinstance(anchor, dict) or not isinstance(anchor.get("parts"), list)
                        or len(anchor["parts"]) != len(rule["match"])
                        or not all(isinstance(p, dict) and "jp" in p for p in anchor["parts"])
                        or "sentence" in anchor and anchor["sentence"][rule["start"]:rule["start"]+
                            len(anchor["parts"])] != anchor["parts"]):
                    raise ValueError("局部规则的原日文与片段范围不一致")
            if not all(isinstance(rule[k], list) and rule[k] for k in ("match", "emit")):
                raise ValueError("match 和 emit 必须为非空数组")
            if type(rule.get("special", False)) is not bool:
                raise ValueError("special 必须为布尔值")
            for k in ("tables", "ids"):
                if k in rule and (not isinstance(rule[k], list) or not all(isinstance(t,str) for t in rule[k])):
                    raise ValueError(f"{k} 必须为字符串数组")
            for x in rule["match"]:
                if isinstance(x, str) and x:
                    continue
                if not isinstance(x, dict) or not x or set(x) - (set(ENUMS) | {"target", "jp"}):
                    raise ValueError(f"无法识别的条件 {x}")
                if not all(isinstance(v, str) or (isinstance(v, list) and all(isinstance(t,str) for t in v))
                           for v in x.values()):
                    raise ValueError("字段条件必须为字符串或字符串数组")
            yield name, rule
        except (ValueError, KeyError, TypeError) as e:
            warnings.add(f"{name} 跳过，{e}")


def project(seq, start, width, emit):
    def piece(x):
        if isinstance(x, int):
            return seq[start+x]
        return {"type": "PlainText", "text": x if isinstance(x, str) else x["text"]}
    return seq[:start] + [piece(x) for x in emit] + seq[start+width:]


def protected(part):
    """Only genuinely plain text may be split or have its caption replaced."""
    attr = signature(part)
    return (attr.get("type") != "PlainText" or not attr.get("text")
            or bool(attr.keys() - {"type", "text"})
            or any(part.get(k) for k in ("produceDescriptionSwapId", "isCost", "isOnlyOutGame",
                                         "changeColor", "isCustomized", "originMoveProduceExamTriggerId",
                                         "originMoveProduceExamEffectId", "targetLevel", "effectValue1",
                                         "effectValue2", "effectCount", "turn", "costValue")))


def safe_emit(recipe, original, pattern, cn):
    """Keep the source recipe reusable. Only split the rendered CN for this match."""
    emit = expand(recipe, original)
    validate(emit, pattern)
    width = len(pattern)
    if recipe.get("scope") == "scene" and emit == list(range(width)):
        return emit
    projected = project(pattern, 0, width, emit)
    if not any(projected[i:i+width] == pattern for i in range(len(projected)-width+1)):
        return emit
    for pos, index in enumerate(emit):
        if not isinstance(index, int) or protected(cn[index]):
            continue
        text = cn[index]["text"]
        # Prefer attaching inserted text to an adjacent ordinary object.
        if pos and isinstance(emit[pos-1], str):
            emit[pos-1:pos+1] = [dict(replace=index, text=emit[pos-1]+text)]
            break
        if pos+1 < len(emit) and isinstance(emit[pos+1], str):
            emit[pos:pos+2] = [dict(replace=index, text=text+emit[pos+1])]
            break
        # A label may separate the insertion and the nearest ordinary object.
        # Never cut through a tag, a no-break run, or a parameter.
        depth = 0
        if re.search(r"[{}]|[<>]", re.sub(r"</?nobr>", "", text)):
            continue
        for token in re.finditer(r"</?nobr>|[，。！？、；：\n]+(?=\S)", text):
            if token[0] == "<nobr>":
                depth += 1
            elif token[0] == "</nobr>":
                depth -= 1
            elif not depth and token.start() > 0:
                emit[pos:pos+1] = [dict(replace=index, text=text[:token.end()]), text[token.end():]]
                validate(emit, pattern)
                return emit
    validate(emit, pattern)
    return emit


def _context_part(part):
    # The Master slice can represent a game's line break as empty plain text.
    if part.get("type") == "PlainText" and part.get("text") in ("\n", "\r\n"):
        return dict(part, text="")
    return part


class Matcher:
    """Read old contextual files and exact source-bound DMM files, never mix them."""
    def __init__(self, config):
        self.index = defaultdict(list)
        self.locations = defaultdict(dict)
        self.widths = {}
        self.fields = ["type", "effect", "exam", "target", "text"]
        extra = ("category", "position", "step")
        if any(k in p for r in config["rules"] for group in ("match", "before", "after")
               for p in r.get(group, ()) for k in extra):
            self.fields.extend(extra)
        self.bound = config.get("sourceRequired", False) or any(
            "source" in r["match"][0] for r in config["rules"])
        for rule in config["rules"]:
            pattern = tuple(map(self.key, rule["match"]))
            first = rule["match"][0]
            if self.bound:
                source = first.get("source")
                if not isinstance(source, dict):
                    raise ValueError("独立调序配置中有缺少来源的规则")
                table, field = source["table"], source["field"]
                pk, start = source["key"], source["start"]
                if (not isinstance(pk, list) or not pk or type(start) is not int or start < 0
                        or any(not isinstance(x, str) or not x or "|" in x for x in [table, *pk, field])
                        or self.widths.setdefault(table, len(pk)) != len(pk)):
                    raise ValueError("调序来源的表名、主键、字段或位置无效")
                starts = self.locations[table, tuple(pk), field]
                if start in starts:
                    raise ValueError(f"同一来源有多条执行规则 {table} {pk} {field}[{start}]")
                starts[start] = (pattern, rule)
            else:
                priority = first.get("priority", rule.get("priority", 0))
                self.index[pattern[0]].append((pattern, priority, rule))

    def key(self, part):
        return tuple(part.get(k, "") for k in self.fields)

    def find(self, parts, table=None, key=None, field=None):
        if self.bound and table not in self.widths:
            return []
        return self.select(list(map(signature, parts)), table, key, field)

    def select(self, parts, table=None, key=None, field=None):
        if self.bound:
            if table not in self.widths or not key:
                return []
            # Only the leading scalar columns of a translation key belong to
            # the row. The suffix describes nested fields of the first segment.
            n = self.widths[table]
            pk = tuple(key.split("|", n)[:n]) if isinstance(key, str) else tuple(map(str, key))
            targets = self.locations.get((table, pk, field))
            if not targets:
                return []
            return [(i, rule) for i, (pattern, rule) in sorted(targets.items())
                    if tuple(map(self.key, parts[i:i + len(pattern)])) == pattern]
        keys = tuple(map(self.key, parts))
        found = []
        for start, first in enumerate(keys):
            if first not in self.index:
                continue
            winners = {}
            for pattern, priority, rule in self.index[first]:
                stop = start + len(pattern)
                if keys[start:stop] != pattern:
                    continue
                if priority or any(k in rule for k in ("before", "after", "atStart", "atEnd")):
                    before, after = rule.get("before", ()), rule.get("after", ())
                    left, right = start - len(before), stop + len(after)
                    if (left < 0 or right > len(keys) or (rule.get("atStart") and left)
                            or (rule.get("atEnd") and right != len(keys))):
                        continue
                    if any(self.key(_context_part(parts[pos])) != self.key(_context_part(p))
                           for begin, group in ((left, before), (stop, after))
                           for pos, p in enumerate(group, begin)):
                        continue
                best, rules = winners.get(stop, (-1, []))
                if priority > best:
                    winners[stop] = priority, [rule]
                elif priority == best:
                    rules.append(rule)
            for _, rules in winners.values():
                found.extend((start, r) for r in rules)
        return found


def scene_anchor(jp, start, stop):
    """Keep the original JP including numeric literals when overriding a template."""
    parts = [dict(signature(p), jp=p.get("text", "")) for p in jp]
    anchor = {"parts": parts[start:stop]}
    width = stop - start
    if any(i != start and parts[i:i+width] == anchor["parts"] for i in range(len(parts)-width+1)):
        # An identical occurrence cannot be relocated safely by index alone.
        anchor["sentence"] = parts
    return anchor


def _locate(rule, jp):
    anchor = rule.get("anchor")
    if anchor is None:
        return rule["start"]
    parts = [dict(signature(p), jp=p.get("text", "")) for p in jp]
    if "sentence" in anchor:
        return rule["start"] if anchor["sentence"] == parts else None
    needle = anchor["parts"]
    matches = [i for i in range(len(parts)-len(needle)+1) if parts[i:i+len(needle)] == needle]
    return matches[0] if len(matches) == 1 else None


def _primary_fields(root, table):
    """Use the same scalar fields and order as MasterLocal::BuildBaseMainUniqueKey."""
    for directory in (root / "data", root / "gakumasu-diff" / "json"):
        path = directory / (table + ".json")
        if not path.is_file():
            continue
        with path.open(encoding="utf-8-sig") as stream:
            head = stream.read(4096)
        start = re.match(r'^\s*\{\s*"rules"\s*:\s*', head)
        try:
            rules = json.JSONDecoder().raw_decode(head, start.end())[0] if start else read(path)["rules"]
        except json.JSONDecodeError:
            rules = read(path)["rules"]
        keys = rules["primaryKeys"]
        scalar = [k for k in keys if "." not in k]
        if not scalar or scalar != keys[:len(scalar)]:
            raise ValueError(f"{table} 没有可与 DMM 对齐的前置主键")
        return scalar
    raise ValueError(f"找不到 {table} 的主键定义")


def compile_rules(root, doc, records=None, *, suppressed=None):
    """Expand reusable JP recipes into isolated operations on Master coordinates."""
    warnings = set()
    by_first, other, scenes = defaultdict(lambda: defaultdict(list)), [], defaultdict(list)
    for name, rule in checked_sources(doc, warnings):
        if rule.get("scope") == "scene":
            scenes[rule["tables"][0], rule["key"], rule["field"]].append((name, rule))
            continue
        first = rule["match"][0]
        if isinstance(first, str):
            first = {"jp": first}
        # Index one exact selector. Full matching below still checks every
        # attribute, template parameter and scope on the original JP row.
        for attr, expected in first.items():
            values = [expected] if isinstance(expected, str) else expected
            if any("{N}" in v for v in values):
                continue
            for value in set(values):
                by_first[attr][value].append((name, rule))
            break
        else:
            other.append((name, rule))

    output, hits, primary, owners = [], {}, {}, set()
    used = set()
    for table, row, key, field, jp, cn, custom in (pairs(root) if records is None else records):
        if not jp:
            continue
        seq = list(map(signature, cn))
        if table not in primary:
            primary[table] = _primary_fields(root, table)
        pk = [str(row[k]) for k in primary[table]]
        if (any(not x or "|" in x for x in [table, *pk, field])
                or key.split("|", len(pk))[:len(pk)] != pk):
            raise ValueError(f"{table} 的描述主键无法对应到 DMM：{key}")
        owner = (table, tuple(pk), field)
        if owner in owners:
            raise ValueError(f"重复的描述来源 {table} {pk} {field}")
        owners.add(owner)
        local = defaultdict(list)
        for name, rule in scenes.get((table, key, field), ()):
            pos = _locate(rule, jp)
            if pos is None:
                warnings.add(f"{name} 的原日文已经变化或存在重复，无法定位，已跳过局部修改")
                continue
            if pos != rule["start"]:
                warnings.add(f"{name} 按原日文定位到 {field}[{pos}]，请核对原位置 [{rule['start']}]")
            local[pos].append((name, rule))

        selected = []
        for i, part in enumerate(jp):
            choices = []
            candidates = other + local.get(i, [])
            for attr, index in by_first.items():
                value = part.get("text", "") if attr == "jp" else seq[i].get(attr, "")
                candidates.extend(index.get(value, ()))
            for name, rule in candidates:
                if ("tables" in rule and table not in rule["tables"]) or ("ids" in rule and row.get("id") not in rule["ids"]):
                    continue
                if "base" in rule:
                    base = doc["rules"][rule["base"]]
                    if ("tables" in base and table not in base["tables"]
                            or "ids" in base and row.get("id") not in base["ids"]):
                        continue
                selectors = rule["match"]
                stop = i + len(selectors)
                if stop > len(seq) or not all(match(x, jp[i+k], seq[i+k]) for k, x in enumerate(selectors)):
                    continue
                if not rule.get("special") and any(i <= k < stop for k in custom):
                    continue
                pattern = seq[i:stop]
                try:
                    emit = safe_emit(rule, jp[i:stop], pattern, cn[i:stop])
                    if any(p.get("text") == "" for p in pattern):
                        raise ValueError("不能匹配空白占位段")
                except (ValueError, KeyError, TypeError) as e:
                    warnings.add(f"{name} 跳过 {table} {pk} {field}[{i}]，{e}")
                    continue
                choices.append((SCOPE_PRIORITY.get(rule.get("scope"), 0), name, pattern, emit))
                used.add(name)
            if not choices:
                continue
            choices.sort(key=lambda v: -v[0])
            priority, name, pattern, emit = choices[0]
            if (len(choices) > 1 and choices[1][0] == priority
                    or any(len(x[2]) != len(pattern) for x in choices)
                    or selected and selected[-1][0] + len(selected[-1][1]["match"]) > i):
                warnings.add(f"{table} {pk} {field}[{i}] 有优先级冲突或重叠，跳过整段")
                selected = []
                break
            source = dict(table=table, key=pk, field=field, start=i)
            # The first selector is intentionally incompatible with older
            # parsers. An old plugin must never apply this as a global recipe.
            runtime = dict(name=name, match=[dict(pattern[0], source=source), *pattern[1:]], emit=emit)
            selected.append((i, runtime, priority))

        if not selected:
            continue
        # A second display pass must not re-apply an insertion to a retained
        # run of the same objects. Replacements and literals break the run.
        projected = list(range(len(seq)))
        for i, rule, _ in reversed(selected):
            projected[i:i+len(rule["match"])] = [i+op if type(op) is int else None for op in rule["emit"]]
        for i, rule, priority in selected:
            width = len(rule["match"])
            if priority == SCOPE_PRIORITY["scene"] and rule["emit"] == list(range(width)):
                if suppressed is not None:
                    suppressed[table, key, field, i] = rule["name"]
                continue
            if i in projected:
                k = projected.index(i)
                if projected[k:k+width] == list(range(i, i+width)):
                    warnings.add(f"{rule['name']} 输出会重复命中 {table} {pk} {field}[{i}]，已跳过")
                    continue
            output.append(rule)
            hits[table, key, field, i] = rule
    for name in set(doc["rules"]) - used:
        warnings.add(f"{name} 当前无有效匹配")
    return dict(mode=doc.get("mode", "apply"), trace=doc.get("trace", False),
                sourceRequired=True, rules=output), hits, sorted(warnings)


def render(config):
    rows = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in config["rules"]]
    required = ',\n  "sourceRequired": true' if config.get("sourceRequired") else ""
    return ('{\n  "mode": ' + json.dumps(config["mode"]) + ',\n  "trace": ' +
            json.dumps(config["trace"]) + required + ',\n  "rules": [\n    ' + ',\n    '.join(rows) + '\n  ]\n}\n')


def generate(root=ROOT, write=True):
    config, hits, warnings = compile_rules(root, read(root / "description_rules.json"))
    path = root / OUTPUT
    before = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    after = render(config)
    if before != after:
        old = json.loads(before).get("rules", []) if before else []
        def index(items):
            return {json.dumps(r, ensure_ascii=False, sort_keys=True):r["name"] for r in items}
        a, b = index(old if isinstance(old,list) else []), index(config["rules"])
        for heading, keys, items in (("新增或变更", b.keys()-a.keys(), b), ("移除或替换", a.keys()-b.keys(), a)):
            if keys:
                print(heading, dict(Counter(items[k] for k in sorted(keys))))
        if write:
            path.write_text(after, encoding="utf-8", newline="\n")
    for w in warnings:
        print("描述规则提示", w, file=sys.stderr)
    print(f"调序模板和局部规则 {len({r['name'] for r in config['rules']})} 条，独立执行位置 {len(hits)} 处，提示 {len(warnings)} 条")
    return before == after, warnings


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只检查生成结果是否与仓库一致")
    parser.add_argument("--stdout", action="store_true", help="仅输出配置内容")
    opts = parser.parse_args()
    if opts.stdout:
        cfg, _, warnings = compile_rules(ROOT, read(ROOT / "description_rules.json"))
        for warning in warnings:
            print(warning, file=sys.stderr)
        print(render(cfg), end="")
    else:
        same, warnings = generate(write=not opts.check)
        if opts.check and (not same or warnings):
            sys.exit(1)
