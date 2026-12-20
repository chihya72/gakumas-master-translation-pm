"""Shared desktop controls for the rule browser, editor and impact preview."""
from difflib import SequenceMatcher
from html import escape
import re

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, QRunnable, QSize,
                            Qt, QThreadPool, Signal, Slot)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListView,
    QMessageBox, QPushButton, QSplitter, QStyle, QStyledItemDelegate, QTextBrowser,
    QVBoxLayout,
)


STYLE = """
QWidget { font-family: 'Microsoft YaHei UI'; font-size: 14px; color: #182942; }
QMainWindow, QDialog { background: #f4f6fa; }
QFrame#panel { background: white; border: 1px solid #dde4ee; border-radius: 12px; }
QFrame#header { background: white; border-bottom: 1px solid #dce3ed; }
QLabel { background: transparent; border: none; }
QLabel#title { font-size: 18px; font-weight: 700; color: #15263e; }
QLabel#heading { font-size: 16px; font-weight: 650; }
QLabel#muted, QLabel#caption { font-size: 13px; color: #536581; }
QLabel#caption { font-size: 12px; }
QLabel#mark { background: #235cc6; color: white; border-radius: 9px; font-size: 18px; font-weight: 700; }
QLabel#badge { background: #eaf2ff; color: #204f9f; border-radius: 6px; padding: 4px 9px; font-size: 13px; }
QPushButton, QToolButton {
  background: white; border-radius: 7px; border: 1px solid #cdd8e6; padding: 6px 12px; min-height: 20px;
  font-weight: 500; color: #253a57;
}
QPushButton#quiet { background: transparent; border-color: transparent; color: #48617d; }
QPushButton:hover, QPushButton#quiet:hover, QToolButton:hover { background: #f0f5ff; border-color: #abc2e7; }
QPushButton:pressed, QPushButton:checked, QPushButton#quiet:checked {
  background: #e9f1ff; color: #164fae; border-color: #adc8f8; font-weight: 600;
}
QPushButton#primary { background: #235cc6; color: white; font-weight: 600; border-color: #235cc6; padding: 7px 16px; }
QPushButton#primary:hover { background: #194ba9; }
QPushButton#primary:pressed { background: #123c92; }
QPushButton:disabled, QPushButton#primary:disabled, QToolButton:disabled {
  background: #f1f4f8; color: #8293a9; border-color: #e2e8f0;
}
QPushButton:focus, QToolButton:focus { border-color: #548df0; }
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit, QTextBrowser {
  border: 1px solid #d7e0ea; background: #fff; border-radius: 7px; padding: 5px 8px;
  selection-background-color: #cde3ff; selection-color: #153e6a;
}
QLineEdit, QComboBox { min-height: 22px; }
QComboBox::drop-down { border: 0; width: 26px; }
QComboBox::down-arrow { image: none; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus { border-color: #578ae4; }
QTextBrowser, QTextEdit:read-only { border: none; background: transparent; padding: 0; }
QComboBox QAbstractItemView { padding: 4px; border: 1px solid #d7e0ea; background: white; outline: 0; }
QComboBox QAbstractItemView::item { padding: 6px; min-height: 22px; }
QCheckBox { spacing: 6px; color: #354d6d; font-size: 13px; }
QListView { background: transparent; border: 0; outline: 0; }
QSplitter::handle { background: transparent; width: 7px; height: 7px; }
QSplitter::handle:hover { background: #cdddf6; border-radius: 3px; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 0; }
QScrollBar:horizontal { height: 9px; background: transparent; margin: 0; }
QScrollBar::handle { background: #bfccdc; border-radius: 4px; min-width: 30px; min-height: 30px; }
QScrollBar::handle:hover { background: #91a5be; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {
  background: transparent; border: none; height: 0; width: 0;
}
QToolTip { background: #182942; color: white; padding: 6px; border: none; }
QProgressBar { background: #e3eaf6; border: none; border-radius: 2px; height: 4px; }
QProgressBar::chunk { background: #3773dc; border-radius: 2px; }
"""


class ComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#536581"), 1.6, Qt.SolidLine, Qt.RoundCap))
        x, y = self.width() - 15, self.height() // 2
        painter.drawLine(x - 4, y - 2, x, y + 2)
        painter.drawLine(x, y + 2, x + 4, y - 2)
        painter.end()


class _Results(QObject):
    ready = Signal(object, bool)

    def __init__(self, owner, done, failed):
        super().__init__(owner)
        self.callbacks = (done, failed)
        self.ready.connect(self.finish, Qt.QueuedConnection)

    @Slot(object, bool)
    def finish(self, value, error):
        self.deleteLater()
        self.callbacks[error](value)


class _Task(QRunnable):
    def __init__(self, work, results):
        super().__init__()
        self.work, self.results = work, results

    def run(self):
        try:
            value, error = self.work(), False
        except Exception as exc:
            value, error = exc, True
        try:
            self.results.ready.emit(value, error)
        except RuntimeError:
            pass  # The owning window closed while a read was in progress.


def run_task(owner, work, done, failed):
    QThreadPool.globalInstance().start(_Task(work, _Results(owner, done, failed)))


class _Rows(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        if role == Qt.DisplayRole:
            return self.rows[index.row()][0]
        if role == Qt.ToolTipRole:
            return "\n".join(filter(None, self.rows[index.row()]))


class _PaintRow(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.title = QFont("Microsoft YaHei UI")
        self.title.setPixelSize(14)
        self.title.setWeight(QFont.Medium)
        self.note = QFont(self.title)
        self.note.setPixelSize(12)
        self.note.setWeight(QFont.Normal)
        self.large, self.small = QFontMetrics(self.title), QFontMetrics(self.note)

    def sizeHint(self, option, index):
        return QSize(80, 61)

    def paint(self, painter, option, index):
        title, detail, badge = index.model().rows[index.row()]
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        area = option.rect.adjusted(1, 2, -2, -2)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if selected or hover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e8f1ff" if selected else "#f3f6fb"))
            painter.drawRoundedRect(area, 8, 8)
            if selected:
                painter.setBrush(QColor("#326edf"))
                painter.drawRoundedRect(area.left(), area.top() + 11, 3, 35, 1.5, 1.5)
        x, y, width = area.left()+11, area.top(), max(12, area.width()-22)
        small_width = min(width//2, self.small.horizontalAdvance(badge)) if badge else 0
        painter.setFont(self.title)
        painter.setPen(QColor("#174caa" if selected else "#20344f"))
        painter.drawText(x, y+22, self.large.elidedText(title, Qt.ElideRight, width-small_width-6))
        painter.setFont(self.note)
        painter.setPen(QColor("#375d93" if selected else "#596d85"))
        painter.drawText(x, y+43, self.small.elidedText(detail, Qt.ElideRight, width))
        if badge:
            painter.drawText(x+width-small_width, y+22, self.small.elidedText(badge, Qt.ElideRight, small_width))
        painter.restore()


class RowList(QListView):
    """Keep one lightweight model and paint just the visible bilingual rows."""
    picked = Signal(int)
    opened = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = _Rows(self)
        self.setModel(self._model)
        self.setItemDelegate(_PaintRow(self))
        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.selectionModel().currentChanged.connect(lambda idx, old: self.picked.emit(idx.row()))
        self.doubleClicked.connect(lambda idx: self.opened.emit(idx.row()))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and self.index_now() >= 0:
            self.opened.emit(self.index_now())
        else:
            super().keyPressEvent(event)

    def index_now(self):
        return self.currentIndex().row()

    def select(self, i):
        i = min(max(0, i), self._model.rowCount()-1)
        if self.index_now() == i:
            self.picked.emit(i)
        else:
            self.setCurrentIndex(self._model.index(i))

    def set_rows(self, rows, selected=0):
        self.blockSignals(True)
        try:
            self._model.beginResetModel()
            self._model.rows = rows
            self._model.endResetModel()
            self.select(selected)
        finally:
            self.blockSignals(False)
        self.picked.emit(self.index_now())


def _diff(a, b):
    left, right = [], []
    for op, i, j, k, l in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        for chunks, value, shade in ((left, a[i:j], "#ffe4d2"), (right, b[k:l], "#c9f4e5")):
            text = escape(value).replace("\n", "<br>")
            chunks.append(text if op == "equal" else f'<span style="background:{shade}">{text}</span>')
    return "".join(left), "".join(right)


class Impact(QDialog):
    """Review the complete scope of a draft before applying it."""
    def __init__(self, plan, mode, merge, parent=None, *, scope_label=""):
        super().__init__(parent)
        self.plan = plan
        self.setWindowTitle("核对修改影响")
        self.resize(min(parent.width(), 1160), min(parent.height(), 795))
        self.setMinimumSize(830, 540)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        label = {"normal": "普通翻译", "special": "特殊映射", "order": "调序规则"}[mode]
        if scope_label:
            label += "  ·  " + scope_label
        total = len(plan["changes"])
        tables = len({s["table"] for s in plan["changes"]})
        heading = QHBoxLayout()
        heading.addWidget(QLabel(f"{label}   /   影响 {tables} 张表，{total:,} 组内容", objectName="title"))
        heading.addStretch()
        self.tags = QCheckBox("显示标签")
        self.tags.setChecked(parent.raw.isChecked())
        self.tags.toggled.connect(lambda: self.describe(self.list.index_now()))
        heading.addWidget(self.tags)
        layout.addLayout(heading)
        detail = QTextBrowser()
        detail.setMaximumHeight(112)
        detail.setHtml(f'<b>{escape(plan["summary"])}</b><br><span style="color:#596d85">将更新　'
                       + "、".join(map(escape, plan["files"])) + '</span>'
                       + "".join(f'<br><span style="color:#a04312">{escape(w)}</span>' for w in plan["warnings"]))
        layout.addWidget(detail)
        split = QSplitter()
        split.setChildrenCollapsible(False)
        layout.addWidget(split, 1)
        side = QFrame(objectName="panel")
        left = QVBoxLayout(side)
        self.search = QLineEdit(placeholderText="搜索表名、名称、原文或新译文")
        self.search.setClearButtonEnabled(True)
        self.list = RowList()
        left.addWidget(self.search)
        left.addWidget(self.list)
        split.addWidget(side)
        main = QFrame(objectName="panel")
        right = QVBoxLayout(main)
        right.setContentsMargins(20, 16, 20, 16)
        self.detail = QTextBrowser()
        right.addWidget(self.detail)
        split.addWidget(main)
        split.setSizes([345, 705])
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        submit = QPushButton("确认暂存" if merge else "确认保存", objectName="primary")
        submit.setAutoDefault(False)
        if plan.get("shared"):
            shared = QCheckBox("确认修改列出位置共用的规则")
            bottom.addWidget(shared)
            submit.setEnabled(False)
            shared.toggled.connect(submit.setEnabled)
        bottom.addStretch()
        back = QPushButton("返回编辑")
        back.clicked.connect(self.reject)
        bottom.addWidget(back)
        bottom.addWidget(submit)
        submit.clicked.connect(self.confirm)
        self.list.picked.connect(self.describe)
        self.search.textChanged.connect(self.filter)
        self.filter("")

    def filter(self, query):
        self.items = [s for s in self.plan["changes"] if not query or
                      query.casefold() in "\n".join(s.values()).casefold()]
        self.list.set_rows([(s["name"] or s["after"].replace("\n", " ") or s["id"],
                             "  ·  ".join((s["id"], s["table"], s["field"])), "") for s in self.items])

    def describe(self, index):
        if index < 0:
            self.detail.setPlainText("没有符合筛选条件的场景。")
            return
        scene = self.items[index]
        original, revised = scene["before"], scene["after"]
        if not self.tags.isChecked():
            original, revised = (re.sub(r"</?nobr>", "", value) for value in (original, revised))
        before, after = _diff(original, revised)
        self.detail.setHtml(
            f'<b style="font-size:17px">{escape(scene["name"] or scene["table"])}</b>'
            f'<p style="color:#596d85">{escape(scene["table"])}　{escape(scene["field"])}'
            f'<br>{escape(scene["id"])}</p>'
            f'<h4 style="color:#a04312">修改前</h4><p style="font-size:16px">{before}</p>'
            f'<h4 style="color:#007660">修改后</h4><p style="font-size:16px">{after}</p>')

    def confirm(self):
        dirs = self.plan.get("create_dirs", [])
        if dirs and QMessageBox.question(self, "创建特殊映射目录", "是否同意保存时创建以下目录？\n\n" +
                                        "\n".join(dirs), QMessageBox.Yes | QMessageBox.No,
                                        QMessageBox.No) != QMessageBox.Yes:
            return
        self.accept()
