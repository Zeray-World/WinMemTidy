# -*- coding: utf-8 -*-
"""定时管理弹窗、求 Star 弹窗与定时调度线程（以 Mixin 形式供 App 继承）。"""

import ctypes
import ctypes.wintypes as wt
import datetime
import os
import time
import tkinter as tk
import webbrowser

from mt_config import (
    GITHUB_URL,
    ICON_ICO,
    ICON_PNG,
    LEVEL_SHORT,
    MAX_HISTORY,
    MODE_STD,
    MODE_CN,
    next_run_text,
    parse_hhmm,
    parse_interval,
    save_local_state,
    save_settings,
)
from mt_memory import is_admin
from mt_theme import (
    F_BOLD,
    F_SM,
    F_TINY,
    F_UI,
    get_star_colors,
)
from mt_widgets import CanvasButton, round_rect


class DialogsMixin(object):
    # ---------- 定时设置辅助 ----------
    def _next_run_text(self, s):
        return next_run_text(s)

    @staticmethod
    def _interval_label(minutes):
        minutes = int(minutes)
        if minutes >= 60 and minutes % 60 == 0:
            return "每 %d 小时" % (minutes // 60)
        return "每 %d 分钟" % minutes

    def _update_schedule_ui(self):
        s = self.settings
        try:
            if s.get("configured") and s.get("schedule_enabled"):
                self.cv.itemconfig(self.sched_status_id, text="● 已启用", fill=self.T["free"])
                lvl = LEVEL_SHORT.get(s.get("level", MODE_STD), "一键整理")
                if s.get("schedule_mode") == "fixed":
                    detail = "每天 %s · %s档" % (s.get("fixed_time", "03:00"), lvl)
                else:
                    detail = "%s · %s档" % (self._interval_label(s.get("interval_minutes", 60)), lvl)
                self.cv.itemconfig(self.sched_detail_id, text=detail, fill=self.T["sub"])
                self.cv.itemconfig(self.sched_next_id,
                                   text="下次清理：%s" % self._next_run_text(s), fill=self.T["sub"])
            else:
                self.cv.itemconfig(self.sched_status_id, text="○ 未启用", fill=self.T["dim"])
                self.cv.itemconfig(self.sched_detail_id, text="点击下方按钮设置清理时机与档位",
                                   fill=self.T["dim"])
                self.cv.itemconfig(self.sched_next_id, text="", fill=self.T["dim"])
        except Exception:
            pass

    # ---------- 调度线程 ----------
    def _scheduler_loop(self):
        warned_no_admin = False
        while not self._stop_event.wait(1.0):
            try:
                action = None
                with self._lock:
                    s = self.settings
                    if not (s.get("configured") and s.get("schedule_enabled")):
                        continue
                    # 非管理员时定时清理无法执行：不写执行时间、不重复刷屏，只提示一次
                    if not is_admin():
                        if not warned_no_admin:
                            warned_no_admin = True
                            self.root.after(0, lambda: self._log("定时整理需要管理员权限，暂未执行（提权后会自动补跑）", "warn"))
                        continue
                    warned_no_admin = False
                    # busy / 弹窗打开 / 已投递待执行 时先不触发，也绝不记录执行时间；
                    # 等解除遮挡后下一秒重新判定到点，补跑当天任务。
                    if self.busy or self.modal_open or getattr(self, "_sched_pending", False):
                        continue
                    now = datetime.datetime.now()
                    if s.get("schedule_mode") == "fixed":
                        hh, mm = parse_hhmm(s.get("fixed_time", "03:00"), default=(3, 0))
                        today = now.strftime("%Y-%m-%d")
                        due_ts = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
                        # 到点（含过点尚未执行）且今天还没执行过即可触发
                        if now >= due_ts and s.get("last_run_date") != today:
                            action = s.get("level", MODE_STD)
                    else:
                        interval = parse_interval(s.get("interval_minutes", 60), default=60)
                        try:
                            base = float(s.get("last_run_ts", 0) or 0)
                        except (TypeError, ValueError):
                            base = 0.0
                        if base <= 0:
                            s["last_run_ts"] = time.time()
                            save_settings(dict(s))
                        elif time.time() - base >= interval * 60:
                            action = s.get("level", MODE_STD)
                if action:
                    self._sched_pending = True
                    self.root.after(0, lambda lv=action: self._scheduled_clean(lv))
            except Exception:
                pass

    def _scheduled_clean(self, level):
        self._sched_pending = False
        if self.busy or self.modal_open:
            return
        if not is_admin():
            self._log("定时整理需要管理员权限，已跳过本次", "warn")
            return
        mode = level if level in MODE_CN else MODE_STD
        # 确认真正开始执行了，才记录本次执行时间与日期并持久化
        with self._lock:
            s = dict(self.settings)
            now = datetime.datetime.now()
            s["last_run_ts"] = time.time()
            s["last_run_date"] = now.strftime("%Y-%m-%d")
            s["last_run_text"] = now.strftime("%Y-%m-%d %H:%M:%S")
            if not save_settings(dict(s)):
                self.settings = s
            else:
                # 保存失败也在内存里标记，避免同一秒内反复尝试写盘
                self.settings = s
        self._log("定时任务触发 · %s档" % LEVEL_SHORT.get(mode, "一键整理"), "ok")
        self.clean(mode, scheduled=True)

    # ---------- 弹窗底层 ----------
    def _sync_overlay(self):
        """主窗口移动 / 缩放时，让弹窗覆盖层紧贴主窗口客户区。"""
        top = self._overlay_top
        if top is None:
            return
        try:
            if not top.winfo_exists():
                return
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            w, h = self.root.winfo_width(), self.root.winfo_height()
            top.geometry("%dx%d+%d+%d" % (w, h, x, y))
        except Exception:
            pass

    def _make_overlay(self):
        self.root.update_idletasks()
        x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        top = tk.Toplevel(self.root)
        top.withdraw()
        try:
            top.transient(self.root)
        except Exception:
            pass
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
            img = ImageEnhance.Brightness(img).enhance(float(self.T.get("overlay_brightness", 0.55)))
            photo = ImageTk.PhotoImage(img)
            cv.create_image(0, 0, image=photo, anchor="nw")
            cv.image = photo
        except Exception:
            cv.configure(bg="#080A0F")
            cv.create_rectangle(0, 0, w, h, fill="#080A0F", outline="")

        top.deiconify()
        top.lift()
        # 显式把弹窗设为「主窗口的附属窗口」（GWLP_HWNDPARENT）：
        # 这样点击主窗口标题栏 / 激活主窗口后，弹窗仍然盖在主窗口上方，
        # 不会被主窗口反压到下面，弹窗里的关闭按钮也始终可点。
        try:
            u = ctypes.windll.user32
            u.GetParent.argtypes = [wt.HWND]
            u.GetParent.restype = wt.HWND
            root_hwnd = u.GetParent(self.root.winfo_id())
            top_hwnd = u.GetParent(top.winfo_id())
            if root_hwnd and top_hwnd:
                set_owner = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
                set_owner.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
                set_owner.restype = ctypes.c_void_p
                set_owner(top_hwnd, -8, root_hwnd)
        except Exception:
            pass
        try:
            top.focus_force()
            # 注意：不要用 grab_set 独占输入，否则主窗口标题栏的关闭按钮会被吞掉/卡住；
            # 弹窗覆盖整个客户区已能挡住主界面点击，主窗口原生关闭按钮仍应随时可用。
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
        T = self.T
        s = self.settings
        hh0, mm0 = parse_hhmm(s.get("fixed_time", "03:00"), default=(3, 0))
        st = {
            "enabled": True if not s.get("configured") else bool(s.get("schedule_enabled")),
            "mode": s.get("schedule_mode", "fixed") if s.get("schedule_mode") in ("fixed", "interval") else "fixed",
            "hh": max(0, min(23, hh0)),
            # 保留实际分钟（如 03:01），不在打开弹窗时悄悄改成 03:00
            "mm": max(0, min(59, mm0)),
            "interval": parse_interval(s.get("interval_minutes", 60), default=60),
            "unit": "min",
            "level": s.get("level", MODE_STD) if s.get("level") in LEVEL_SHORT else MODE_STD,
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
            round_rect(cv, cx + 4, cy + 6, cx + cw + 4, cy + ch + 6, 18,
                       fill=T["modal_shadow"], outline="", tags=("card",))
            round_rect(cv, cx, cy, cx + cw, cy + ch, 18,
                       fill=T["modal"], outline=T["modal_border"], width=1, tags=("card",))

            cv.create_text(cx + 30, cy + 24, text="定时管理", fill=T["txt"], anchor="nw",
                           font=("Microsoft YaHei UI", 16, "bold"), tags=("card",))
            cv.create_text(cx + 30, cy + 54, text="设置自动清理的时机与档位，点击「应用」后生效并持久化保存",
                           fill=T["dim"], anchor="nw", font=F_TINY, tags=("card",))
            # 关闭按钮
            cbtn = CanvasButton(cv, new_tag(), cx + cw - 46, cy + 20, 28, 28, "×",
                                self._close_overlay, fill=T["modal"], hover=T["modal_close_hover"],
                                fg=T["sub"], hover_fg=T["txt"], font=("Microsoft YaHei UI", 13),
                                radius=8)
            cv.addtag_withtag("card", cbtn.rect)
            cv.addtag_withtag("card", cbtn.label)

            cv.create_line(cx + 30, cy + 80, cx + cw - 30, cy + 80, fill=T["border"], tags=("card",))

            # 启用开关
            cv.create_text(cx + 30, cy + 96, text="启用定时清理", fill=T["txt"], anchor="nw",
                           font=F_BOLD, tags=("card",))
            cv.create_text(cx + 30, cy + 118, text="关闭后应用，将停止自动清理", fill=T["dim"],
                           anchor="nw", font=F_TINY, tags=("card",))
            sw_x2, sw_y1 = cx + cw - 30, cy + 98
            sw_x1 = sw_x2 - 46
            sw_tag = new_tag()
            sw_fill = T["accent"] if st["enabled"] else T["dot_off"]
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
            cv.create_text(cx + 30, cy + 146, text="清理时机", fill=T["dim"], anchor="nw",
                           font=F_SM, tags=("card",))
            modes = [("fixed", "固定时间", "每天到点自动执行"),
                     ("interval", "间隔循环", "每隔一段时间执行一次")]
            for i, (key, label, desc) in enumerate(modes):
                tx = cx + 30 + i * 290
                ty, tw, th = cy + 166, 270, 48
                selected = st["mode"] == key
                tag = new_tag()
                fill = T["accent_dim"] if selected else T["card2"]
                outline = T["accent"] if selected else T["border"]
                crect = round_rect(cv, tx, ty, tx + tw, ty + th, 11, fill=fill,
                                   outline=outline, width=1.5 if selected else 1,
                                   tags=("card", tag))
                cv.create_text(tx + 16, ty + 12, text=label, fill=T["txt"] if selected else T["sub"],
                               anchor="nw", font=F_BOLD, tags=("card", tag))
                cv.create_text(tx + 16, ty + 30, text=desc, fill=T["dim"], anchor="nw",
                               font=F_TINY, tags=("card", tag))
                cv.create_oval(tx + tw - 26, ty + 19, tx + tw - 14, ty + 31,
                               fill=T["accent"] if selected else T["card"],
                               outline=T["accent"] if selected else T["dim"], width=1,
                               tags=("card", tag))

                def pick_mode(k=key):
                    st["mode"] = k
                    st["err"] = ""
                    draw()
                click_region(tag, pick_mode)
                cv.tag_bind(tag, "<Enter>",
                            lambda e, r=crect, sel=selected: (
                                cv.configure(cursor="hand2"),
                                cv.itemconfig(r, outline=T["accent"] if sel else T["outline_hover"])))
                cv.tag_bind(tag, "<Leave>",
                            lambda e, r=crect, out=outline: (
                                cv.configure(cursor=""),
                                cv.itemconfig(r, outline=out)))

            # 时机参数区
            if st["mode"] == "fixed":
                cv.create_text(cx + cw / 2.0, cy + 228, text="每天在此时自动清理（24 小时制）",
                               fill=T["sub"], anchor="n", font=F_SM, tags=("card",))
                sy = cy + 252
                total = 34 + 8 + 50 + 8 + 34 + 16 + 34 + 8 + 50 + 8 + 34
                sx = cx + (cw - total) / 2.0

                def time_step(kind, delta):
                    if kind == "h":
                        st["hh"] = (st["hh"] + delta) % 24
                    else:
                        st["mm"] = (st["mm"] + delta * 5) % 60
                    st["err"] = ""
                    draw()

                def step_btn(x, txt, cmd):
                    b = CanvasButton(cv, new_tag(), x, sy, 34, 40, txt, cmd,
                                     fill=T["card2"], hover=T["tile_hover"],
                                     fg=T["sub"], hover_fg=T["txt"],
                                     font=("Microsoft YaHei UI", 15), radius=9,
                                     disabled_fill=T["card3"], disabled_fg=T["dim"])
                    cv.addtag_withtag("card", b.rect)
                    cv.addtag_withtag("card", b.label)

                step_btn(sx, "−", lambda: time_step("h", -1))
                round_rect(cv, sx + 42, sy, sx + 92, sy + 40, 9, fill=T["modal_input"],
                           outline=T["border"], tags=("card",))
                cv.create_text(sx + 67, sy + 20, text="%02d" % st["hh"], fill=T["txt"],
                               font=("Consolas", 22, "bold"), tags=("card",))
                cv.create_text(sx + 142, sy + 20, text=":", fill=T["sub"],
                               font=("Consolas", 20, "bold"), tags=("card",))
                step_btn(sx + 100, "+", lambda: time_step("h", 1))
                sx2 = sx + 150
                step_btn(sx2, "−", lambda: time_step("m", -1))
                round_rect(cv, sx2 + 42, sy, sx2 + 92, sy + 40, 9, fill=T["modal_input"],
                           outline=T["border"], tags=("card",))
                cv.create_text(sx2 + 67, sy + 20, text="%02d" % st["mm"], fill=T["txt"],
                               font=("Consolas", 22, "bold"), tags=("card",))
                step_btn(sx2 + 100, "+", lambda: time_step("m", 1))
                cv.create_text(cx + cw / 2.0, cy + 302, text="分钟按 5 分钟步进 · 设为当前时间之后即可",
                               fill=T["dim"], anchor="n", font=F_TINY, tags=("card",))
            else:
                cv.create_text(cx + cw / 2.0, cy + 228, text="每隔多久自动清理一次",
                               fill=T["sub"], anchor="n", font=F_SM, tags=("card",))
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
                for bx, txt, cmd in ((sx, "−", lambda: interval_step(-1)),
                                     (sx + 136, "+", lambda: interval_step(1))):
                    b = CanvasButton(cv, new_tag(), bx, sy, 34, 40, txt, cmd,
                                     fill=T["card2"], hover=T["tile_hover"],
                                     fg=T["sub"], hover_fg=T["txt"],
                                     font=("Microsoft YaHei UI", 15), radius=9,
                                     disabled_fill=T["card3"], disabled_fg=T["dim"])
                    cv.addtag_withtag("card", b.rect)
                    cv.addtag_withtag("card", b.label)
                round_rect(cv, sx + 42, sy, sx + 128, sy + 40, 9, fill=T["modal_input"],
                           outline=T["border"], tags=("card",))
                cv.create_text(sx + 85, sy + 20, text=str(st["interval"]), fill=T["txt"],
                               font=("Consolas", 20, "bold"), tags=("card",))
                ux = sx + 192
                for i, (unit, label) in enumerate((("min", "分钟"), ("hour", "小时"))):
                    bx = ux + i * 58
                    sel = st["unit"] == unit
                    tag = new_tag()
                    round_rect(cv, bx, sy, bx + 54, sy + 40, 9,
                               fill=T["accent_dim"] if sel else T["card2"],
                               outline=T["accent"] if sel else T["border"],
                               width=1.5 if sel else 1, tags=("card", tag))
                    cv.create_text(bx + 27, sy + 20, text=label,
                                   fill=T["txt"] if sel else T["sub"], font=F_SM, tags=("card", tag))
                    click_region(tag, lambda u=unit: set_unit(u))
                    cv.tag_bind(tag, "<Enter>", lambda e: cv.configure(cursor="hand2"))
                    cv.tag_bind(tag, "<Leave>", lambda e: cv.configure(cursor=""))
                unit_text = "小时" if st["unit"] == "hour" else "分钟"
                cv.create_text(cx + cw / 2.0, cy + 302,
                               text="从点击「应用」开始计时，每隔 %d %s自动清理" % (st["interval"], unit_text),
                               fill=T["dim"], anchor="n", font=F_TINY, tags=("card",))

            # 清理档位
            cv.create_text(cx + 30, cy + 322, text="清理档位", fill=T["dim"], anchor="nw",
                           font=F_SM, tags=("card",))
            levels = [(MODE_STD, "一键整理", "标准 · 清待命 + 整理后台", T["accent"]),
                      ("light", "轻度", "只清系统缓存", T["free"]),
                      ("deep", "深度", "连窗口进程一起压", T["standby"])]
            lw, lh = 182, 78
            for i, (key, label, desc, col) in enumerate(levels):
                tx = cx + 30 + i * (lw + 7)
                ty = cy + 342
                sel = st["level"] == key
                tag = new_tag()
                crect = round_rect(cv, tx, ty, tx + lw, ty + lh, 12,
                                   fill=T["accent_dim"] if sel else T["card2"],
                                   outline=T["accent"] if sel else T["border"],
                                   width=1.5 if sel else 1, tags=("card", tag))
                cv.create_oval(tx + 14, ty + 16, tx + 22, ty + 24, fill=col, outline="",
                               tags=("card", tag))
                cv.create_text(tx + 30, ty + 12, text=label, fill=T["txt"] if sel else T["sub"],
                               anchor="nw", font=F_BOLD, tags=("card", tag))
                cv.create_text(tx + 14, ty + 40, text=desc, fill=T["dim"], anchor="nw",
                               font=F_TINY, tags=("card", tag))
                if sel:
                    cv.create_text(tx + lw - 14, ty + 14, text="✓", fill=T["accent"], anchor="ne",
                                   font=("Microsoft YaHei UI", 10, "bold"), tags=("card", tag))

                def pick_level(k=key):
                    st["level"] = k
                    st["err"] = ""
                    draw()
                click_region(tag, pick_level)
                cv.tag_bind(tag, "<Enter>",
                            lambda e, r=crect, selected=sel: (
                                cv.configure(cursor="hand2"),
                                cv.itemconfig(r, outline=T["accent"] if selected else T["outline_hover"])))
                cv.tag_bind(tag, "<Leave>",
                            lambda e, r=crect, selected=sel: (
                                cv.configure(cursor=""),
                                cv.itemconfig(r, outline=T["accent"] if selected else T["border"])))

            cv.create_line(cx + 30, cy + 438, cx + cw - 30, cy + 438, fill=T["border"], tags=("card",))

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
                preview["last_run_ts"] = time.time()
                if st["mode"] == "fixed":
                    now = datetime.datetime.now()
                    if (st["hh"], st["mm"]) <= (now.hour, now.minute):
                        preview["last_run_date"] = now.strftime("%Y-%m-%d")
                nxt = self._next_run_text(preview)
                lvl = LEVEL_SHORT[st["level"]]
                if st["mode"] == "fixed":
                    summary = "已启用 · 每天 %02d:%02d 自动清理 · %s档　|　下次：%s" % (
                        st["hh"], st["mm"], lvl, nxt)
                else:
                    summary = "已启用 · %s 自动清理 · %s档　|　下次：%s" % (
                        self._interval_label(preview["interval_minutes"]), lvl, nxt)
                s_fg = T["sub"]
            else:
                summary = "未启用 · 应用后将停止自动清理"
                s_fg = T["dim"]
            cv.create_text(cx + 30, cy + 452, text=summary, fill=s_fg, anchor="nw",
                           width=cw - 60, font=F_SM, tags=("card",))
            if st["err"]:
                cv.create_text(cx + 30, cy + 478, text=st["err"], fill=T["used"], anchor="nw",
                               width=cw - 60, font=F_TINY, tags=("card",))

            # 底部按钮
            by = cy + ch - 64
            b_cancel = CanvasButton(cv, new_tag(), cx + cw - 30 - 160 - 12 - 110, by, 110, 42,
                                    "取消", self._close_overlay, fill=T["card2"],
                                    hover=T["tile_hover"], fg=T["sub"], hover_fg=T["txt"],
                                    font=F_UI, radius=10, disabled_fill=T["card3"],
                                    disabled_fg=T["dim"])
            b_apply = CanvasButton(cv, new_tag(), cx + cw - 30 - 160, by, 160, 42,
                                   "应用", apply_settings, fill=T["accent"], hover=T["accent_hi"],
                                   fg="#FFFFFF", font=("Microsoft YaHei UI", 10, "bold"),
                                   radius=10, disabled_fill=T["card3"], disabled_fg=T["dim"])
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
                new_settings = dict(self.settings)
                new_settings["configured"] = True
                new_settings["schedule_enabled"] = bool(st["enabled"])
                new_settings["schedule_mode"] = st["mode"]
                new_settings["fixed_time"] = fixed_time
                new_settings["interval_minutes"] = interval
                new_settings["level"] = st["level"]
                if st["enabled"]:
                    new_settings["last_run_ts"] = time.time()
                    if st["mode"] == "fixed" and (st["hh"], st["mm"]) <= (now.hour, now.minute):
                        new_settings["last_run_date"] = now.strftime("%Y-%m-%d")
                    elif st["mode"] == "fixed":
                        new_settings["last_run_date"] = ""
                err = save_settings(dict(new_settings))
                if not err:
                    self.settings = new_settings
            if err:
                st["err"] = "保存失败：%s。请检查程序目录是否可写（可点左下角提权后再试）。" % err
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
    def _load_star_avatar(self):
        try:
            if os.path.exists(ICON_PNG):
                return tk.PhotoImage(file=ICON_PNG)
        except Exception:
            pass
        try:
            if os.path.exists(ICON_ICO):
                from PIL import Image, ImageTk
                im = Image.open(ICON_ICO).convert("RGBA").resize((144, 144), Image.LANCZOS)
                return ImageTk.PhotoImage(im)
        except Exception:
            pass
        return None

    def _show_star_popup(self, count):
        if self.modal_open:
            return
        with self._lock:
            self.local_state["star_last_prompt"] = count
            save_local_state(self.local_state)

        top, cv, ox, oy, ow, oh = self._make_overlay()
        cw, ch = 720, 272
        cx = int((ow - cw) / 2)
        cy = int((oh - ch) / 2)
        S = get_star_colors(self.theme_name)
        self._star_avatar = self._load_star_avatar()

        def close_only():
            self._close_overlay()

        def mark_done(go=False):
            with self._lock:
                self.local_state["star_done"] = True
                save_local_state(self.local_state)
            if go:
                try:
                    webbrowser.open(GITHUB_URL, new=2)
                except Exception:
                    pass
            self._close_overlay()

        # 玻璃感深色横向卡片
        round_rect(cv, cx + 6, cy + 8, cx + cw + 6, cy + ch + 8, 24,
                   fill=S["shadow"], outline="")
        round_rect(cv, cx, cy, cx + cw, cy + ch, 24,
                   fill=S["card"], outline=S["card_border"], width=1)
        cv.create_line(cx + 24, cy + 1, cx + cw - 24, cy + 1,
                       fill=S["card_highlight"], width=1)

        # 左列：Ciallo～ 标签 + 头像图标（1.png，来自根目录 1.ico）
        lx = cx + 38
        cv.create_text(lx, cy + 24, text="Ciallo～(∠・ω< )⌒☆", fill=S["cill"],
                       anchor="nw", font=("Microsoft YaHei UI", 9, "bold"))
        ax, ay, asz = cx + 38, cy + 52, 144
        if self._star_avatar is not None:
            cv.create_image(ax, ay, image=self._star_avatar, anchor="nw")
        else:
            round_rect(cv, ax, ay, ax + asz, ay + asz, 24,
                       fill=S["btn"], outline=S["card_border"])
            cv.create_text(ax + asz / 2.0, ay + asz / 2.0, text="Ciallo～",
                           fill=S["btn_fg"], font=("Microsoft YaHei UI", 11, "bold"))

        # 右列：提示文案 + 项目链接 + 三个按钮
        rx = cx + 208
        rw = cw - 208 - 36
        cv.create_text(rx, cy + 46,
                       text="使用 %d 次啦，要不要点个 star？求求！" % count,
                       fill=S["white"], anchor="nw",
                       font=("Microsoft YaHei UI", 14, "bold"), width=rw)
        ly = cy + 88
        cv.create_text(rx, ly, text="项目链接：", fill=S["muted"], anchor="nw", font=F_SM)
        link_id = cv.create_text(rx + 68, ly, text=GITHUB_URL, fill=S["link"], anchor="nw",
                                 font=("Microsoft YaHei UI", 9, "bold"), tags=("star_link",))
        cv.tag_bind("star_link", "<Button-1>", lambda e: mark_done(go=True))
        cv.tag_bind("star_link", "<Enter>",
                    lambda e: (cv.configure(cursor="hand2"),
                               cv.itemconfig(link_id, fill=S["link_hover"])))
        cv.tag_bind("star_link", "<Leave>",
                    lambda e: (cv.configure(cursor=""),
                               cv.itemconfig(link_id, fill=S["link"])))

        bw, bh, gap = 150, 44, 13
        by = cy + 188
        CanvasButton(cv, "star_later", rx, by, bw, bh, "下次再说", close_only,
                     fill=S["btn"], hover=S["btn_hover"], fg=S["btn_fg"],
                     font=("Microsoft YaHei UI", 10, "bold"), radius=12)
        CanvasButton(cv, "star_done", rx + bw + gap, by, bw, bh, "点过啦",
                     lambda: mark_done(go=False), fill=S["btn"], hover=S["btn_hover"],
                     fg=S["btn_fg"], font=("Microsoft YaHei UI", 10, "bold"), radius=12)
        CanvasButton(cv, "star_go", rx + (bw + gap) * 2, by, bw, bh, "现在就去点",
                     lambda: mark_done(go=True), fill=S["go"], hover=S["go_hover"],
                     fg=S["go_fg"], font=("Microsoft YaHei UI", 10, "bold"), radius=12)
