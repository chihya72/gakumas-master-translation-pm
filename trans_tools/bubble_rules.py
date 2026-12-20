"""Translate edited display bubbles back to description_rules.json recipes.

Editor indices are absolute input positions. Compiled and source rules use
positions relative to the start of a match. Nothing here writes to disk.
"""
import json
import re

from scripts import description_rules as rules


is_locked = rules.protected


def _shift(op, offset):
    if isinstance(op, str):
        return op
    if isinstance(op, dict):
        return {"replace": op["replace"] + offset, "text": op["text"]}
    return op + offset


def _layout(cn, applied):
    output, spans = [], []
    cursor = 0
    for start, rule in sorted(applied, key=lambda hit: hit[0]):
        stop = start + len(rule["match"])
        if start < cursor or stop > len(cn):
            raise ValueError("当前规则的命中范围重叠或超出描述，请先刷新检查。")
        output.extend(range(cursor, start))
        left = len(output)
        output.extend(_shift(op, start) for op in rule["emit"])
        spans.append((start, stop, left, len(output), rule))
        cursor = stop
    output.extend(range(cursor, len(cn)))
    return output, spans


def tokens(cn, applied):
    """Return original indices, inserted strings and absolute replacement objects."""
    return _layout(cn, applied)[0]


def editor_layout(cn, applied):
    """Map each output bubble, including inserted literals, to its input match."""
    sequence, spans = _layout(cn, applied)
    positions = {}
    for start, stop, left, right, rule in spans:
        info = dict(start=start, stop=stop, name=rule["name"], disabled=rule.get("disabled", False))
        for pos in range(left, right):
            positions[pos] = info
    return sequence, positions


def editor_hits(doc, jp, cn, applied):
    """Keep the recipe's original indices when the compiler split a plain fragment.

    The game may receive a clone and a literal to prevent another match. They
    are one editable source, not two independent translations to save back.
    """
    if not jp:
        return applied
    result = []
    for start, rule in applied:
        stop = start + len(rule["match"])
        original = jp[start:stop]
        pattern = list(map(rules.signature, cn[start:stop]))
        try:
            recipe = rules.source_recipe(doc, rule["name"])
            if (len(recipe["match"]) == len(pattern)
                    and all(rules.match(x, j, p) for x, j, p in zip(recipe["match"], original, pattern))
                    and rules.safe_emit(recipe, original, pattern, cn[start:stop]) == rule["emit"]):
                expanded = rules.expand(recipe, original)
                if expanded != rule["emit"]:
                    rule = dict(rule, emit=expanded, runtime_emit=rule["emit"])
        except (KeyError, ValueError, TypeError):
            # A previously generated configuration may outlive its source.
            # Still allow inspection; propose() checks it again before editing.
            pass
        result.append((start, rule))
    return result


def _window(cn, applied, edited, preferred_start=None):
    """Map the changed output span to one whole existing recipe or a free input range."""
    old, spans = _layout(cn, applied)
    if old == edited:
        raise ValueError("气泡顺序和文字都没有变化。")
    left = 0
    while left < min(len(old), len(edited)) and old[left] == edited[left]:
        left += 1
    tail = 0
    while tail < min(len(old), len(edited)) - left and old[-1-tail] == edited[-1-tail]:
        tail += 1
    right = len(old) - tail
    inside = [s for s in spans if s[2] <= left and right <= s[3]]
    if len(inside) > 1 and left == right:
        # A prefix on the second of two adjacent matches has exactly the
        # same output offset as a suffix on the first. Use the clicked bubble.
        preferred = [s for s in inside if s[0] == preferred_start] if preferred_start is not None else [
            s for s in inside if s[4].get("disabled")]
        if len(preferred) == 1:
            inside = preferred
    if len(inside) == 1:
        start, stop, lo, hi, rule = inside[0]
        return start, stop, edited[lo:len(edited)-len(old)+hi], rule
    if inside or any(lo < right and left < hi for _, _, lo, hi, _ in spans):
        raise ValueError("这次操作跨越了已有调序规则的边界，请分开修改。")

    # An insertion needs anchors on both sides. Include one neighbour when
    # available to avoid matching a lone punctuation mark in other sentences.
    start = left + sum((b-a) - (hi-lo) for a, b, lo, hi, _ in spans if hi <= left)
    stop = start + right - left
    source = list(map(rules.signature, cn))
    floor = max((s[1] for s in spans if s[3] <= left), default=0)
    ceiling = min((s[0] for s in spans if s[2] >= right), default=len(cn))
    emit = edited[left:len(edited)-tail]
    if left == right and all(isinstance(op, str) for op in emit):
        # A literal before/after an intact pattern would re-match every time
        # the view refreshes. Attach it to a free adjacent plain object.
        prefix = "".join(emit)
        if start == floor and stop < ceiling and not is_locked(cn[stop]):
            emit = [{"replace": stop, "text": prefix + cn[stop]["text"]}]
            stop += 1
        elif stop == ceiling and start > floor and not is_locked(cn[start-1]):
            start -= 1
            emit = [{"replace": start, "text": cn[start]["text"] + prefix}]
        elif start == floor:
            while stop < ceiling and source[stop].get("text") != "" and is_locked(cn[stop]):
                emit.append(stop)
                stop += 1
        elif stop == ceiling:
            while start > floor and source[start-1].get("text") != "" and is_locked(cn[start-1]):
                start -= 1
                emit.insert(0, start)
    while True:
        before = start > floor and source[start-1].get("text") != ""
        after = stop < ceiling and source[stop].get("text") != ""
        if before:
            start -= 1
            emit.insert(0, start)
        if after:
            emit.append(stop)
            stop += 1
        if not before and not after:
            break
        if not any(i != start and source[i:i+stop-start] == source[start:stop]
                   for i in range(len(source)-stop+start+1)):
            break
    return start, stop, emit, None


def _keep_numbers(recipe, jp, emit):
    """Do not hard-code one row's number into an existing {N} rule."""
    for old, expanded in zip(recipe["emit"], rules.expand(recipe, jp)):
        if old != expanded and expanded in emit:
            emit[emit.index(expanded)] = old
    for index, (selector, part) in enumerate(zip(recipe["match"], jp)):
        text = selector if isinstance(selector, str) else selector.get("jp")
        if not isinstance(text, str) or "{N}" not in text or index in emit:
            continue
        values = set(rules.numeric_pattern(text).fullmatch(part["text"]).groups())
        if len(values) != 1:
            raise ValueError("无法确定动态数字来源，请保留原来的数字气泡。")
        number = re.compile(r"(?<![0-9])" + next(iter(values)) + r"(?![0-9])")
        changed = 0
        for i, op in enumerate(emit):
            if isinstance(op, int):
                continue
            value = op if isinstance(op, str) else op["text"]
            changed += value.count("{N}")
            if isinstance(op, dict) and op["replace"] == index:
                value, n = number.subn("{N}", value)
                changed += n
                emit[i] = dict(op, text=value)
        if changed != 1:
            raise ValueError("该规则共用不同张数，请保留原来的数字，避免其他张数被改写。")


def propose(doc, table, row, field, jp, cn, applied, edited, custom=(), *, scope="scene", key=None,
            with_start=False, preferred_start=None):
    """Return a candidate and its name. The caller recompiles and previews all tables."""
    if not jp or len(jp) != len(cn):
        raise ValueError("日文和中文未对齐，无法生成调序规则。")
    edited = list(edited)
    source = list(map(rules.signature, cn))
    rules.validate(edited, source)
    locked = [i for i, part in enumerate(cn) if is_locked(part)]
    if [op for op in edited if isinstance(op, int) and op in locked] != locked:
        raise ValueError("带引用、动态数值或附加标记的气泡必须保留原顺序。可以移动它们前后的普通文字。")
    start, stop, output, applied_rule = _window(cn, applied, edited, preferred_start)
    pattern = source[start:stop]
    if not output or not pattern or any(p.get("text") == "" for p in pattern):
        raise ValueError("调序组合不能包含空白占位或空输出，请分段编辑。")
    emit = [_shift(op, -start) for op in output]
    rules.validate(emit, pattern)
    names = dict(doc["rules"])
    original = jp[start:stop]
    if scope not in (*rules.SCOPE_PRIORITY, "shared"):
        raise ValueError("请选择有效的修改范围。")
    current = applied_rule["name"] if applied_rule else None
    base = None
    if current:
        recipe = rules.source_recipe(doc, current)
        if (len(recipe["match"]) != len(original)
                or not all(rules.match(x, j, p) for x, j, p in zip(recipe["match"], original, pattern))
                or rules.safe_emit(recipe, original, pattern, cn[start:stop])
                != applied_rule.get("runtime_emit", applied_rule["emit"])):
            raise ValueError("源规则与当前显示组合不一致，请刷新调序配置后再编辑。")
        _keep_numbers(recipe, original, emit)
        base = recipe.get("base") if "scope" in recipe else current
        if rules.SCOPE_PRIORITY.get(recipe.get("scope"), 0) > rules.SCOPE_PRIORITY.get(scope, 0):
            # Widening from this exception replaces it. Keep other overrides intact.
            del names[current]
    else:
        selectors = []
        for j, p in zip(original, pattern):
            selector = {k: v for k, v in p.items() if k != "text"}
            selector["jp"] = j.get("text", "")
            selectors.append(selector)
        recipe = dict(match=selectors)
        if any(start <= i < stop for i in custom):
            recipe["special"] = True

    if current and recipe.get("scope") == scope:
        name = current
        revised = dict(names[name], emit=emit)
        if scope == "scene":
            # An upstream insertion may have moved this same scene.
            revised.update(start=start, anchor=rules.scene_anchor(jp, start, stop))
    elif scope == "shared" and base:
        name = base
        revised = dict(names[name], emit=emit)
    else:
        revised = {} if scope == "shared" else {"tables": [table]}
        if scope == "scene":
            if not key:
                raise ValueError("缺少当前描述的完整主键。")
            revised.update(key=key, field=field, start=start, anchor=rules.scene_anchor(jp, start, stop))
        elif scope == "item":
            if not isinstance(row.get("id"), str) or not row["id"]:
                raise ValueError("该表没有条目 ID，请选择仅当前描述或仅当前表。")
            revised["ids"] = [row["id"]]
        if scope != "shared":
            revised["scope"] = scope
        if base:
            revised["base"] = base
        else:
            revised["match"] = recipe["match"]
            if recipe.get("special"):
                revised["special"] = True
        # Reuse a matching rule hidden by the current narrower override.
        def identity(r):
            return {k: v for k, v in r.items() if k != "emit"}
        name = next((n for n, r in names.items() if identity(r) == revised), None)
        if name is None:
            prefix = f"bubble-{table}-{field}"
            n = 1
            while f"{prefix}-{n}" in doc["rules"]:
                n += 1
            name = f"{prefix}-{n}"
        revised["emit"] = emit
    names[name] = revised
    result = dict(doc, rules=names), name
    return (*result, start) if with_start else result


def _members(text, start):
    """Locate JSON members without rewriting other users' formatting."""
    decoder = json.JSONDecoder()
    i = start + 1
    while True:
        i = re.compile(r"\s*").match(text, i).end()
        if text[i] == "}":
            return
        key, i = decoder.raw_decode(text, i)
        i = re.compile(r"\s*:\s*").match(text, i).end()
        _, end = decoder.raw_decode(text, i)
        yield key, (i, end)
        i = re.compile(r"\s*").match(text, end).end()
        if text[i] != ",":
            return
        i += 1


def format_doc(old_text, doc, name):
    """Preserve hand formatting, including when widening an existing exception."""
    def compact(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    start = dict(_members(old_text, old_text.index("{")))["rules"][0]
    members = dict(_members(old_text, start))
    for removed in members.keys() - doc["rules"].keys():
        index = list(members).index(removed)
        prev = start + 1 if not index else list(members.values())[index-1][1]
        end = members[removed][1]
        if not index and len(members) > 1:
            end = old_text.index(",", end) + 1
        old_text = old_text[:prev] + old_text[end:]
        members = dict(_members(old_text, start))
    if name is None:
        return old_text
    recipe = doc["rules"][name]
    newline = "\r\n" if "\r\n" in old_text else "\n"
    if name in members:
        left, right = members[name]
        fields = dict(_members(old_text, left))
        if fields.keys() == recipe.keys():
            for k, (a, b) in reversed(fields.items()):
                if json.loads(old_text[a:b]) != recipe[k]:
                    old_text = old_text[:a] + compact(recipe[k]) + old_text[b:]
            return old_text
        # Older scene rules gain an anchor on the next edit.
        body = ("," + newline).join("      " + compact(k) + ": " + compact(v) for k, v in recipe.items())
        return old_text[:left] + "{" + newline + body + newline + "    }" + old_text[right:]
    offset = max((end for _, end in members.values()), default=start + 1)
    lines = ["    " + compact(name) + ": {",
             ("," + newline).join("      " + compact(k) + ": " + compact(v) for k, v in recipe.items()),
             "    }"]
    return old_text[:offset] + ("," if members else "") + newline + newline.join(lines) + old_text[offset:]
