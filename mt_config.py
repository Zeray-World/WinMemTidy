# -*- coding: utf-8 -*-
"""路径、默认设置与持久化（设置与本地状态都放在程序根目录）。"""

import datetime
import json
import os
import sys

APP = "内存整理 · 加强版"
VER = "2.2"

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

LOGFILE = os.path.join(BASE, "使用记录.log")
ERRFILE = os.path.join(BASE, "启动错误.log")

GITHUB_URL = "https://github.com/Zeray-World/WinMemTidy"


def asset_path(name):
    """图标等资源优先取程序根目录；打包单文件时再回退到 PyInstaller 解包目录。"""
    p = os.path.join(BASE, name)
    if os.path.exists(p):
        return p
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        q = os.path.join(meipass, name)
        if os.path.exists(q):
            return q
    return p


# 全部集中放在程序根目录：设置.json / 本地状态.json / 1.ico / 1.png
SETTINGS_DIR = BASE
SETTINGS_FILE = os.path.join(BASE, "设置.json")

# 本地状态（主题 / 启动次数 / Star 状态）：同样放根目录；根目录不可写时回退到用户目录
LOCAL_STATE_DIR = BASE
LOCAL_STATE_FILE = os.path.join(BASE, "本地状态.json")
LOCAL_STATE_FALLBACK = os.path.join(os.environ.get("APPDATA", BASE), "内存整理器", "本地状态.json")

ICON_ICO = asset_path("1.ico")
ICON_PNG = asset_path("1.png")

STAR_THRESHOLDS = (4, 20, 100)
MAX_HISTORY = 60

MODE_LIGHT, MODE_STD, MODE_DEEP = "light", "standard", "deep"
MODE_CN = {MODE_LIGHT: "轻度", MODE_STD: "标准", MODE_DEEP: "深度"}

LEVEL_CN = {
    MODE_STD: "一键整理（标准）",
    MODE_LIGHT: "轻度",
    MODE_DEEP: "深度",
}
LEVEL_SHORT = {MODE_STD: "一键整理", MODE_LIGHT: "轻度", MODE_DEEP: "深度"}
LEVEL_MODE = {MODE_STD: MODE_STD, MODE_LIGHT: MODE_LIGHT, MODE_DEEP: MODE_DEEP}

DEFAULT_SETTINGS = {
    "configured": False,
    "schedule_enabled": False,
    "schedule_mode": "fixed",
    "fixed_time": "03:00",
    "interval_minutes": 60,
    "level": MODE_STD,
    "last_run_ts": 0.0,
    "last_run_date": "",
    "last_run_text": "",
}

DEFAULT_LOCAL_STATE = {
    "theme": "dark",
    "launch_count": 0,
    "star_done": False,
    "star_last_prompt": 0,
}


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _to_bool(v, default=False):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if t in ("1", "true", "yes", "on"):
            return True
        if t in ("0", "false", "no", "off", ""):
            return False
    return default


def parse_hhmm(v, default=(3, 0)):
    """把 'HH:MM' 解析为 (时, 分)；格式或范围不合法时返回 default。"""
    try:
        parts = str(v).strip().split(":")
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            return default
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh, mm
    except Exception:
        pass
    return default


def parse_interval(v, default=60):
    try:
        iv = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default
    return max(1, min(1440, iv))


def normalize_settings(raw):
    """清洗设置字段（兼容手改 设置.json 填错格式的情况），坏字段一律回退默认值。"""
    data = dict(DEFAULT_SETTINGS)
    if isinstance(raw, dict):
        data.update(raw)

    data["configured"] = _to_bool(data.get("configured"), False)
    data["schedule_enabled"] = _to_bool(data.get("schedule_enabled"), False)
    if data.get("schedule_mode") not in ("fixed", "interval"):
        data["schedule_mode"] = "fixed"

    hh, mm = parse_hhmm(data.get("fixed_time"), default=(3, 0))
    data["fixed_time"] = "%02d:%02d" % (hh, mm)
    data["interval_minutes"] = parse_interval(data.get("interval_minutes"), default=60)

    if data.get("level") not in LEVEL_SHORT:
        data["level"] = MODE_STD

    try:
        ts = float(data.get("last_run_ts", 0) or 0)
        if ts < 0 or ts != ts or ts in (float("inf"), float("-inf")):
            ts = 0.0
    except (TypeError, ValueError):
        ts = 0.0
    data["last_run_ts"] = ts

    d = data.get("last_run_date")
    try:
        datetime.datetime.strptime(str(d), "%Y-%m-%d")
        data["last_run_date"] = str(d)
    except Exception:
        data["last_run_date"] = ""

    if not isinstance(data.get("last_run_text"), str):
        data["last_run_text"] = ""
    return data


def _write_json(path, data):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_settings():
    return normalize_settings(read_json(SETTINGS_FILE))


def save_settings(data):
    """保存定时设置到程序根目录的设置.json；返回 None 表示成功，否则返回错误文本。"""
    try:
        _write_json(SETTINGS_FILE, data)
        return None
    except Exception as e:
        return str(e)


def load_local_state():
    data = dict(DEFAULT_LOCAL_STATE)
    file_data = read_json(LOCAL_STATE_FILE)
    if not file_data:
        # 根目录没有时读取回退文件（兼容上一版保存在 %APPDATA% 的启动统计）
        file_data = read_json(LOCAL_STATE_FALLBACK)
        if file_data:
            try:
                _write_json(LOCAL_STATE_FILE, file_data)
                # 迁移成功后移除旧回退文件，避免删掉根目录文件后又被旧数据覆盖
                try:
                    os.remove(LOCAL_STATE_FALLBACK)
                except Exception:
                    pass
            except Exception:
                pass
    if not file_data:
        # 兼容旧版本：从 设置.json 迁入启动次数 / Star / 主题字段
        legacy = read_json(SETTINGS_FILE)
        if legacy:
            migrated = False
            for k in ("launch_count", "star_done", "star_last_prompt", "theme"):
                if k in legacy:
                    data[k] = legacy[k]
                    migrated = True
            if migrated:
                try:
                    _write_json(LOCAL_STATE_FILE, data)
                except Exception:
                    pass
    if file_data:
        data.update(file_data)
    if data.get("theme") not in ("dark", "light"):
        data["theme"] = "dark"
    try:
        data["launch_count"] = max(0, int(data.get("launch_count", 0) or 0))
    except (TypeError, ValueError):
        data["launch_count"] = 0
    done = data.get("star_done", False)
    if isinstance(done, str):
        done = done.strip().lower() in ("1", "true", "yes", "on")
    data["star_done"] = bool(done)
    try:
        data["star_last_prompt"] = max(0, int(data.get("star_last_prompt", 0) or 0))
    except (TypeError, ValueError):
        data["star_last_prompt"] = 0
    return data


def pending_star_prompt(state):
    """达到过阈值且该阈值之后还没提醒/点过，就返回当前启动次数作为弹窗文案数字。"""
    if state.get("star_done"):
        return None
    try:
        count = int(state.get("launch_count", 0) or 0)
    except (TypeError, ValueError):
        return None
    try:
        last = int(state.get("star_last_prompt", 0) or 0)
    except (TypeError, ValueError):
        last = 0
    for threshold in STAR_THRESHOLDS:
        if count >= threshold and last < threshold:
            return count
    return None


def save_local_state(data):
    """保存主题 / 启动次数 / Star 状态到根目录；根目录不可写时回退到用户目录。"""
    try:
        _write_json(LOCAL_STATE_FILE, data)
        return None
    except Exception:
        try:
            _write_json(LOCAL_STATE_FALLBACK, data)
            return None
        except Exception as e:
            return str(e)


def next_run_text(s):
    if not s.get("schedule_enabled"):
        return ""
    now = datetime.datetime.now()
    if s.get("schedule_mode") == "fixed":
        hh, mm = parse_hhmm(s.get("fixed_time", "03:00"), default=(3, 0))
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target <= now:
            target += datetime.timedelta(days=1)
    else:
        interval = parse_interval(s.get("interval_minutes", 60), default=60)
        try:
            base = float(s.get("last_run_ts", 0) or 0)
        except (TypeError, ValueError):
            base = 0.0
        if base <= 0:
            import time
            base = time.time()
        target = datetime.datetime.fromtimestamp(base + interval * 60)
    if target.date() == now.date():
        day = "今天"
    elif target.date() == (now + datetime.timedelta(days=1)).date():
        day = "明天"
    else:
        day = target.strftime("%m-%d")
    return "%s %s" % (day, target.strftime("%H:%M"))
