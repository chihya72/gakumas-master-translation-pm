"""Browse generated display rules and compare their effects on full sentences."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from html import escape
import json
import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy, QSplitter, QTextBrowser,
    QVBoxLayout, QWidget,
)

from trans_tools.description_ui import ComboBox, RowList


_TAGS = re.compile(r"</?nobr>|〈Customize\w+〉")
_FOCUS, _INVOLVED, _ALL = "本轮描述", "本轮涉及的表", "全部场景"


def _short(text):
    return " ".join(_TAGS.sub("", text).split())


def _id(scene):
    return scene["key"].split("|ProduceDescriptionType_")[0]


def _label(text, role):
    widget = QLabel(text)
    widget.setObjectName(role)
    return widget


def _combo(title):
    box = ComboBox()
    box.setAccessibleName(title)
    box.setSizeAdjustPolicy(ComboBox.AdjustToMinimumContentsLengthWithIcon)
    box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    box.setMinimumContentsLength(6)
    return box


def _panel(splitter, width):
    pane = QFrame()
    pane.setObjectName("panel")
    pane.setMinimumWidth(width)
    splitter.addWidget(pane)
    layout = QVBoxLayout(pane)
    layout.setContentsMargins(12, 12, 12, 10)
    layout.setSpacing(8)
    return layout


def _bar(layout, title, right):
    bar = QHBoxLayout()
    bar.setSpacing(6)
    bar.addWidget(title)
    bar.addStretch()
    bar.addWidget(right)
    layout.addLayout(bar)


def _html(text):
    return escape(text).replace("\n", "<br>")


def _comparison(before, after):
    """Escape game markup first. Diff the plain characters, never the HTML."""
    old, new = [], []
    for op, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        removed, added = _html(before[a:b]), _html(after[c:d])
        if op == "equal":
            old.append(removed)
            new.append(added)
        else:
            old.append(f'<span style="background:#FFE5D6;color:#903600">{removed}</span>')
            new.append(f'<span style="background:#CFF5E5;color:#005842">{added}</span>')
    return "".join(old), "".join(new)


def _block(title, body, color="#54657C"):
    return (f'<p style="margin:14px 0 3px;color:{color};font-size:13px;font-weight:600">'
            f'{escape(title)}</p><p style="margin:0;line-height:140%;white-space:pre-wrap">{body}</p>')


class Inspector(QWidget):
    editRequested = Signal(object)

    def __init__(self, report, parent=None):
        super().__init__(parent)
        self.report = report
        self.scenes = report["scenes"]
        self.current = self.variant = None
        self.active = ""
        self.tables = defaultdict(set)
        self.patterns = defaultdict(list)
        self.examples = {}
        self.searchable, self.marks, self.summaries = [], [], []
        for i, pattern in enumerate(report["patterns"]):
            self.patterns[pattern["name"]].append(i)
        # Prepare just the text needed to search and paint lists. Details are
        # computed for one selection, and never recomputed on a window resize.
        for scene in self.scenes:
            words = [scene[k] for k in ("name", "table", "field", "key", "jp", "before", "after")]
            words += [scene.get(k, "") for k in ("reason", "old_after", "prior_after")]
            text = "\n".join(words + scene.get("audition", [])).casefold()
            self.searchable.append(text + "\n" + _TAGS.sub("", text))
            self.summaries.append(scene["name"] or _short(scene["after"]) or _id(scene))
            marks = Counter(n for n, _, _ in scene["hits"])
            for n, _, _ in scene.get("old_hits", []) + scene.get("excluded", []):
                marks.setdefault(n, 0)
            self.marks.append(marks)
            for i, (name, _, _) in enumerate(scene["hits"]):
                self.tables[name].add(scene["table"])
                if i < len(scene["snippets"]):
                    sample = _short(scene["snippets"][i][1])
                    self.examples.setdefault(scene["patterns"][i], sample)
        self._layout()
        self.refresh()

    def _layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        filters = QHBoxLayout()
        filters.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("查找规则、名称、ID、日文或译文    Ctrl+F")
        self.search.setAccessibleName("搜索规则和描述")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.scope = _combo("检查范围")
        self.scope.addItems([_FOCUS, _INVOLVED, _ALL])
        if self.report["merge"]:
            self.scope.setFixedWidth(152)
            filters.addWidget(self.scope)
        else:
            self.scope.setCurrentText(_ALL)
            self.scope.setParent(self)
            self.scope.hide()
        self.table = _combo("来源表")
        self.table.addItems(["全部来源表", *sorted({s["table"] for s in self.scenes})])
        self.table.setFixedWidth(285)
        filters.addWidget(self.table)
        clear = QPushButton("重置筛选")
        clear.clicked.connect(self.clear)
        filters.addWidget(clear)
        if self.report["warnings"]:
            notes = QPushButton(f"检查提示  {len(self.report['warnings'])}")
            notes.clicked.connect(lambda: self._popup("检查提示", "\n\n".join(self.report["warnings"])))
            filters.addWidget(notes)
        layout.addLayout(filters)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

        left = _panel(splitter, 218)
        self.rule_count = _label("调序规则", "heading")
        self.multi = QCheckBox("仅跨表")
        self.multi.setToolTip("只看实际命中两张及以上来源表的规则")
        _bar(left, self.rule_count, self.multi)
        self.rules = RowList()
        self.rules.setAccessibleName("调序规则和命中次数")
        left.addWidget(self.rules, 1)
        self.recipe = QPushButton("查看源规则和实际组合")
        self.recipe.clicked.connect(self.show_rule)
        left.addWidget(self.recipe)

        middle = _panel(splitter, 240)
        self.scene_count = _label("", "muted")
        _bar(middle, _label("命中场景", "heading"), self.scene_count)
        self.pattern = _combo("按调序位置筛选")
        middle.addWidget(self.pattern)
        self.rows = RowList()
        self.rows.setAccessibleName("匹配场景，按回车进入编辑")
        middle.addWidget(self.rows, 1)
        self.scope_note = _label("", "caption")
        middle.addWidget(self.scope_note)

        right = _panel(splitter, 380)
        self.copy = QPushButton("复制定位键")
        self.copy.setObjectName("quiet")
        self.copy.clicked.connect(self.copy_key)
        _bar(right, _label("完整描述", "heading"), self.copy)
        options = QHBoxLayout()
        self.raw = QCheckBox("显示标签")
        self.only = QCheckBox("只对比选中规则")
        self.only.setToolTip("保持其他规则生效，单独对比这一条规则")
        options.addWidget(self.raw)
        options.addWidget(self.only)
        options.addStretch()
        right.addLayout(options)
        self.detail = QTextBrowser()
        self.detail.setAccessibleName("日文、调序前和调序后中文")
        self.detail.setFrameShape(QFrame.NoFrame)
        self.detail.setOpenLinks(False)
        self.detail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.detail.setStyleSheet("QTextBrowser {border:0; background:white; padding:0; color:#182942; font-size:15px;}")
        right.addWidget(self.detail, 1)
        splitter.setSizes([266, 332, 630])
        splitter.setStretchFactor(2, 1)
        hits = sum(len(s["hits"]) for s in self.scenes)
        matched = sum(bool(s["hits"]) for s in self.scenes)
        status = (f"全库    {len(self.report['rules'])} 条规则   ·   {len(self.report['patterns'])} 条配置"
                  f"   ·   {hits:,} 处命中   ·   {matched:,} / {self.report['total']:,} 组描述")
        _bar(layout, _label(status, "caption"), _label("离线预览    ·    〈数值〉等由游戏动态填入", "caption"))

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda: self.timer.start(150))
        for widget in (self.scope, self.table):
            widget.currentIndexChanged.connect(self.refresh)
        self.multi.toggled.connect(self.refresh)
        self.raw.toggled.connect(self.draw)
        self.only.toggled.connect(self.draw)
        self.rules.picked.connect(self._rule)
        self.pattern.currentIndexChanged.connect(self._list_scenes)
        self.rows.picked.connect(self._scene)
        self.rows.opened.connect(self._open)
        self.copied = QTimer(self)
        self.copied.setSingleShot(True)
        self.copied.timeout.connect(lambda: self.copy.setText("复制定位键"))
        for key, action in (("Ctrl+F", self._focus), ("Escape", self.clear)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)

    def _focus(self):
        self.search.setFocus()
        self.search.selectAll()

    def clear(self):
        self.search.clear()
        self.table.blockSignals(True)
        self.multi.blockSignals(True)
        self.scope.blockSignals(True)
        self.table.setCurrentIndex(0)
        self.multi.setChecked(False)
        self.scope.setCurrentText(_FOCUS if self.report["merge"] else _ALL)
        for widget in (self.table, self.multi, self.scope):
            widget.blockSignals(False)
        self.active = ""
        self.refresh()

    def refresh(self):
        self.timer.stop()
        terms = self.search.text().casefold().split()
        scope = self.scope.currentText()
        table = self.table.currentText() if self.table.currentIndex() else ""
        eligible = [name for name in self.report["rules"]
                    if not self.multi.isChecked() or len(self.tables[name]) > 1]
        self.groups = {name: {} for name in ["", *eligible]}
        for idx, scene in enumerate(self.scenes):
            if (scope == _FOCUS and not scene.get("touched", scene.get("reason"))
                    or scope == _INVOLVED and scene["table"] not in self.report["tables"]
                    or table and scene["table"] != table):
                continue
            for name, count in self.marks[idx].items():
                if name not in self.groups or any(t not in name.casefold() and t not in self.searchable[idx]
                                                  for t in terms):
                    continue
                self.groups[name][idx] = count
                self.groups[""][idx] = self.groups[""].get(idx, 0) + count
        self.names, records = [], []
        for name, entries in self.groups.items():
            if name and not entries and (scope != _ALL or table or any(t not in name.casefold() for t in terms)):
                continue
            tables = len({self.scenes[i]["table"] for i, count in entries.items() if count})
            sample = f"{len(entries):,} 组描述"
            if name:
                sample = next((self.examples[p] for i in entries for p in self.scenes[i]["patterns"]
                               if p in self.examples and self.report["patterns"][p]["name"] == name),
                              "暂无有效命中")
            records.append((name or "全部规则", f"{tables} 张表  ·  {sample}", f"{sum(entries.values()):,} 处"))
            self.names.append(name)
        self.rule_count.setText(f"调序规则  {len(records)-1}")
        self.rules.set_rows(records, self.names.index(self.active) if self.active in self.names else 0)

    def _rule(self, index):
        if index < 0:
            return
        name = self.names[index]
        keep = self.variant if self.active == name else None
        self.active = name
        self.recipe.setEnabled(bool(name))
        self.pattern.blockSignals(True)
        self.pattern.clear()
        counts = Counter(p for idx in self.groups[name] for p in self.scenes[idx]["patterns"])
        variants = self.variants = [p for p in self.patterns[name] if counts[p]]
        self.pattern.addItem("全部位置", None)
        for j, key in enumerate(variants, 1):
            example = self.examples.get(key, "暂无示例")
            source = self.report["patterns"][key]["match"][0].get("source")
            where = (f"{'|'.join(source['key'])}  ·  {source['field']}[{source['start']}]"
                     if source else f"{j}  ·  {counts[key]} 处")
            self.pattern.addItem(f"{where}  ·  {example}", key)
            self.pattern.setItemData(j, f"{where}\n{example}", Qt.ToolTipRole)
        self.pattern.setCurrentIndex(variants.index(keep)+1 if keep in variants and counts[keep] else 0)
        self.pattern.blockSignals(False)
        self.pattern.setVisible(len(variants) > 1)
        self._list_scenes()

    def _list_scenes(self):
        self.variant = self.pattern.currentData()
        entries = self.groups[self.active]
        if self.variant is not None:
            entries = {i: self.scenes[i]["patterns"].count(self.variant) for i in entries
                       if self.variant in self.scenes[i]["patterns"]}
        self.entries = list(entries)
        self.scene_count.setText(f"{len(entries):,} 组  ·  {sum(entries.values()):,} 处")
        if self.active:
            recipe = self.report["rules"][self.active]
            scope = {"scene": "单条描述", "item": "条目", "table": "表"}.get(recipe.get("scope"), "共用规则")
            self.scope_note.setText(f"{scope}    ·    筛选范围内 {len(self.variants)} 条配置")
        else:
            self.scope_note.setText("↑ ↓ 切换场景    ·    双击进入编辑")
        items = []
        for i in self.entries:
            scene = self.scenes[i]
            offsets = "、".join(str(start) for pattern, (name, start, _) in zip(scene["patterns"], scene["hits"])
                               if (not self.active or name == self.active)
                               and (self.variant is None or pattern == self.variant))
            field = scene["field"] + (f"[{offsets}]" if offsets else "")
            items.append((self.summaries[i], f"{_id(scene)}  ·  {scene['table']}  ·  {field}", scene.get("reason", "")))
        self.rows.set_rows(items)

    def _scene(self, index):
        self.current = self.scenes[self.entries[index]] if index >= 0 else None
        self.copy.setEnabled(self.current is not None)
        self.copy.setText("复制定位键")
        self.draw()

    def selected_ref(self):
        s = self.current
        if s and s.get("reason") != "原描述移除":
            return s["table"], s["key"], s["field"]
        return None

    def _open(self, index):
        if index >= 0:
            self._scene(index)
            if self.selected_ref():
                self.editRequested.emit(self.selected_ref())

    def draw(self):
        s = self.current
        without = s.get("without", {}).get(self.active) if s else None
        self.only.setVisible(bool(without))
        if not s:
            self.detail.setPlainText("当前筛选没有匹配的场景。可重置筛选或查看源规则。")
            return
        text = (lambda value: value) if self.raw.isChecked() else (lambda value: _TAGS.sub("", value))
        parts = []
        if s["name"]:
            parts.append(f'<b style="font-size:17px">{escape(s["name"])}</b><br>')
        parts.append(f'<span style="color:#53687F;font-size:13px">{escape(s["table"])}'
                     f'   ·   {escape(s["field"])}<br>{escape(_id(s))}</span>')
        if s.get("reason") == "原描述移除":
            parts.append(_block("原描述移除", "本轮已无此描述，以下为导入前的内容。", "#9C480C"))
        if s.get("excluded"):
            parts.append(_block("旧组合已排除，沿用旧配置时显示", _html(text(s["prior_after"])), "#9C480C"))
        single = bool(without and self.only.isChecked())
        modes = [(s["jp"], s["before"], s["after"])]
        if "audition" in s:
            modes.append(s["audition"])
        for i, (jp, before, after) in enumerate(modes):
            if len(modes) > 1:
                title = "训练" if i == 0 else "考试 / 舞台"
                parts.append(f'<p style="margin-top:18px;color:#135999"><b>{title}</b></p>')
            off = f"关闭 {self.active}，保留其他规则" if single else "调序前"
            on = f"启用 {self.active}" if single else "调序后"
            if not s["hits"] and s.get("reason") != "原描述移除":
                on = "重新生成后没有命中"
            old, new = _comparison(text(without[i] if single else before), text(after))
            parts.extend((_block("日文原文", _html(text(jp) or "未对齐")),
                          _block(off, old, "#974316"), _block(on, new, "#006C55")))
        if s.get("old_after") and s["old_after"] != s.get("prior_after"):
            parts.append(_block("导入前已调序的中文", _html(text(s["old_after"]))))
        for i, (name, start, width) in enumerate(s["hits"]):
            if (self.active and self.active != name or i >= len(s["snippets"])
                    or self.variant is not None and self.variant != s["patterns"][i]):
                continue
            old, new = map(text, s["snippets"][i])
            parts.append(_block(f"{name}   [{start}–{start+width-1}]",
                                f"{_html(old.strip())}   →   {_html(new.strip())}", "#135999"))
        for title, marks in (("当前命中", s["hits"]), ("原命中", s.get("old_hits")), ("已排除", s.get("excluded"))):
            if marks:
                lines = [f"{name}   {s['field']}[{i}–{i+w-1}]" for name, i, w in marks]
                parts.append(_block(title, _html("\n".join(lines))))
        self.detail.setHtml("".join(parts))
        self.detail.verticalScrollBar().setValue(0)
        self.copy.setToolTip(s["key"] + "|" + s["field"])

    def copy_key(self):
        if self.current:
            QApplication.clipboard().setText(self.current["key"] + "|" + self.current["field"])
            self.copy.setText("已复制")
            self.copied.start(1500)

    def show_rule(self):
        if not self.active:
            return
        tables = "、".join(sorted({self.scenes[i]["table"] for i in self.entries if self.marks[i][self.active]})) or "无"
        body = "筛选范围内命中表    " + tables + "\n\ndescription_rules.json\n"
        body += json.dumps({self.active: self.report["rules"][self.active]}, ensure_ascii=False, indent=2)
        for j, i in enumerate(self.variants, 1):
            if self.variant is None or self.variant == i:
                body += f"\n\n实际组合 {j}    ·    descriptionOrder.json\n"
                body += json.dumps(self.report["patterns"][i], ensure_ascii=False, indent=2)
        self._popup(self.active, body)

    def _popup(self, title, body):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(760, 560)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(body)
        layout.addWidget(text)
        close = QPushButton("关闭")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        dialog.exec()
