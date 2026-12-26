# -*- coding: utf-8 -*-
"""内存整理 · 加强版 入口文件。

项目已拆分为多个模块，便于维护：
- mt_config.py   路径、默认设置、持久化（设置 / 本地状态 / 图标都在程序根目录）
- mt_memory.py   Win32 内存读取 / 清理逻辑
- mt_theme.py    深色 / 浅色主题配色与字体
- mt_widgets.py  Canvas 圆角矩形、通用按钮
- mt_dialogs.py  定时管理弹窗、求 Star 弹窗、定时调度
- mt_app.py      主窗口与业务逻辑
"""

import sys
import tkinter as tk

from mt_app import App, report_crash
from mt_config import MODE_CN, MODE_STD


def main():
    # 只有用户主动点了清理按钮触发的提权才带 --autostart（重启后继续该模式清理）；
    # 左下角「点此提权」只带 --elevate，重启后只拿管理员权限，不自动执行清理。
    # 旧参数 --autostart 仍按标准模式处理。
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
