"""Table-local usage, display-level impact analysis and edits for the bubble editor."""
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
import re
import tempfile

from scripts import description_rules as rules
from scripts.import_db_json import fill_back_translations
from scripts.export_db_json import collect_translatable_text
from trans_tools import bubble_rules
from trans_tools.description_display import Display
from trans_tools.description_scenarios import Matcher, _overlap


def _replace(path, content):
    # Use a short name even if a special mapping ID almost fills a Windows path.
    out = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".b", delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class Edits:
    """A merge keeps its edits in memory until the existing import confirmation."""

    def __init__(self, root, prior=None):
        self.root = root
        self.original = dict(prior.original) if prior else {}
        self.updated = dict(prior.updated) if prior else {}
        self.changed = []

    def text(self, path):
        if path not in self.original:
            self.original[path] = path.read_bytes() if path.is_file() else None
        return (self.updated.get(path, self.original[path]) or b"").decode("utf-8-sig")

    def mapping(self, path):
        return json.loads(self.text(path) or "{}")

    def put(self, path, value, indent=2):
        original = self.text(path)
        if isinstance(value, str):
            text = value
        else:
            if original and json.loads(original) == value:
                return
            layout = re.search(r"\n( +)\"", original)
            text = json.dumps(value, ensure_ascii=False, indent=len(layout[1]) if layout else indent)
            if original.endswith("\n") or not original:
                text += "\n"
        if "\r\n" in original:
            text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        if text != original:
            encoding = "utf-8-sig" if (self.original[path] or b"").startswith(b"\xef\xbb\xbf") else "utf-8"
            content = text.encode(encoding)
            if content == self.original[path]:
                # Disabling and restoring a template in one merge cancels the edit.
                self.updated.pop(path, None)
            else:
                self.updated[path] = content
            self.changed.append(path)

    def commit(self):
        for path, previous in self.original.items():
            if (path.read_bytes() if path.is_file() else None) != previous:
                raise ValueError(f"{path.name} 在预览后被其他程序修改，请重新读取后再编辑。")
        written = []
        try:
            for path, content in self.updated.items():
                if not path.parent.exists() and path.parent.parent == self.root / "special_mapping":
                    path.parent.mkdir()
                _replace(path, content)
                written.append(path)
        except Exception:
            for path in reversed(written):
                if self.original[path] is None:
                    path.unlink(missing_ok=True)
                else:
                    _replace(path, self.original[path])
            raise


def _location(ref, index):
    return f"{ref[1]}|{ref[2]}[{index}].text"


def _identity(part):
    # Empty dynamic values do not have dictionary keys. Count the same kind of
    # dynamic field, never all empty strings in a table as one shared word.
    return part.get("text") or tuple(rules.signature(part).items())


def _applied(matcher, cn, ref):
    found = matcher.find(cn, *ref)
    return [] if _overlap(found) else found


def _identifier(key):
    return key.split("|ProduceDescriptionType_")[0]


def _summary(table, row, key, field, jp, after, ref, new=False):
    return dict(table=table, name=row.get("name", ""), id=_identifier(key), field=field, jp=jp,
                after=after, ref=ref, new=new, source="本轮" if new else "已入库")


class Table:
    """Keep just the table currently being browsed in the editor."""

    def __init__(self, service, table):
        self.table = table
        self.scenes, self.records = {}, {}
        self.uses, self.insertions = defaultdict(list), defaultdict(list)
        self.by_token = {}
        self.key_jp = service.files.mapping(service.pre / "temp_key_jp" / (table + ".json"))
        self.normal = service.files.mapping(service.pre / "jp_cn" / (table + ".json"))
        self.special = {}
        folder = service.root / "special_mapping" / table
        for path in sorted(folder.glob("*.json")):
            for k, v in rules.read(path).items():
                if k in self.special or path.stem != k.partition("|")[0]:
                    raise ValueError(f"特殊映射重复或文件名与 ID 不符，请核对 {path.name}")
                self.special[k] = v
        self.special.update(service.special.get(table, {}))
        touched = service.touched.get(table, set())
        disabled = {(rule["key"], rule["field"])
                    for _, rule in rules.checked_sources(service.doc, set())
                    if rule.get("scope") == "scene" and table in rule["tables"]
                    and rule["emit"] == list(range(len(rule["match"])))}
        check = []
        seen = set()
        for t, row, key, field, jp, cn, custom in rules.pairs(
                service.root, service.overrides, tables={table}, preview=True, extra_special=service.special):
            ref = t, key, field
            if ref in self.records:
                raise ValueError(f"描述主键重复，无法定位 {key} {field}")
            applied = _applied(service.matcher, cn, ref)
            view = service.display.render(t, row, field, jp, cn, applied)
            applied = bubble_rules.editor_hits(service.doc, jp, cn, applied)
            new = (key, field) in touched
            self.scenes[ref] = _summary(t, row, key, field, view["jp"], view["after"], ref, new)
            self.records[ref] = row, jp, cn, applied
            if jp and (key, field) in disabled:
                check.append((t, row, key, field, jp, cn, custom))
            for i, part in enumerate(jp or []):
                full = _location(ref, i)
                seen.add(full)
                self.uses[_identity(part)].append((ref, i, full))
            offset = 0
            for start, rule in applied:
                for pos, op in enumerate(rule["emit"]):
                    if isinstance(op, str):
                        token = start + offset + pos
                        origin = (rule["name"], pos)
                        self.by_token[ref, token] = origin
                        self.insertions[origin].append((ref, token))
                offset += len(rule["emit"]) - len(rule["match"])
        if check:
            # Disabled matches are deliberately absent from the runtime file.
            # Ask the compiler for their verified (possibly relocated) positions.
            suppressed = {}
            rules.compile_rules(service.root, service.doc, check, suppressed=suppressed)
            for (t, key, field, start), name in suppressed.items():
                _, _, cn, applied = self.records[t, key, field]
                emit = service.doc["rules"][name]["emit"]
                stop = start + len(emit)
                if any(i < stop and start < i + len(r["match"]) for i, r in applied):
                    continue
                match = list(map(rules.signature, cn[start:stop]))
                applied.append((start, dict(name=name, match=match, emit=emit, disabled=True)))
                applied.sort(key=lambda pair: pair[0])
        for full, text in self.key_jp.items():
            if full not in seen:
                self.uses[text].append((None, -1, full))
        self.current = service.merged.get(table + ".json") or service.files.mapping(
            service.pre / "temp_key_cn" / (table + ".json"))

    def source(self, full, jp, cn):
        if full in self.special:
            return "特殊映射"
        if full not in self.key_jp:
            return "动态字段"
        if self.normal.get(jp) == cn:
            return "普通翻译"
        return "本轮翻译" if self.current.get(full) == cn and self.pending else "原有译文"


class Workspace:
    def __init__(self, root, report, *, overrides=None, touched=None, merged=None):
        self.root = Path(root)
        self.pre = self.root / "pretranslate_todo"
        self.merge = report["merge"]
        self.overrides = overrides or {}
        self.touched = touched or {}
        self.merged = dict(merged or {})
        self.special = {}
        self.files = Edits(self.root)
        self.doc = self.files.mapping(self.root / "description_rules.json")
        self.config = dict(mode=report["mode"], rules=report["patterns"], trace=self.doc.get("trace", False))
        if report.get("sourceRequired"):
            self.config["sourceRequired"] = True
        self.notes = report["warnings"]
        self.tables = sorted({p.stem for p in (self.root / "data").glob("*.json")
                              if b"ProduceDescriptionType_" in p.read_bytes()}
                             | {t for t, d in self.overrides.items() if any(
                                 "Descriptions" in k for row in d["data"] for k in row)},
                             key=lambda t: (t not in self.touched, t))
        self._reset()

    def _reset(self):
        self.matcher = Matcher(self.config if self.config["mode"] == "apply" else {"rules": []})
        self.display = Display(self.root, self.overrides)
        self._table = None
        self._plan = None

    def _load(self, table):
        if table not in self.tables:
            raise ValueError("所选表没有可编辑的描述。")
        if not self._table or self._table.table != table:
            self._table = None
            self._table = Table(self, table)
            self._table.pending = table + ".json" in self.merged
        return self._table

    def list_scenes(self, table, query="", only_new=False):
        terms = query.strip().casefold().split()
        def matches(scene):
            if only_new and not scene["new"]:
                return False
            if not terms:
                return True
            text = "\n".join(scene[k] for k in ("id", "name", "field", "jp", "after")).casefold()
            text += "\n" + re.sub(r"</?nobr>", "", text)
            return all(word in text for word in terms)
        return [s for s in self._load(table).scenes.values() if matches(s)]

    def open(self, ref):
        table, key, field = ref
        data = self._load(table)
        row, jp, cn, applied = data.records[ref]
        if not jp:
            raise ValueError("当前日文与已入库的中文片段没有对齐，请先完成本表的合并。")
        values = self.display.fragments(table, row, field, cn)
        parts = []
        for i, (original, part) in enumerate(zip(jp, cn)):
            source, value = original.get("text", ""), part.get("text", "")
            full = _location(ref, i)
            parts.append(dict(jp=source, cn=value, display=values[i][0],
                              source=data.source(full, source, value),
                              protected=bubble_rules.is_locked(part) or full not in data.key_jp,
                              kind=rules.signature(part).get("type", "Unknown"),
                              count=len(data.uses[_identity(original)])))
        sequence, matches = bubble_rules.editor_layout(cn, applied)
        for start, rule in applied:
            recipe = self.doc["rules"].get(rule["name"], {})
            if rule.get("disabled") or recipe.get("scope") != "scene" or recipe.get("base"):
                continue
            # A standalone scene edit might have no template to return to.
            # Check this single row before offering a reversible off/on action.
            others = dict(self.doc["rules"])
            del others[rule["name"]]
            custom = {i for i in range(len(cn)) if _location(ref, i) in data.special}
            record = (table, row, key, field, jp, cn, custom)
            _, underlying, _ = rules.compile_rules(self.root, dict(self.doc, rules=others), [record])
            if (*ref, start) not in underlying:
                for info in matches.values():
                    if info["start"] == start:
                        info["standalone"] = True
        inserted = {}
        for i, op in enumerate(sequence):
            if isinstance(op, str):
                origin = data.by_token[ref, i]
                inserted[i] = dict(rule=origin[0], count=len(data.insertions[origin]))
        labels = [r["name"] + ("（此处停用）" if r.get("disabled") else "") for _, r in applied]
        return dict(data.scenes[ref], parts=parts, tokens=sequence, inserted=inserted, matches=matches,
                    before="".join(x[0] for x in values), rules=labels)

    def uses(self, ref, index):
        data = self._load(ref[0])
        original = data.records[ref][1][index]
        result = []
        for other, i, full in data.uses[_identity(original)]:
            if other:
                scene = data.scenes[other]
                value = data.records[other][2][i].get("text", "")
            else:
                key, _, path = full.rpartition("|")
                value = data.current.get(full, "")
                scene = _summary(ref[0], {}, key, path, data.key_jp[full], value, None)
            source = data.source(full, original.get("text", ""), value)
            result.append(dict(scene, index=i, source=source, key=full))
        return result

    def uses_inserted(self, ref, index):
        data = self._load(ref[0])
        origin = data.by_token.get((ref, index))
        return [dict(data.scenes[other], index=i, source="调序规则")
                for other, i in data.insertions.get(origin, ())]

    def render(self, ref, tokens):
        row, _, cn, _ = self._load(ref[0]).records[ref]
        values = self.display.fragments(ref[0], row, ref[2], cn)
        return "".join(values[op][0] if isinstance(op, int) else op if isinstance(op, str)
                       else op["text"] for op in tokens)

    def _translate(self, files, ref, mode, index, value, warnings):
        table, key, field = ref
        data = self._load(table)
        filename = table + ".json"
        part = self.open(ref)["parts"][index]
        full = _location(ref, index)
        jp = part["jp"]
        if part["protected"]:
            raise ValueError("引用、动态值与空占位不能直接改写。请切到调序规则，调整它前后的文字。")
        if not value or value == part["cn"]:
            raise ValueError("请输入不同的译文。删除片段请使用调序模式。")
        if re.findall(r"</?nobr>", value) != re.findall(r"</?nobr>", part["cn"]):
            raise ValueError("请保留该片段中的 <nobr> 和 </nobr> 标签。")
        if data.key_jp.get(full) != jp:
            raise ValueError("该片段与 temp_key_jp 不一致，请重新提取后再编辑。")
        extra = self.special.copy()
        if mode == "special":
            item = key.partition("|")[0]
            if not item or any(c in item for c in '\\/:*?"<>|') or item in (".", ".."):
                raise ValueError("该条目的 ID 不能用作特殊映射文件名。")
            path = self.root / "special_mapping" / table / (item + ".json")
            mapping = files.mapping(path)
            mapping[full] = value
            files.put(path, mapping)
            extra[table] = {**extra.get(table, {}), full: value}
            updates = {full: value}
            summary = "特殊映射只覆盖选中的 1 个完整键，普通译文不变。"
        else:
            if full in data.special:
                raise ValueError("此处已由特殊映射覆盖。请直接改此处，或在使用列表中选一个普通用例。")
            shared = {k for k, text in data.key_jp.items() if text == jp}
            updates = {k: value for k in shared if k not in data.special}
            path = self.pre / "jp_cn" / filename
            mapping = files.mapping(path)
            mapping[jp] = value
            files.put(path, mapping, 4)
            new = self.pre / "todo" / "new" / (table + "_translated.json")
            if new.is_file():
                inputs = files.mapping(new)
                if jp in inputs and inputs[jp] != value:
                    inputs[jp] = value
                    files.put(new, inputs)
                    warnings.append("本轮 new 中也有这句日文，将同步更新这一项，避免下次合并覆盖。")
            summary = (f"{table} 同文共 {len(shared)} 处，普通翻译覆盖 {len(updates)} 个键，"
                       f"保留 {len(shared)-len(updates)} 个特殊映射。")
        cache = self.pre / "temp_key_cn" / filename
        translations = files.mapping(cache)
        translations.update(updates)
        files.put(cache, translations)
        path = self.root / "data" / filename
        if filename in self.merged:
            merged = self.pre / "merged" / filename
            batch = files.mapping(merged)
            if batch != self.merged[filename]:
                raise ValueError("本轮 merged 文件已在外部变化，请重新合并。")
            batch.update(updates)
            files.put(merged, batch, 4)
            source = self.overrides[table]
            # Clone only rows that are addressed. The preview never mutates its input.
            table_doc = dict(source, data=list(source["data"]))
        else:
            table_doc = files.mapping(path)
        primary = table_doc["rules"]["primaryKeys"]
        keys = {k.rpartition("|")[0] for k in updates}
        edits = {}
        for pos, record in enumerate(table_doc["data"]):
            base = rules.base_key(record, primary)
            if base not in keys:
                continue
            before = collect_translatable_text(record, primary)
            for k in updates.keys() & before.keys():
                edits[k] = before[k]
            if filename in self.merged:
                record = table_doc["data"][pos] = deepcopy(record)
            fill_back_translations(record, primary, updates, filename)
        if edits.keys() != updates.keys():
            raise ValueError("有完整键在当前数据中找不到。请在该表的合并窗口里编辑，避免遗漏。")
        if edits[full] != part["cn"]:
            raise ValueError("原文已在其他窗口更改，请重新加载。")
        if filename not in self.merged:
            files.put(path, table_doc)
        raw = {k: (old, value) for k, old in edits.items() if old != value}
        return {**self.overrides, table: table_doc}, extra, raw, summary

    def _impact(self, ref, overrides, candidate, raw, warnings, scope="shared", order=None):
        """Compare the two runtime views, including other tables using a changed label."""
        matcher = Matcher(candidate if candidate["mode"] == "apply" else {"rules": []})
        display = Display(self.root, overrides)
        edited = {}
        if raw:
            data = overrides[ref[0]]
            pk = data["rules"]["primaryKeys"]
            edited = {rules.base_key(r, pk): r for r in data["data"]}
        changes, raw_groups = [], defaultdict(list)
        for full, (old, new) in raw.items():
            key, _, path = full.rpartition("|")
            match = re.fullmatch(r"(\w+)\[(\d+)\]\.text", path)
            if match:
                raw_groups[key, match[1]].append(int(match[2]))
            else:
                changes.append(dict(table=ref[0], id=_identifier(key), field=path,
                                    name=edited[key].get("name", ""), before=old, after=new))
        target = None
        replaced = defaultdict(int)
        for table, row, key, field, jp, cn, _ in rules.pairs(self.root, self.overrides, preview=True):
            updated = edited.get(key, row) if table == ref[0] else row
            current = updated[field]
            location = table, key, field
            old_hits = _applied(self.matcher, cn, location)
            new_hits = _applied(matcher, current, location)
            if order and old_hits != new_hits:
                name, removed, disabled_at = order
                by_start = dict(new_hits)
                for i, old in old_hits:
                    prior = old["name"]
                    new = by_start.get(i, {}).get("name")
                    if prior == new:
                        continue
                    if new is None and disabled_at == (*location, i):
                        continue
                    previous = self.doc["rules"].get(prior, {})
                    if prior in removed and new == name:
                        replaced[prior] += 1
                    elif (new == name and rules.SCOPE_PRIORITY.get(scope, 0)
                          > rules.SCOPE_PRIORITY.get(previous.get("scope"), 0)):
                        # A narrower override intentionally shadows its parent.
                        continue
                    else:
                        raise ValueError(f"{table} {_identifier(key)} {field}[{i}] 的原规则 {prior} "
                                         "会被意外替换或失效。请检查范围和重叠片段。")
            indices = raw_groups.pop((key, field), []) if table == ref[0] else []
            if (not indices and old_hits == new_hits and ref != (table, key, field)
                    and not (raw and ref[0] == "ProduceDescriptionLabel")):
                continue
            before = self.display.render(table, row, field, jp, cn, old_hits)
            after = display.render(table, updated, field, jp, current, new_hits)
            if ref == (table, key, field):
                target = after["after"]
            def both(view):
                normal = view["after"]
                exam = view.get("audition", [None, None, normal])[2]
                return normal if exam == normal else f"训练    {normal}\n考试 / 舞台    {exam}"
            a, b = both(before), both(after)
            if not indices and a == b:
                continue
            if scope != "shared" and (table != ref[0]
                    or (scope == "item" and row.get("id") != self._load(ref[0]).records[ref][0].get("id"))
                    or (scope == "scene" and (table, key, field) != ref)):
                raise ValueError(f"预览发现所选范围外的变化，未保存。涉及 {table} {_identifier(key)} {field}")
            if indices and a == b:
                # A protected caption can be stored in data but replaced during display.
                a += "\n存储值    " + "、".join(cn[i]["text"] for i in indices)
                b += "\n存储值    " + "、".join(current[i]["text"] for i in indices)
                field += "（仅存储值变化）"
            if [r["name"] for _, r in old_hits] != [r["name"] for _, r in new_hits]:
                field += "（调序命中变化）"
            changes.append(dict(table=table, name=updated.get("name", ""), id=_identifier(key),
                                field=field, before=a, after=b))
        if raw_groups:
            raise ValueError("部分描述无法完整定位，请重新载入。")
        for prior, count in replaced.items():
            warnings.insert(0, f"扩大范围会移除当前例外 {prior}，原有 {count} 处匹配将改用 {order[0]}。")
        indirect = sorted({c["table"] for c in changes} - {ref[0]})
        if indirect:
            warnings.append("还会影响其他表的显示，请核对 " + "、".join(indirect))
        hidden = sum("仅存储值变化" in c["field"] for c in changes)
        if hidden:
            warnings.append(f"{hidden} 组只改变存储值。引用名或现有调序仍会覆盖这部分文字。")
        return changes, target

    def preview(self, ref, mode, index, value, tokens, *, scope="scene", toggle_start=None, preferred_start=None):
        self._plan = None
        files = Edits(self.root, self.files)
        table, _, field = ref
        data = self._load(table)
        row, jp, cn, applied = data.records[ref]
        warnings = []
        new_rule = False
        order = None
        restoring = None
        doc, overrides, extra, raw = self.doc, self.overrides, self.special, {}
        if toggle_start is not None:
            if (mode != "order" or scope != "scene" or type(toggle_start) is not int
                    or tokens != bubble_rules.tokens(cn, applied)):
                raise ValueError("请先处理当前草稿，再选择「仅当前描述」切换模板。")
            active = dict(applied).get(toggle_start)
            if not active:
                raise ValueError("该位置已无可切换的规则，请重新打开描述。")
            if any(m["start"] == toggle_start and m.get("standalone")
                   for m in self.open(ref)["matches"].values()):
                raise ValueError("此处为独立调序，没有可恢复的上层模板。可直接编辑原有气泡。")
            remaining = [(i, r) for i, r in applied if i != toggle_start]
            if active.get("disabled"):
                restoring = active["name"]
                names = dict(doc["rules"])
                del names[restoring]
                doc = dict(doc, rules=names)
                start, name = toggle_start, None
            else:
                tokens = bubble_rules.tokens(cn, remaining)
        if mode == "order":
            if not restoring:
                custom = {i for i in range(len(cn)) if _location(ref, i) in data.special}
                doc, name, start = bubble_rules.propose(doc, table, row, field, jp, cn, applied, tokens, custom,
                                                        scope=scope, key=ref[1], with_start=True,
                                                        preferred_start=preferred_start)
                if toggle_start is not None and start != toggle_start:
                    raise ValueError("无法确定停用位置，请重新打开描述。")
                new_rule = name not in self.doc["rules"]
            path = self.root / "description_rules.json"
            files.put(path, bubble_rules.format_doc(files.text(path), doc, name))
            limits = {"scene": f"仅 {_identifier(ref[1])} 的 {field}[{start}] 起的选定片段",
                      "item": "当前表内同一条目 ID 的匹配，包含不同等级",
                      "table": "当前表内的匹配", "shared": "共用此规则的匹配，保留其他局部例外"}
            summary = f"{'新建' if new_rule else '更新'}调序规则 {name}。{limits[scope]}。"
            warnings.append("需要支持来源定位的新版 DMM 插件。")
        elif mode in ("normal", "special"):
            overrides, extra, raw, summary = self._translate(files, ref, mode, index, value, warnings)
        else:
            raise ValueError("未知编辑方式。")
        suppressed = {}
        candidate, hits, notes = rules.compile_rules(
            self.root, doc, rules.pairs(self.root, overrides, extra_special=extra), suppressed=suppressed)
        if mode == "order":
            location = (*ref, start)
            selected = hits.get(location)
            disabled_at = None
            if restoring and selected:
                name = selected["name"]
                tokens = bubble_rules.tokens(cn, remaining + [(start, selected)])
                summary = f"只移除停用例外 {restoring}。{field}[{start}] 恢复套用 {name}。"
            elif name and suppressed.get(location) == name and not selected:
                disabled_at = location
                previous = dict(applied)[start]
                last = start + len(previous["match"]) - 1
                summary = (f"此处不套用 {previous['name']}。仅将 {field}[{start}–{last}] 恢复为原始顺序，"
                           "同句其他位置不变。")
                if previous["name"] == name:
                    warnings.append("当前局部改写将替换为停用例外。恢复套用时会使用上层模板。")
            if toggle_start is not None and not restoring and not disabled_at:
                raise ValueError("无法确认此处已停用，未修改规则。\n" + "\n".join(notes[:4]))
            if selected and selected["name"] != name:
                blocker = selected["name"]
                level = doc["rules"][blocker].get("scope")
                label = {"scene": "仅当前描述", "item": "仅当前条目", "table": "仅当前表"}.get(level, "修改共用规则")
                raise ValueError(f"{field}[{start}] 仍受「{label}」规则 {blocker} 保护。"
                                 f"请先选择「{label}」修改该层，或从未使用此例外的位置编辑更大范围。"
                                 "原有规则均未更改。")
            if not selected and not disabled_at:
                reason = [n for n in notes if (name and name in n) or (table in n and field in n)]
                details = [re.sub(r"\|ProduceDescriptionType_\S+", "", n) for n in reason[:4]]
                issue = "没有可恢复的上层模板" if restoring else f"未命中 {name}"
                raise ValueError(f"{field}[{start}] {issue}，未更改原规则。请检查范围与重叠片段。\n" + "\n".join(details))
            order = name, self.doc["rules"].keys() - doc["rules"].keys(), disabled_at
        warnings.extend(notes)
        if candidate != self.config:
            if not self.merge:
                files.put(self.root / rules.OUTPUT, rules.render(candidate))
            else:
                warnings.append("确认导入后会重新生成 descriptionOrder.json。")
        changes, target = self._impact(ref, overrides, candidate, raw, warnings,
                                       scope if order else "shared", order)
        shared = mode == "order" and scope == "shared" and sum(
            r["name"] == name for r in hits.values()) > 1
        if shared:
            warnings.append("如只想调整当前片段，请返回并选择「仅当前描述」。")
        if order and target != self.render(ref, tokens):
            if scope == "scene":
                raise ValueError("编译结果与当前描述的草稿不同，请检查同句其他匹配。")
            isolated = [(i, rule) for i, rule in applied if i != start] + [(start, selected)]
            expected = self.display.render(table, row, field, jp, cn, isolated)["after"]
            if expected != self.render(ref, tokens):
                raise ValueError("编译结果与气泡草稿不同，请分开编辑各条规则。")
            warnings.append(f"本句多次应用 {name}，其他匹配也会一起变化，请核对完整句子。")
        if not changes or not files.changed:
            raise ValueError("没有实际变化。")
        paths = [str(p.relative_to(self.root)) for p in files.changed]
        if self.merge and raw and table + ".json" in self.merged:
            paths.append(str(Path("data") / (table + ".json")))
        if self.merge and candidate != self.config:
            paths.append(str(rules.OUTPUT))
        dirs = sorted({str(p.parent.relative_to(self.root)) for p in files.changed if not p.parent.exists()})
        plan = dict(changes=changes, summary=summary, files=paths, warnings=warnings,
                    create_dirs=dirs, shared=shared and new_rule)
        self._plan = plan, files, doc, overrides, extra, candidate, notes, ref, raw
        return plan

    def save(self, plan):
        if not self._plan or self._plan[0] is not plan:
            raise ValueError("预览已过期，请重新查看修改影响。")
        _, files, doc, overrides, extra, config, notes, ref, raw = self._plan
        if self.merge:
            self.files, self.overrides, self.special = files, overrides, extra
            table = ref[0]
            filename = table + ".json"
            if raw and filename in self.merged:
                self.merged[filename] = files.mapping(self.pre / "merged" / filename)
        else:
            files.commit()
            self.files = Edits(self.root)
        self.doc, self.config, self.notes = doc, config, notes
        self._reset()
        return "已暂存。选择「完成并导入」后写入。" if self.merge else "已保存并核对调序配置。"

    def commit(self):
        if self.merge and self.files.updated:
            self.files.commit()
