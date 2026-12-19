"""离线检查 Master 描述。以当前 data 为中文结果，其他目录仅作对照。"""
import argparse
import base64
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PLAIN = "PlainText"
LABEL = "ProduceDescriptionName"
HAND = "Label_ProduceCardPositionType_Hand"
EFFECT = "ProduceExamEffectType"
TAG = re.compile(r"</?nobr>", re.I)
NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?%?")
BLANK = re.compile(r"\n    text: \|[ \t]*\n[ \t]*\n    targetId:")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def base_key(row, keys):
    # 和 export_db_json.collect_translatable_text 一致。长键中的类型来自首项。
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


def newline_hints(path, primary):
    """只识别上游的空行块标量。按原主键及整个数组的类型序列验证后再使用。"""
    if not path.exists() or not primary or primary[0] != "id":
        return {}
    hints = {}
    for block in path.read_text(encoding="utf-8-sig").split("\n- id: "):
        if not BLANK.search(block):
            continue
        key = [block.split("\n", 1)[0].removeprefix("- id: ").strip('"')]
        for field in primary[1:]:
            m = re.search(r"^  " + re.escape(field) + r": (.*)$", block, re.M)
            key.append(m[1].strip('"') if m else "")
        for a in re.finditer(r"^  (\w*Descriptions):[ \t]*\n", block, re.M):
            body = re.split(r"^  [a-zA-Z_]\w*:", block[a.end():], 1, re.M)[0]
            items = re.split(r"^  - produceDescriptionType: ", body, flags=re.M)[1:]
            lines = [i for i, part in enumerate(items) if BLANK.search(part)]
            if lines:
                hints[tuple(key), a[1]] = ([v.split("\n", 1)[0] for v in items], lines)
    return hints


def swap_ids(path, primary):
    """仅取标签表及效果表的顶层 ASCII 标识符，不解释 YAML 正文。"""
    ids = {}
    if path.exists():
        for block in re.split(r"^- " + primary + r": ", path.read_text(encoding="utf-8-sig"), flags=re.M)[1:]:
            match = re.search(r'^  produceDescriptionSwapId: "?([\w.-]+)"?$', block, re.M)
            if match:
                ids[block.split("\n", 1)[0].strip('"')] = match[1]
    return ids


class Display:
    def __init__(self, root):
        def data(name):
            path = root / "data" / (name + ".json")
            return read(path)["data"] if path.exists() else []

        orig = root / "gakumasu-diff" / "orig"
        self.labels = {x["id"]: x.get("name", "") for x in data("ProduceDescriptionLabel")}
        self.effects = {x["type"]: x.get("name", "") for x in data("ProduceDescriptionExamEffect")}
        self.swaps = {x["id"]: x["text"] for x in data("ProduceDescriptionSwap")
                      if x["swapType"].endswith("_Audition") and x.get("text")}
        self.label_swap = swap_ids(orig / "ProduceDescriptionLabel.yaml", "id")
        self.effect_swap = swap_ids(orig / "ProduceDescriptionExamEffect.yaml", "type")

    def resolve(self, seg, kind, text):
        target = seg.get("targetId", "")
        effect = seg.get("examEffectType", "")
        if target == "Label_StyleDot" and kind in (LABEL, "ProduceDescription"):
            return "◆ ", "◆ ", "项目图标"
        if kind in (LABEL, "ProduceDescription") and self.labels.get(target):
            value, swap, source = self.labels[target], self.label_swap.get(target), "标签名称"
        elif kind == EFFECT and self.effects.get(effect):
            value, swap, source = self.effects[effect], self.effect_swap.get(effect), "效果名称"
        else:
            source = "动态值样例" if kind == "Exam" else "text"
            return text, text, source
        return value, self.swaps.get(swap, value), source


def recipes(segments):
    """只按日文和类型匹配，逐键对照旧写法。禁止将结果混入翻译数据。"""
    for i, seg in enumerate(segments):
        if seg["type"] == "ProduceCard":
            u = segments[i:i+5]
            if ([v["type"] for v in u] == ["ProduceCard", PLAIN, LABEL, PLAIN, EFFECT]
                    and u[1]["jp"] == "を" and u[4]["jp"] == "生成"
                    and u[2]["target"].startswith("Label_ProduceCardPositionType_")):
                m = re.fullmatch(r"に(?:<nobr>(\d+)枚</nobr>)?", u[3]["jp"])
                if m and m[1]:
                    yield "指定张数生成", {i+1: f"会有<nobr>{m[1]}张</nobr>在", i+3: "中"}
                elif m:
                    yield "生成", {i+1: "会在"}
        elif seg["target"] == HAND:
            u = segments[i:i+4]
            if ([v["type"] for v in u] == [LABEL, PLAIN, LABEL, PLAIN]
                    and u[2]["target"] == HAND and u[3]["jp"] == "に移動"
                    and re.fullmatch(r"が<nobr>\d+枚</nobr>になるように、山札にあるスキルカードを、ランダムに", u[1]["jp"])):
                yield "补足手牌", {i: "为了使手牌的数量"}


def tag_error(text):
    depth = 0
    for mark in TAG.findall(text):
        depth += -1 if "/" in mark else 1
        if depth < 0:
            return True
    return depth != 0


def check_text(jp, cn):
    """检查整句，容许数量、动词在不同键之间移动。返回的是复查提示。"""
    issues = []
    if tag_error(jp) and TAG.findall(jp) == TAG.findall(cn):
        issues.append(("原文标签", "日文原有 nobr 未配对，中文沿用相同的标签序列"))
    elif tag_error(cn) or tag_error(jp) or len(TAG.findall(cn)) != len(TAG.findall(jp)):
        issues.append(("标签", "nobr 配对或数量不同"))
    jp, cn = TAG.sub("", jp), TAG.sub("", cn)
    a, b = Counter(NUMBER.findall(jp)), Counter(NUMBER.findall(cn))
    if a != b:
        def fmt(nums):
            return "、".join(nums.elements()) or "无"
        issues.append(("数字", f"日文多 {fmt(a - b)} / 中文多 {fmt(b - a)}"))
    if jp.strip() and not cn.strip():
        issues.append(("缺译", "中文为空"))
    for m in re.finditer(r"(抽取|生成|选择|强化|获得|移动|增加|向|中|会在|为了使)\s*\1|向在|向中|会在在|中\d+张生成|向[^，。\n]{1,16}中生成", cn):
        issues.append(("语序", m[0]))
    for word, translated in (("生成", "生成"), ("に移動", "移动"), ("を選択", "选择"), ("枚引く", "抽取")):
        if word in jp and translated not in cn:
            issues.append(("动作", f"含「{word}」，未见「{translated}」"))
    if "抽取" in cn and re.search(r"抽取\d+张抽取", cn):
        issues.append(("动作", "抽取重复"))
    return issues


def signature(parts):
    """只用于归类，不能据此自动替换。保留普通词、效果类型和位置。"""
    return tuple((p["type"], NUMBER.sub("#", p["jp"]) if p["type"] in (PLAIN, "DiffText")
                  else "" if p["type"] in ("ProduceCard", "ProduceItem", "ProduceDrink", "ProduceCardAnyUpgradeCount")
                  else p["target"] or p["detail"]) for p in parts)


def indexed(rows, primary, name, warnings):
    result = {}
    for r in rows:
        key = tuple(str(r[k]) for k in primary)
        if key in result:
            warnings.append(f"{name} 重复主键，跳过该键 {'|'.join(key)}")
            result[key] = None
        else:
            result[key] = r
    return result


def analyze(root):
    work = root / "pretranslate_todo"
    jp_dir, cn_dir = root / "gakumasu-diff" / "json", root / "data"
    if not jp_dir.is_dir() or not cn_dir.is_dir():
        raise FileNotFoundError("缺少日文切片目录或 data")
    display = Display(root)
    warnings, rows, groups = [], [], {}
    stats, hits = Counter(), Counter()
    variants = defaultdict(set)
    tables = sorted({p.name for d in (jp_dir, cn_dir) for p in d.glob("*.json")
                     if b"ProduceDescriptionType_" in p.read_bytes()})
    for file in tables:
        table = Path(file).stem
        if not all((d / file).exists() for d in (jp_dir, cn_dir)):
            warnings.append(f"{file} 缺少日文或中文表")
            continue
        jp_doc, cn_doc = read(jp_dir / file), read(cn_dir / file)
        keys = jp_doc["rules"]["primaryKeys"]
        primary = [x for x in keys if "." not in x]
        if not primary or keys != cn_doc["rules"]["primaryKeys"]:
            warnings.append(f"{file} 两侧主键定义不一致或缺少主键，跳过")
            continue
        stats["tables"] += 1
        jp_rows = indexed(jp_doc["data"], primary, file, warnings)
        cn_rows = indexed(cn_doc["data"], primary, file, warnings)
        extras = {}
        for folder in ("temp_key_jp", "temp_key_cn", "jp_cn"):
            path = work / folder / file
            extras[folder] = read(path) if path.exists() else None
            if extras[folder] is None:
                warnings.append(f"{folder} 缺少 {file}")
        special = {}
        for path in sorted((root / "special_mapping" / table).glob("*.json")):
            for key, val in read(path).items():
                if key in special:
                    warnings.append(f"{table} 重复特殊键 {key}")
                special[key] = val
        unused = {k for k in special if "Descriptions[" in k}
        yaml_path = jp_dir.parent / "orig" / (table + ".yaml")
        hints = newline_hints(yaml_path, primary)
        if not yaml_path.exists():
            warnings.append(f"{table} 缺少原始 YAML，换行可能缺失")
        for key in sorted(jp_rows.keys() | cn_rows.keys()):
            jp_row, cn_row = jp_rows.get(key), cn_rows.get(key)
            ident = "|".join(key)
            if not jp_row or not cn_row:
                warnings.append(f"{table} 未配对主键 {ident}")
                continue
            base = base_key(jp_row, keys)
            for field in sorted(jp_row.keys() | cn_row.keys()):
                left, right = jp_row.get(field), cn_row.get(field)
                if not field.endswith("Descriptions") or not (left or right):
                    continue
                if not isinstance(left, list) or not isinstance(right, list) or len(left) != len(right):
                    warnings.append(f"{table} {ident} {field} 数组缺失或长度不同，跳过")
                    continue
                if not left or not isinstance(left[0], dict) or "produceDescriptionType" not in left[0]:
                    continue
                if any({k:v for k,v in j.items() if k != "text"} !=
                       {k:v for k,v in c.items() if k != "text"} for j,c in zip(left, right)):
                    warnings.append(f"{table} {ident} {field} 字段类型或引用不一致，跳过")
                    continue
                types, breaks = hints.get((key, field), ([], []))
                if breaks and types != [j["produceDescriptionType"] for j in left]:
                    warnings.append(f"{table} {ident} {field} YAML 结构不同，停用换行提示")
                    breaks = []
                parts, issues = [], []
                for i, (j, c) in enumerate(zip(left, right)):
                    kind = j["produceDescriptionType"].removeprefix("ProduceDescriptionType_")
                    a, b = j.get("text", ""), c.get("text", "")
                    full = f"{base}|{field}[{i}].text"
                    normal = (extras["jp_cn"] or {}).get(a)
                    piece = dict(type=kind, jp=a, cn=b, target=j.get("targetId", ""),
                                 detail=" ".join(str(v).split("_", 1)[-1] for k,v in j.items()
                                                 if k.endswith("Type") and k != "produceDescriptionType"
                                                 and v and not str(v).endswith("_Unknown")))
                    if i in breaks and not a and not b:
                        piece["br"] = True
                        stats["newlines"] += 1
                    view, battle, via = display.resolve(c, kind, b)
                    piece["via"] = via
                    if view != b:
                        piece["view"] = view
                    if battle != view:
                        piece["battle"] = battle
                    if full in special:
                        unused.discard(full)
                        piece["special"] = special[full]
                        piece["normal"] = normal
                        stats["special"] += 1
                        if b != special[full]:
                            issues.append(("映射差异", f"[{i}] data 与特殊映射不同"))
                        if via in ("标签名称", "效果名称") and (b != view or b != battle):
                            issues.append(("显示覆盖", f"[{i}] {via}可能覆盖特殊译文"))
                    elif normal is not None and normal != b and a.strip():
                        piece["normal"] = normal
                        issues.append(("映射差异", f"[{i}] data 与普通译文不同"))
                    if a.strip() and not b.strip() and not view.strip():
                        issues.append(("缺译", f"[{i}] 片段缺少中文"))
                    for folder, value in (("temp_key_jp", a), ("temp_key_cn", b)):
                        cache = extras[folder]
                        if a.strip() and cache is not None and cache.get(full) != value:
                            piece[folder] = cache.get(full)
                            issues.append(("临时文件", f"[{i}] {folder} 值不同或缺键"))
                    parts.append(piece)
                stats["segments"] += len(parts)
                def compose(lang):
                    return "".join("\n" if v.get("br") else v[lang] for v in parts)
                original, current = compose("jp"), compose("cn")
                issues.extend(check_text(original, current))
                patterns = []
                for title, repl in recipes(parts):
                    hits[title] += 1
                    patterns.append(title)
                    for i, text in repl.items():
                        parts[i]["proposed"] = text
                        if parts[i].get("special") == text:
                            stats["covered"] += 1
                        else:
                            issues.append(("句式差异", f"[{i}] 试算值与现有特殊映射不同或尚无映射"))
                sig = signature(parts)
                group = groups.setdefault(sig, len(groups) + 1)
                variants[original].add(current)
                rows.append(dict(table=table, key=ident, field=field, base=base,
                                 name=cn_row.get("name", ""), group=group, parts=parts,
                                 issues=list(dict.fromkeys(issues)), patterns=patterns,
                                 jp=original, cn=current))
        warnings.extend(f"{table} 未命中特殊键 {key}" for key in sorted(unused))
    counts = Counter()
    for row in rows:
        if row["jp"].strip() and len(variants[row["jp"]]) > 1:
            row["issues"].append(("同文异译", "相同日文全文有不同中文写法，可按原句对照"))
        counts.update(set(k for k, _ in row["issues"]))
    stats.update(arrays=len(rows), groups=len(groups), warnings=len(warnings))
    return dict(stats=stats, counts=dict(sorted(counts.items())), hits=hits,
                warnings=warnings, rows=rows)


def html(report):
    raw = json.dumps(report, ensure_ascii=False, separators=(",", ":")).encode()
    encoded = base64.b64encode(gzip.compress(raw, compresslevel=5, mtime=0)).decode()
    return Path(__file__).with_suffix(".html").read_text(encoding="utf-8").replace("__PAYLOAD__", encoded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--output", type=Path, help="独立 HTML 文件，父目录需已存在")
    opts.add_argument("--summary", action="store_true", help="只打印统计")
    opts.add_argument("--stdout", action="store_true", help="将 HTML 输出至标准输出")
    args = parser.parse_args()
    result = analyze(ROOT)
    if args.stdout:
        sys.stdout.buffer.write(html(result).encode())
        return
    print(json.dumps({k:v for k,v in result.items() if k != "rows"}, ensure_ascii=False, indent=2))
    if not args.summary:
        path = (args.output or ROOT / "logs" / "description_audit.html").resolve()
        if path.suffix.lower() != ".html" or path == Path(__file__).with_suffix(".html").resolve():
            parser.error("请指定独立的 .html 报告路径")
        path.write_text(html(result), encoding="utf-8")
        print(f"已生成 {path}")


if __name__ == "__main__":
    main()
