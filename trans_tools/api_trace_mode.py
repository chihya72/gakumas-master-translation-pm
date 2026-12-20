"""Temporarily switch the DMM plugin while the game is closed."""
import ctypes
import os
import shutil
from pathlib import Path

COLLECTOR = Path(__file__).resolve().with_name("api_trace_collector.dll")


def game_running():
    # Process names only. Refuse to switch if Windows cannot provide the list.
    from ctypes import wintypes as w
    class Entry(ctypes.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
                    ("heap", ctypes.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                    ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                    ("name", w.WCHAR * 260)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    h = w.HANDLE(kernel.CreateToolhelp32Snapshot(2, 0))
    if h.value in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(entry)
        more = kernel.Process32FirstW(h, ctypes.byref(entry))
        while more:
            if entry.name.casefold() == "gakumas.exe":
                return True
            more = kernel.Process32NextW(h, ctypes.byref(entry))
        if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise ctypes.WinError(ctypes.get_last_error())
        return False
    finally:
        kernel.CloseHandle(h)


def kind(p):
    if p.is_symlink():
        raise ValueError(f"请先检查符号链接 · {p}")
    if not p.exists():
        return "missing"
    b = p.read_bytes()
    if b[:2] == b"MZ":
        if all(name.encode("utf-16-le") in b for name in ("api-trace.json", "api-trace.request")):
            return "trace"
        if b"GakumasLocal-Native" in b:
            return "normal"
    return "unknown"


class Mode:
    def __init__(self, game, collector=COLLECTOR):
        self.game, self.collector = Path(game), Path(collector)
        self.live = self.game / "version.dll"
        self.backup = self.game / "version.dll.apitrace-backup"
        self.previous = self.game / "version.dll.1"

    def check(self):
        if not (self.game / "gakumas.exe").is_file() or not (self.game / "gakumas-local").is_dir():
            raise ValueError("请选择已安装汉化插件的 DMM 游戏目录。")
        if game_running():
            raise ValueError("请先退出游戏。运行中不会替换 DLL。")

    def import_collector(self, source):
        self.check()
        if kind(source)!="trace":
            raise ValueError("请选择采集专版 version.dll")
        with self.collector.open("xb") as out:
            try:
                out.write(source.read_bytes())
            except OSError:
                out.close()
                self.collector.unlink(missing_ok=True)
                raise

    def install(self):
        self.check()
        if self.backup.exists():
            raise ValueError("还有上次的备份，请先还原。")
        if kind(self.collector) != "trace":
            raise ValueError(f"找不到有效的采集专版 · {self.collector}")
        original = self.live
        if kind(original) == "trace":
            # The first manual installation left the user's normal DLL here.
            original = self.previous
        if kind(original) != "normal":
            raise ValueError("未识别到汉化版 version.dll 或原备份 version.dll.1，已保留现有文件。")
        staged = self.game / "version.dll.apitrace-stage"
        staged_backup = self.game / "version.dll.apitrace-save"
        created = []
        try:
            for src, dest in ((original, staged_backup), (self.collector, staged)):
                with src.open("rb") as inp, dest.open("xb") as out:
                    created.append(dest)
                    shutil.copyfileobj(inp, out)
                    out.flush()
                    os.fsync(out.fileno())
                if src.read_bytes() != dest.read_bytes():
                    raise OSError(f"插件复制未完成 · {dest}")
            self.check()
            if original.read_bytes() != staged_backup.read_bytes() or (
                    original != self.live and kind(self.live) != "trace"):
                raise ValueError("操作期间插件发生变化，已停止替换。")
            staged_backup.rename(self.backup)  # Windows refuses an existing destination.
            os.replace(staged, self.live)
        finally:
            for f in created:
                f.unlink(missing_ok=True)

    def restore(self):
        self.check()
        managed = self.backup.exists()
        saved = self.backup if managed else self.previous
        if kind(saved) != "normal":
            raise ValueError("没有找到有效的汉化备份，已保留当前文件。")
        current = kind(self.live)
        if current == "normal" and managed and self.live.read_bytes() == saved.read_bytes():
            self.backup.unlink()
            return
        if current not in ("trace", "missing"):
            raise ValueError("检测到其他插件，未覆盖。请检查 " + str(saved))
        if managed:
            os.replace(saved, self.live)
        else:
            # Manual backups always belong to the user. Leave them in place.
            staged = self.game / "version.dll.apitrace-restore"
            with staged.open("xb") as f:
                try:
                    f.write(saved.read_bytes())
                    f.flush()
                    os.fsync(f.fileno())
                except Exception:
                    f.close()
                    staged.unlink(missing_ok=True)
                    raise
            try:
                if staged.read_bytes() != saved.read_bytes():
                    raise OSError("原备份复制未完成。")
                os.replace(staged, self.live)
            finally:
                staged.unlink(missing_ok=True)
