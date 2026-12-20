"""Flow layout for translation fragments, painted as one scrollable surface."""
from html import escape

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetrics, QPainter, QPen, QStaticText, QTransform
from PySide6.QtWidgets import QApplication, QScrollBar, QSizePolicy, QToolTip, QWidget


COLORS = {
    "normal": ("普通翻译", "#E9F2FF", "#194B86"),
    "special": ("特殊映射", "#E2F6EE", "#006046"),
    "order": ("调序规则", "#F0EAFE", "#6531A6"),
    "protected": ("引用或动态值", "#FFF2D7", "#835100"),
}
BLUE = "#1664CB"
HEIGHT, GAP, PAD = 52, 8, 6
PITCH = HEIGHT + GAP


def _label(text, font):
    label = QStaticText(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.prepare(QTransform(), font)
    return label


class BubbleCanvas(QWidget):
    picked = Signal(int)
    moved = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAccessibleName("描述气泡")
        self._title = QFont("Microsoft YaHei UI")
        self._title.setPixelSize(14)
        self._meta = QFont(self._title)
        self._meta.setPixelSize(12)
        self._metrics = QFontMetrics(self._title)
        # Some Windows font configurations show a missing-glyph box for ↵.
        self._newline = "↵" if "Segoe UI Symbol" in QFontDatabase.families() else " / "
        self._scroll = QScrollBar(Qt.Orientation.Vertical, self)
        self._scroll.setAccessibleName("滚动气泡")
        self._scroll.setSingleStep(PITCH // 3)
        self._scroll.valueChanged.connect(self.update)
        self._timer = QTimer(self, interval=32)
        self._timer.timeout.connect(self._autoscroll)
        self._items, self._boxes, self._rows = [], [], []
        self._cache = {}
        self._width = self._limit = self._content = 0
        self._selected = self._hover = self._source = self._target = -1
        self._reorder = False
        self._pointer = QPoint()

    def sizeHint(self):
        return QSize(520, 3 * PITCH + PAD)

    def minimumSizeHint(self):
        return QSize(145, 85)

    def set_reorder_enabled(self, enabled):
        self._reorder = enabled
        if not enabled:
            self._end_drag()

    def set_items(self, items, selected=0):
        keys = [(p["text"], p["kind"], p["index"], p["count"]) for p in items]
        if keys != self._items:
            self._end_drag()
            self._hover = -1
            self._items = keys
            self._layout()
        self.set_selected(selected)

    def set_selected(self, i):
        self._selected = i if 0 <= i < len(self._items) else -1
        if self._selected >= 0:
            text, kind, _, _ = self._items[i]
            meta = self._cache[self._items[i]][3]
            self.setAccessibleDescription(f"第 {i+1} 个，共 {len(self._items)} 个，"
                                          f"{COLORS[kind][0]}，{text or '待输入'}，{meta}")
            self._reveal()
        else:
            self.setAccessibleDescription("暂无气泡")
        self.update()

    def _measure(self, key):
        text, _, index, count = key
        value = text.replace("\n", self._newline)
        if text == "\n":
            value = "↵ 换行" if self._newline == "↵" else "换行"
        if not value.strip():
            value = "空格" if value else "待输入"
        info = f"[{index}]   " if index is not None else ""
        info += f"{count:,} 次" if count is not None else "新插字"
        value = self._metrics.elidedText(value, Qt.TextElideMode.ElideRight, self._limit)
        title, meta = _label(value, self._title), _label(info, self._meta)
        width = max(64, round(max(title.size().width(), meta.size().width())) + 24)
        return width, title, meta, info

    def _layout(self):
        # Keep the scroll gutter stable, so wrapping never triggers a second resize.
        self._width = self.width() - 16 - PAD
        limit = max(80, min(246, self._width - 24 - PAD))
        old = self._cache if self._limit == limit else {}
        self._limit = limit
        self._cache = {k: old.get(k) or self._measure(k) for k in dict.fromkeys(self._items)}
        x = y = PAD
        self._boxes = []
        self._rows = [0]
        for i, k in enumerate(self._items):
            width = self._cache[k][0]
            if x > PAD and x + width > self._width:
                self._rows.append(i)
                x, y = PAD, y + PITCH
            self._boxes.append(QRect(x, y, width, HEIGHT))
            x += width + GAP
        self._rows.append(len(self._items))
        self._content = y + HEIGHT + PAD if self._items else 0
        self._range()
        self.update()

    def _range(self):
        self._scroll.setPageStep(self.height())
        self._scroll.setRange(0, max(0, self._content - self.height()))
        self._scroll.setVisible(self._scroll.maximum() > 0)

    def _reveal(self):
        if self._selected < 0:
            return
        box = self._boxes[self._selected]
        top = self._scroll.value()
        if box.top() - PAD < top:
            self._scroll.setValue(box.top() - PAD)
        elif box.bottom() + PAD >= top + self.height():
            self._scroll.setValue(box.bottom() + 1 + PAD - self.height())

    def resizeEvent(self, event):
        self._scroll.setGeometry(self.width()-13, 0, 13, self.height())
        if self.width() - 16 - PAD != self._width:
            self._layout()
        else:
            self._range()
        self._reveal()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(event.rect(), Qt.GlobalColor.white)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        top = self._scroll.value()
        p.translate(0, -top)
        if not self._boxes:
            p.end()
            return
        first = self._rows[top // PITCH]
        last = self._rows[min(len(self._rows)-1, (top + self.height()) // PITCH + 1)]
        for i in range(first, last):
            box = self._boxes[i]
            key = self._items[i]
            _, bg, fg = COLORS[key[1]]
            _, title, meta, _ = self._cache[key]
            if i == self._selected:
                p.setPen(QPen(QColor(BLUE), 2 if self.hasFocus() else 1.6))
            elif i == self._hover:
                p.setPen(QPen(QColor("#84A9D9"), 1))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(box, 9, 9)
            p.setPen(QColor(fg))
            p.setFont(self._title)
            p.drawStaticText(box.x()+round((box.width()-title.size().width())/2), box.y()+6, title)
            p.setFont(self._meta)
            p.drawStaticText(box.x()+round((box.width()-meta.size().width())/2), box.y()+29, meta)
        if self._target >= 0 and self._target != self._source:
            box = self._boxes[self._target]
            x = box.left()-4 if self._target < self._source else box.right()+5
            p.setPen(QPen(QColor(BLUE), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(x, box.top()+1, x, box.bottom()-1)
        p.end()

    def _hit(self, point, closest=False):
        if not self._items:
            return -1
        y = point.y() + self._scroll.value()
        row = max(0, min(len(self._rows)-2, (y-PAD+GAP//2) // PITCH))
        first, last = self._rows[row:row+2]
        for i in range(first, last):
            box = self._boxes[i]
            if box.contains(point.x(), y) or (closest and point.x() < box.right()+GAP//2):
                return i
        return last-1 if closest else -1

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            i = self._hit(event.pos())
            if i >= 0:
                key = self._items[i]
                text = escape(key[0] or "待输入").replace("\n", self._newline + "<br>")
                if key[0] == "\n":
                    text = "换行"
                meta = self._cache[key][3]
                tip = f"<b>{COLORS[key[1]][0]}</b>　{meta}<br><span style='white-space:pre-wrap'>{text}</span>"
                QToolTip.showText(event.globalPos(), tip, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def wheelEvent(self, event):
        delta = event.pixelDelta().y() or round(event.angleDelta().y() * PITCH / 120)
        self._scroll.setValue(self._scroll.value() - delta)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._pointer = self._press = event.position().toPoint()
        i = self._hit(self._pointer)
        if i >= 0:
            if i != self._selected:
                self.picked.emit(i)
            if self._reorder:
                self._source = i

    def mouseMoveEvent(self, event):
        self._pointer = event.position().toPoint()
        if self._source >= 0 and event.buttons() & Qt.MouseButton.LeftButton:
            if self._target < 0 and (self._pointer-self._press).manhattanLength() < QApplication.startDragDistance():
                return
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._target = self._hit(self._pointer, True)
            if not self._timer.isActive():
                self._timer.start()
            self.update()
            return
        i = self._hit(self._pointer)
        if i != self._hover:
            self._hover = i
            if i < 0:
                self.unsetCursor()
            else:
                self.setCursor(Qt.CursorShape.OpenHandCursor if self._reorder else Qt.CursorShape.PointingHandCursor)
            self.update()

    def _autoscroll(self):
        y = self._pointer.y()
        step = -12 if y < 16 else 12 if y > self.height()-16 else 0
        if step and self._source >= 0:
            self._scroll.setValue(self._scroll.value() + step)
            self._target = self._hit(self._pointer, True)

    def _end_drag(self):
        self._timer.stop()
        self._source = self._target = self._hover = -1
        self.unsetCursor()
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            start, end = self._source, self._target
            self._end_drag()
            if start >= 0 and end >= 0 and start != end and self.rect().contains(event.position().toPoint()):
                self.moved.emit(start, end)

    def leaveEvent(self, event):
        if self._source < 0:
            self._end_drag()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape and self._source >= 0:
            self._end_drag()
            return
        if self._selected >= 0:
            target = {Qt.Key.Key_Left: self._selected-1, Qt.Key.Key_Right: self._selected+1,
                      Qt.Key.Key_Home: 0, Qt.Key.Key_End: len(self._items)-1}.get(key)
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                center = self._boxes[self._selected].center()
                row = center.y() // PITCH + (-1 if key == Qt.Key.Key_Up else 1)
                if 0 <= row < len(self._rows)-1:
                    first, last = self._rows[row:row+2]
                    target = min(range(first, last), key=lambda i: abs(self._boxes[i].center().x()-center.x()))
            if target is None:
                return super().keyPressEvent(event)
            if 0 <= target < len(self._items) and target != self._selected:
                if self._reorder and event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
                    self.moved.emit(self._selected, target)
                else:
                    self.picked.emit(target)
            return
        super().keyPressEvent(event)
