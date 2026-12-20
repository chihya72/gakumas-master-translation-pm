"""GenericTrans source and translation flow for the DMM UI collector."""
from __future__ import annotations

import collections
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLAGS = re.compile(r"[0-9+＋\-－%％.×,，]+")
TOKEN = re.compile(r"\{([0-9]+)\}")


def read(path):
    with path.open(encoding="utf-8-sig") as f:
        return json.load(f, object_pairs_hook=unique_keys)


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("JSON 存在重复键，请检查源文件")
    return result


def write_batch(changes):
    """Stage all output first. Never replace a handwritten file on a failed validation."""
    temps, before, done = {}, {}, []
    try:
        for p, obj in changes.items():
            before[p] = p.read_bytes() if p.is_file() else None
            if before[p] is not None and read(p) == obj:
                continue
            if before[p] is not None and any(obj.get(k) != v for k,v in read(p).items()):
                raise ValueError(f"不能覆盖已有译文，请刷新 · {p}")
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", newline="\n",
                                             delete=False, dir=p.parent, suffix=".tmp") as f:
                temps[p] = Path(f.name)
                if (before[p] and isinstance(obj, dict) and (old := read(p))
                        and all(k in obj and obj[k] == v for k,v in old.items())):
                    # Keep existing spacing, ordering, and all handwritten values.
                    original = before[p].decode("utf8")
                    body, tail = original.rsplit("}", 1)
                    extra = {k:v for k,v in obj.items() if k not in old}
                    f.write(body.rstrip() + "," + json.dumps(extra, ensure_ascii=False, indent=4)[1:] + tail)
                else:
                    json.dump(obj, f, ensure_ascii=False, indent=4)
                    f.write("\n")
        for p, tmp in temps.items():
            if (p.read_bytes() if p.exists() else None) != before[p]:
                raise ValueError(f"文件已被修改，请刷新 · {p}")
            os.replace(tmp, p)
            done.append(p)
    except Exception:
        for p in reversed(done):
            if before[p] is None:
                p.unlink(missing_ok=True)
            else:
                p.write_bytes(before[p])
        raise
    finally:
        for t in temps.values():
            t.unlink(missing_ok=True)


def format_key(s):
    """Match StringParser::parse(s, false), including chained signs and punctuation."""
    if "{" in s:
        return None
    numbers = iter(range(len(s)))
    key = FLAGS.sub(lambda _: "{%d}" % next(numbers), s)
    return key if key != s else None


def validate(key, fmt, value=None):
    if not isinstance(key, str) or not key.strip() or key.startswith("[__split__]") or "\x00" in key:
        raise ValueError("无效的界面原文")
    if value is not None and (not isinstance(value, str) or not value.strip() or "\x00" in value):
        raise ValueError(f"译文为空或类型错误 · {key}")
    if fmt:
        tokens = TOKEN.findall(key)
        remainder = TOKEN.sub("", key)
        if (not tokens or not remainder.strip() or tokens != list(map(str, range(len(tokens)))) or
                "{" in remainder or "}" in remainder or FLAGS.search(remainder)):
            raise ValueError(f"无法被插件识别的 FMT 键 · {key}")
        if value is not None:
            rest = TOKEN.sub("", value)
            if "{" in rest or "}" in rest or sorted(TOKEN.findall(value)) != sorted(tokens):
                raise ValueError(f"请保留全部数字占位符 · {key}")
    elif value is not None and sorted(TOKEN.findall(key)) != sorted(TOKEN.findall(value)):
        raise ValueError(f"请保留原文占位符 · {key}")


def index(directory, translations=False, locations=None):
    result = collections.defaultdict(set)
    for p in sorted(directory.rglob("*.json")):
        if p.name == "home_voice_subtitles.json" or "lyrics" in p.parts:
            continue
        fmt = p.name.endswith(".fmt.json")
        obj = read(p)
        if not isinstance(obj, dict if translations else (list, dict)):
            raise ValueError(f"JSON 格式有误 · {p}")
        for k in obj:
            if isinstance(k, str) and not k.startswith("[__split__]"):
                if not translations:
                    result[fmt, k].add(p)
                elif isinstance(obj[k], str):
                    # Membership records the key even while its translation is blank.
                    values = result[fmt,k]
                    if obj[k].strip():
                        values.add(obj[k])
                    if locations is not None:
                        locations.setdefault((fmt,k), []).append(p)
    return result


@dataclass(frozen=True)
class Row:
    key: str
    fmt: bool
    originals: tuple
    sources: tuple
    values: tuple
    conflict: bool = False
    stored: bool = False
    reason: str = ""
    files: tuple = ()

    @property
    def filename(self):
        return destination(self.sources, self.fmt)

    @property
    def button(self):
        return any(s.startswith(("弹窗 · 跳转按钮", "弹窗 · 关闭按钮")) for s in self.sources)

    @property
    def state(self):
        if self.conflict:
            return "需核对"
        if self.reason:
            return self.reason
        if self.values:
            return "已有译文"
        return "已入库待译" if self.stored else "未入库"


# The source scene controls the file, never the in-game lookup key.
ROUTES = (
    ("弹窗", "popup"), ("公告", "notice"), ("兑换所 · 顶部标签", "exchange"),
    ("兑换所 · 商品名称", "items"), ("研修", "study"), ("硬币扭蛋", "gasha"),
    ("扭蛋", "gasha"), ("首页与任务", "News"), ("剧情活动", "News"),
    ("每日登录奖励", "login_bonus"), ("自选登录奖励", "login_bonus"),
    ("地方巡演", "gvg_raid"), ("巡演", "tour"), ("格子活动 · 任务", "mission"),
    ("格子活动", "trail"), ("P 排行榜", "producer_ranking"), ("TOPS", "refine"),
    ("培育", "produce"), ("登录 · 协议入口", "login"),
)


def destination(sources, fmt):
    stem = next((name for prefix,name in ROUTES if any(s.startswith(prefix) for s in sources)), "generic")
    return stem + (".fmt.json" if fmt else ".json")


def number_memory(known):
    """Only reuse a numeric pattern supported by consistent existing translations."""
    memories = collections.defaultdict(dict)
    for (fmt, jp), values in known.items():
        if fmt or not (key := format_key(jp)) or "<" in jp:
            continue
        numbers = FLAGS.findall(jp)
        if not all(re.search("[0-9]", n) for n in numbers):
            continue
        for cn in values:
            template = format_key(cn) if FLAGS.findall(cn) == numbers else None
            memories[key].setdefault(jp,set()).add(template)
    result = {}
    for key, examples in memories.items():
        vals = set().union(*examples.values())
        if len(examples) >= 2 and len(vals) == 1 and None not in vals:
            result[key] = next(iter(vals))
    return result



def preserved(text, values=()):
    # A quiz can also ask for names. Keep existing quoted Japanese answers,
    # but do not mistake a numbered issue (#11) for a social media tag.
    if re.search(r"[#＃][^\W\d]\w*|歌詞", text):
        return True
    quiz = re.fullmatch(r"Q[0-9０-９]+の回答を(.+)と予想する！?", text)
    return bool(quiz and (not values or any("「"+quiz[1]+"」" in v for v in values)))


def numeric(text):
    key = format_key(text)
    if not key or "<" in text or "}" in text or not TOKEN.sub("", key).strip():
        return None
    if not all(re.search("[0-9]", x) for x in FLAGS.findall(text)):
        return None
    return key


class Catalog(dict):
    def __init__(self, known, locations, master, master_files):
        super().__init__(known)
        self.locations = locations
        self.master = master
        self.master_files = master_files
        # Do not generalize new variants across a manually translated number.
        self.blocked = {numeric(k) for k in master}
        self.blocked.update(numeric(k) for fmt,k in self if not fmt)

    def lookup(self, text, sources):
        key = format_key(text)
        exact = (False, text)
        template = (True, key)
        legacy = (False, key)
        values = set(self.get(exact, ()))
        files = list(self.locations.get(exact, ()))
        master = self.master.get(text, ())
        stored = exact in self
        if master:
            files.extend(self.master_files.get(text, ()))
            values.update(master)
        has_fmt = template in self
        hints = legacy in self
        for ref in (template, legacy):
            if ref not in self:
                continue
            files.extend(self.locations.get(ref, ()))
            for value in self[ref]:
                try:
                    validate(key, True, value)
                    values.add(TOKEN.sub(lambda m: FLAGS.findall(text)[int(m[1])], value))
                except (ValueError, IndexError):
                    return Row(text, False, (text,), tuple(sources), tuple(sorted(values | {value})),
                               conflict=True, files=tuple(files))
        if not (stored or master or has_fmt or hints):
            return None
        reason = ""
        if stored and not self[exact] or has_fmt and not self[template]:
            reason = "已入库待译"
        elif not stored and not has_fmt:
            reason = "Master 已有" if master else "普通文件模板"
        if preserved(text, values) and values and reason != "已入库待译":
            reason = "原文保留"
        return Row(text, has_fmt and not stored, (text,), tuple(sorted(sources)), tuple(sorted(values)),
                   len(values) > 1, True, reason, tuple(dict.fromkeys(files)))


def make_rows(items, dictionary, templates=True):
    """Resolve individual samples before combining only genuinely new variants."""
    rows, pending = [], collections.defaultdict(list)
    for text, sources in items.items():
        validate(text, False)
        if not isinstance(sources,list) or not all(isinstance(x,str) for x in sources):
            raise ValueError("采集来源格式错误")
        hit = dictionary.lookup(text, sources)
        if hit:
            rows.append(hit)
            continue
        special = preserved(text)
        key = numeric(text) if templates and not special else None
        pending[key or text].append(text)
    for key, samples in pending.items():
        sources = sorted({s for text in samples for s in items[text]})
        variants = {destination(items[s], False) for s in samples}
        if (key not in dictionary.blocked and len(samples)>1 and len(variants)==1
                and all(numeric(s)==key for s in samples)):
            rows.append(Row(key,True,tuple(sorted(samples)),tuple(sources),()))
        else:
            for text in samples:
                rows.append(Row(text,False,(text,),tuple(sorted(items[text])),()))
    return sorted(rows,key=lambda r:(r.state!="未入库",not r.conflict,r.key))


class Store:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()
        self.translated = self.root / "gakumas-local" / "local-files" / "genericTrans"
        self.directory = self.translated / "genericTrans" / "index"
        self.master = self.root / "pretranslate_todo" / "jp_cn"
        self.work = self.root / "logs"
        for d in (self.directory,self.master):
            if not d.is_dir() or not d.resolve().is_relative_to(self.root):
                raise ValueError(f"本仓库缺少目录或路径越界 · {d}")

    def catalog(self):
        locations, master_files = {}, collections.defaultdict(list)
        known = index(self.translated, True, locations)
        master = collections.defaultdict(set)
        for path in sorted(self.master.glob("*.json")):
            for k,v in read(path).items():
                if isinstance(v,str) and v.strip() and k!=v:
                    master[k].add(v)
                    master_files[k].append(path)
        self.locations = locations
        return Catalog(known, locations, master, master_files)

    def suggestions(self, rows, known):
        memory = number_memory(known)
        found = {}
        for row in rows:
            if row.state!="未入库" or any(preserved(x) for x in row.originals):
                continue
            key = row.key if row.fmt else numeric(row.key)
            if key in memory:
                value = memory[key]
                if not row.fmt:
                    value = TOKEN.sub(lambda m: FLAGS.findall(row.key)[int(m[1])], value)
                try:
                    validate(row.key, row.fmt, value)
                except ValueError:
                    continue
                if value!=row.key and not re.search(r"[ぁ-んァ-ヺ]",value):
                    found[row.key] = value
        return found

    def plan(self, rows):
        known = self.catalog()
        suggestions = self.suggestions(rows, known)
        changes, seen = {}, set()
        added = waiting = 0
        for row in rows:
            if row.state!="未入库" or (row.fmt,row.key) in seen:
                continue
            if any(known.lookup(s,row.sources) for s in row.originals):
                raise ValueError("词库已变化，请刷新后重新预览")
            validate(row.key,row.fmt)
            if row.fmt and any(numeric(s)!=row.key for s in row.originals):
                raise ValueError("数字模板与原文不一致")
            if row.fmt and row.key in known.blocked:
                raise ValueError("同类原文已有单独翻译，请刷新后按原文处理")
            dest = self.directory / row.filename
            if dest.resolve().parent != self.directory.resolve() or dest.is_symlink():
                raise ValueError("入库目标必须是本仓库分类文件")
            if dest not in changes:
                changes[dest] = read(dest) if dest.exists() else {}
            if row.key in changes[dest]:
                raise ValueError("分类文件已含此键，请刷新")
            value = suggestions.get(row.key,"")
            if value:
                validate(row.key,row.fmt,value)
            changes[dest][row.key] = value
            seen.add((row.fmt,row.key))
            added += int(bool(value))
            waiting += int(not value)
        return changes,added,waiting

    def enroll(self, rows, preview):
        current = self.plan(rows)
        if current != preview:
            raise ValueError("预览后词库发生变化，请重新确认")
        changes,added,waiting = current
        if changes:
            write_batch(changes)
        return added,waiting


def simulate(path):
    store = Store()
    rows = make_rows(read(path)["items"],store.catalog())
    changes,added,waiting = store.plan(rows)
    print("仅模拟，不写入",dict(collections.Counter(r.state for r in rows)))
    print("拟预译",added,"拟留空",waiting,"目标文件",[p.name for p in changes])
    for r in rows:
        if r.conflict or r.state=="未入库":
            print(r.state,r.key,r.values)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="仅在内存模拟采集入库")
    parser.add_argument("packet",type=Path)
    simulate(parser.parse_args().packet)
