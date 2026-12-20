"""Offline Master description previews for the lesson and audition views."""
import json
import re
from functools import lru_cache
from pathlib import Path


_DYNAMIC = {
    "ExamValue": "数值", "ExamValue2": "数值2", "ExamTurn": "回合",
    "ExamTurnMinus": "回合差", "ExamCount": "次数",
}
_LABELS = ("ProduceDescriptionName", "ProduceDescription")
_BLANK_LINE = re.compile(r"\n    text: \|[ \t]*\n[ \t]*\n    targetId:")
_PART_SWAP = re.compile(r'\n    produceDescriptionSwapId: "?([\w.-]+)"?$', re.M)
_ROOT_SWAP = re.compile(r'^  produceDescriptionSwapId: "?([\w.-]+)"?$', re.M)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}


def _keys(path):
    """Read just the rules header when the table follows the exporter layout."""
    if not path.is_file():
        return ()
    with path.open(encoding="utf-8-sig") as stream:
        head = stream.read(4096)
    start = re.match(r'^\s*\{\s*"rules"\s*:\s*', head)
    if start:
        try:
            rules, _ = json.JSONDecoder().raw_decode(head, start.end())
            return rules.get("primaryKeys", ())
        except json.JSONDecodeError:
            pass
    return _read(path).get("rules", {}).get("primaryKeys", ())


def _swap_ids(path, primary):
    """The translation slice omits the top-level audition lookup ID."""
    if not path.is_file():
        return {}
    result = {}
    for block in re.split(r"^- " + primary + ": ", path.read_text(encoding="utf-8-sig"), flags=re.M)[1:]:
        swap = _ROOT_SWAP.search(block)
        if swap:
            result[block.partition("\n")[0].strip('"')] = swap[1]
    return result


def _blocks(path):
    """Stream large raw tables one row at a time without retaining their text."""
    with path.open(encoding="utf-8-sig") as stream:
        tail = ""
        while chunk := stream.read(256 * 1024):
            blocks = (tail + chunk).split("\n- id: ")
            tail = blocks.pop()
            for block in blocks:
                yield block.removeprefix("- id: ")
        if tail:
            yield tail.removeprefix("- id: ")


@lru_cache(maxsize=32)
def _hints(path, primary, modified):
    """Recover only newline-only YAML scalars and per-segment swap IDs.

    Cache the compact index across the pre-merge and candidate views. A hint
    is used only when the full row key, field and sequence of types agree.
    """
    hints = {}
    if not primary or primary[0] != "id":
        return hints
    key_fields = [re.compile(r"^  " + re.escape(k) + r": (.*)$", re.M) for k in primary[1:]]
    for block in _blocks(path):
        if "    text: |" not in block and not _PART_SWAP.search(block):
            continue
        key = [block.partition("\n")[0].strip('"')]
        for pattern in key_fields:
            match = pattern.search(block)
            key.append(match[1].strip('"') if match else "")
        for field in re.finditer(r"\n  (\w*Descriptions):[ \t]*\n", block):
            body = re.split(r"\n  \w+:", block[field.end() - 1:], 1)[0]
            parts = body.split("\n  - produceDescriptionType: ")[1:]
            breaks = {i for i, p in enumerate(parts) if _BLANK_LINE.search(p)}
            swaps = {i: m[1] for i, p in enumerate(parts) if (m := _PART_SWAP.search(p))}
            if breaks or swaps:
                types = tuple(p.partition("\n")[0] for p in parts)
                hints[tuple(key), field[1], types] = breaks, swaps
    return hints


class Display:
    """Resolve labels from the same (possibly uncommitted) tables as the preview."""

    def __init__(self, root, overrides=None):
        self.root = Path(root)
        self.overrides = overrides or {}
        self.orig = self.root / "gakumasu-diff" / "orig"
        self.indices = {}
        self.labels = {r["id"]: r.get("name") for r in self._table("ProduceDescriptionLabel").get("data", [])}
        self.effects = {r["type"]: r.get("name") for r in self._table("ProduceDescriptionExamEffect").get("data", [])}
        self.label_swap = _swap_ids(self.orig / "ProduceDescriptionLabel.yaml", "id")
        self.effect_swap = _swap_ids(self.orig / "ProduceDescriptionExamEffect.yaml", "type")
        jp = _read(self.root / "gakumasu-diff" / "json" / "ProduceDescriptionSwap.json")
        self.lesson, self.audition = [], []
        for doc in (jp, self._table("ProduceDescriptionSwap")):
            for index, suffix in ((self.lesson, "_Lesson"), (self.audition, "_Audition")):
                index.append({r["id"]: r["text"] for r in doc.get("data", [])
                              if r["swapType"].endswith(suffix) and r.get("text")})

    def _table(self, name):
        if name in self.overrides:
            return self.overrides[name]
        return _read(self.root / "data" / (name + ".json"))

    def _index(self, table):
        if table not in self.indices:
            path = self.orig / (table + ".yaml")
            if not path.is_file():
                return (), {}
            keys = self.overrides.get(table, {}).get("rules", {}).get("primaryKeys")
            if keys is None:
                keys = _keys(self.root / "data" / (table + ".json"))
            primary = tuple(k for k in keys if "." not in k)
            self.indices[table] = primary, _hints(path, primary, path.stat().st_mtime_ns)
        return self.indices[table]

    def _resolve(self, part, translated, line_break, swap):
        kind = part.get("produceDescriptionType", "").removeprefix("ProduceDescriptionType_")
        text = part.get("text", "")
        target = part.get("targetId", "")
        swap = part.get("produceDescriptionSwapId") or swap
        # The segment swap may be the enclosing title. In the body the game
        # resolves the linked name first, e.g. レッスン + 終了まで...
        if kind in _LABELS:
            if target == "Label_StyleDot":
                return "◆ ", "◆ "
            if translated:
                text = self.labels.get(target) or text
            swap = self.label_swap.get(target) or swap
        elif kind == "ProduceExamEffectType":
            effect = part.get("examEffectType")
            if translated:
                text = self.effects.get(effect) or text
            swap = self.effect_swap.get(effect) or swap
        elif not text and kind == "Exam":
            code = part.get("examDescriptionType", "").removeprefix("ExamDescriptionType_")
            text = "〈" + _DYNAMIC.get(code, code or "Exam") + "〉"
        elif not text and line_break and kind == "PlainText":
            text = "\n"
        normal = self.lesson[translated].get(swap, text)
        return normal, self.audition[translated].get(swap, normal)

    def fragments(self, table, row, field, parts, translated=True):
        primary, hints = self._index(table)
        pk = tuple(str(row.get(k, "")) for k in primary)
        types = tuple(p.get("produceDescriptionType") for p in parts)
        breaks, swaps = hints.get((pk, field, types), ((), {}))
        return [self._resolve(p, translated, i in breaks, swaps.get(i))
                for i, p in enumerate(parts)]

    def render(self, table, row, field, jp, cn, applied):
        """Render a full array, with rule indices referring to the original array."""
        original = self.fragments(table, row, field, jp or [], False)
        before = self.fragments(table, row, field, cn)
        snippets = {}
        edits = []
        for start, rule in sorted(applied, key=lambda hit: hit[0], reverse=True):
            emitted = []
            for op in rule["emit"]:
                if isinstance(op, int):
                    emitted.append(before[start + op])
                else:
                    text = op if isinstance(op, str) else op["text"]
                    emitted.append((text, text))
            stop = start + len(rule["match"])
            snippets[start] = ["".join(p[0] for p in segment)
                               for segment in (before[start:stop], emitted)]
            edits.append((rule["name"], start, stop, emitted))

        def apply_except(disabled=None):
            after = before.copy()
            for name, start, stop, emitted in edits:
                if name != disabled:
                    after[start:stop] = emitted
            return after

        after = apply_except()

        def scene(mode):
            return ["".join(p[mode] for p in text) for text in (original, before, after)]

        normal, audition = scene(0), scene(1)
        result = dict(zip(("jp", "before", "after"), normal))
        result["snippets"] = [snippets[start] for start, _ in applied]
        # Preserve other rules when the reviewer isolates one change in a long sentence.
        names = dict.fromkeys(rule["name"] for _, rule in applied)
        if len(names) > 1:
            result["without"] = {}
            for name in names:
                parts = apply_except(name)
                result["without"][name] = ["".join(p[mode] for p in parts) for mode in (0, 1)]
        if normal != audition:
            result["audition"] = audition
        return result
