"""Interactive Master translation editor. The workspace owns all persistence."""
from collections import Counter
from html import escape
import re

from PySide6.QtCore import Qt, QSignalBlocker, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
    QSplitter, QTextBrowser, QVBoxLayout, QWidget,
)

from trans_tools.bubble_canvas import BubbleCanvas
from trans_tools.description_ui import ComboBox, Impact, RowList, run_task


MODES = {"special": "特殊映射", "normal": "普通翻译", "order": "调序规则"}
SCOPE = {
    "special": "仅覆盖当前键，写入 special_mapping。下方按原文顺序显示。",
    "normal": "修改本表相同日文的 jp_cn 译文，保留特殊映射。下方按原文顺序显示。",
}
ORDER_SCOPES = {
    "scene": ("仅当前描述", "仅改本主键、字段内选中的片段。"),
    "item": ("仅当前条目", "本表同一 ID 的匹配，含不同等级和字段。"),
    "table": ("仅当前表", "匹配本表所有条目，保留其他局部例外。"),
    "shared": ("修改共用规则", "可能跨表复用，保留其他局部例外。"),
}


def _label(text="", role="muted", flexible=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(role)
    if flexible:
        widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    return widget


def _button(text, slot, role=""):
    button = QPushButton(text)
    button.setObjectName(role)
    button.setCursor(Qt.PointingHandCursor)
    button.clicked.connect(lambda: slot())
    return button


def _panel(padding=14):
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(10)
    return frame, layout


def _reader():
    box = QTextBrowser()
    box.setFrameShape(QFrame.NoFrame)
    box.setOpenLinks(False)
    box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    box.setStyleSheet("QTextBrowser { background: #f5f8fc; color: #243954; border: 0; border-radius: 8px; padding: 5px; }")
    box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
    box.setMinimumHeight(54)
    return box


def _show(box, *rows):
    html = []
    for label, value, *accent in rows:
        color = accent[0] if accent else "#526780"
        value = escape(value).replace("\n", "<br>")
        html.append(f'<p style="margin: 0 0 6px 0"><b style="color:{color}">{escape(label)}</b>'
                    f'&nbsp;&nbsp;{value}</p>')
    box.setHtml("".join(html))
    box.verticalScrollBar().setValue(0)


def _index(token):
    return token if isinstance(token, int) else token["replace"] if isinstance(token, dict) else None


def _one(text):
    return " ".join(re.sub(r"</?nobr>", "", text).split())


class _ScopeCombo(ComboBox):
    def wheelEvent(self, event):
        # Scrolling through the editor should never broaden the edit.
        event.ignore()


class _Scenes(QWidget):
    """Search an in-memory table without creating a widget for every occurrence."""
    picked = Signal(object)
    opened = Signal(object)

    def __init__(self, placeholder):
        super().__init__()
        self.items = []
        self.filtered = []
        self.search = QLineEdit()
        self.search.setPlaceholderText(placeholder)
        self.search.setClearButtonEnabled(True)
        self.rows = RowList()
        self.rows.setMinimumHeight(60)
        self.rows.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.count = _label(role="caption")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.search)
        layout.addWidget(self.rows, 1)
        layout.addWidget(self.count)
        self.rows.picked.connect(lambda i: self.picked.emit(self.filtered[i] if i >= 0 else None))
        self.rows.opened.connect(lambda i: self.opened.emit(self.filtered[i] if i >= 0 else None))
        self.timer = QTimer(self, singleShot=True, interval=150)
        self.timer.timeout.connect(self.filter)
        self.search.textChanged.connect(lambda: self.timer.start())

    def set_rows(self, rows, ref=None, clear=True, index=None):
        self.items = rows
        if clear:
            self.search.clear()
        self.filter(ref, index)

    def filter(self, ref=None, index=None):
        self.timer.stop()
        query = _one(self.search.text()).casefold()
        self.filtered = [r for r in self.items if not query or any(
            query in _one(r.get(k, "")).casefold() for k in ("name", "id", "field", "jp", "after", "source"))]
        selected = next((i for i, r in enumerate(self.filtered) if ref and r.get("ref") == ref
                         and (index is None or r.get("index") == index)), 0)
        if ref and query and (not self.filtered or self.filtered[selected].get("ref") != ref):
            self.search.clear()
            self.filter(ref, index)
            return
        values = []
        for row in self.filtered:
            title = row["name"] or _one(row["after"]) or row["id"]
            field = row["field"]
            if row.get("index", -1) >= 0:
                field = ("调序后" if row["source"] == "调序规则" else field) + f" [{row['index']}]"
            values.append((title, f"{row['id']}  ·  {field}", row["source"]))
        self.count.setText(f"显示 {len(values):,} / {len(self.items):,} 条" if values else "没有匹配的用例")
        self.rows.set_rows(values, selected)


class BubbleEditor(QWidget):
    saved = Signal()
    busyChanged = Signal(bool)

    def __init__(self, service, initial=None, parent=None):
        super().__init__(parent)
        self.service = service
        self.scene = None
        self.busy = self.dirty = False
        self.mode = "special"
        self.history = []
        self.tokens, self.origin = [], []
        self.pos = 0
        self.batch = [t for t in service.tables if service.touched.get(t)] if service.merge else []
        self.table_name = initial[0] if initial else (self.batch or service.tables)[0]
        self.current_only = bool(self.batch)
        self._layout()
        self._sync_tables(self.table_name, self.current_only)
        self._buttons()
        self.search_key = QShortcut(QKeySequence.Find, self)
        self.search_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.search_key.activated.connect(self.scenes.search.setFocus)
        self.preview_key = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.preview_key.setContext(Qt.WidgetWithChildrenShortcut)
        self.preview_key.activated.connect(self.preview_edit)
        QTimer.singleShot(0, self, lambda: self.load_table(initial))

    def _layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        panes = QSplitter(Qt.Horizontal)
        panes.setChildrenCollapsible(False)
        layout.addWidget(panes)
        left, nav = _panel()
        center, content = _panel(16)
        content.setSpacing(8)
        right, details = _panel()
        for i, (panel, minimum) in enumerate(((left, 182), (center, 485), (right, 222))):
            panel.setMinimumWidth(minimum)
            panes.addWidget(panel)
            panes.setStretchFactor(i, int(i == 1))
        panes.setSizes([243, 745, 304])

        nav.addWidget(_label("描述场景", "heading"))
        self.table = ComboBox()
        self.table.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.table.setMinimumContentsLength(14)
        self.table.setSizeAdjustPolicy(ComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.table.activated.connect(lambda: self.load_table())
        nav.addWidget(self.table)
        self.only_new = QCheckBox("只看本轮内容")
        self.only_new.setVisible(bool(self.batch))
        self.only_new.clicked.connect(lambda: self.load_table())
        nav.addWidget(self.only_new)
        self.scenes = _Scenes("名称、ID 或正文   Ctrl+F")
        self.scenes.picked.connect(self.choose)
        nav.addWidget(self.scenes, 1)

        header = QHBoxLayout()
        self.title = _label("选择一条描述", "title", True)
        self.raw = QCheckBox("显示标签")
        self.raw.clicked.connect(self._toggle_tags)
        header.addWidget(self.title, 1)
        header.addWidget(self.raw)
        content.addLayout(header)
        self.path = _label(role="caption", flexible=True)
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        content.addWidget(self.path)
        modes = QHBoxLayout()
        modes.setSpacing(6)
        self.buttons = {}
        for key, name in MODES.items():
            button = _button(name, lambda k=key: self.change_mode(k))
            button.setCheckable(True)
            self.buttons[key] = button
            modes.addWidget(button, 1)
        content.addLayout(modes)
        scope_row = QHBoxLayout()
        self.scope_title = _label("修改范围")
        self.order_scope = _ScopeCombo()
        self.order_scope.setAccessibleName("调序规则修改范围")
        self.scope_title.setBuddy(self.order_scope)
        for code, (label, hint) in ORDER_SCOPES.items():
            self.order_scope.addItem(label, code)
            self.order_scope.setItemData(self.order_scope.count() - 1, hint, Qt.ToolTipRole)
        self.order_scope.setMinimumWidth(146)
        scope_row.addWidget(self.scope_title)
        scope_row.addWidget(self.order_scope)
        self.scope = _label(role="caption")
        self.scope.setWordWrap(True)
        scope_row.addWidget(self.scope, 1)
        self.template_toggle = _button("此处不套用", self.toggle_template)
        scope_row.addWidget(self.template_toggle)
        self.order_scope.currentIndexChanged.connect(self._scope_hint)
        content.addLayout(scope_row)
        work = QSplitter(Qt.Vertical)
        work.setChildrenCollapsible(False)
        self.compare = _reader()
        work.addWidget(self.compare)
        board = QWidget()
        vertical = QVBoxLayout(board)
        vertical.setContentsMargins(0, 0, 0, 0)
        vertical.setSpacing(6)
        legend = QHBoxLayout()
        legend.addWidget(_label("描述片段", "heading"))
        legend.addStretch()
        for text, color in (("普通", "#3c619a"), ("特殊映射", "#087459"), ("动态 / 引用", "#976013"), ("调序", "#7943ac")):
            item = _label("● " + text, "caption")
            item.setStyleSheet(f"color:{color}")
            legend.addWidget(item)
        vertical.addLayout(legend)
        self.canvas = BubbleCanvas()
        self.canvas.setMinimumHeight(70)
        self.canvas.setAccessibleName("描述气泡。方向键选择，调序模式下按住 Shift 或 Ctrl 加方向键移动。")
        self.canvas.picked.connect(self.pick_request)
        self.canvas.moved.connect(self.move)
        vertical.addWidget(self.canvas, 1)
        work.addWidget(board)
        work.setSizes([161, 246])
        content.addWidget(work, 1)

        tools = QHBoxLayout()
        tools.setSpacing(4)
        self.edit_label = _label("编辑片段", "caption", True)
        tools.addWidget(self.edit_label, 1)
        self.order_buttons = []
        for text, command in (("左移", lambda: self.move(self.pos, self.pos-1)),
                              ("右移", lambda: self.move(self.pos, self.pos+1)),
                              ("前插字", lambda: self.insert(0)), ("后插字", lambda: self.insert(1)),
                              ("删除", self.remove)):
            action = _button(text, command)
            action.setStyleSheet("QPushButton {padding: 5px 8px; min-width: 0;}")
            tools.addWidget(action)
            self.order_buttons.append(action)
        tools.addStretch()
        self.undo_button = _button("撤销", self.undo, "quiet")
        self.reset_button = _button("还原", self.reset, "quiet")
        for action in (self.undo_button, self.reset_button):
            tools.addWidget(action)
        content.addLayout(tools)
        self.input = QPlainTextEdit()
        self.input.setReadOnly(True)
        self.input.setStyleSheet("QPlainTextEdit:read-only {background: #f5f8fc; color: #536581;}")
        self.input.setTabChangesFocus(True)
        self.input.setFixedHeight(62)
        self.input.setPlaceholderText("输入译文，保留原有标签")
        self.input.textChanged.connect(self.change_text)
        content.addWidget(self.input)
        actions = QHBoxLayout()
        self.status = _label(role="caption", flexible=True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedSize(65, 6)
        self.progress.hide()
        self.preview = _button("查看修改影响", self.preview_edit, "primary")
        self.preview.setToolTip("核对所有实际变化后再保存    Ctrl+Enter")
        actions.addWidget(self.progress)
        actions.addWidget(self.status, 1)
        actions.addWidget(self.preview)
        content.addLayout(actions)

        self.use_count = _label("同表用例", "heading")
        details.addWidget(self.use_count)
        self.sources = _label(role="caption")
        self.sources.setWordWrap(True)
        details.addWidget(self.sources)
        self.meta = _reader()
        self.meta.setMaximumHeight(145)
        details.addWidget(self.meta, 2)
        details.addWidget(_label("双击用例跳转到对应片段", "caption"))
        self.uses = _Scenes("筛选同表用例")
        self.uses.picked.connect(self.use_detail)
        self.uses.opened.connect(self.jump)
        details.addWidget(self.uses, 5)
        self.context = _reader()
        details.addWidget(self.context, 3)

    def _message(self, text):
        self.status.setText(text)
        self.status.setToolTip(text)

    def _task(self, text, worker, done, failed=None):
        if self.busy:
            return
        self._message(text)
        self.scenes.timer.stop()
        self.busy = True
        self.setEnabled(False)
        self.progress.show()
        self.busyChanged.emit(True)

        def finish():
            self.busy = False
            self.progress.hide()
            self.setEnabled(True)
            self.busyChanged.emit(False)

        def failure(error):
            finish()
            if failed:
                failed()
            self._message("操作未完成")
            QMessageBox.warning(self, "操作未完成", str(error))

        def success(result):
            finish()
            done(result)

        run_task(self, worker, success, failure)

    def can_leave(self):
        if self.busy:
            return False
        if not self.dirty:
            return True
        return QMessageBox.question(self, "有未保存的编辑", "放弃当前草稿并继续？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _sync_tables(self, table, new):
        self.only_new.setChecked(new)
        self.table.clear()
        self.table.addItems(self.batch if new else self.service.tables)
        self.table.setCurrentText(table)
        self.table.setToolTip(self.table.currentText())

    def load_table(self, ref=None, saved="", order_start=None):
        def restore():
            self._sync_tables(self.table_name, self.current_only)

        if not self.can_leave():
            restore()
            return
        table, new = self.table.currentText(), self.only_new.isChecked()
        if new and table not in self.batch:
            table = self.batch[0]
        if not table:
            return

        def ready(rows):
            self.table_name, self.current_only = table, new
            self._sync_tables(table, new)
            self.scene = None
            self.dirty = False
            self.scenes.set_rows(rows, ref, clear=not saved)
            if order_start is not None and self.scene and self.scene["ref"] == ref:
                self.change_mode("order")
                pos = next((pos for pos, match in self.scene["matches"].items()
                            if match["start"] == order_start), None)
                if pos is not None:
                    self.pick(pos)
            if saved:
                self._message(saved)

        self._task(f"正在读取 {table}…", lambda: self.service.list_scenes(table, only_new=new), ready, restore)

    def _clear(self):
        self.scene = None
        self.tokens = []
        self.dirty = False
        self.history.clear()
        self.title.setText("没有匹配的描述")
        self.path.setText("请更换表或搜索条件")
        self.canvas.set_items([], 0)
        self.input.clear()
        self.input.setReadOnly(True)
        self.edit_label.clear()
        self.status.clear()
        self.use_count.setText("同表用例")
        self.sources.clear()
        self.uses.set_rows([])
        self.compare.clear()
        self.meta.clear()
        self.context.clear()
        self._buttons()

    def _restore_selection(self):
        if self.scene:
            with QSignalBlocker(self.scenes):
                self.scenes.filter(self.scene["ref"])

    def choose(self, row, index=None):
        if self.busy or (row and not row.get("ref")):
            return
        if self.scene and row and row["ref"] == self.scene["ref"] and index is None:
            return
        if not self.can_leave():
            self._restore_selection()
            return
        if not row:
            self._clear()
            return
        try:
            self.scene = self.service.open(row["ref"])
        except Exception as error:
            self._restore_selection()
            QMessageBox.warning(self, "无法打开场景", str(error))
            return
        s = self.scene
        self.title.setText(s["name"] or _one(s["after"]) or s["id"])
        self.title.setToolTip(self.title.text())
        self.path.setText("   ·   ".join((s["field"], ", ".join(s["rules"]) or "无调序规则", s["id"])))
        self.path.setToolTip(self.path.text())
        self.mode = "order" if row["source"] == "调序规则" else "special"
        self.order_scope.setCurrentIndex(0)
        self.reset(index or 0)
        if self.mode == "order" and index is not None:
            self.pick(index)
        return True

    def jump(self, row):
        if not row or not row.get("ref") or not self.choose(row, row["index"]):
            return
        if self.current_only and not row["new"]:
            self.current_only = False
            self._sync_tables(self.table_name, False)
            self.scenes.set_rows(self.service.list_scenes(self.table_name), row["ref"])
        else:
            self.scenes.set_rows(self.scenes.items, row["ref"])

    def use_detail(self, row):
        if row is None:
            self.context.clear()
            return
        suffix = f" [{row['index']}]" if row["index"] >= 0 else ""
        location = "调序后位置" if row["source"] == "调序规则" else row["field"]
        _show(self.context, (location + suffix, row["id"]), ("日文", self.literal(row["jp"])),
              ("当前", self.literal(row["after"]), "#087459"))

    def _toggle_tags(self):
        self.redraw()
        if self.scene:
            self._show_source()
        index = self.uses.rows.index_now()
        if index >= 0:
            self.use_detail(self.uses.filtered[index])

    def change_mode(self, mode):
        if mode != self.mode and self.scene and self.can_leave():
            index = _index(self.tokens[self.pos])
            self.mode = mode
            if mode == "order":
                self.order_scope.setCurrentIndex(0)
            self.reset(index or 0)
        else:
            self._buttons()

    def reset(self, index=0):
        if not self.scene:
            return
        self.tokens = (list(self.scene["tokens"]) if self.mode == "order"
                       else list(range(len(self.scene["parts"]))))
        self.initial = self.tokens.copy()
        self.origin = list(range(len(self.tokens)))
        self.history.clear()
        pos = next((i for i, token in enumerate(self.tokens) if _index(token) == index), 0)
        self.pick(pos)

    def part(self, pos):
        index = _index(self.tokens[pos])
        return self.scene["parts"][index] if index is not None else None

    def text(self, pos):
        token = self.tokens[pos]
        if isinstance(token, int):
            return self.part(pos)["display" if self.mode == "order" else "cn"]
        return token if isinstance(token, str) else token["text"]

    def locked(self, pos):
        part = self.part(pos)
        return bool(part and part["protected"])

    def extra(self, pos):
        return self.scene["inserted"].get(self.origin[pos], {})

    def pick_request(self, pos):
        if self.busy or not self.scene or pos == self.pos:
            return
        if self.mode != "order" and self.dirty:
            if not self.can_leave():
                self.canvas.set_selected(self.pos)
                return
            self.tokens = self.initial.copy()
            self.history.clear()
        self.pick(pos)

    def pick(self, pos, focus=False):
        self.pos = pos
        part = self.part(pos)
        locked = self.locked(pos)
        covered = self.mode == "normal" and part["source"] == "特殊映射"
        with QSignalBlocker(self.input):
            self.input.setPlainText(self.text(pos))
        self.input.setReadOnly(locked or covered)
        if locked:
            self.edit_label.setText("只读引用，可在调序模式下前后插字")
        elif covered:
            self.edit_label.setText("此处已用特殊映射。请从右侧选择普通用例")
        else:
            self.edit_label.setText("编辑选中片段    ·    请保留原有标签")
        self.edit_label.setToolTip(self.edit_label.text())
        self.input.setToolTip(self.edit_label.text())
        if focus:
            self.input.setFocus()

        self._show_source()
        if part:
            index = _index(self.tokens[pos])
            matches = self.service.uses(self.scene["ref"], index)
            count = part["count"]
        elif self.extra(pos):
            info = self.extra(pos)
            index = self.origin[pos]
            matches = self.service.uses_inserted(self.scene["ref"], index)
            count = info["count"]
        else:
            count, matches = 0, []
        self.use_count.setText(f"同表使用   {count:,} 次")
        counts = Counter(row["source"] for row in matches)
        self.sources.setText("    ".join(f"{key} {n:,}" for key, n in counts.items()))
        self.uses.set_rows(matches, self.scene["ref"], index=index if matches else None)
        self.redraw()

    def _show_source(self):
        part = self.part(self.pos)
        if part:
            index = _index(self.tokens[self.pos])
            self.meta.setToolTip(part["kind"])
            rows = [(f"[{index}]  {part['source']}", "引用 / 动态" if self.locked(self.pos) else "普通文本"),
                    ("日文", self.fragment_label(part["jp"])), ("译文", self.fragment_label(part["cn"]))]
            if part["cn"] != part["display"]:
                rows.append(("显示", self.fragment_label(part["display"]), "#087459"))
            _show(self.meta, *rows)
        elif self.extra(self.pos):
            info = self.extra(self.pos)
            self.meta.setToolTip(info["rule"])
            _show(self.meta, ("调序插字", info["rule"]), ("当前文字", self.fragment_label(self.text(self.pos))))
        else:
            self.meta.setToolTip("")
            _show(self.meta, ("新插字", "预览时检查可能影响的场景。"))

    def _scope_hint(self):
        order = self.mode == "order"
        self.template_toggle.setVisible(order)
        match = self._selected_match()
        self.template_toggle.setText("恢复套用" if match and match["disabled"] else "此处不套用")
        local = self.order_scope.currentData() == "scene"
        self.template_toggle.setEnabled(bool(match and local and not self.dirty and not match.get("standalone")))
        if self.dirty:
            tip = "请先处理当前草稿。"
        elif not local:
            tip = "请先选择「仅当前描述」。"
        elif not match:
            tip = "请选择已有调序模板内的气泡。"
        elif match.get("standalone"):
            tip = "此处为独立调序，没有可恢复的上层模板。"
        else:
            tip = (f"{match['name']} [{match['start']}–{match['stop']-1}]\n"
                   "仅切换这一处完整匹配。预览确认后生效。")
        self.template_toggle.setToolTip(tip)
        if self.mode == "order":
            hint = ORDER_SCOPES[self.order_scope.currentData()][1]
            if match and local:
                state = "已停用" if match["disabled"] else "已套用"
                hint = f"[{match['start']}–{match['stop']-1}] {state} · 仅影响此处匹配。"
            self.order_scope.setToolTip(hint)
            self.scope.setText(hint)
        else:
            self.scope.setText(SCOPE[self.mode])

    def _selected_match(self):
        if self.scene and self.mode == "order" and self.pos < len(self.origin):
            return self.scene.get("matches", {}).get(self.origin[self.pos])
        return None

    def _buttons(self):
        for key, button in self.buttons.items():
            button.setEnabled(bool(self.scene))
            button.setChecked(self.mode == key)
        self.preview.setEnabled(self.dirty)
        order = self.mode == "order"
        self.scope_title.setVisible(order)
        self.order_scope.setVisible(order)
        self.order_scope.setEnabled(bool(self.scene))
        self._scope_hint()
        self.canvas.set_reorder_enabled(order)
        self.edit_label.setVisible(not order)
        for action in self.order_buttons:
            action.setVisible(order)
            action.setEnabled(bool(self.scene))
        if self.scene:
            self.order_buttons[0].setEnabled(self.pos > 0)
            self.order_buttons[1].setEnabled(self.pos + 1 < len(self.tokens))
            self.order_buttons[-1].setEnabled(len(self.tokens) > 1 and not self.locked(self.pos))
        self.undo_button.setEnabled(bool(self.history))
        self.reset_button.setEnabled(self.dirty)

    def _record(self, editing=False):
        if not editing or not self.history or self.history[-1][2:] != (self.pos, True):
            self.history.append((self.tokens.copy(), self.origin.copy(), self.pos, editing))

    def undo(self):
        if self.history:
            self.tokens, self.origin, pos, _ = self.history.pop()
            self.pick(pos)

    def change_text(self):
        if not self.scene or self.busy or self.input.isReadOnly():
            return
        value = self.input.toPlainText()
        if value == self.text(self.pos):
            return
        self._record(True)
        index = _index(self.tokens[self.pos])
        if index is None:
            token = value
        elif value == self.part(self.pos)["display" if self.mode == "order" else "cn"]:
            token = index
        else:
            token = {"replace": index, "text": value}
        self.tokens[self.pos] = token
        if self.extra(self.pos):
            self._show_source()
        self.redraw()

    def insert(self, after):
        self._record()
        origin = self.origin[self.pos]
        pos = self.pos + after
        self.tokens.insert(pos, "")
        self.origin.insert(pos, ("insert", origin) if isinstance(origin, int) else origin)
        self.pick(pos, True)

    def remove(self):
        if not self.locked(self.pos) and len(self.tokens) > 1:
            self._record()
            self.tokens.pop(self.pos)
            self.origin.pop(self.pos)
            self.pick(min(self.pos, len(self.tokens)-1))

    def move(self, source, target):
        if (self.mode != "order" or source != self.pos or target == source
                or not 0 <= target < len(self.tokens)):
            return
        if self.locked(source) and any(i != source and self.locked(i)
                                      for i in range(min(target, source), max(target, source)+1)):
            self._message("带引用的片段不能相互换位。请移动它们前后的普通文字。")
            return
        self._record()
        for seq in (self.tokens, self.origin):
            seq.insert(target, seq.pop(source))
        self.pick(target)

    def literal(self, text):
        return text if self.raw.isChecked() else re.sub(r"</?nobr>", "", text)

    def fragment_label(self, text):
        # Keep one selectable bubble per segment. A label is presentation only,
        # never part of the draft, the raw edit field or the compiled rule.
        if self.raw.isChecked() or "nobr>" not in text:
            return text
        # Hide complete pairs inside one fragment. Make both boundaries of a
        # pair that spans multiple bubbles visible, even when one contains '+'.
        visible = re.sub(r"<nobr>(.*?)</nobr>", r"\1", text, flags=re.S)
        labels = {"<nobr>": "不换行开始", "</nobr>": "不换行结束"}
        return " · ".join(labels.get(piece, piece)
                          for piece in re.split(r"(</?nobr>)", visible) if piece)

    def redraw(self):
        if not self.scene:
            return
        self.dirty = self.tokens != self.initial
        self._buttons()
        self.paint()
        s = self.scene
        rows = [("日文", self.literal(s["jp"])), ("当前", self.literal(s["after"]))]
        if self.dirty:
            draft = self.service.render(s["ref"], self.tokens)
            caption = "调序草稿" if self.mode == "order" else "原始拼接草稿"
            rows.append((caption, self.literal(draft), "#087459"))
        elif self.mode != "order" and s["rules"]:
            rows.append(("未调序", self.literal(s["before"])))
        _show(self.compare, *rows)
        if self.dirty:
            bar = self.compare.verticalScrollBar()
            bar.setValue(bar.maximum())
            self._message("预览将核对全库影响。")
        elif self.mode == "order":
            self._message("拖动或按 Shift + 方向键移动，保留引用的相对顺序。")
        else:
            self._message("点选片段查看同表用例。")

    def paint(self):
        items = []
        for i, token in enumerate(self.tokens):
            part = self.part(i)
            if self.locked(i):
                kind = "protected"
            elif not isinstance(token, int) and self.mode == "order":
                kind = "order"
            elif i == self.pos and self.dirty and self.mode != "order":
                kind = self.mode
            else:
                kind = "special" if part and part["source"] == "特殊映射" else "normal"
            count = part["count"] if part else self.extra(i).get("count")
            value = part["display"] if self.locked(i) else self.text(i)
            items.append(dict(text=self.fragment_label(value), kind=kind, index=_index(token), count=count))
        self.canvas.set_items(items, self.pos)

    def toggle_template(self):
        match = self._selected_match()
        if match and not self.dirty and self.order_scope.currentData() == "scene":
            self.preview_edit(toggle_start=match["start"])

    def preview_edit(self, *, toggle_start=None):
        if (not self.dirty and toggle_start is None) or self.busy:
            return
        args = self.scene["ref"], self.mode, _index(self.tokens[self.pos]), self.text(self.pos), self.tokens.copy()
        options = {"scope": self.order_scope.currentData()} if self.mode == "order" else {}
        if toggle_start is not None:
            options["toggle_start"] = toggle_start
        elif self.mode == "order":
            matches = self.scene.get("matches", {})
            anchors = {matches[o[1]]["start"] for o in self.origin if isinstance(o, tuple) and o[1] in matches}
            if len(anchors) == 1:
                options["preferred_start"] = anchors.pop()
        self._task("正在核对全部场景和跨表影响…", lambda: self.service.preview(*args, **options),
                   lambda plan: self._impact(plan, args, options))

    def _impact(self, plan, args, options):
        scope = options.get("scope")
        if Impact(plan, self.mode, self.service.merge, self,
                  scope_label=ORDER_SCOPES[scope][0] if scope else "").exec() != QDialog.Accepted:
            self._message("修改尚未保存，可继续编辑。")
            return
        if (args[0] != self.scene["ref"] or args[1] != self.mode or args[-1] != self.tokens
                or scope and self.order_scope.currentData() != scope):
            QMessageBox.warning(self, "预览已过期", "请重新查看修改影响。")
            return

        def done(message):
            self.dirty = False
            self.saved.emit()
            self.load_table(self.scene["ref"], message, order_start=options.get("toggle_start"))

        self._task("正在暂存…" if self.service.merge else "正在保存…",
                   lambda: self.service.save(plan), done)
