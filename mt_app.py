# -*- coding: utf-8 -*-
"""主窗口、界面绘制与整理流程。"""

import ctypes
import ctypes.wintypes as wt
import datetime
import os
import sys
import threading
import time
import traceback
import tkinter as tk
from collections import deque

from mt_config import (
    APP,
    BASE,
    ERRFILE,
    ICON_ICO,
    LEVEL_SHORT,
    LOGFILE,
    MAX_HISTORY,
    MODE_CN,
    MODE_DEEP,
    MODE_LIGHT,
    MODE_STD,
    VER,
    load_local_state,
    pending_star_prompt,
    load_settings,
    save_local_state,
    save_settings,
)
from mt_dialogs import DialogsMixin
from mt_memory import MemStats, gb, is_admin, run_clean, top_processes
from mt_theme import (
    F_BOLD,
    F_CLOCK,
    F_LIVE,
    F_SM,
    F_TINY,
    F_UI,
    get_theme,
)
from mt_widgets import CanvasButton, round_rect

W, H = 1080, 700
SB_W = 176
MAIN_X = 196
MAIN_W = 864
METRIC_Y = 72
METRIC_H = 94
MID_Y = 178
MID_H = 250
BOT_Y = 440
BOT_H = 236


def _signed_gb(v):
    """带正负号的容量变化文本（下降不再被 max(0, ...) 抹成 +0）。"""
    if v is None:
        return "—"
    if v > 0:
        return "+" + gb(v)
    if v < 0:
        return "-" + gb(-v)
    return gb(0)


class App(DialogsMixin):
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
        self._sched_pending = False
        self._last_top = 0.0
        self.top_items = []
        self.history = deque(maxlen=MAX_HISTORY)
        self.modal_open = False
        self._overlay_top = None
        self._modal_seq = 0
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._live_dots = 1
        self._closing = False

        self.settings = load_settings()
        self.local_state = load_local_state()
        self.theme_name = "light" if self.local_state.get("theme") == "light" else "dark"
        self.T = get_theme(self.theme_name)

        with self._lock:
            self.local_state["launch_count"] = int(self.local_state.get("launch_count", 0) or 0) + 1
            self._star_prompt = pending_star_prompt(self.local_state)
            save_local_state(self.local_state)

        self._result_text = self._last_summary()
        self._result_kind = "sub"

        root.title(APP)
        try:
            if os.path.exists(ICON_ICO):
                root.iconbitmap(ICON_ICO)
        except Exception:
            pass
        root.configure(bg=self.T["bg"])
        self._center(W, H)
        root.minsize(W, H)
        root.resizable(False, False)
        self._title_bar(self.theme_name == "dark")

        self._build()
        self._log("就绪。等待命缓存攒多再清，效果最明显。", "dim")

        root.bind("<Return>", lambda e: self._key_clean())
        root.bind("<space>", lambda e: self._key_clean())
        root.bind("<Escape>", lambda e: self._key_escape())
        root.bind("<Configure>", self._on_root_configure)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.refresh_loop()
        self._update_live_text()
        root.after(1000, self._animate_live)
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
        if self.modal_open:
            # 焦点落在主窗口时（例如点过标题栏），Esc 也应能关闭当前弹窗
            self._close_overlay()
        else:
            self._on_close()

    def _on_close(self):
        """主窗口原生关闭按钮 / Esc：无论是否有弹窗都立即干净退出。"""
        if self._closing:
            return
        self._closing = True
        self._overlay_top = None
        self.modal_open = False
        self._stop_event.set()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_root_configure(self, event):
        if event.widget is self.root:
            self._sync_overlay()

    def _center(self, w, h):
        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry("%dx%d+%d+%d" % (w, h, int((sw - w) / 2), max(0, int((sh - h) / 2 - 20))))

    def _title_bar(self, dark):
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            v = ctypes.c_int(1 if dark else 0)
            for attr in (20, 19):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), 4)
        except Exception:
            pass

    # ---------- 主题切换 ----------
    def toggle_theme(self):
        if self.modal_open:
            return
        try:
            old_log = self.log.get("1.0", "end").rstrip("\n")
        except Exception:
            old_log = ""
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.T = get_theme(self.theme_name)
        with self._lock:
            self.local_state["theme"] = self.theme_name
            save_local_state(self.local_state)
        self._title_bar(self.theme_name == "dark")
        self.root.configure(bg=self.T["bg"])
        self._build()
        if old_log:
            self.log.insert("end", old_log + "\n")
            self.log.see("end")
        self._log("已切换为%s主题" % ("浅色" if self.theme_name == "light" else "深色"), "ok")
        self._last_top = 0
        self.paint()
        self._update_clock()
        self._update_schedule_ui()

    # ---------- 布局 ----------
    def _build(self):
        T = self.T
        if not hasattr(self, "cv"):
            self.cv = tk.Canvas(self.root, width=W, height=H, bg=T["bg"],
                                highlightthickness=0, bd=0)
            self.cv.pack(fill="both", expand=True)
        if getattr(self, "log", None) is not None:
            try:
                self.log.destroy()
            except Exception:
                pass
        cv = self.cv
        cv.delete("all")
        cv.configure(bg=T["bg"])
        self.root.configure(bg=T["bg"])

        # 左侧导航栏
        cv.create_rectangle(0, 0, SB_W, H, fill=T["sidebar"], outline="")
        cv.create_line(SB_W, 0, SB_W, H, fill=T["sidebar_border"])
        round_rect(cv, 18, 22, 52, 56, 11, fill=T["accent"], outline=T["accent"])
        cv.create_text(35, 39, text="M", fill="#FFFFFF",
                       font=("Microsoft YaHei UI", 17, "bold"))
        cv.create_oval(45, 49, 55, 59, fill=T["free"], outline=T["sidebar"], width=2)
        cv.create_text(64, 30, text="内存整理", fill=T["txt"], anchor="w",
                       font=("Microsoft YaHei UI", 13, "bold"))
        cv.create_text(64, 49, text="WinMemTidy", fill=T["dim"], anchor="w",
                       font=("Consolas", 8))

        self._draw_nav_item(12, 104, 152, 40, "仪表盘", "dash", None, active=True)
        self._draw_nav_item(12, 150, 152, 40, "定时管理", "timer", self.open_timer_modal)
        if self.theme_name == "dark":
            theme_label, theme_icon = "浅色模式", "sun"
        else:
            theme_label, theme_icon = "深色模式", "moon"
        self._draw_nav_item(12, 196, 152, 40, theme_label, theme_icon, self.toggle_theme)

        cv.create_line(16, H - 104, SB_W - 16, H - 104, fill=T["border"])
        if is_admin():
            dot, txt_admin, col = T["free"], "● 管理员权限", T["free"]
            cmd_admin = None
        else:
            dot, txt_admin, col = T["standby"], "○ 普通权限 · 点此提权", T["standby"]
            cmd_admin = lambda: self.relaunch_admin()
        self.admin_tag = "admin_badge"
        round_rect(cv, 12, H - 88, SB_W - 12, H - 52, 9,
                   fill=T["card"], outline=T["border"], tags=(self.admin_tag,))
        cv.create_oval(24, H - 74, 31, H - 67, fill=col, outline="", tags=(self.admin_tag,))
        cv.create_text(38, H - 70, text=txt_admin, fill=col, anchor="w",
                       font=F_SM, tags=(self.admin_tag,))
        if cmd_admin:
            cv.tag_bind(self.admin_tag, "<Button-1>", lambda e: cmd_admin())
            cv.tag_bind(self.admin_tag, "<Enter>", lambda e: cv.configure(cursor="hand2"))
            cv.tag_bind(self.admin_tag, "<Leave>", lambda e: cv.configure(cursor=""))
        cv.create_text(SB_W / 2.0, H - 30, text="v%s · Windows 内存工具" % VER,
                       fill=T["dim"], font=F_TINY)

        # 顶部标题
        cv.create_text(MAIN_X, 18, text="内存仪表盘", fill=T["txt"], anchor="nw",
                       font=("Microsoft YaHei UI", 20, "bold"))
        cv.create_text(MAIN_X, 54, text="实时监测物理内存，一键清待命缓存", fill=T["sub"],
                       anchor="nw", font=F_SM)
        self.clock_id = cv.create_text(W - 24, 26, text="", fill=T["txt"], anchor="e", font=F_CLOCK)
        self.date_id = cv.create_text(W - 24, 52, text="", fill=T["dim"], anchor="e", font=F_TINY)
        self.live_id = cv.create_text(W - 140, 27, text="", fill=T["accent"], anchor="e", font=F_LIVE)

        # 四张指标卡（整体上移，内部文字也收紧）
        self.metrics = []
        self._metric_specs = [
            ("已用内存", "程序与系统正在占用", "used"),
            ("系统缓存", "可随时回收的待命缓存", "standby"),
            ("纯空闲", "新程序启动立即可用", "free"),
            ("内存占用率", "已用 / 物理内存总量", "accent"),
        ]
        gap = 12
        cw_card = (MAIN_W - gap * 3) / 4.0
        for i, (title, hint, color_key) in enumerate(self._metric_specs):
            x = MAIN_X + i * (cw_card + gap)
            y = METRIC_Y
            color = T[color_key]
            round_rect(cv, x, y, x + cw_card, y + METRIC_H, 14, fill=T["card"], outline=T["border"])
            cv.create_text(x + 16, y + 12, text=title, fill=T["sub"], anchor="nw", font=F_SM)
            cv.create_oval(x + cw_card - 26, y + 15, x + cw_card - 19, y + 22,
                           fill=color, outline="")
            vid = cv.create_text(x + 16, y + 31, text="—", fill=color, anchor="nw",
                                 font=("Consolas", 20, "bold"))
            sid = cv.create_text(x + 16, y + 63, text=hint, fill=T["dim"], anchor="nw", font=F_TINY)
            by = y + 82
            cv.create_line(x + 16, by, x + cw_card - 16, by, fill=T["top_track"],
                           width=4, capstyle="round")
            fill_id = cv.create_line(x + 16, by, x + 16, by, fill=color,
                                     width=4, capstyle="round")
            self.metrics.append({
                "value": vid, "sub": sid, "bar": fill_id,
                "x1": x + 16, "x2": x + cw_card - 16, "y": by,
            })

        # 中部：内存走势 + 占用排行
        chart_x, chart_w = MAIN_X, 576
        round_rect(cv, chart_x, MID_Y, chart_x + chart_w, MID_Y + MID_H, 14,
                   fill=T["card"], outline=T["border"])
        cv.create_text(chart_x + 18, MID_Y + 16, text="内存走势", fill=T["txt"], anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        cv.create_text(chart_x + chart_w - 18, MID_Y + 19, text="最近 72 秒", fill=T["dim"],
                       anchor="ne", font=F_TINY)
        cv.create_text(chart_x + chart_w - 104, MID_Y + 19, text="● 已用内存 %", fill=T["accent"],
                       anchor="ne", font=F_TINY)

        top_x, top_w = 784, 276
        round_rect(cv, top_x, MID_Y, top_x + top_w, MID_Y + MID_H, 14,
                   fill=T["card"], outline=T["border"])
        cv.create_text(top_x + 18, MID_Y + 16, text="谁在占内存", fill=T["txt"], anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        cv.create_text(top_x + top_w - 18, MID_Y + 19, text="TOP 5", fill=T["dim"],
                       anchor="ne", font=F_TINY)

        # 底部：整理控制 + 定时清理
        ctrl_x, ctrl_w = MAIN_X, 576
        round_rect(cv, ctrl_x, BOT_Y, ctrl_x + ctrl_w, BOT_Y + BOT_H, 14,
                   fill=T["card"], outline=T["border"])
        cv.create_text(ctrl_x + 18, BOT_Y + 14, text="整理控制", fill=T["txt"], anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        cv.create_text(ctrl_x + ctrl_w - 18, BOT_Y + 17, text="Enter / 空格 快速一键整理",
                       fill=T["dim"], anchor="ne", font=F_TINY)

        self.btn_main = CanvasButton(cv, "clean_main", ctrl_x + 18, BOT_Y + 40, 150, 40,
                                     "一键整理", lambda: self.clean(MODE_STD),
                                     fill=T["accent"], hover=T["accent_hi"], fg="#FFFFFF",
                                     font=("Microsoft YaHei UI", 10, "bold"), radius=10,
                                     disabled_fill=T["card3"], disabled_fg=T["dim"])
        self.btn_light = CanvasButton(cv, "clean_light", ctrl_x + 180, BOT_Y + 40, 92, 40,
                                      "轻度", lambda: self.clean(MODE_LIGHT),
                                      fill=T["card2"], hover=T["btn_hover"], fg=T["sub"],
                                      hover_fg=T["txt"], radius=10,
                                      disabled_fill=T["card3"], disabled_fg=T["dim"])
        self.btn_deep = CanvasButton(cv, "clean_deep", ctrl_x + 282, BOT_Y + 40, 92, 40,
                                     "深度", lambda: self.clean(MODE_DEEP),
                                     fill=T["card2"], hover=T["btn_hover"], fg=T["sub"],
                                     hover_fg=T["txt"], radius=10,
                                     disabled_fill=T["card3"], disabled_fg=T["dim"])
        self._clean_btns = [self.btn_main, self.btn_light, self.btn_deep]
        cv.create_text(ctrl_x + 394, BOT_Y + 60, text="轻度只清缓存 · 深度连窗口进程一起压",
                       fill=T["dim"], anchor="w", font=F_TINY)

        self.result_id = cv.create_text(ctrl_x + 18, BOT_Y + 90, text=self._result_text,
                                        fill=T.get(self._result_kind, T["sub"]), anchor="nw",
                                        width=ctrl_w - 36, font=F_SM)

        self.log = tk.Text(cv, bg=T["log_bg"], fg=T["sub"], font=("Consolas", 9),
                           relief="flat", bd=0, highlightthickness=0,
                           padx=12, pady=8, wrap="none", height=5,
                           insertbackground=T["bg"])
        self.log.tag_configure("ok", foreground=T["free"])
        self.log.tag_configure("warn", foreground=T["standby"])
        self.log.tag_configure("err", foreground=T["used"])
        self.log.tag_configure("dim", foreground=T["dim"])
        cv.create_window(ctrl_x + 12, BOT_Y + 126, anchor="nw",
                         width=ctrl_w - 24, height=BOT_H - 138, window=self.log)

        sched_x, sched_w = 784, 276
        round_rect(cv, sched_x, BOT_Y, sched_x + sched_w, BOT_Y + BOT_H, 14,
                   fill=T["card"], outline=T["border"])
        cv.create_text(sched_x + 18, BOT_Y + 14, text="定时清理", fill=T["txt"], anchor="nw",
                       font=("Microsoft YaHei UI", 11, "bold"))
        self.sched_status_id = cv.create_text(sched_x + 18, BOT_Y + 44, text="○ 未启用",
                                              fill=T["dim"], anchor="nw",
                                              font=("Microsoft YaHei UI", 13, "bold"))
        self.sched_detail_id = cv.create_text(sched_x + 18, BOT_Y + 72, text="",
                                              fill=T["sub"], anchor="nw", width=240, font=F_SM)
        self.sched_next_id = cv.create_text(sched_x + 18, BOT_Y + 104, text="",
                                            fill=T["dim"], anchor="nw", width=240, font=F_TINY)
        self.sched_btn = CanvasButton(cv, "sched_open", sched_x + 18, BOT_Y + 134, 240, 40,
                                      "定时管理", self.open_timer_modal,
                                      fill=T["accent"], hover=T["accent_hi"], fg="#FFFFFF",
                                      font=("Microsoft YaHei UI", 10, "bold"), radius=10,
                                      disabled_fill=T["card3"], disabled_fg=T["dim"])
        cv.create_text(sched_x + 18, BOT_Y + 184,
                       text="设置保存在程序目录 设置.json",
                       fill=T["dim"], anchor="nw", width=246, font=F_TINY)
        self._update_schedule_ui()
        self._update_clock()
        self._update_live_text()

    def _draw_nav_item(self, x, y, w, h, label, icon_kind, cmd, active=False):
        T = self.T
        cv = self.cv
        tag = "nav_%s" % label
        base = T["nav_active"] if active else T["sidebar"]
        hover = T["nav_active"] if active else T["nav_hover"]
        fg = T["accent"] if active else T["sub"]
        ic = T["accent"] if active else T["dim"]
        rect = round_rect(cv, x, y, x + w, y + h, 10, fill=base, outline=base, tags=(tag,))
        if active:
            round_rect(cv, x, y + 9, x + 3, y + h - 9, 1.5, fill=T["accent"],
                       outline="", tags=(tag,))

        cx0, cy0 = x + 22, y + h / 2.0
        if icon_kind == "dash":
            for dx, dy in ((-6, -6), (2, -6), (-6, 2), (2, 2)):
                cv.create_rectangle(cx0 + dx, cy0 + dy, cx0 + dx + 4, cy0 + dy + 4,
                                    fill=ic, outline="", tags=(tag,))
        elif icon_kind == "timer":
            cv.create_oval(cx0 - 6, cy0 - 6, cx0 + 6, cy0 + 6, outline=ic, width=1.5, tags=(tag,))
            cv.create_line(cx0, cy0, cx0, cy0 - 3.5, fill=ic, width=1.5, tags=(tag,))
            cv.create_line(cx0, cy0, cx0 + 3, cy0 + 1.5, fill=ic, width=1.5, tags=(tag,))
        elif icon_kind == "sun":
            cv.create_oval(cx0 - 3, cy0 - 3, cx0 + 3, cy0 + 3, outline=ic, width=1.5, tags=(tag,))
            for dx, dy in ((0, -7), (0, 7), (-7, 0), (7, 0),
                           (-5, -5), (5, -5), (-5, 5), (5, 5)):
                cv.create_line(cx0 + dx * 0.72, cy0 + dy * 0.72, cx0 + dx, cy0 + dy,
                               fill=ic, width=1.3, tags=(tag,))
        else:  # moon
            cv.create_oval(cx0 - 6, cy0 - 6, cx0 + 6, cy0 + 6, fill=ic, outline="", tags=(tag,))
            cv.create_oval(cx0 - 2, cy0 - 7, cx0 + 8, cy0 + 4, fill=base, outline="", tags=(tag,))

        txt = cv.create_text(x + 40, y + h / 2.0, text=label, fill=fg, anchor="w",
                             font=F_UI, tags=(tag,))
        if cmd:
            cv.tag_bind(tag, "<Button-1>", lambda e: cmd())
            cv.tag_bind(tag, "<Enter>",
                        lambda e: (cv.configure(cursor="hand2"),
                                   cv.itemconfig(rect, fill=hover, outline=hover),
                                   cv.itemconfig(txt, fill=T["txt"])))
            cv.tag_bind(tag, "<Leave>",
                        lambda e: (cv.configure(cursor=""),
                                   cv.itemconfig(rect, fill=base, outline=base),
                                   cv.itemconfig(txt, fill=fg)))

    # ---------- 顶部动态文字 ----------
    def _update_live_text(self):
        try:
            self.cv.itemconfig(self.live_id, text="实时监测中" + "." * self._live_dots)
        except Exception:
            pass

    def _animate_live(self):
        if self._closing:
            return
        self._live_dots = self._live_dots % 3 + 1
        self._update_live_text()
        try:
            self.root.after(1000, self._animate_live)
        except Exception:
            pass

    # ---------- 首页数据刷新 ----------
    def refresh_loop(self):
        if self._closing:
            return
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
        T = self.T
        s = self.stats
        total = max(1, s.total)
        used_pct = 100.0 * s.used / total
        self.history.append((time.time(), used_pct))

        stb = s.standby
        fz = s.free_zero
        vals = [
            (gb(s.used), "占总量 %.0f%%" % used_pct, s.used / float(total)),
            (gb(stb), ("占总内存 %.0f%%" % (100.0 * stb / total)) if stb is not None else "计数器不可用",
             (stb / float(total)) if stb is not None else 0.0),
            (gb(fz), ("占总内存 %.0f%%" % (100.0 * fz / total)) if fz is not None else "计数器不可用",
             (fz / float(total)) if fz is not None else 0.0),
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
        T = self.T
        cv = self.cv
        cv.delete("chart")
        px, py, pw, ph = MAIN_X, MID_Y, 576, MID_H
        x0, x1 = px + 38, px + pw - 18
        y0, y1 = py + 44, py + ph - 28

        for frac, label in ((0.0, "100%"), (0.25, "75%"), (0.5, "50%"), (0.75, "25%"), (1.0, "0%")):
            yy = y0 + (y1 - y0) * frac
            cv.create_line(x0, yy, x1, yy, fill=T["grid"], tags=("chart",))
            cv.create_text(px + 18, yy, text=label, fill=T["dim"], anchor="w",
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
                cv.create_polygon(poly, fill=T["chart_fill"], outline="", tags=("chart",))
                cv.create_line(coords, fill=T["accent"], width=2, tags=("chart",))
            lx, ly = coords[-2], coords[-1]
            cv.create_oval(lx - 3.5, ly - 3.5, lx + 3.5, ly + 3.5, fill="#FFFFFF",
                           outline=T["accent"], width=2, tags=("chart",))
            pct_now = pts[-1][1]
            bx2 = x1
            bx1 = bx2 - 54
            by_c = max(y0 + 12, min(y1 - 12, ly))
            round_rect(cv, bx1, by_c - 10, bx2, by_c + 10, 6, fill=T["accent"],
                       outline=T["accent"], tags=("chart",))
            cv.create_text((bx1 + bx2) / 2.0, by_c, text="%.0f%%" % pct_now,
                           fill="#FFFFFF", font=("Consolas", 8, "bold"), tags=("chart",))
        cv.create_text(x0, y1 + 14, text="72 秒前", fill=T["dim"], anchor="w",
                       font=("Consolas", 7), tags=("chart",))
        cv.create_text((x0 + x1) / 2.0, y1 + 14, text="内存占用率实时曲线", fill=T["dim"],
                       anchor="n", font=("Microsoft YaHei UI", 7), tags=("chart",))
        cv.create_text(x1, y1 + 14, text="现在", fill=T["accent"], anchor="e",
                       font=("Microsoft YaHei UI", 7), tags=("chart",))

    def _paint_top(self):
        try:
            items = top_processes(5)
        except Exception:
            return
        self.top_items = items
        T = self.T
        cv = self.cv
        cv.delete("top")
        px, py, pw, ph = 784, MID_Y, 276, MID_H
        top_val = items[0][1] if items else 1
        colors = [T["used"], T["standby"], T["accent"], T["rank_tail_1"], T["rank_tail_2"]]
        row_y = py + 46
        for i in range(5):
            ry = row_y + i * 36
            if i < len(items):
                name, val = items[i]
                short = name if len(name) <= 15 else name[:14] + "…"
                cv.create_text(px + 18, ry + 10, text=str(i + 1), fill=T["dim"], anchor="w",
                               font=("Consolas", 8), tags=("top",))
                cv.create_text(px + 34, ry + 10, text=short, fill=T["txt"], anchor="w",
                               font=F_SM, tags=("top",))
                cv.create_text(px + pw - 18, ry + 10, text=gb(val), fill=T["sub"], anchor="e",
                               font=("Consolas", 8), tags=("top",))
                cv.create_line(px + 34, ry + 26, px + pw - 18, ry + 26,
                               fill=T["top_track"], width=3, capstyle="round", tags=("top",))
                ratio = max(0.03, min(1.0, val / float(top_val)))
                bx = px + 34 + max(4.0, (pw - 52) * ratio)
                cv.create_line(px + 34, ry + 26, bx, ry + 26, fill=colors[i],
                               width=3, capstyle="round", tags=("top",))
            else:
                cv.create_text(px + 18, ry + 10, text="—", fill=T["dim"], anchor="w",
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

    def _set_result(self, text, kind="sub"):
        self._result_text = text
        self._result_kind = kind
        try:
            self.cv.itemconfig(self.result_id, text=text, fill=self.T.get(kind, self.T["sub"]))
        except Exception:
            pass

    def relaunch_admin(self, mode=None):
        """提权重启。mode 为 None 时仅获取管理员权限（左下角提权按钮），不自动执行清理；
        传入具体 mode 时（用户主动点了某档清理）重启后自动继续该模式整理。"""
        if self._elevating:
            return
        if mode is not None and mode not in MODE_CN:
            mode = MODE_STD
        self._elevating = True
        try:
            for k in ("_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL",
                      "_PYI_ARCHIVE_FILE", "_MEIPASS2"):
                os.environ.pop(k, None)
            extra = ("--autostart=%s" % mode) if mode else "--elevate"
            if getattr(sys, "frozen", False):
                target, params = sys.executable, extra
            else:
                target = sys.executable
                params = '"%s" %s' % (os.path.abspath(sys.argv[0]), extra)

            sh = ctypes.WinDLL("shell32", use_last_error=True)
            sh.ShellExecuteW.restype = ctypes.c_void_p
            sh.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR,
                                         wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
            ret = sh.ShellExecuteW(None, "runas", target, params, BASE, 1)
            code = int(ret) if ret else 0
            if code <= 32:
                raise OSError(self._shell_reason(code))
            self._set_result("正在以管理员身份重新启动…", "sub")
            self.root.after(1500, self._on_close)
        except Exception as e:
            self._elevating = False
            self._set_result("提权失败：%s。窗口已保留，可用普通权限继续。" % e, "used")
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
            self._set_result("清待命列表需要管理员权限，正在请求提权，授权后自动继续本次整理（左下角提权按钮仅提权不清理）。", "standby")
            self.relaunch_admin(mode)
            return

        self.busy = True
        for b in self._clean_btns:
            b.set_enabled(False)
        self.btn_main.set_text("整理中…")
        self._set_result("正在整理……", "standby")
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
        self._set_result("出错了：%s" % e, "used")
        self._log("异常：%s" % e, "err")

    def done(self, r):
        self.busy = False
        for b in self._clean_btns:
            b.set_enabled(True)
        self.btn_main.set_text("一键整理")

        b, a = r.before, r.after
        used_drop = max(0, b.used - a.used)
        pdh_ok = bool(getattr(r, "pdh_ok", False)) and b.free_zero is not None and a.free_zero is not None

        if not pdh_ok:
            # PDH 计数器失效时改用 GlobalMemoryStatusEx 的可用物理内存(avail)统计真实增减
            gain = a.avail - b.avail
            if gain > 0:
                self._set_result("可用内存增加 %s —— 可用物理内存 %s → %s，耗时 %.1f 秒（计数器不可用，按可用内存统计）" % (
                    gb(gain), gb(b.avail), gb(a.avail), r.elapsed), "free" if r.purged else "sub")
            elif gain < 0:
                self._set_result("可用内存减少 %s —— 可用物理内存 %s → %s，耗时 %.1f 秒（计数器不可用，按可用内存统计）" % (
                    gb(-gain), gb(b.avail), gb(a.avail), r.elapsed), "used")
            else:
                self._set_result("可用内存 %s → %s（计数器不可用，本次按可用物理内存统计）" % (
                    gb(b.avail), gb(a.avail)), "sub")
            self._log("已用      %s → %s（-%s）" % (gb(b.used), gb(a.used), gb(used_drop)), "dim")
            self._log("可用内存  %s → %s（%s）" % (gb(b.avail), gb(a.avail), _signed_gb(gain)), "ok" if gain >= 0 else "warn")
            self._log("PDH 计数器不可用：系统缓存 / 纯空闲本次不计假数字", "warn")
        else:
            gain = a.free_zero - b.free_zero
            stb_drop = max(0, (b.standby or 0) - (a.standby or 0))
            if not r.purged:
                self._set_result("没能真正腾出物理内存：页面只是从「已用」搬到了「缓存」。以管理员身份运行才能清待命列表。", "standby")
            elif gain > 0:
                self._set_result("让出 %s —— 纯空闲 %s → %s，耗时 %.1f 秒" % (
                    gb(gain), gb(b.free_zero), gb(a.free_zero), r.elapsed), "free")
            elif gain < 0:
                self._set_result("纯空闲减少 %s —— 纯空闲 %s → %s，耗时 %.1f 秒（整理后其他程序占用了物理内存）" % (
                    gb(-gain), gb(b.free_zero), gb(a.free_zero), r.elapsed), "used")
            else:
                self._set_result("纯空闲没有变化 —— 本来就不缺可用内存，这次清了也白清", "sub")
            self._log("已用      %s → %s（-%s）" % (gb(b.used), gb(a.used), gb(used_drop)), "dim")
            self._log("系统缓存  %s → %s（-%s）" % (gb(b.standby or 0), gb(a.standby or 0), gb(stb_drop)), "dim")
            self._log("纯空闲    %s → %s（%s）" % (gb(b.free_zero), gb(a.free_zero), _signed_gb(gain)), "ok" if gain >= 0 else "warn")

        self.stats.refresh()
        self.paint()
        self._last_top = 0
        self.write_log(r, gain, pdh_ok)

    def write_log(self, r, gain, pdh_ok=True):
        try:
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if pdh_ok:
                free_seg = "空闲 %s -> %s (%s)" % (
                    gb(r.before.free_zero), gb(r.after.free_zero), _signed_gb(gain))
            else:
                free_seg = "空闲 N/A (PDH失效) | 可用 %s -> %s (%s)" % (
                    gb(r.before.avail), gb(r.after.avail), _signed_gb(gain))
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write("%s | %-4s | %s | 压缩 %d 个进程 %.0fMB | %.2fs\n"
                        % (ts, MODE_CN[r.mode], free_seg,
                           r.trim_count, r.trimmed / 1048576.0, r.elapsed))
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
