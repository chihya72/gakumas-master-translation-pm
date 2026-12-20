"""One resizable desktop window for manual review and the merge workflow."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (
        QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
        QProgressBar, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
    )
except ImportError as exc:
    message = "描述检查与编辑需要 PySide6。请在当前 Python 环境运行 python -m pip install PySide6。"
    if __name__ == "__main__":
        from tkinter import messagebox
        messagebox.showerror("缺少图形组件", message)
    raise RuntimeError(message) from exc

from trans_tools.description_scenarios import inspect
from trans_tools.description_review import Inspector
from trans_tools.description_ui import STYLE, run_task
from trans_tools.bubble_workspace import Workspace
from trans_tools.bubble_editor import BubbleEditor


class Window(QMainWindow):
    def __init__(self, report=None, service=None, *, review_first=True, prepare=None):
        super().__init__()
        self.setWindowTitle("MasterTrans   ·   描述校对")
        self.merge = prepare is not None or bool(report and report["merge"])
        self.load_error = None
        self.report, self.service = report, service
        self.approved = self.changed = self.busy = False
        self.review = self.editor = None
        self.setMinimumSize(1070, 650)
        area = self.screen().availableGeometry()
        self.resize(min(1520, area.width()-48), min(935, area.height()-65))
        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame(objectName="header")
        layout.addWidget(header)
        nav = QHBoxLayout(header)
        nav.setContentsMargins(18, 12, 18, 12)
        nav.setSpacing(9)
        mark = QLabel("译", objectName="mark", alignment=Qt.AlignCenter)
        mark.setFixedSize(36, 36)
        nav.addWidget(mark)
        nav.addWidget(QLabel("MasterTrans", objectName="title"))
        nav.addSpacing(16)
        self.check_tab = QPushButton("调序检查", objectName="quiet", checkable=True)
        self.edit_tab = QPushButton("气泡编辑", objectName="quiet", checkable=True)
        nav.addWidget(self.check_tab)
        nav.addWidget(self.edit_tab)
        self.check_tab.clicked.connect(self.show_review)
        self.edit_tab.clicked.connect(self.show_editor)
        self.check_tab.setVisible(prepare is None and (not self.merge or review_first))
        self.edit_tab.setVisible(prepare is None)
        nav.addStretch()
        self.scope = QLabel(objectName="muted")
        nav.addWidget(self.scope)
        self.secondary = QPushButton("取消导入" if self.merge else "重新读取", objectName="quiet")
        self.secondary.clicked.connect(self.cancel if self.merge else self.reload)
        nav.addWidget(self.secondary)
        self.next_step = QPushButton(objectName="primary")
        self.next_step.clicked.connect(self.advance)
        self.next_step.setVisible(self.merge and prepare is None)
        nav.addWidget(self.next_step)
        self.pages = QStackedWidget()
        self.pages.setContentsMargins(15, 12, 15, 14)
        layout.addWidget(self.pages, 1)

        self.waiting = QWidget()
        wait = QVBoxLayout(self.waiting)
        wait.addStretch()
        hint = "正在核对本轮描述与全库调序规则…" if self.merge else "正在读取描述和调序规则…"
        wait.addWidget(QLabel(hint, objectName="heading"), 0, Qt.AlignCenter)
        progress = QProgressBar(minimum=0, maximum=0, textVisible=False)
        progress.setFixedSize(275, 4)
        wait.addWidget(progress, 0, Qt.AlignCenter)
        wait.addStretch()
        self.pages.addWidget(self.waiting)
        if report is None:
            self.reload(prepare=prepare)
        elif review_first:
            self.show_review()
        else:
            self.show_editor()

    def set_busy(self, busy):
        self.busy = busy
        for button in (self.check_tab, self.edit_tab, self.secondary, self.next_step):
            button.setEnabled(not busy)

    def switch(self, page):
        self.pages.setCurrentWidget(page)
        editing = page is self.editor
        self.check_tab.setChecked(not editing)
        self.edit_tab.setChecked(editing)
        self.next_step.setText("完成并导入" if editing else "检查完成，进入气泡编辑")
        if self.merge:
            tables = self.service.touched
            count = sum(len(v) for v in tables.values())
            status = "有暂存" if self.service.files.updated else "未写入"
            self.scope.setText(f"本轮 {len(tables)} 张表  ·  {count:,} 组描述  ·  {status}")
        else:
            self.scope.setText("独立编辑  ·  确认保存后写入仓库" if editing else "当前仓库")

    def drop(self, widget):
        if widget is not None:
            self.pages.removeWidget(widget)
            widget.deleteLater()

    def show_review(self):
        if self.editor and not self.editor.can_leave():
            self.switch(self.editor)
            return
        self.drop(self.editor)
        self.editor = None
        if self.changed:
            self.reload()
            return
        if self.review is None:
            self.review = Inspector(self.report)
            self.review.editRequested.connect(self.open_ref)
            self.pages.addWidget(self.review)
        self.switch(self.review)

    def show_editor(self):
        self.open_ref(self.review.selected_ref() if self.review else None)

    def open_ref(self, ref):
        if not self.editor:
            if self.service is None:
                self.service = Workspace(ROOT, self.report)
            if self.merge and ref and ref[1:] not in self.service.touched.get(ref[0], ()):
                ref = None
            self.editor = BubbleEditor(self.service, ref)
            self.editor.busyChanged.connect(self.set_busy)
            self.editor.saved.connect(self.saved)
            self.pages.addWidget(self.editor)
        self.switch(self.editor)

    def saved(self):
        self.changed = True
        self.switch(self.editor)

    def reload(self, *, prepare=None):
        if self.editor and not self.editor.can_leave():
            return
        self.pages.setCurrentWidget(self.waiting)
        self.drop(self.review)
        self.drop(self.editor)
        self.review = self.editor = None
        self.set_busy(True)
        self.changed = False
        if not self.merge:
            self.service = None
        service = self.service

        def read():
            if prepare is not None:
                return prepare()
            if service is None:
                return inspect(ROOT), None, True
            report = inspect(ROOT, service.overrides, service.touched, doc=service.doc,
                             compiled=(service.config, service.notes))
            return report, service, True

        def done(result):
            self.report, self.service, review_first = result
            self.check_tab.setVisible(review_first)
            self.edit_tab.show()
            self.next_step.setVisible(self.merge)
            self.set_busy(False)
            if review_first:
                self.show_review()
            else:
                self.show_editor()

        def failure(exc):
            self.set_busy(False)
            if prepare is not None:
                self.load_error = exc
                self.cancelled = True
                self.close()
                return
            QMessageBox.warning(self, "无法读取描述", str(exc))
            if self.merge:
                self.show_editor()
            else:
                self.close()

        run_task(self, read, done, failure)

    def advance(self):
        if self.editor is None:
            self.show_editor()
        elif self.editor.can_leave():
            self.approved = True
            self.close()

    def cancel(self):
        if self.editor and not self.editor.can_leave():
            return
        if self.service.files.updated and QMessageBox.question(
                self, "取消导入", "放弃本轮暂存的气泡编辑并退出导入？", QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No) != QMessageBox.Yes:
            return
        self.cancelled = True
        self.close()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        elif self.merge and not self.approved and not getattr(self, "cancelled", False):
            event.ignore()
            if self.editor is None:
                self.show_editor()
            else:
                QTimer.singleShot(0, self.cancel)
        elif not self.merge and self.editor and not self.editor.can_leave():
            event.ignore()
        else:
            event.accept()


def main(*, prepare=None):
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window(prepare=prepare)
    # Dispose the native widgets on the GUI thread even if a load error's
    # traceback keeps the Python window alive until a later background scan.
    window.setAttribute(Qt.WA_DeleteOnClose)
    window.show()
    app.exec()
    if window.load_error is not None:
        raise window.load_error
    return window.service if window.approved else False


if __name__ == "__main__":
    main()
