# -*- coding: utf-8 -*-
"""路径、默认设置与持久化（定时设置 / 本地状态分离，避免非管理员时启动次数丢失）。"""

import datetime
import json
import os
import sys

APP = "内存整理 · 加强版"
VER = "2.1"

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

LOGFILE = os.path.join(BASE, "使用记录.log")
ERRFILE = os.path.join(BASE, "启动错误.log")

GITHUB_URL = "https://github.com/Zeray-World/WinMemTidy"

# 定时设置：按需求固定放在 Program Files\内存整理器\设置.json
SETTINGS_DIR = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "内存整理器")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "设置.json")

# 本地状态（主题 / 启动次数 / Star 状态）：放用户可写目录，普通权限也能持久化
LOCAL_STATE_DIR = os.path.join(os.environ.get("APPDATA", BASE), "内存整理器")
LOCAL_STATE_FILE = os.path.join(LOCAL_STATE_DIR, "本地状态.json")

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


def _write_json(path, data):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_settings():
    data = dict(DEFAULT_SETTINGS)
    data.update(read_json(SETTINGS_FILE))
    return data


def save_settings(data):
    """保存定时设置到 Program Files；返回 None 表示成功，否则返回错误文本。"""
    try:
        _write_json(SETTINGS_FILE, data)
        return None
    except Exception as e:
        return str(e)


def load_local_state():
    data = dict(DEFAULT_LOCAL_STATE)
    file_data = read_json(LOCAL_STATE_FILE)
    if not file_data:
        # 兼容旧版本：从 Program Files 的设置.json 迁入启动次数 / Star 字段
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
    else:
        data.update(file_data)
    if data.get("theme") not in ("dark", "light"):
        data["theme"] = "dark"
    try:
        data["launch_count"] = int(data.get("launch_count", 0) or 0)
    except Exception:
        data["launch_count"] = 0
    data["star_done"] = bool(data.get("star_done", False))
    data["star_last_prompt"] = int(data.get("star_last_prompt", 0) or 0)
    return data


def save_local_state(data):
    """保存主题 / 启动次数 / Star 状态到用户目录；返回 None 表示成功。"""
    try:
        _write_json(LOCAL_STATE_FILE, data)
        return None
    except Exception:
        # APPDATA 不可用时退化到脚本目录（普通权限一般也可写）
        try:
            fallback = os.path.join(BASE, "本地状态.json")
            _write_json(fallback, data)
            return None
        except Exception as e:
            return str(e)


def next_run_text(s):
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
