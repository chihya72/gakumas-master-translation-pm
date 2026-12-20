"""Independent Windows UI for the DMM ApiTrace collector."""
import ctypes
import os
import sys
import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QAbstractTableModel, QModelIndex, QSortFilterProxyModel
from PySide6.QtGui import QFont, QColor, QDesktopServices
from PySide6.QtCore import QUrl, QLockFile
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QTableView, QVBoxLayout, QWidget,
)
from api_trace import Store, make_rows, read, preserved
from api_trace_mode import Mode, game_running

GAME = Path(r"D:\Games\gakumas")


def connected(packet):
    # A status left by a closed game must not be accepted as a live collection.
    if not packet or os.name != "nt":
        return False
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000, False, int(packet["pid"]))
    if not handle:
        return False
    handle = ctypes.c_void_p(handle)
    try:
        exit_code = ctypes.c_uint32()
        buf, n = ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
        return (kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)) and exit_code.value == 259 and
                kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(n)) and
                Path(buf.value).name.lower() == "gakumas.exe")
    finally:
        kernel.CloseHandle(handle)


def send_request(folder, session):
    token = uuid.uuid4().hex
    tmp = folder / ("api-trace." + token + ".tmp")
    try:
        tmp.write_text(session + " " + token, encoding="ascii")
        tmp.replace(folder / "api-trace.request")
    finally:
        tmp.unlink(missing_ok=True)
    return token


class Table(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.checked = set()
        self.excluded = set()

    def reset_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.checked = {(r.fmt, r.key) for r in rows if r.state == "未入库"
                        and self.excluded.isdisjoint(r.originals)}
        self.endResetModel()

    def mark_row(self, row, checked):
        if checked:
            self.excluded.difference_update(row.originals)
            self.checked.add((row.fmt,row.key))
        else:
            self.excluded.update(row.originals)
            self.checked.discard((row.fmt,row.key))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 5

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("入库", "类型", "日文原文 / 模板", "来源", "翻译进度")[section]

    def flags(self, index):
        f = super().flags(index)
        if index.column()==0 and self.rows[index.row()].state=="未入库":
            f |= Qt.ItemIsUserCheckable
        return f

    def setData(self, index, value, role=Qt.EditRole):
        if role!=Qt.CheckStateRole or index.column()!=0:
            return False
        row = self.rows[index.row()]
        if row.state!="未入库":
            return False
        check = value in (Qt.Checked, Qt.Checked.value)
        self.mark_row(row,check)
        self.dataChanged.emit(index,index)
        return True

    def data(self, index, role=Qt.DisplayRole):
        r = self.rows[index.row()]
        col = index.column()
        if role == Qt.CheckStateRole and col == 0 and r.state == "未入库":
            return Qt.Checked if (r.fmt,r.key) in self.checked else Qt.Unchecked
        if role == Qt.ToolTipRole:
            return "\n".join([r.key,*r.sources,*r.values])
        if role == Qt.ForegroundRole and col in (1,4):
            return QColor(("#7852bd" if r.fmt else "#426482") if col==1 else
                          {"已有译文":"#14775f","未入库":"#245ed1","已入库待译":"#936006","需核对":"#bb5425"}.get(r.state,"#14775f"))
        if role == Qt.DisplayRole:
            src = r.sources[0].split(" · ")[0] if r.sources else ""
            if len(r.sources)>1:
                src += f" 等 {len(r.sources)} 处"
            return ("","FMT" if r.fmt else "普通",r.key.replace("\n"," ↵ "),src,r.state)[col]


class Filter(QSortFilterProxyModel):
    status, term = "待处理", ""

    def filterAcceptsRow(self, row, parent):
        r = self.sourceModel().rows[row]
        return ((self.status == "全部" or self.status==r.state
                 or self.status=="待处理" and r.state in ("未入库","已入库待译","需核对")
                 or self.status=="FMT" and r.fmt
                 or self.status=="弹窗按钮" and r.button)
                and self.term in "\n".join((r.key,*r.sources,*r.originals,*r.values)).casefold())


STYLE = """
QWidget {font-family:"Microsoft YaHei UI"; font-size:14px; color:#203049;}
QMainWindow, QWidget#main {background:#f4f6fb}
QFrame#panel {background:white;border:1px solid #dfe5ef;border-radius:12px}
QLabel#title {font-size:23px;font-weight:700}
QLabel#section {font-size:16px;font-weight:600}
QLabel#hint {color:#60738a;font-size:13px}
QLabel#count {font-size:15px;color:#245ac2;font-weight:600}
QPushButton,QComboBox,QLineEdit {background:white;border:1px solid #cbd6e6;padding:8px 12px;border-radius:7px}
QPushButton:hover {background:#eef4ff;border-color:#8daee9}
QPushButton#primary {background:#205bce;color:white;border:1px solid #205bce;font-weight:600}
QPushButton#primary:hover {background:#154cae}
QPushButton:disabled,QPushButton#primary:disabled {background:#ebeff5;color:#8493aa;border-color:#dee5ed}
QTableView,QPlainTextEdit,QListWidget {border:0;background:white;alternate-background-color:#f7f9fc;selection-background-color:#e1edff;selection-color:#1646a3;outline:0}
QHeaderView::section {background:#f1f5fa;border:0;padding:8px 2px;color:#53657c}
QListWidget::item {padding:6px 0}
QSplitter::handle {background:transparent}
"""


class Window(QMainWindow):
    def __init__(self, store=None, game=GAME):
        super().__init__()
        self.store=store or Store()
        self.folder=game/"gakumas-local"
        self.mode=Mode(game)
        self.managed=self.mode.backup.exists()
        self.seen_game=self.managed
        self.auto=False
        self.last_session=""
        self.recovery_error=False
        self.catalog=self.store.catalog()
        self.packet={}
        self.stamp=None
        self.waiting=""
        self.start_time=0
        self.resize(1210,770)
        self.setMinimumSize(960,620)
        self.setWindowTitle("ApiTrace  ·  DMM 界面文本采集")
        body=QWidget(objectName="main")
        self.setCentralWidget(body)
        layout=QVBoxLayout(body)
        layout.setContentsMargins(23,20,23,20)
        layout.setSpacing(14)
        def button(parent, title, callback, primary=False):
            b=QPushButton(title)
            if primary:
                b.setObjectName("primary")
            b.clicked.connect(callback)
            parent.addWidget(b)
            return b

        head=QHBoxLayout()
        head.addWidget(QLabel("ApiTrace",objectName="title"))
        head.addWidget(QLabel("  DMM",objectName="hint"))
        head.addStretch()
        self.state=QLabel("等待采集专用版",objectName="hint")
        head.addWidget(self.state)
        self.choose_button=button(head,"游戏目录",self.choose)
        self.switch=button(head,"启动采集模式",self.switch_mode)
        self.restore_button=button(head,"还原汉化",self.restore)
        self.start=button(head,"一键采集",self.collect,True)
        layout.addLayout(head)
        self.location=QLabel(objectName="hint")
        self.location.setTextFormat(Qt.PlainText)
        layout.addWidget(self.location)
        panels=QSplitter()
        panels.setHandleWidth(12)
        layout.addWidget(panels,1)
        left,right=QFrame(objectName="panel"),QFrame(objectName="panel")
        panels.addWidget(left)
        panels.addWidget(right)
        panels.setStretchFactor(0,3)
        panels.setStretchFactor(1,1)
        panels.setSizes([810,340])
        l=QVBoxLayout(left)
        l.setContentsMargins(14,14,14,14)
        controls=QHBoxLayout()
        self.search=QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索日文、场景、字段或译文")
        controls.addWidget(self.search)
        self.filter=QComboBox()
        self.filter.addItems(["待处理","未入库","已入库待译","需核对","全部","已有译文","Master 已有","普通文件模板","原文保留","FMT","弹窗按钮"])
        controls.addWidget(self.filter)
        self.fmt=QCheckBox("归纳数字")
        self.fmt.setChecked(True)
        self.fmt.setToolTip("新键有两种以上数字时建议 FMT 模板。已经入库的普通键和模板沿用原有分类。")
        controls.addWidget(self.fmt)
        l.addLayout(controls)
        self.model=Table()
        self.proxy=Filter()
        self.proxy.setSourceModel(self.model)
        self.table=QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QTableView.SelectRows)
        self.table.setSelectionMode(QTableView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setShowGrid(False)
        for i,n in enumerate([53,63,300,155,91]):
            self.table.setColumnWidth(i,n)
        self.table.horizontalHeader().setSectionResizeMode(2,QHeaderView.Stretch)
        l.addWidget(self.table,1)
        bar=QHBoxLayout()
        self.n=QLabel(objectName="count")
        bar.addWidget(self.n)
        bar.addStretch()
        button(bar,"全选当前",lambda:self.mark(True))
        button(bar,"取消当前",lambda:self.mark(False))
        l.addLayout(bar)
        r=QVBoxLayout(right)
        r.setContentsMargins(15,16,15,16)
        r.addWidget(QLabel("列表采集进度",objectName="section"))
        coverage=QHBoxLayout()
        self.buttons=button(coverage,"弹窗按钮 0",self.show_buttons)
        self.fields=button(coverage,"字段统计",self.show_fields)
        r.addLayout(coverage)
        self.progress=QListWidget()
        r.addWidget(self.progress,1)
        r.addWidget(QLabel("来源与原文",objectName="section"))
        self.detail=QPlainTextEdit()
        self.detail.setReadOnly(True)
        r.addWidget(self.detail,1)
        foot=QHBoxLayout()
        button(foot,"打开分类目录",lambda:self.open_dir(self.store.directory))
        self.open_class=button(foot,"打开所选分类文件",self.open_selected)
        self.open_class.setEnabled(False)
        foot.addStretch()
        button(foot,"模拟入库",self.preview)
        button(foot,"刷新译文",self.reload_catalog)
        self.export=button(foot,"预翻译并分类入库",self.save,True)
        layout.addLayout(foot)
        self.hint=QLabel("先启动采集模式，再从 DMM 打开游戏。到达首页后自动采集，退出游戏会还原汉化。",objectName="hint")
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.model.dataChanged.connect(self.summary)
        self.table.selectionModel().currentChanged.connect(self.details)
        self.search.textChanged.connect(self.filter_rows)
        self.filter.currentTextChanged.connect(self.filter_rows)
        self.fmt.toggled.connect(self.refresh)
        self.setStyleSheet(STYLE)
        self.timer=QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.poll()
        self.timer.start(650)

    def open_dir(self, path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def show_buttons(self):
        self.search.clear()
        self.filter.setCurrentText("待处理" if self.filter.currentText()=="弹窗按钮" else "弹窗按钮")

    def show_fields(self):
        counts=self.packet.get("coverage",{})
        lines=[f"{label}    {n} 条" if n else f"{label}    未收到" for label,n in counts.items()]
        self.detail.setPlainText("本次游戏会话 · 按字段去重\n未收到可能是本期无内容或条件未满足。\n\n" +
                                 ("\n".join(lines) or "当前结果来自旧版，请用新版采集。"))
        self.detail.verticalScrollBar().setValue(0)

    def switch_mode(self):
        try:
            if not self.mode.collector.is_file():
                name,_=QFileDialog.getOpenFileName(self,"首次选择采集专版 DLL，保存至本仓库工具目录",
                                                   str(self.store.root),"采集插件 (*.dll)")
                if not name:
                    return
                self.mode.import_collector(Path(name))
            self.mode.install()
            self.managed=True
            self.auto=True
            self.seen_game=False
            self.recovery_error=False
            self.last_session=self.packet.get("session","")
            self.hint.setText("已备份并换入采集版。请从 DMM 打开游戏并进入首页，可最小化本窗口。退出游戏后自动还原。")
        except (OSError,ValueError) as e:
            self.managed=self.mode.backup.exists()
            QMessageBox.warning(self,"无法启动采集模式",str(e))
        self.poll()

    def restore(self, checked=False, *, automatic=False):
        try:
            self.mode.restore()
            self.managed=self.auto=self.seen_game=self.recovery_error=False
            self.waiting=""
            self.hint.setText("已还原原来的汉化 DLL。采集结果仍可查看和分类。")
            return True
        except (OSError,ValueError) as e:
            self.recovery_error=True
            self.hint.setText(f"还原未完成，备份保留。{e}")
            if not automatic:
                QMessageBox.warning(self,"无法还原",str(e))
            return False

    def closeEvent(self,event):
        if self.managed:
            try:
                if game_running():
                    self.showMinimized()
                    self.hint.setText("游戏运行中，窗口会保持最小化以便退出游戏时自动还原。")
                    event.ignore()
                    return
                self.restore(automatic=True)
            except OSError as e:
                QMessageBox.warning(self,"备份已保留",str(e))
        super().closeEvent(event)

    def choose(self):
        name=QFileDialog.getExistingDirectory(self,"选择包含 gakumas.exe 的目录",str(self.folder.parent))
        if name:
            folder=Path(name)
            if not (folder/"gakumas.exe").is_file() or not (folder/"gakumas-local").is_dir():
                QMessageBox.warning(self,"未找到游戏","请选择包含 gakumas.exe 和 gakumas-local 的目录。")
                return
            self.folder=folder/"gakumas-local"
            self.mode=Mode(folder)
            self.managed=self.seen_game=self.mode.backup.exists()
            self.auto=self.recovery_error=False
            self.packet={}
            self.waiting=""
            self.stamp=None
            self.refresh()
            self.poll()

    def poll(self):
        path=self.folder/"api-trace.json"
        self.location.setText(str(self.folder.parent)+"     ·     仅连接采集专用版 version.dll")
        try:
            running=game_running()
            self.seen_game |= self.managed and running
            if self.managed and self.seen_game and not running and not self.recovery_error:
                self.restore(automatic=True)
            self.choose_button.setEnabled(not self.managed)
            self.switch.setEnabled(not running and not self.managed)
            self.restore_button.setEnabled(not running and (self.managed or self.mode.previous.exists()))
            stamp=path.stat().st_mtime_ns if path.is_file() else None
            if stamp!=self.stamp:
                p=read(path) if stamp else {}
                if p and (not isinstance(p.get("items"),dict) or not isinstance(p.get("steps"),list)):
                    raise ValueError("采集结果格式错误")
                new_session=p.get("session")!=self.packet.get("session")
                if new_session:
                    self.model.excluded.clear()
                changed=new_session or p.get("items")!=self.packet.get("items")
                self.packet=p
                if changed:
                    self.refresh()
                self.stamp=stamp
            live=connected(self.packet)
            p=self.packet
            busy=p.get("status")=="running" and live
            if (self.auto and live and p.get("session")!=self.last_session and p.get("ready")
                    and not self.waiting and not busy):
                self.auto=False
                self.collect()
                return
            if self.waiting and p.get("job")==self.waiting:
                self.waiting=""
            if self.waiting and time.monotonic()-self.start_time>10:
                self.waiting=""
                self.hint.setText("游戏未确认请求，请检查是否在首页且游戏没有暂停。")
            self.start.setEnabled(bool(live and p.get("ready") and not busy and not self.waiting))
            self.export.setEnabled(not busy and not self.waiting and bool(self.selected()))
            if not live:
                state="等待从 DMM 打开游戏" if self.managed else ("已离线 · 上次结果" if p else "等待采集专用版启动")
            elif self.waiting:
                state="等待游戏确认"
            elif busy:
                state="采集中 · "+p.get("current","")
            elif p.get("status")=="error":
                state="初始化失败"
            elif not p.get("ready"):
                state="已连接 · 等待进入首页"
            elif p.get("status")=="done":
                state="本轮部分完成" if p.get("message") or p.get("warnings") or any(s["error"] for s in p["steps"]) else "本轮列表已返回"
            else:
                state="已连接 · 可以采集"
            self.state.setText(state)
            lines=[]
            if p.get("message"):
                lines.append("⚠ "+p["message"])
            lines.extend("⚠ "+s for s in p.get("warnings",[]))
            counts=p.get("coverage",{})
            self.fields.setText(f"字段 {sum(n>0 for n in counts.values())}/{len(counts)}" if counts else "字段统计")
            for step in p.get("steps",[]):
                lines.append(step["title"]+"   "+("⚠ "+step["error"] if step["error"] else f'{step["count"]} 条'))
            if busy:
                lines.append("正在读取   "+p.get("current",""))
            if not lines:
                lines=["打开采集版游戏并进入首页","点击右上方的一键采集","已下发的弹窗标题和按钮会自动加入"]
                if live and p.get("last_response"):
                    lines.append("最近收到  "+p["last_response"])
            if self.progress.property("lines")!=lines:
                self.progress.clear()
                self.progress.addItems(lines)
                self.progress.setProperty("lines",lines)
                self.progress.scrollToBottom()
        except (OSError,ValueError,KeyError,TypeError,AttributeError) as e:
            self.state.setText("结果暂不可用")
            self.start.setEnabled(False)
            self.export.setEnabled(False)
            self.hint.setText(str(e))

    def collect(self):
        try:
            self.auto=False
            self.catalog=self.store.catalog()
            self.refresh()
            self.waiting=send_request(self.folder,self.packet["session"])
            self.start_time=time.monotonic()
            self.hint.setText("同一游戏会话的结果自动合并。单项显示 0 条表示列表已返回，但未发现目标文字。")
            self.poll()
        except (OSError,ValueError) as e:
            QMessageBox.warning(self,"无法发起采集",str(e))

    def refresh(self):
        self.model.reset_rows(make_rows(self.packet.get("items",{}),self.catalog,self.fmt.isChecked()))
        self.buttons.setText(f"弹窗按钮 {sum(len(r.originals) for r in self.model.rows if r.button)}")
        self.suggestions=self.store.suggestions(self.model.rows,self.catalog)
        self.filter_rows()

    def filter_rows(self):
        modern=hasattr(self.proxy,"endFilterChange")
        if modern:
            self.proxy.beginFilterChange()
        self.proxy.term=self.search.text().strip().casefold()
        self.proxy.status=self.filter.currentText()
        if modern:
            self.proxy.endFilterChange()
        else:
            self.proxy.invalidateFilter()
        self.table.selectRow(0)
        self.details()
        self.summary()

    def visible(self):
        for i in range(self.proxy.rowCount()):
            yield self.model.rows[self.proxy.mapToSource(self.proxy.index(i,0)).row()]

    def selected(self):
        return [r for r in self.visible() if (r.fmt,r.key) in self.model.checked]

    def mark(self, checked):
        for row in self.visible():
            if row.state=="未入库":
                self.model.mark_row(row,checked)
        self.table.viewport().update()
        self.summary()

    def summary(self):
        self.n.setText(f"原文 {len(self.packet.get('items',{}))}   ·   显示 {self.proxy.rowCount()}   ·   选中 {len(self.selected())}")
        self.export.setEnabled(bool(self.selected()) and not self.waiting and self.packet.get("status")!="running")

    def details(self):
        i=self.proxy.mapToSource(self.table.currentIndex())
        self.open_class.setEnabled(False)
        if not i.isValid():
            if self.proxy.status=="待处理" and self.model.rows and not self.proxy.term and not self.proxy.rowCount():
                self.detail.setPlainText("没有待处理的原文。已隐藏已有翻译和保留原文，可切换到「全部」查看。")
                return
            self.detail.setPlainText("选择一行查看原文、出现位置和已有翻译。")
            return
        row=self.model.rows[i.row()]
        preview=self.suggestions.get(row.key)
        files=row.files
        self.open_class.setEnabled(len(files)==1)
        dest=("匹配文件  "+"、".join(p.name for p in files)) if files else ("入库分类  "+row.filename)
        if row.state=="普通文件模板":
            dest+="\n普通文件中已有模板，本次不重复导入。游戏能否展开需另行确认。"
        if row.conflict:
            dest+="\n匹配结果不一致，仅供核对，不会自动入库。"
        if preserved(row.key,row.values):
            dest+="\n歌词或话题原文保留，不自动翻译引用内容。"
        self.detail.setPlainText("\n".join([row.key,dest,*(["预翻译  "+preview] if preview else []),
                                          "",*row.sources,"","采集原文",*row.originals,"",row.state,*row.values]))

    def preview(self):
        try:
            self.catalog=self.store.catalog()
            self.refresh()
            rows=self.model.rows
            changes,added,pending=self.store.plan(rows)
            counts={}
            for row in rows:
                counts[row.state]=counts.get(row.state,0)+len(row.originals)
            summary="\n".join(f"{k}  {v} 条原文" for k,v in counts.items())
            targets="、".join(p.name for p in changes) or "无"
            QMessageBox.information(self,"模拟全部采集结果 · 不写入",
                f"{summary}\n\n拟预译 {added} 个键，留空 {pending} 个键\n目标文件  {targets}")
        except (OSError,ValueError) as e:
            QMessageBox.warning(self,"模拟失败",str(e))

    def save(self):
        rows=self.selected()
        if not rows:
            return
        try:
            preview=self.store.plan(rows)
            _,added,pending=preview
            if QMessageBox.question(self,"确认分类入库",
                    f"仅处理当前筛选中勾选的 {len(rows)} 个键。\n将向 GenericTrans 写入 {added} 条译文，"
                    f"并在对应分类 JSON 中新增 {pending} 个空值键。\n已入库的键保持不变。继续吗？")!=QMessageBox.Yes:
                return
            added,pending=self.store.enroll(rows,preview)
            self.catalog=self.store.catalog()
            self.refresh()
            self.hint.setText(f"已分类写入 {added} 条译文和 {pending} 个空值键。筛选「已入库待译」，选中一行后可直接打开对应 JSON。")
        except (ValueError,OSError) as e:
            QMessageBox.warning(self,"原文未写入",str(e))

    def open_selected(self):
        i=self.proxy.mapToSource(self.table.currentIndex())
        if i.isValid():
            row=self.model.rows[i.row()]
            files=row.files
            if len(files)==1:
                self.open_dir(files[0])

    def reload_catalog(self):
        try:
            self.catalog=self.store.catalog()
            self.refresh()
            self.hint.setText("已重新读取分类文件。直接保存 JSON 即可，无需回填。")
        except (OSError,ValueError) as e:
            QMessageBox.warning(self,"刷新失败",str(e))


if __name__=="__main__":
    app=QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI",10))
    try:
        store=Store()
        # A second window must not restore the first window's backup before the game starts.
        owner=QLockFile(str(store.work/"api_trace_window.lock"))
        owner.setStaleLockTime(0)
        if not owner.tryLock(0):
            raise ValueError("采集窗口已打开或目录不可写，请检查任务栏和 logs 目录。")
        app.aboutToQuit.connect(owner.unlock)
        window=Window(store)
    except (OSError,ValueError) as exc:
        QMessageBox.critical(None,"ApiTrace 无法启动",str(exc))
        sys.exit(1)
    window.show()
    sys.exit(app.exec())
