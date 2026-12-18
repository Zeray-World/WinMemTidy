# -*- coding: utf-8 -*-
"""
内存整理 · 加强版
────────────────
1. 会清「待命列表」（Standby List）—— 多数同类工具只踢工作集，不做这一步
2. 动手前先筛：跳过前台窗口、系统关键进程、活跃进程
3. 数字拆成三条独立度量：已用 / 系统缓存 / 纯空闲，各自占多大一目了然
"""

import ctypes
import ctypes.wintypes as wt
import datetime
import json
import os
import sys
import threading
import time
import traceback
import webbrowser
from collections import deque

APP = "内存整理 · 加强版"
VER = "2.0"

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
LOGFILE = os.path.join(BASE, "使用记录.log")
ERRFILE = os.path.join(BASE, "启动错误.log")

GITHUB_URL = "https://github.com/Zeray-World/WinMemTidy"
SETTINGS_DIR = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "内存整理器")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "设置.json")
STAR_THRESHOLDS = (4, 20, 100)

DEFAULT_SETTINGS = {
    "configured": False,
    "schedule_enabled": False,
    "schedule_mode": "fixed",
    "fixed_time": "03:00",
    "interval_minutes": 60,
    "level": "standard",
    "last_run_ts": 0.0,
    "last_run_date": "",
    "last_run_text": "",
    "launch_count": 0,
    "star_done": False,
    "star_last_prompt": 0,
}


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def load_settings():
    data = dict(DEFAULT_SETTINGS)
    data.update(_read_json(SETTINGS_FILE))
    return data


def save_settings(data):
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_FILE)
        return None
    except Exception as e:
        return str(e)

# ─────────────────────────── Win32 ───────────────────────────
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
advapi = ctypes.WinDLL("advapi32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll", use_last_error=True)

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED = 0x1000
PROCESS_SET_QUOTA = 0x0100
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_QUERY = 0x0008
SE_PRIVILEGE_ENABLED = 0x0002
SystemMemoryListInformation = 80
MEM_PURGE_STANDBY = 4
MEM_PURGE_LOW_STANDBY = 5
MEM_FLUSH_MODIFIED = 3


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", wt.DWORD)]


class TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wt.DWORD),
                ("Privileges", LUID_AND_ATTRIBUTES * 1)]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


k32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
k32.OpenProcess.restype = wt.HANDLE
psapi.EnumProcesses.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, ctypes.POINTER(wt.DWORD)]
psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wt.DWORD]
psapi.EmptyWorkingSet.argtypes = [wt.HANDLE]
advapi.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
advapi.LookupPrivilegeValueW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.POINTER(LUID)]
advapi.AdjustTokenPrivileges.argtypes = [wt.HANDLE, wt.BOOL, ctypes.POINTER(TOKEN_PRIVILEGES),
                                         wt.DWORD, ctypes.c_void_p, ctypes.c_void_p]
k32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def enable_privileges():
    """清待命列表需要 SeProfileSingleProcessPrivilege。"""
    ok = []
    for name in ("SeProfileSingleProcessPrivilege", "SeIncreaseQuotaPrivilege",
                 "SeDebugPrivilege"):
        h = wt.HANDLE()
        if not advapi.OpenProcessToken(k32.GetCurrentProcess(),
                                       TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(h)):
            continue
        luid = LUID()
        if not advapi.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            k32.CloseHandle(h)
            continue
        tp = TOKEN_PRIVILEGES()
        tp.PrivilegeCount = 1
        tp.Privileges[0].Luid = luid
        tp.Privileges[0].Attributes = SE_PRIVILEGE_ENABLED
        ok_call = advapi.AdjustTokenPrivileges(h, False, ctypes.byref(tp), 0, None, None)
        # 调用成功 ≠ 特权到手，非管理员时是 ERROR_NOT_ALL_ASSIGNED
        err = ctypes.get_last_error()
        if ok_call and err == 0:
            ok.append(name)
        k32.CloseHandle(h)
    return ok


def purge_memory_list(cmd):
    val = ctypes.c_int(cmd)
    st = ntdll.NtSetSystemInformation(SystemMemoryListInformation,
                                      ctypes.byref(val), ctypes.sizeof(val))
    return st & 0xFFFFFFFF


def list_pids():
    arr = (wt.DWORD * 4096)()
    need = wt.DWORD(0)
    if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(need)):
        return []
    return list(arr[: need.value // ctypes.sizeof(wt.DWORD)])


def proc_name(pid):
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wt.DWORD(520)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
    finally:
        k32.CloseHandle(h)
    return None


def proc_ws(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        pmc = PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = ctypes.sizeof(pmc)
        if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            return int(pmc.WorkingSetSize)
    finally:
        k32.CloseHandle(h)
    return None


def trim(pid, before):
    h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return 0
    try:
        if not psapi.EmptyWorkingSet(h):
            return 0
        pmc = PROCESS_MEMORY_COUNTERS_EX()
        pmc.cb = ctypes.sizeof(pmc)
        after = before
        if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
            after = int(pmc.WorkingSetSize)
        return max(0, before - after)
    finally:
        k32.CloseHandle(h)


def foreground_pid():
    hwnd = user32.GetForegroundWindow()
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_WIN_PIDS = set()


def window_pids():
    global _WIN_PIDS
    _WIN_PIDS = set()
    EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)(_enum_cb)
    user32.EnumWindows(EnumProc, 0)
    return _WIN_PIDS


def _enum_cb(hwnd, _):
    try:
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                _WIN_PIDS.add(pid.value)
    except Exception:
        pass
    return True


def top_processes(count=5):
    """按进程名聚合内存占用，返回 [(名字, 字节数), ...]。给用户看'该关哪个'。"""
    me = os.getpid()
    agg = {}
    for pid in list_pids():
        if pid in (0, 4, me):
            continue
        ws = proc_ws(pid)
        if not ws or ws < 8 * 1024 * 1024:
            continue
        nm = proc_name(pid)
        if not nm:
            continue
        key = nm[:-4] if nm.lower().endswith(".exe") else nm
        agg[key] = agg.get(key, 0) + ws
    items = sorted(agg.items(), key=lambda x: -x[1])
    return items[:count]


# ───────────────────────── 内存数字（PDH） ─────────────────────────
class MemStats(object):
    def __init__(self):
        self.total = 0
        self.avail = 0
        self.standby = 0
        self.modified = 0
        self.free_zero = 0
        self._q = None
        self._c = {}

    def open(self):
        try:
            pdh = ctypes.WinDLL("pdh")
            q = wt.HANDLE()
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
                return False
            self._q = q
            self._pdh = pdh
            for key, path in {
                "standby_normal": r"\Memory\Standby Cache Normal Priority Bytes",
                "standby_reserve": r"\Memory\Standby Cache Reserve Bytes",
                "standby_core": r"\Memory\Standby Cache Core Bytes",
                "modified": r"\Memory\Modified Page List Bytes",
                "free_zero": r"\Memory\Free & Zero Page List Bytes",
            }.items():
                hc = wt.HANDLE()
                if pdh.PdhAddEnglishCounterW(q, path, 0, ctypes.byref(hc)) == 0:
                    self._c[key] = hc
            return True
        except Exception:
            return False

    def refresh(self):
        ms = MEMORYSTATUSEX()
        ms.dwLength = ctypes.sizeof(ms)
        k32.GlobalMemoryStatusEx(ctypes.byref(ms))
        self.total = int(ms.ullTotalPhys)
        self.avail = int(ms.ullAvailPhys)

        if not self._q:
            self.standby = 0
            self.modified = 0
            self.free_zero = max(0, self.total - self.avail)
            return self

        pdh = self._pdh
        pdh.PdhCollectQueryData(self._q)

        class VAL(ctypes.Structure):
            _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]

        def read(key):
            hc = self._c.get(key)
            if not hc:
                return 0
            v = VAL()
            if pdh.PdhGetFormattedCounterValue(hc, 0x00000200, None, ctypes.byref(v)) == 0:
                return int(v.doubleValue)
            return 0

        self.standby = (read("standby_normal") + read("standby_reserve")
                        + read("standby_core"))
        self.modified = read("modified")
        self.free_zero = read("free_zero")
        return self

    def close(self):
        if self._q:
            try:
                self._pdh.PdhCloseQuery(self._q)
            except Exception:
                pass
            self._q = None

    @property
    def used(self):
        return max(0, self.total - self.avail)


# ─────────────────────────── 清理逻辑 ───────────────────────────
MODE_LIGHT, MODE_STD, MODE_DEEP = "light", "standard", "deep"
MODE_CN = {MODE_LIGHT: "轻度", MODE_STD: "标准", MODE_DEEP: "深度"}

CRITICAL = {
    "system", "idle", "registry", "memory compression", "secure system",
    "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "smss.exe", "dwm.exe", "fontdrvhost.exe", "audiodg.exe", "svchost.exe",
    "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe", "wudfhost.exe",
    "explorer.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "ctfmon.exe",
}
MIN_WS = 60 * 1024 * 1024


class Result(object):
    def __init__(self):
        self.before = None
        self.after = None
        self.mode = MODE_LIGHT
        self.purge_status = []
        self.purged = False
        self.trimmed = 0
        self.trim_count = 0
        self.skipped = 0
        self.candidates = 0
        self.elapsed = 0.0
        self.lines = []


def _snap(stats):
    return type("S", (), {k: getattr(stats, k) for k in
                          ("total", "avail", "standby", "modified", "free_zero", "used")})()


def run_clean(mode, stats, on_log=None):
    r = Result()
    r.mode = mode
    t0 = time.time()

    def log(s, tag=None):
        r.lines.append(s)
        if on_log:
            on_log(s, tag)

    stats.refresh()
    r.before = _snap(stats)

    privs = enable_privileges()

    for cmd, label in ((MEM_FLUSH_MODIFIED, "刷已修改页"),
                       (MEM_PURGE_LOW_STANDBY, "清低优先级待命"),
                       (MEM_PURGE_STANDBY, "清待命列表")):
        r.purge_status.append((label, purge_memory_list(cmd)))

    bad = [l for l, s in r.purge_status if s != 0]
    if not bad:
        purge_txt = "清待命 ✓"
    elif len(bad) == len(r.purge_status):
        purge_txt = "清待命 ✗ 权限不足"
    else:
        purge_txt = "清待命 部分失败"
    log("模式：%s　|　%s　|　特权 %d 项" % (MODE_CN[mode], purge_txt, len(privs)), "ok")

    r.purged = any(s == 0 for label, s in r.purge_status if "待命" in label)

    if mode != MODE_LIGHT:
        fg = foreground_pid()
        win = window_pids()
        me = os.getpid()
        pids = list_pids()

        targets = []
        for pid in pids:
            if pid in (0, 4, me) or pid == fg:
                continue
            nm = proc_name(pid)
            if not nm or nm.lower() in CRITICAL:
                r.skipped += 1
                continue
            ws = proc_ws(pid)
            if not ws or ws < MIN_WS:
                continue
            if mode == MODE_STD and pid in win:
                r.skipped += 1
                continue
            targets.append((pid, nm, ws))

        targets.sort(key=lambda x: -x[2])
        r.candidates = len(targets)
        for pid, nm, ws in targets:
            got = trim(pid, ws)
            if got:
                r.trimmed += got
                r.trim_count += 1

        log("扫描 %d 个进程 → 压缩 %d 个（%.0f MB 转入缓存/页面文件）"
            % (len(pids), r.trim_count, r.trimmed / 1048576.0))
        if r.skipped:
            log("跳过 %d 个（前台窗口 / 系统关键 / 体积太小）" % r.skipped, "dim")
        if not r.purged:
            log("⚠ 待命没清掉：这些页面仍在内存里，只是不再算「已用」", "warn")

    time.sleep(0.4)
    stats.refresh()
    r.after = _snap(stats)
    r.elapsed = time.time() - t0
    return r


# ─────────────────────────── 界面 ───────────────────────────
import tkinter as tk

BG = "#0F1116"
SIDEBAR = "#12151C"
CARD = "#171A20"
CARD2 = "#20242C"
CARD3 = "#13161C"
BORDER = "#262C38"
TXT = "#E9ECF2"
SUB = "#868D9B"
DIM = "#59606D"
ACCENT = "#4C8DFF"
ACCENT_HI = "#6BA3FF"
ACCENT_DIM = "#1C3157"
USED = "#FF6B57"
STANDBY = "#E0A23C"
FREE = "#35D0A5"
INDIGO = "#343A8F"
INDIGO_HI = "#454CB5"
LAVENDER = "#D8D6FF"
LAVENDER_HI = "#ECEAFF"

F_UI = ("Microsoft YaHei UI", 10)
F_SM = ("Microsoft YaHei UI", 9)
F_TINY = ("Microsoft YaHei UI", 8)
F_BOLD = ("Microsoft YaHei UI", 10, "bold")
F_NUM = ("Consolas", 21, "bold")
F_BTN = ("Microsoft YaHei UI", 12, "bold")
F_CLOCK = ("Consolas", 15, "bold")

LEVEL_CN = {"standard": "一键整理（标准）", "light": "轻度", "deep": "深度"}
LEVEL_SHORT = {"standard": "一键整理", "light": "轻度", "deep": "深度"}
LEVEL_MODE = {"standard": MODE_STD, "light": MODE_LIGHT, "deep": MODE_DEEP}

W, H = 1080, 700
SB_W = 176
MAIN_X = 196
MAIN_W = 864
MAX_HISTORY = 60


def gb(v):
    if v is None:
        return "—"
    if v >= 1024 ** 3:
        return "%.2f GB" % (v / 1024.0 ** 3)
    return "%d MB" % round(v / 1048576.0)


def round_rect(cv, x1, y1, x2, y2, r, **kw):
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, splinesteps=32, **kw)


class CanvasButton(object):
    def __init__(self, cv, tag, x, y, w, h, text, cmd, fill=CARD2,
                 hover="#282D37", fg=SUB, hover_fg=None, font=F_UI,
                 radius=10, outline="", hover_outline=None, width=1):
        self.cv = cv
        self.tag = tag
        self.fill = fill
        self.hover = hover
        self.fg = fg
        self.hover_fg = hover_fg or fg
        self.outline = outline or fill
        self.hover_outline = hover_outline or self.outline
        self.cmd = cmd
        self.enabled = True
        self.rect = round_rect(cv, x, y, x + w, y + h, radius,
                               fill=fill, outline=self.outline, width=width, tags=(tag,))
        self.label = cv.create_text(x + w / 2.0, y + h / 2.0, text=text,
                                    fill=fg, font=font, tags=(tag,))
        cv.tag_bind(tag, "<Enter>", self._enter)
        cv.tag_bind(tag, "<Leave>", self._leave)
        cv.tag_bind(tag, "<Button-1>", self._click)

    def _enter(self, _e=None):
        if not self.enabled:
            return
        self.cv.configure(cursor="hand2")
        self.cv.itemconfig(self.rect, fill=self.hover, outline=self.hover_outline)
        self.cv.itemconfig(self.label, fill=self.hover_fg)

    def _leave(self, _e=None):
        self.cv.configure(cursor="")
        if not self.enabled:
            return
        self.cv.itemconfig(self.rect, fill=self.fill, outline=self.outline)
        self.cv.itemconfig(self.label, fill=self.fg)

    def _click(self, _e=None):
        if self.enabled and self.cmd:
            self.cmd()

    def set_enabled(self, on):
        self.enabled = on
        if on:
            self.cv.itemconfig(self.rect, fill=self.fill, outline=self.outline)
            self.cv.itemconfig(self.label, fill=self.fg)
        else:
            self.cv.itemconfig(self.rect, fill="#141821", outline="#141821")
            self.cv.itemconfig(self.label, fill=DIM)

    def set_text(self, t):
        self.cv.itemconfig(self.label, text=t)


class App(object):
    def __init__(self, root, autostart=False):
        self.root = root
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

        self.stats = MemStats()
        self.stats.open()
        self.busy = False
        self._elevating = False
        self._last_top = 0.0
        self.top_items = []
        self.history = deque(maxlen=MAX_HISTORY)
        self.modal_open = False
        self._overlay_top = None
        self._modal_seq = 0
        self._lock = threading.RLock()
        self._stop_event = threading.Event()

        self.settings = load_settings()
        with self._lock:
            self.settings["launch_count"] = int(self.settings.get("launch_count", 0) or 0) + 1
            self._star_prompt = None
            cnt = self.settings["launch_count"]
            if (not self.settings.get("star_done")
                    and cnt in STAR_THRESHOLDS
                    and self.settings.get("star_last_prompt") != cnt):
                self._star_prompt = cnt
            save_settings(dict(self.settings))

        root.title(APP)
        root.configure(bg=BG)
        self._center(W, H)
        root.minsize(W, H)
        root.resizable(False, False)
        self._dark_title()

        self._build()
        root.bind("<Return>", lambda e: self._key_clean())
        root.bind("<space>", lambda e: self._key_clean())
        root.bind("<Escape>", lambda e: self._key_escape())

        self.refresh_loop()
        threading.Thread(target=self._scheduler_loop, daemon=True).start()

        if autostart:
            mode = autostart if autostart in MODE_CN else MODE_STD
            root.after(500, lambda: self.clean(mode))
        if self._star_prompt:
            root.after(900, lambda: self._show_star_popup(self._star_prompt))

    def _key_clean(self):
        if not self.modal_open:
            self.clean(MODE_STD)

    def _key_escape(self):
        if not self.modal_open:
            self.root.destroy()

    def _center(self, w, h):
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry("%dx%d+%d+%d" % (w, h, int((sw - w) / 2), max(0, int((sh - h) / 2 - 20))))

    def _dark_title(self):
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            for attr in (20, 19):
                v = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
        except Exception:
            pass

    # ---------- 布局 ----------
    def _build(self):
        self.cv = tk.Canvas(self.root, width=W, height=H, bg=BG,
                            highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        cv = self.cv

        # 左侧导航栏
        cv.create_rectangle(0, 0, SB_W, H, fill=SIDEBAR, outline="")
        cv.create_line(SB_W, 0, SB_W, H, fill="#1C212B")
        round_rect(cv, 18, 22, 52, 56, 11, fill=ACCENT, outline=ACCENT)
        cv.create_text(35, 39, text="M", fill="#FFFFFF",
                       font=("Microsoft YaHei UI", 17, "bold"))
        cv.create_oval(45, 49, 55, 59, fill=FREE, outline=SIDEBAR, width=2)
        cv.create_text(64, 30, text="内存整理", fill=TXT, anchor="w",
                       font=("Microsoft YaHei UI", 13, "bold"))
        cv.create_text(64, 49, text="WinMemTidy", fill=DIM, anchor="w",
                       font=("Consolas", 8))

        self._draw_nav_item(12, 104, 152, 40, "仪表盘", "dash", None, active=True)
        self._draw_nav_item(12, 150, 152, 40, "定时管理", "timer", self.open_timer_modal)
        self._draw_nav_item(12, 196, 152, 40, "立即整理", "bolt",
                            lambda: self.clean(MODE_STD))

        cv.create_line(16, H - 104, SB_W - 16, H - 104, fill="#1E232E")
        if is_admin():
            dot, txt_admin, col = FREE, "● 管理员权限", FREE
            cmd_admin = None
        else:
            dot, txt_admin, col = STANDBY, "○ 普通权限 · 点此提权", STANDBY
            cmd_admin = lambda: self.relaunch_admin(MODE_STD)
        self.admin_tag = "admin_badge"
        round_rect(cv, 12, H - 88, SB_W - 12, H - 52, 9,
                   fill=CARD, outline=BORDER, tags=(self.admin_tag,))
        cv.create_oval(24, H - 74, 31, H - 67, fill=col, outline="", tags=(self.admin_tag,))
        cv.create_text(38, H - 70, text=txt_admin, fill=col, anchor="w",
                       font=F_SM, tags=(self.admin_tag,))
        if cmd_admin:
            cv.tag_bind(self.admin_tag, "<Button-1>", lambda e: cmd_admin())
            cv.tag_bind(self.admin_tag, "<Enter>", lambda e: cv.configure(cursor="hand2"))
            cv.tag_bind(self.admin_tag, "<Leave>", lambda e: cv.configure(cursor=""))
        cv.create_text(SB_W / 2.0, H - 30, text="v%s · Windows 内存工具" % VER,
                       fill=DIM, font=F_TINY)

        # 顶部标题
        cv.create_text(MAIN_X, 18, text="内存仪表盘", fill=TXT, anchor="nw",
                       font=("Microsoft YaHei UI", 20, "bold"))
        cv.create_text(MAIN_X, 54, text="实时监测物理内存，一键清待命缓存", fill=SUB,
                       anchor="nw", font=F_SM)
        self.clock_id = cv.create_text(W - 24, 26, text="", fill=TXT, anchor="e", font=F_CLOCK)
        self.date_id = cv.create_text(W - 24, 52, text="", fill=DIM, anchor="e", font=F_TINY)
        cv.create_oval(W - 240, 30, W - 232, 38, fill=FREE, outline="")
        cv.create_text(W - 226, 26, text="实时监测中", fill=SUB, anchor="w", font=F_SM)

        # 四张指标卡
        self.metrics = []
        self._metric_specs = [
            ("已用内存", "程序与系统正在占用", USED),
            ("系统缓存", "可随时回收的待命缓存", STANDBY),
            ("纯空闲", "新程序启动立即可用", FREE),
            ("内存占用率", "已用 / 物理内存总量", ACCENT),
        ]
        gap = 12
        cw_card = (MAIN_W - gap * 3) / 4.0
        for i, (title, hint, color) in enumerate(self._metric_specs):
            x = MAIN_X + i * (cw_card + gap)
            y, h = 82, 96
            round_rect(cv, x, y, x + cw_card, y + h, 14, fill=CARD, outline=BORDER)
            cv.create_text(x + 16, y + 15, text=title, fill=SUB, anchor="nw", font=F_SM)
            cv.create_oval(x + cw_card - 26, y + 19, x + cw_card - 19, y + 26,
                           fill=color, outline="")
            vid = cv.create_text(x + 16, y + 42, text="—", fill=color, anchor="nw",
                                 font=("Consolas", 20, "bold"))
            sid = cv.create_text(x + 16, y + 72, text=hint, fill=DIM, anchor="nw", font=F_TINY)
            by = y + 88
            cv.create_line(x + 16, by, x + cw_card - 16, by, fill="#262C38",
                           width=4, capstyle="round")
            fill_id = cv.create_line(x + 16, by, x + 16, by, fill=color,
                                     width=4, capstyle="round")
            self.metrics.append({
                "value": vid, "sub": sid, "bar": fill_id,
                "x1": x + 16, "x2": x + cw_card - 16, "y": by,
            })

        # 中部：内存走势 + 占用排行
        my, mh = 192, 246
        chart_x, chart_w = MAIN_X, 576
        round_rect(cv, chart_x, my, chart_x + chart_w, my + mh, 14, fill=CARD, outline=BORDER)
        cv.create_text(chart_x + 18, my + 16, text="内存走势", fill=TXT, anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        cv.create_text(chart_x + chart_w - 18, my + 19, text="最近 72 秒", fill=DIM,
                       anchor="ne", font=F_TINY)
        cv.create_text(chart_x + chart_w - 104, my + 19, text="● 已用内存 %", fill=ACCENT,
                       anchor="ne", font=F_TINY)

        top_x, top_w = 784, 276
        round_rect(cv, top_x, my, top_x + top_w, my + mh, 14, fill=CARD, outline=BORDER)
        cv.create_text(top_x + 18, my + 16, text="谁在占内存", fill=TXT, anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        cv.create_text(top_x + top_w - 18, my + 19, text="TOP 5", fill=DIM,
                       anchor="ne", font=F_TINY)

        # 底部：整理控制 + 定时清理
        by = 452
        bh = 224
        ctrl_x, ctrl_w = MAIN_X, 576
        round_rect(cv, ctrl_x, by, ctrl_x + ctrl_w, by + bh, 14, fill=CARD, outline=BORDER)
        cv.create_text(ctrl_x + 18, by + 16, text="整理控制", fill=TXT, anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        cv.create_text(ctrl_x + ctrl_w - 18, by + 19, text="Enter / 空格 快速一键整理",
                       fill=DIM, anchor="ne", font=F_TINY)

        self.btn_main = CanvasButton(cv, "clean_main", ctrl_x + 18, by + 44, 150, 40,
                                     "一键整理", lambda: self.clean(MODE_STD),
                                     fill=ACCENT, hover=ACCENT_HI, fg="#FFFFFF",
                                     font=("Microsoft YaHei UI", 10, "bold"), radius=10)
        self.btn_light = CanvasButton(cv, "clean_light", ctrl_x + 180, by + 44, 92, 40,
                                      "轻度", lambda: self.clean(MODE_LIGHT))
        self.btn_deep = CanvasButton(cv, "clean_deep", ctrl_x + 282, by + 44, 92, 40,
                                     "深度", lambda: self.clean(MODE_DEEP))
        self._clean_btns = [self.btn_main, self.btn_light, self.btn_deep]
        cv.create_text(ctrl_x + 394, by + 64, text="轻度只清缓存 · 深度连窗口进程一起压",
                       fill=DIM, anchor="w", font=F_TINY)

        self.result_id = cv.create_text(ctrl_x + 18, by + 94, text=self._last_summary(),
                                        fill=SUB, anchor="nw", width=ctrl_w - 36, font=F_SM)

        self.log = tk.Text(cv, bg=CARD3, fg=SUB, font=("Consolas", 9),
                           relief="flat", bd=0, highlightthickness=0,
                           padx=12, pady=8, wrap="none", height=5,
                           insertbackground=BG)
        self.log.tag_configure("ok", foreground=FREE)
        self.log.tag_configure("warn", foreground=STANDBY)
        self.log.tag_configure("err", foreground=USED)
        self.log.tag_configure("dim", foreground=DIM)
        cv.create_window(ctrl_x + 12, by + 130, anchor="nw",
                         width=ctrl_w - 24, height=82, window=self.log)
        self._log("就绪。等待命缓存攒多再清，效果最明显。", "dim")

        sched_x, sched_w = 784, 276
        round_rect(cv, sched_x, by, sched_x + sched_w, by + bh, 14, fill=CARD, outline=BORDER)
        cv.create_text(sched_x + 18, by + 16, text="定时清理", fill=TXT, anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        self.sched_status_id = cv.create_text(sched_x + 18, by + 48, text="○ 未启用",
                                             fill=DIM, anchor="nw",
                                             font=("Microsoft YaHei UI", 13, "bold"))
        self.sched_detail_id = cv.create_text(sched_x + 18, by + 78, text="",
                                             fill=SUB, anchor="nw", width=240, font=F_SM)
        self.sched_next_id = cv.create_text(sched_x + 18, by + 112, text="",
                                           fill=DIM, anchor="nw", width=240, font=F_TINY)
        self.sched_btn = CanvasButton(cv, "sched_open", sched_x + 18, by + 140, 240, 40,
                                      "定时管理", self.open_timer_modal,
                                      fill=ACCENT, hover=ACCENT_HI, fg="#FFFFFF",
                                      font=("Microsoft YaHei UI", 10, "bold"), radius=10)
        cv.create_text(sched_x + 18, by + 194, text="设置保存在 Program Files\\内存整理器\\设置.json",
                       fill=DIM, anchor="nw", width=246, font=F_TINY)
        self._update_schedule_ui()
        self._update_clock()

    def _draw_nav_item(self, x, y, w, h, label, icon_kind, cmd, active=False):
        cv = self.cv
        tag = "nav_%s" % label
        base = "#1A2435" if active else SIDEBAR
        hover = "#1A2435" if active else "#171C26"
        fg = ACCENT_HI if active else SUB
        ic = ACCENT_HI if active else DIM
        rect = round_rect(cv, x, y, x + w, y + h, 10, fill=base, outline=base, tags=(tag,))
        if active:
            round_rect(cv, x, y + 9, x + 3, y + h - 9, 1.5, fill=ACCENT, outline="", tags=(tag,))

        cx0, cy0 = x + 22, y + h / 2.0
        if icon_kind == "dash":
            for dx, dy in ((-6, -6), (2, -6), (-6, 2), (2, 2)):
                cv.create_rectangle(cx0 + dx, cy0 + dy, cx0 + dx + 4, cy0 + dy + 4,
                                    fill=ic, outline="", tags=(tag,))
        elif icon_kind == "timer":
            cv.create_oval(cx0 - 6, cy0 - 6, cx0 + 6, cy0 + 6, outline=ic, width=1.5, tags=(tag,))
            cv.create_line(cx0, cy0, cx0, cy0 - 3.5, fill=ic, width=1.5, tags=(tag,))
            cv.create_line(cx0, cy0, cx0 + 3, cy0 + 1.5, fill=ic, width=1.5, tags=(tag,))
        else:
            pts = [cx0 + 1, cy0 - 7, cx0 + 6, cy0 - 7, cx0 + 2, cy0 - 1,
                   cx0 + 6, cy0 - 1, cx0 - 2, cy0 + 7, cx0, cy0 + 1,
                   cx0 - 4, cy0 + 1, cx0, cy0 - 1, cx0 - 3, cy0 - 1]
            cv.create_polygon(pts, fill=ic, outline="", tags=(tag,))
        txt = cv.create_text(x + 40, y + h / 2.0, text=label, fill=fg, anchor="w",
                             font=F_UI, tags=(tag,))
        if cmd:
            cv.tag_bind(tag, "<Button-1>", lambda e: cmd())
            cv.tag_bind(tag, "<Enter>",
                        lambda e: (cv.configure(cursor="hand2"),
                                   cv.itemconfig(rect, fill=hover, outline=hover),
                                   cv.itemconfig(txt, fill=TXT)))
            cv.tag_bind(tag, "<Leave>",
                        lambda e: (cv.configure(cursor=""),
                                   cv.itemconfig(rect, fill=base, outline=base),
                                   cv.itemconfig(txt, fill=fg)))

    # ---------- 定时设置 ----------
    def _next_run_text(self, s):
        if not s.get("schedule_enabled"):
            return ""
        now = datetime.datetime.now()
        if s.get("schedule_mode") == "fixed":
            try:
                hh, mm = [int(v) for v in str(s.get("fixed_time", "03:00")).split(":")[:2]]
            except Exception:
                hh, mm = 3, 0
            target = now.replace(hour=max(0, min(23, hh)), minute=max(0, min(59, mm)),
                                 second=0, microsecond=0)
            if target <= now:
                target += datetime.timedelta(days=1)
        else:
            interval = max(1, int(s.get("interval_minutes", 60) or 60))
            base = float(s.get("last_run_ts", 0) or 0)
            if base <= 0:
                base = time.time()
            target = datetime.datetime.fromtimestamp(base + interval * 60)
        if target.date() == now.date():
            day = "今天"
        elif target.date() == (now + datetime.timedelta(days=1)).date():
            day = "明天"
        else:
            day = target.strftime("%m-%d")
        return "%s %s" % (day, target.strftime("%H:%M"))

    def _update_schedule_ui(self):
        s = self.settings
        if s.get("configured") and s.get("schedule_enabled"):
            self.cv.itemconfig(self.sched_status_id, text="● 已启用", fill=FREE)
            lvl = LEVEL_SHORT.get(s.get("level", "standard"), "一键整理")
            if s.get("schedule_mode") == "fixed":
                detail = "每天 %s · %s档" % (s.get("fixed_time", "03:00"), lvl)
            else:
                detail = "%s · %s档" % (self._interval_label(int(s.get("interval_minutes", 60))), lvl)
            self.cv.itemconfig(self.sched_detail_id, text=detail, fill=SUB)
            self.cv.itemconfig(self.sched_next_id, text="下次清理：%s" % self._next_run_text(s), fill=SUB)
        else:
            self.cv.itemconfig(self.sched_status_id, text="○ 未启用", fill=DIM)
            self.cv.itemconfig(self.sched_detail_id, text="点击下方按钮设置清理时机与档位", fill=DIM)
            self.cv.itemconfig(self.sched_next_id, text="", fill=DIM)

    @staticmethod
    def _interval_label(minutes):
        minutes = int(minutes)
        if minutes >= 60 and minutes % 60 == 0:
            return "每 %d 小时" % (minutes // 60)
        return "每 %d 分钟" % minutes

    def _scheduler_loop(self):
        while not self._stop_event.wait(1.0):
            try:
                action = None
                with self._lock:
                    s = self.settings
                    if not (s.get("configured") and s.get("schedule_enabled")):
                        continue
                    if self.busy or self.modal_open:
                        continue
                    now = datetime.datetime.now()
                    if s.get("schedule_mode") == "fixed":
                        target = str(s.get("fixed_time", "03:00"))
                        today = now.strftime("%Y-%m-%d")
                        if now.strftime("%H:%M") == target and s.get("last_run_date") != today:
                            s["last_run_date"] = today
                            s["last_run_ts"] = time.time()
                            s["last_run_text"] = now.strftime("%Y-%m-%d %H:%M:%S")
                            save_settings(dict(s))
                            action = s.get("level", "standard")
                    else:
                        interval = max(1, int(s.get("interval_minutes", 60) or 60))
                        base = float(s.get("last_run_ts", 0) or 0)
                        if base <= 0:
                            s["last_run_ts"] = time.time()
                            save_settings(dict(s))
                        elif time.time() - base >= interval * 60:
                            s["last_run_ts"] = time.time()
                            s["last_run_text"] = now.strftime("%Y-%m-%d %H:%M:%S")
                            save_settings(dict(s))
                            action = s.get("level", "standard")
                if action:
                    self.root.after(0, lambda lv=action: self._scheduled_clean(lv))
            except Exception:
                pass

    def _scheduled_clean(self, level):
        if self.busy or self.modal_open:
            return
        mode = LEVEL_MODE.get(level, MODE_STD)
        self._log("定时任务触发 · %s档" % LEVEL_SHORT.get(level, "一键整理"), "ok")
        self.clean(mode, scheduled=True)

    # ---------- 弹窗底层 ----------
    def _make_overlay(self):
        self.root.update_idletasks()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        top = tk.Toplevel(self.root)
        top.withdraw()
        top.overrideredirect(True)
        top.geometry("%dx%d+%d+%d" % (w, h, x, y))
        cv = tk.Canvas(top, width=w, height=h, bg="#0A0C11", highlightthickness=0, bd=0)
        cv.pack(fill="both", expand=True)

        # 背景虚化：优先用 Pillow 截屏高斯模糊；没有 Pillow 时退化为深色遮罩
        try:
            from PIL import ImageEnhance, ImageFilter, ImageGrab, ImageTk
            img = None
            try:
                img = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
            except TypeError:
                img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
            if img.size != (w, h):
                img = img.resize((w, h))
            img = img.filter(ImageFilter.GaussianBlur(radius=9))
            img = ImageEnhance.Brightness(img).enhance(0.52)
            photo = ImageTk.PhotoImage(img)
            cv.create_image(0, 0, image=photo, anchor="nw")
            cv.image = photo
        except Exception:
            cv.configure(bg="#080A0F")
            cv.create_rectangle(0, 0, w, h, fill="#080A0F", outline="")

        top.deiconify()
        top.lift()
        try:
            top.focus_force()
            top.grab_set()
        except Exception:
            pass
        self.modal_open = True
        self._overlay_top = top
        return top, cv, x, y, w, h

    def _close_overlay(self):
        top = self._overlay_top
        self._overlay_top = None
        self.modal_open = False
        if top is not None:
            try:
                top.grab_release()
            except Exception:
                pass
            try:
                top.destroy()
            except Exception:
                pass
        try:
            self.root.focus_force()
        except Exception:
            pass

    # ---------- 定时管理弹窗 ----------
    def open_timer_modal(self):
        if self.modal_open:
            return
        s = self.settings
        try:
            hh0, mm0 = [int(v) for v in str(s.get("fixed_time", "03:00")).split(":")[:2]]
        except Exception:
            hh0, mm0 = 3, 0
        st = {
            "enabled": True if not s.get("configured") else bool(s.get("schedule_enabled")),
            "mode": s.get("schedule_mode", "fixed") if s.get("schedule_mode") in ("fixed", "interval") else "fixed",
            "hh": max(0, min(23, hh0)),
            "mm": max(0, min(55, (mm0 // 5) * 5)),
            "interval": max(1, int(s.get("interval_minutes", 60) or 60)),
            "unit": "min",
            "level": s.get("level", "standard") if s.get("level") in LEVEL_CN else "standard",
            "err": "",
        }
        if st["interval"] >= 60 and st["interval"] % 60 == 0:
            st["unit"] = "hour"
            st["interval"] = st["interval"] // 60

        top, cv, ox, oy, ow, oh = self._make_overlay()
        cw, ch = 620, 570
        cx = int((ow - cw) / 2)
        cy = int((oh - ch) / 2)

        def new_tag():
            self._modal_seq += 1
            return "mbtn_%d" % self._modal_seq

        def click_region(tag, cmd):
            cv.tag_bind(tag, "<Button-1>", lambda e: cmd())

        def draw():
            cv.delete("card")
            cv.tag_bind("card", "<Button-1>", lambda e: None)
            # 阴影 + 卡片
            round_rect(cv, cx + 4, cy + 6, cx + cw + 4, cy + ch + 6, 18,
                       fill="#05070B", outline="", tags=("card",))
            round_rect(cv, cx, cy, cx + cw, cy + ch, 18,
                       fill="#151922", outline="#2B3341", width=1, tags=("card",))

            cv.create_text(cx + 30, cy + 24, text="定时管理", fill=TXT, anchor="nw",
                           font=("Microsoft YaHei UI", 16, "bold"), tags=("card",))
            cv.create_text(cx + 30, cy + 54, text="设置自动清理的时机与档位，点击「应用」后生效并持久化保存",
                           fill=DIM, anchor="nw", font=F_TINY, tags=("card",))
            # 关闭按钮
            tcl = new_tag()
            cbtn = CanvasButton(cv, tcl, cx + cw - 46, cy + 20, 28, 28, "×",
                                self._close_overlay, fill="#151922", hover=CARD2,
                                fg=SUB, hover_fg=TXT, font=("Microsoft YaHei UI", 13),
                                radius=8)
            cv.addtag_withtag("card", cbtn.rect)
            cv.addtag_withtag("card", cbtn.label)

            cv.create_line(cx + 30, cy + 80, cx + cw - 30, cy + 80, fill=BORDER, tags=("card",))

            # 启用开关
            cv.create_text(cx + 30, cy + 96, text="启用定时清理", fill=TXT, anchor="nw",
                           font=F_BOLD, tags=("card",))
            cv.create_text(cx + 30, cy + 118, text="关闭后应用，将停止自动清理", fill=DIM,
                           anchor="nw", font=F_TINY, tags=("card",))
            sw_x2, sw_y1 = cx + cw - 30, cy + 98
            sw_x1 = sw_x2 - 46
            sw_tag = new_tag()
            sw_fill = ACCENT if st["enabled"] else CARD2
            round_rect(cv, sw_x1, sw_y1, sw_x2, sw_y1 + 24, 12, fill=sw_fill,
                       outline=sw_fill, tags=("card", sw_tag))
            knob_x = sw_x2 - 12 if st["enabled"] else sw_x1 + 12
            cv.create_oval(knob_x - 8, sw_y1 + 4, knob_x + 8, sw_y1 + 20, fill="#FFFFFF",
                           outline="", tags=("card", sw_tag))

            def toggle_enabled():
                st["enabled"] = not st["enabled"]
                st["err"] = ""
                draw()
            click_region(sw_tag, toggle_enabled)
            cv.tag_bind(sw_tag, "<Enter>", lambda e: cv.configure(cursor="hand2"))
            cv.tag_bind(sw_tag, "<Leave>", lambda e: cv.configure(cursor=""))

            # 清理时机
            cv.create_text(cx + 30, cy + 146, text="清理时机", fill=DIM, anchor="nw",
                           font=F_SM, tags=("card",))
            modes = [("fixed", "固定时间", "每天到点自动执行"),
                     ("interval", "间隔循环", "每隔一段时间执行一次")]
            for i, (key, label, desc) in enumerate(modes):
                tx = cx + 30 + i * 290
                ty, tw, th = cy + 166, 270, 48
                selected = st["mode"] == key
                tag = new_tag()
                fill = ACCENT_DIM if selected else CARD2
                outline = ACCENT if selected else BORDER
                crect = round_rect(cv, tx, ty, tx + tw, ty + th, 11, fill=fill,
                                   outline=outline, width=1.5 if selected else 1,
                                   tags=("card", tag))
                cv.create_text(tx + 16, ty + 12, text=label, fill=TXT if selected else SUB,
                               anchor="nw", font=F_BOLD, tags=("card", tag))
                cv.create_text(tx + 16, ty + 30, text=desc, fill=DIM, anchor="nw",
                               font=F_TINY, tags=("card", tag))
                cv.create_oval(tx + tw - 26, ty + 19, tx + tw - 14, ty + 31,
                               fill=ACCENT if selected else CARD,
                               outline=ACCENT if selected else DIM, width=1,
                               tags=("card", tag))

                def pick_mode(k=key):
                    st["mode"] = k
                    st["err"] = ""
                    draw()
                click_region(tag, pick_mode)
                cv.tag_bind(tag, "<Enter>",
                            lambda e, r=crect, sel=selected: (
                                cv.configure(cursor="hand2"),
                                cv.itemconfig(r, outline=ACCENT if sel else "#3A4456")))
                cv.tag_bind(tag, "<Leave>",
                            lambda e, r=crect, sel=selected, out=outline: (
                                cv.configure(cursor=""),
                                cv.itemconfig(r, outline=out)))

            # 时机参数区
            if st["mode"] == "fixed":
                cv.create_text(cx + cw / 2.0, cy + 228, text="每天在此时自动清理（24 小时制）",
                               fill=SUB, anchor="n", font=F_SM, tags=("card",))
                sy = cy + 252
                total = 34 + 8 + 50 + 8 + 34 + 16 + 34 + 8 + 50 + 8 + 34
                sx = cx + (cw - total) / 2.0

                def time_step(kind, delta):
                    if kind == "h":
                        st["hh"] = (st["hh"] + delta) % 24
                    else:
                        st["mm"] = (st["mm"] + delta) % 60
                    st["err"] = ""
                    draw()

                # 小时
                for dx, txt, delta, kind in ((0, "−", -1, "h"), (78, "+", 1, "h")):
                    b = CanvasButton(cv, new_tag(), sx + dx, sy, 34, 40, txt,
                                     lambda dd=delta, kk=kind: time_step(kk, dd),
                                     fill=CARD2, hover="#2C3444", fg=SUB, hover_fg=TXT,
                                     font=("Microsoft YaHei UI", 15), radius=9)
                    cv.addtag_withtag("card", b.rect)
                    cv.addtag_withtag("card", b.label)
                round_rect(cv, sx + 42, sy, sx + 92, sy + 40, 9, fill=CARD3,
                           outline=BORDER, tags=("card",))
                cv.create_text(sx + 67, sy + 20, text="%02d" % st["hh"], fill=TXT,
                               font=("Consolas", 22, "bold"), tags=("card",))
                cv.create_text(sx + 126, sy + 20, text=":", fill=SUB,
                               font=("Consolas", 20, "bold"), tags=("card",))
                sx2 = sx + 142
                for dx, txt, delta, kind in ((0, "−", -1, "m"), (78, "+", 1, "m")):
                    b = CanvasButton(cv, new_tag(), sx2 + dx, sy, 34, 40, txt,
                                     lambda dd=delta, kk=kind: time_step(kk, dd),
                                     fill=CARD2, hover="#2C3444", fg=SUB, hover_fg=TXT,
                                     font=("Microsoft YaHei UI", 15), radius=9)
                    cv.addtag_withtag("card", b.rect)
                    cv.addtag_withtag("card", b.label)
                round_rect(cv, sx2 + 42, sy, sx2 + 92, sy + 40, 9, fill=CARD3,
                           outline=BORDER, tags=("card",))
                cv.create_text(sx2 + 67, sy + 20, text="%02d" % st["mm"], fill=TXT,
                               font=("Consolas", 22, "bold"), tags=("card",))
                cv.create_text(cx + cw / 2.0, cy + 302, text="分钟每 5 分钟一档 · 设为当前时间之后即可",
                               fill=DIM, anchor="n", font=F_TINY, tags=("card",))
            else:
                cv.create_text(cx + cw / 2.0, cy + 228, text="每隔多久自动清理一次",
                               fill=SUB, anchor="n", font=F_SM, tags=("card",))
                sy = cy + 252

                def interval_step(delta):
                    step = 1 if st["unit"] == "hour" else 5
                    if st["unit"] == "hour":
                        st["interval"] = max(1, min(24, st["interval"] + delta))
                    else:
                        st["interval"] = max(5, min(1440, st["interval"] + delta * step))
                    st["err"] = ""
                    draw()

                def set_unit(unit):
                    if unit == st["unit"]:
                        return
                    if unit == "hour":
                        st["interval"] = max(1, min(24, int((st["interval"] + 59) // 60)))
                    else:
                        st["interval"] = max(5, min(1440, int(st["interval"]) * 60))
                    st["unit"] = unit
                    st["err"] = ""
                    draw()

                total = 34 + 8 + 86 + 8 + 34 + 22 + 112
                sx = cx + (cw - total) / 2.0
                b1 = CanvasButton(cv, new_tag(), sx, sy, 34, 40, "−",
                                  lambda: interval_step(-1), fill=CARD2, hover="#2C3444",
                                  fg=SUB, hover_fg=TXT, font=("Microsoft YaHei UI", 15), radius=9)
                round_rect(cv, sx + 42, sy, sx + 128, sy + 40, 9, fill=CARD3,
                           outline=BORDER, tags=("card",))
                cv.create_text(sx + 85, sy + 20, text=str(st["interval"]), fill=TXT,
                               font=("Consolas", 20, "bold"), tags=("card",))
                b2 = CanvasButton(cv, new_tag(), sx + 136, sy, 34, 40, "+",
                                  lambda: interval_step(1), fill=CARD2, hover="#2C3444",
                                  fg=SUB, hover_fg=TXT, font=("Microsoft YaHei UI", 15), radius=9)
                for b in (b1, b2):
                    cv.addtag_withtag("card", b.rect)
                    cv.addtag_withtag("card", b.label)
                ux = sx + 192
                for i, (unit, label) in enumerate((("min", "分钟"), ("hour", "小时"))):
                    bx = ux + i * 58
                    sel = st["unit"] == unit
                    tag = new_tag()
                    round_rect(cv, bx, sy, bx + 54, sy + 40, 9,
                               fill=ACCENT_DIM if sel else CARD2,
                               outline=ACCENT if sel else BORDER,
                               width=1.5 if sel else 1, tags=("card", tag))
                    cv.create_text(bx + 27, sy + 20, text=label,
                                   fill=TXT if sel else SUB, font=F_SM, tags=("card", tag))
                    click_region(tag, lambda u=unit: set_unit(u))
                    cv.tag_bind(tag, "<Enter>", lambda e: cv.configure(cursor="hand2"))
                    cv.tag_bind(tag, "<Leave>", lambda e: cv.configure(cursor=""))
                unit_text = "小时" if st["unit"] == "hour" else "分钟"
                cv.create_text(cx + cw / 2.0, cy + 302,
                               text="从点击「应用」开始计时，每隔 %d %s自动清理" % (st["interval"], unit_text),
                               fill=DIM, anchor="n", font=F_TINY, tags=("card",))

            # 清理档位
            cv.create_text(cx + 30, cy + 322, text="清理档位", fill=DIM, anchor="nw",
                           font=F_SM, tags=("card",))
            levels = [("standard", "一键整理", "标准 · 清待命 + 整理后台", ACCENT),
                      ("light", "轻度", "只清系统缓存", FREE),
                      ("deep", "深度", "连窗口进程一起压", STANDBY)]
            lw, lh = 182, 78
            for i, (key, label, desc, col) in enumerate(levels):
                tx = cx + 30 + i * (lw + 7)
                ty = cy + 342
                sel = st["level"] == key
                tag = new_tag()
                crect = round_rect(cv, tx, ty, tx + lw, ty + lh, 12,
                                   fill=ACCENT_DIM if sel else CARD2,
                                   outline=ACCENT if sel else BORDER,
                                   width=1.5 if sel else 1, tags=("card", tag))
                cv.create_oval(tx + 14, ty + 16, tx + 22, ty + 24, fill=col, outline="",
                               tags=("card", tag))
                cv.create_text(tx + 30, ty + 12, text=label, fill=TXT if sel else SUB,
                               anchor="nw", font=F_BOLD, tags=("card", tag))
                cv.create_text(tx + 14, ty + 40, text=desc, fill=DIM, anchor="nw",
                               font=F_TINY, tags=("card", tag))
                if sel:
                    cv.create_text(tx + lw - 14, ty + 14, text="✓", fill=ACCENT, anchor="ne",
                                   font=("Microsoft YaHei UI", 10, "bold"), tags=("card", tag))

                def pick_level(k=key):
                    st["level"] = k
                    st["err"] = ""
                    draw()
                click_region(tag, pick_level)
                cv.tag_bind(tag, "<Enter>",
                            lambda e, r=crect, selected=sel: (
                                cv.configure(cursor="hand2"),
                                cv.itemconfig(r, outline=ACCENT if selected else "#3A4456")))
                cv.tag_bind(tag, "<Leave>",
                            lambda e, r=crect, selected=sel, out=(ACCENT if sel else BORDER): (
                                cv.configure(cursor=""),
                                cv.itemconfig(r, outline=out)))

            cv.create_line(cx + 30, cy + 438, cx + cw - 30, cy + 438, fill=BORDER, tags=("card",))

            # 预览 / 提示
            preview = dict(s)
            preview["schedule_enabled"] = st["enabled"]
            preview["schedule_mode"] = st["mode"]
            preview["fixed_time"] = "%02d:%02d" % (st["hh"], st["mm"])
            if st["unit"] == "hour":
                preview["interval_minutes"] = int(st["interval"]) * 60
            else:
                preview["interval_minutes"] = int(st["interval"])
            preview["level"] = st["level"]
            if st["enabled"]:
                if st["mode"] == "interval":
                    preview["last_run_ts"] = time.time()
                else:
                    preview["last_run_ts"] = time.time()
                    hh, mm = st["hh"], st["mm"]
                    now = datetime.datetime.now()
                    if (hh, mm) <= (now.hour, now.minute):
                        preview["last_run_date"] = now.strftime("%Y-%m-%d")
                nxt = self._next_run_text(preview)
                lvl = LEVEL_SHORT[st["level"]]
                if st["mode"] == "fixed":
                    summary = "已启用 · 每天 %02d:%02d 自动清理 · %s档　|　下次：%s" % (
                        st["hh"], st["mm"], lvl, nxt)
                else:
                    summary = "已启用 · %s 自动清理 · %s档　|　下次：%s" % (
                        self._interval_label(preview["interval_minutes"]), lvl, nxt)
                s_fg = SUB
            else:
                summary = "未启用 · 应用后将停止自动清理"
                s_fg = DIM
            cv.create_text(cx + 30, cy + 452, text=summary, fill=s_fg, anchor="nw",
                           width=cw - 60, font=F_SM, tags=("card",))
            if st["err"]:
                cv.create_text(cx + 30, cy + 478, text=st["err"], fill=USED, anchor="nw",
                               width=cw - 60, font=F_TINY, tags=("card",))

            # 底部按钮
            by = cy + ch - 64
            t_cancel = new_tag()
            b_cancel = CanvasButton(cv, t_cancel, cx + cw - 30 - 160 - 12 - 110, by, 110, 42,
                                    "取消", self._close_overlay, fill=CARD2,
                                    hover="#2C3444", fg=SUB, hover_fg=TXT, font=F_UI, radius=10)
            t_apply = new_tag()
            b_apply = CanvasButton(cv, t_apply, cx + cw - 30 - 160, by, 160, 42,
                                   "应用", apply_settings, fill=ACCENT, hover=ACCENT_HI,
                                   fg="#FFFFFF", font=("Microsoft YaHei UI", 10, "bold"),
                                   radius=10)
            for b in (b_cancel, b_apply):
                cv.addtag_withtag("card", b.rect)
                cv.addtag_withtag("card", b.label)

        def apply_settings():
            if st["unit"] == "hour":
                interval = int(st["interval"]) * 60
            else:
                interval = int(st["interval"])
            interval = max(1, min(1440, interval))
            fixed_time = "%02d:%02d" % (st["hh"], st["mm"])
            now = datetime.datetime.now()
            with self._lock:
                self.settings["configured"] = True
                self.settings["schedule_enabled"] = bool(st["enabled"])
                self.settings["schedule_mode"] = st["mode"]
                self.settings["fixed_time"] = fixed_time
                self.settings["interval_minutes"] = interval
                self.settings["level"] = st["level"]
                if st["enabled"]:
                    self.settings["last_run_ts"] = time.time()
                    if st["mode"] == "fixed" and (st["hh"], st["mm"]) <= (now.hour, now.minute):
                        self.settings["last_run_date"] = now.strftime("%Y-%m-%d")
                    elif st["mode"] == "fixed":
                        self.settings["last_run_date"] = ""
                err = save_settings(dict(self.settings))
            if err:
                st["err"] = "保存失败：%s。需要管理员权限才能写入 Program Files，请先提权。" % err
                draw()
                return
            if st["enabled"]:
                if st["mode"] == "fixed":
                    desc = "每天 %s · %s档" % (fixed_time, LEVEL_SHORT[st["level"]])
                else:
                    desc = "%s · %s档" % (self._interval_label(interval), LEVEL_SHORT[st["level"]])
                self._log("定时清理已应用：%s" % desc, "ok")
            else:
                self._log("定时清理已关闭", "dim")
            self._update_schedule_ui()
            self._close_overlay()

        draw()
        top.bind("<Escape>", lambda e: self._close_overlay())
        top.protocol("WM_DELETE_WINDOW", self._close_overlay)

    # ---------- 求 Star 弹窗 ----------
    def _show_star_popup(self, count):
        if self.modal_open:
            return
        with self._lock:
            self.settings["star_last_prompt"] = count
            save_settings(dict(self.settings))
        top, cv, ox, oy, ow, oh = self._make_overlay()
        cw, ch = 600, 430
        cx = int((ow - cw) / 2)
        cy = int((oh - ch) / 2)

        def close_only():
            self._close_overlay()

        def mark_done(go=False):
            with self._lock:
                self.settings["star_done"] = True
                save_settings(dict(self.settings))
            if go:
                try:
                    webbrowser.open(GITHUB_URL)
                except Exception:
                    pass
            self._close_overlay()

        round_rect(cv, cx + 5, cy + 7, cx + cw + 5, cy + ch + 7, 20,
                   fill="#05070B", outline="")
        round_rect(cv, cx, cy, cx + cw, cy + ch, 20,
                   fill="#151922", outline="#2B3341", width=1)

        # 顶部蓝色胶囊：提示文案
        round_rect(cv, cx + 90, cy + 34, cx + 510, cy + 92, 29,
                   fill=ACCENT, outline=ACCENT)
        cv.create_text(cx + 300, cy + 63,
                       text="使用 %d 次啦，要不要点个 star？求求！" % count,
                       fill="#FFFFFF", font=("Microsoft YaHei UI", 13, "bold"))

        # 黑色区域：Ciallo～
        round_rect(cv, cx + 90, cy + 110, cx + 510, cy + 276, 18,
                   fill="#050608", outline="#252B36", width=1)
        cv.create_text(cx + 300, cy + 176, text="Ciallo～(∠・ω< )⌒☆",
                       fill="#F4F6FB", font=("Microsoft YaHei UI", 21, "bold"))
        cv.create_text(cx + 300, cy + 230, text=GITHUB_URL.replace("https://", ""),
                       fill="#6E7687", font=("Consolas", 8))

        # 三个按钮：下次再说 / 现在就去点 / 点过啦
        bw, bh, gap = 132, 48, 12
        x0 = cx + 90
        by = cy + 316
        CanvasButton(cv, "star_later", x0, by, bw, bh, "下次再说", close_only,
                     fill=INDIGO, hover=INDIGO_HI, fg="#DDE0FF", hover_fg="#FFFFFF",
                     font=("Microsoft YaHei UI", 10, "bold"), radius=12)
        CanvasButton(cv, "star_go", x0 + bw + gap, by, bw, bh, "现在就去点",
                     lambda: mark_done(go=True), fill=ACCENT, hover=ACCENT_HI,
                     fg="#FFFFFF", font=("Microsoft YaHei UI", 10, "bold"), radius=12)
        CanvasButton(cv, "star_done", x0 + (bw + gap) * 2, by, bw, bh, "点过啦",
                     lambda: mark_done(go=False), fill=LAVENDER, hover=LAVENDER_HI,
                     fg="#1E2240", hover_fg="#12152B",
                     font=("Microsoft YaHei UI", 10, "bold"), radius=12)

        cv.create_text(cx + 300, cy + 390,
                       text="点「点过啦」或「现在就去点」后不再提醒 · 点「下次再说」将在第 20、100 次启动时再提醒",
                       fill=DIM, font=F_TINY)

    # ---------- 首页数据刷新 ----------
    def refresh_loop(self):
        if not self.busy:
            try:
                self.stats.refresh()
                self.paint()
            except Exception:
                pass
        self._update_clock()
        self._update_schedule_ui()
        self.root.after(1200, self.refresh_loop)

    def _update_clock(self):
        now = datetime.datetime.now()
        wd = "周" + "一二三四五六日"[now.weekday()]
        try:
            self.cv.itemconfig(self.clock_id, text=now.strftime("%H:%M:%S"))
            self.cv.itemconfig(self.date_id, text=now.strftime("%Y-%m-%d") + " " + wd)
        except Exception:
            pass

    def paint(self):
        s = self.stats
        total = max(1, s.total)
        used_pct = 100.0 * s.used / total
        self.history.append((time.time(), used_pct))

        vals = [
            (gb(s.used), "占总量 %.0f%%" % used_pct, s.used / float(total)),
            (gb(s.standby), "占总内存 %.0f%%" % (100.0 * s.standby / total), s.standby / float(total)),
            (gb(s.free_zero), "占总内存 %.0f%%" % (100.0 * s.free_zero / total), s.free_zero / float(total)),
            ("%.0f%%" % used_pct, "%s / %s" % (gb(s.used), gb(s.total)), used_pct / 100.0),
        ]
        for item, (val, sub, ratio) in zip(self.metrics, vals):
            try:
                self.cv.itemconfig(item["value"], text=val)
                self.cv.itemconfig(item["sub"], text=sub)
                ratio = max(0.0, min(1.0, ratio))
                x1, x2, y = item["x1"], item["x2"], item["y"]
                if ratio > 0.003:
                    self.cv.coords(item["bar"], x1, y, x1 + max(4.0, (x2 - x1) * ratio), y)
                else:
                    self.cv.coords(item["bar"], x1, y, x1, y)
            except Exception:
                pass
        self._draw_chart()

        now = time.time()
        if now - self._last_top > 5:
            self._last_top = now
            self._paint_top()

    def _draw_chart(self):
        cv = self.cv
        cv.delete("chart")
        px, py, pw, ph = MAIN_X, 192, 576, 246
        x0, x1 = px + 38, px + pw - 18
        y0, y1 = py + 44, py + ph - 28

        for frac, label in ((0.0, "100%"), (0.25, "75%"), (0.5, "50%"), (0.75, "25%"), (1.0, "0%")):
            yy = y0 + (y1 - y0) * frac
            cv.create_line(x0, yy, x1, yy, fill="#222834", tags=("chart",))
            cv.create_text(px + 18, yy, text=label, fill=DIM, anchor="w",
                           font=("Consolas", 7), tags=("chart",))

        pts = list(self.history)
        if pts:
            coords = []
            n = len(pts)
            for i, (_t, pct) in enumerate(pts):
                if n == 1:
                    xx = x1
                else:
                    xx = x0 + (x1 - x0) * i / float(n - 1)
                yy = y1 - (max(0.0, min(100.0, pct)) / 100.0) * (y1 - y0)
                coords.extend((xx, yy))
            if len(coords) >= 4:
                poly = [coords[0], y1] + coords + [coords[-2], y1]
                cv.create_polygon(poly, fill="#15243C", outline="", tags=("chart",))
                cv.create_line(coords, fill=ACCENT, width=2, tags=("chart",))
            lx, ly = coords[-2], coords[-1]
            cv.create_oval(lx - 3.5, ly - 3.5, lx + 3.5, ly + 3.5, fill="#FFFFFF",
                           outline=ACCENT, width=2, tags=("chart",))
            if n >= 1:
                pct_now = pts[-1][1]
                bx2 = x1
                bx1 = bx2 - 54
                by_c = max(y0 + 12, min(y1 - 12, ly))
                round_rect(cv, bx1, by_c - 10, bx2, by_c + 10, 6, fill=ACCENT,
                           outline=ACCENT, tags=("chart",))
                cv.create_text((bx1 + bx2) / 2.0, by_c, text="%.0f%%" % pct_now,
                               fill="#FFFFFF", font=("Consolas", 8, "bold"), tags=("chart",))
        cv.create_text(x0, y1 + 14, text="72 秒前", fill=DIM, anchor="w",
                       font=("Consolas", 7), tags=("chart",))
        cv.create_text((x0 + x1) / 2.0, y1 + 14, text="内存占用率实时曲线", fill=DIM,
                       anchor="n", font=("Microsoft YaHei UI", 7), tags=("chart",))
        cv.create_text(x1, y1 + 14, text="现在", fill=ACCENT, anchor="e",
                       font=("Microsoft YaHei UI", 7), tags=("chart",))

    def _paint_top(self):
        try:
            items = top_processes(5)
        except Exception:
            return
        self.top_items = items
        cv = self.cv
        cv.delete("top")
        px, py, pw, ph = 784, 192, 276, 246
        top_val = items[0][1] if items else 1
        colors = [USED, STANDBY, ACCENT, "#7C8CA8", "#4A5364"]
        row_y = py + 46
        for i in range(5):
            ry = row_y + i * 36
            if i < len(items):
                name, val = items[i]
                short = name if len(name) <= 15 else name[:14] + "…"
                cv.create_text(px + 18, ry + 10, text=str(i + 1), fill=DIM, anchor="w",
                               font=("Consolas", 8), tags=("top",))
                cv.create_text(px + 34, ry + 10, text=short, fill=TXT, anchor="w",
                               font=F_SM, tags=("top",))
                cv.create_text(px + pw - 18, ry + 10, text=gb(val), fill=SUB, anchor="e",
                               font=("Consolas", 8), tags=("top",))
                cv.create_line(px + 34, ry + 26, px + pw - 18, ry + 26,
                               fill="#242A35", width=3, capstyle="round", tags=("top",))
                ratio = max(0.03, min(1.0, val / float(top_val)))
                bx = px + 34 + max(4.0, (pw - 52) * ratio)
                cv.create_line(px + 34, ry + 26, bx, ry + 26, fill=colors[i],
                               width=3, capstyle="round", tags=("top",))
            else:
                cv.create_text(px + 18, ry + 10, text="—", fill=DIM, anchor="w",
                               font=F_SM, tags=("top",))

    # ---------- 原有动作逻辑 ----------
    def _last_summary(self):
        try:
            with open(LOGFILE, "r", encoding="utf-8") as f:
                lines = [l for l in f if l.strip()]
            if not lines:
                return "点「一键整理」开始。"
            last = lines[-1]
            parts = [p.strip() for p in last.split("|")]
            try:
                when = datetime.datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S").strftime("%m-%d %H:%M")
            except (ValueError, IndexError):
                when = parts[0][:16] if parts else ""
            gain = ""
            for p in parts:
                if p.startswith("空闲") and "(" in p:
                    gain = p[p.rfind("(") + 1:].rstrip(")")
            if gain:
                return "上次整理 %s · 让出 %s" % (when, gain)
        except Exception:
            pass
        return "点「一键整理」开始。"

    def _log(self, text, tag=None):
        try:
            self.log.insert("end", text + "\n", tag)
            self.log.see("end")
            self.log.yview_moveto(1.0)
        except Exception:
            pass

    def _set_result(self, text, color=SUB):
        self.cv.itemconfig(self.result_id, text=text, fill=color)

    def relaunch_admin(self, mode=MODE_STD):
        """脚本模式下才用得到。exe 由 --uac-admin 在启动时提权，不会走这里。"""
        if self._elevating:
            return
        if mode not in MODE_CN:
            mode = MODE_STD
        self._elevating = True
        try:
            for k in ("_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL",
                      "_PYI_ARCHIVE_FILE", "_MEIPASS2"):
                os.environ.pop(k, None)
            if getattr(sys, "frozen", False):
                target, params = sys.executable, "--autostart=%s" % mode
            else:
                target = sys.executable
                params = '"%s" --autostart=%s' % (os.path.abspath(__file__), mode)

            sh = ctypes.WinDLL("shell32", use_last_error=True)
            sh.ShellExecuteW.restype = ctypes.c_void_p
            sh.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR,
                                         wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
            ret = sh.ShellExecuteW(None, "runas", target, params, BASE, 1)
            code = int(ret) if ret else 0
            if code <= 32:
                raise OSError(self._shell_reason(code))
            self._set_result("正在以管理员身份重新启动…", SUB)
            self.root.after(1500, self.root.destroy)
        except Exception as e:
            self._elevating = False
            self._set_result("提权失败：%s。窗口已保留，可用普通权限继续。" % e, USED)
            self._log("提权失败：%s" % e, "err")

    @staticmethod
    def _shell_reason(code):
        return {
            0: "系统资源不足",
            2: "找不到文件",
            3: "找不到路径",
            5: "访问被拒绝（UAC 被取消？）",
            8: "内存不足",
            26: "共享冲突",
            27: "文件关联不完整",
            28: "DDE 超时",
            29: "DDE 失败",
            30: "DDE 忙",
            31: "没有关联的应用",
            32: "不支持的 ShellExecute 版本",
        }.get(code, "错误码 %d" % code)

    def clean(self, mode, scheduled=False):
        if self.busy:
            return
        if not is_admin():
            if scheduled:
                self._log("定时整理需要管理员权限，已跳过本次", "warn")
                return
            self._set_result("清待命列表需要管理员权限。点左下角提权后会自动开始整理。", STANDBY)
            self.relaunch_admin(mode)
            return

        self.busy = True
        for b in self._clean_btns:
            b.set_enabled(False)
        self.btn_main.set_text("整理中…")
        self._set_result("正在整理……", STANDBY)
        self.log.delete("1.0", "end")

        def work():
            try:
                res = run_clean(mode, self.stats,
                                on_log=lambda s, t=None: self.root.after(
                                    0, lambda x=s, y=t: self._log(x, y or "dim")))
                self.root.after(0, lambda: self.done(res))
            except Exception as e:
                self.root.after(0, lambda err=e: self.fail(err))

        threading.Thread(target=work, daemon=True).start()

    def fail(self, e):
        self.busy = False
        for b in self._clean_btns:
            b.set_enabled(True)
        self.btn_main.set_text("一键整理")
        self._set_result("出错了：%s" % e, USED)
        self._log("异常：%s" % e, "err")

    def done(self, r):
        self.busy = False
        for b in self._clean_btns:
            b.set_enabled(True)
        self.btn_main.set_text("一键整理")

        b, a = r.before, r.after
        gain = max(0, a.free_zero - b.free_zero)
        used_drop = max(0, b.used - a.used)
        stb_drop = max(0, b.standby - a.standby)

        if not r.purged:
            self._set_result("没能真正腾出物理内存：页面只是从「已用」搬到了「缓存」。以管理员身份运行才能清待命列表。", STANDBY)
        elif gain > 0:
            self._set_result("让出 %s —— 纯空闲 %s → %s，耗时 %.1f 秒" % (
                gb(gain), gb(b.free_zero), gb(a.free_zero), r.elapsed), FREE)
        else:
            self._set_result("纯空闲没有变化 —— 本来就不缺可用内存，这次清了也白清", SUB)

        self._log("已用      %s → %s（-%s）" % (gb(b.used), gb(a.used), gb(used_drop)), "dim")
        self._log("系统缓存  %s → %s（-%s）" % (gb(b.standby), gb(a.standby), gb(stb_drop)), "dim")
        self._log("纯空闲    %s → %s（+%s）" % (gb(b.free_zero), gb(a.free_zero), gb(gain)), "ok")

        self.stats.refresh()
        self.paint()
        self._last_top = 0
        self.write_log(r, gain)

    def write_log(self, r, gain):
        try:
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write("%s | %-4s | 空闲 %s -> %s (+%s) | 压缩 %d 个进程 %.0fMB | %.2fs\n"
                        % (ts, MODE_CN[r.mode], gb(r.before.free_zero), gb(r.after.free_zero),
                           gb(gain), r.trim_count, r.trimmed / 1048576.0, r.elapsed))
        except Exception:
            pass


def report_crash(exc_type, exc, tb):
    """--windowed 会吞掉 stderr，所以异常必须自己写到文件 + 弹窗。"""
    txt = "".join(traceback.format_exception(exc_type, exc, tb))
    try:
        with open(ERRFILE, "a", encoding="utf-8") as f:
            f.write("\n[%s] argv=%s admin=%s\n%s\n"
                    % (datetime.datetime.now(), sys.argv, is_admin(), txt))
    except Exception:
        pass
    try:
        last = txt.strip().splitlines()[-1]
        ctypes.windll.user32.MessageBoxW(
            None, "程序遇到错误，已写入 启动错误.log\n\n%s" % last, APP, 0x10)
    except Exception:
        pass


def main():
    # 提权重启要带上用户刚点的模式；旧参数 --autostart 仍按标准模式处理。
    autostart = False
    for arg in sys.argv[1:]:
        if arg.startswith("--autostart="):
            autostart = arg.split("=", 1)[1] or MODE_STD
        elif arg == "--autostart":
            autostart = MODE_STD
    if autostart not in MODE_CN:
        autostart = False
    root = tk.Tk()
    root.report_callback_exception = lambda t, e, tb: report_crash(t, e, tb)
    App(root, autostart=autostart)
    root.mainloop()


if __name__ == "__main__":
    sys.excepthook = report_crash
    try:
        main()
    except Exception:
        report_crash(*sys.exc_info())
        raise
