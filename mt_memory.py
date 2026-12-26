# -*- coding: utf-8 -*-
"""Win32 内存读取 / 清理逻辑（与界面完全解耦）。"""

import ctypes
import ctypes.wintypes as wt
import datetime
import os
import sys
import time

from mt_config import MODE_CN, MODE_DEEP, MODE_LIGHT, MODE_STD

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
        # 有可见顶层窗口即算有窗口（例如某些自绘窗口、游戏、无标题工具窗口没有标题文字）
        if user32.IsWindowVisible(hwnd):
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
        self.standby = None
        self.modified = None
        self.free_zero = None
        self.pdh_ok = False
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
            # PDH 查询句柄不可用：standby / free_zero 无可靠来源，标记未知（None），
            # 绝不能把 total - avail（其实是已用内存）当成纯空闲。
            self.pdh_ok = False
            self.standby = None
            self.modified = None
            self.free_zero = None
            return self

        pdh = self._pdh
        if pdh.PdhCollectQueryData(self._q) != 0:
            self.pdh_ok = False
            self.standby = None
            self.modified = None
            self.free_zero = None
            return self

        class VAL(ctypes.Structure):
            _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]

        def read(key):
            hc = self._c.get(key)
            if not hc:
                return None
            v = VAL()
            if pdh.PdhGetFormattedCounterValue(hc, 0x00000200, None, ctypes.byref(v)) == 0:
                # CStatus 非 0 表示计数器值无效；负数同理不可用
                if v.CStatus == 0 and v.doubleValue >= 0:
                    return int(v.doubleValue)
            return None

        sb_parts = [read("standby_normal"), read("standby_reserve"), read("standby_core")]
        self.standby = sum(sb_parts) if all(v is not None for v in sb_parts) else None
        self.modified = read("modified")
        fz = read("free_zero")
        if fz is not None and fz <= self.avail:
            self.free_zero = fz
        elif self.standby is not None:
            # Free & Zero 计数器读数异常时，用 可用物理内存 - 待命列表 推导纯空闲
            self.free_zero = max(0, self.avail - self.standby)
        else:
            self.free_zero = None
        self.pdh_ok = self.free_zero is not None
        if not self.pdh_ok:
            self.standby = None
            self.modified = None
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
        self.pdh_ok = False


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
    r.pdh_ok = bool(getattr(stats, "pdh_ok", False))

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
    r.pdh_ok = bool(getattr(stats, "pdh_ok", False)) and r.before.free_zero is not None and r.after.free_zero is not None
    r.elapsed = time.time() - t0
    return r




def gb(v):
    if v is None:
        return "—"
    if v >= 1024 ** 3:
        return "%.2f GB" % (v / 1024.0 ** 3)
    return "%d MB" % round(v / 1048576.0)
