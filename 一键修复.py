# -*- coding: utf-8 -*-
"""一键修复并隔离自检 WinMemTidy 问题 53：整理后纯空闲下降却显示“没有变化”、日志记成 +0。

原因：mt_app.py 的 done() 用 gain = max(0, a.free_zero - b.free_zero) 把负增量抹成 0，
结果提示落入“纯空闲没有变化”分支，日志固定写“（+%s）”变成 +0；write_log 同样固定写 (+...)。

修复：gain 保留真实有符号差值（avail 分支同步处理）；新增 _signed_gb 输出 +X / -X / 0 格式；
下降时提示“纯空闲减少 …”，日志和写入 LOGFILE 的文本均使用带符号差值。

用法：python 一键修复.py
幂等：已修复则跳过修改直接自检。自检用纯内存假对象调用真实 done/write_log，日志文件写入临时目录，
不读取或清理真实内存，也不写仓库里的使用记录.log。
"""

import os
import sys
import tempfile
import types
from unittest import mock

BASE = os.path.dirname(os.path.abspath(__file__))
PY_REL = "mt_app.py"

REPLACEMENTS = [
    (
        '''class App(DialogsMixin):''',
        '''def _signed_gb(v):
    """带正负号的容量变化文本（下降不再被 max(0, ...) 抹成 +0）。"""
    if v is None:
        return "—"
    if v > 0:
        return "+" + gb(v)
    if v < 0:
        return "-" + gb(-v)
    return gb(0)


class App(DialogsMixin):''',
    ),
    (
        '''        if not pdh_ok:
            # PDH 计数器失效时改用 GlobalMemoryStatusEx 的可用物理内存(avail)统计真实增减
            gain = max(0, a.avail - b.avail)
            if gain > 0:
                self._set_result("可用内存增加 %s —— 可用物理内存 %s → %s，耗时 %.1f 秒（计数器不可用，按可用内存统计）" % (
                    gb(gain), gb(b.avail), gb(a.avail), r.elapsed), "free" if r.purged else "sub")
            else:
                self._set_result("可用内存 %s → %s（计数器不可用，本次按可用物理内存统计）" % (
                    gb(b.avail), gb(a.avail)), "sub")
            self._log("已用      %s → %s（-%s）" % (gb(b.used), gb(a.used), gb(used_drop)), "dim")
            self._log("可用内存  %s → %s（+%s）" % (gb(b.avail), gb(a.avail), gb(gain)), "ok")
            self._log("PDH 计数器不可用：系统缓存 / 纯空闲本次不计假数字", "warn")
        else:
            gain = max(0, a.free_zero - b.free_zero)
            stb_drop = max(0, (b.standby or 0) - (a.standby or 0))
            if not r.purged:
                self._set_result("没能真正腾出物理内存：页面只是从「已用」搬到了「缓存」。以管理员身份运行才能清待命列表。", "standby")
            elif gain > 0:
                self._set_result("让出 %s —— 纯空闲 %s → %s，耗时 %.1f 秒" % (
                    gb(gain), gb(b.free_zero), gb(a.free_zero), r.elapsed), "free")
            else:
                self._set_result("纯空闲没有变化 —— 本来就不缺可用内存，这次清了也白清", "sub")
            self._log("已用      %s → %s（-%s）" % (gb(b.used), gb(a.used), gb(used_drop)), "dim")
            self._log("系统缓存  %s → %s（-%s）" % (gb(b.standby or 0), gb(a.standby or 0), gb(stb_drop)), "dim")
            self._log("纯空闲    %s → %s（+%s）" % (gb(b.free_zero), gb(a.free_zero), gb(gain)), "ok")''',
        '''        if not pdh_ok:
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
            self._log("纯空闲    %s → %s（%s）" % (gb(b.free_zero), gb(a.free_zero), _signed_gb(gain)), "ok" if gain >= 0 else "warn")''',
    ),
    (
        '''            if pdh_ok:
                free_seg = "空闲 %s -> %s (+%s)" % (
                    gb(r.before.free_zero), gb(r.after.free_zero), gb(gain))
            else:
                free_seg = "空闲 N/A (PDH失效) | 可用 %s -> %s (+%s)" % (
                    gb(r.before.avail), gb(r.after.avail), gb(gain))''',
        '''            if pdh_ok:
                free_seg = "空闲 %s -> %s (%s)" % (
                    gb(r.before.free_zero), gb(r.after.free_zero), _signed_gb(gain))
            else:
                free_seg = "空闲 N/A (PDH失效) | 可用 %s -> %s (%s)" % (
                    gb(r.before.avail), gb(r.after.avail), _signed_gb(gain))''',
    ),
]


def apply_patches():
    path = os.path.join(BASE, PY_REL)
    raw = open(path, "rb").read()
    crlf = b"\r\n" in raw
    text = raw.decode("utf-8").replace("\r\n", "\n")
    for old, new in REPLACEMENTS:
        if new in text:
            continue
        if text.count(old) != 1:
            raise RuntimeError("mt_app.py 片段匹配数不是 1（实际 %d）：%s" % (text.count(old), old[:90]))
        text = text.replace(old, new)
    if "def _signed_gb(v):" not in text or "elif gain < 0:" not in text:
        raise RuntimeError("mt_app.py 修补后缺少标记，未写入")
    out = text.replace("\n", "\r\n") if crlf else text
    data = out.encode("utf-8")
    if data != raw:
        with open(path, "wb") as f:
            f.write(data)
        print("[已修补] mt_app.py")
    else:
        print("[跳过] mt_app.py 已包含修复")


def selftest():
    import importlib
    sys.dont_write_bytecode = True
    sys.path.insert(0, BASE)
    mt_app = importlib.import_module("mt_app")

    MB = 1024 ** 2
    with tempfile.TemporaryDirectory(prefix="wmt_log_test_") as td:
        log_file = os.path.join(td, "test.log")

        def snap(mb):
            return types.SimpleNamespace(
                total=16 * 1024 ** 3, used=10 * 1024 ** 3, standby=1024 ** 3,
                avail=mb * MB, free_zero=mb * MB,
            )

        def run_case(after_mb, pdh_ok=True):
            results = []
            logs = []
            btn_main = types.SimpleNamespace(set_text=lambda t: None)
            btns = [types.SimpleNamespace(set_enabled=lambda v: None)]
            fake_self = types.SimpleNamespace(
                busy=True, _clean_btns=btns, btn_main=btn_main,
                _set_result=lambda text, kind="sub": results.append((text, kind)),
                _log=lambda text, tag=None: logs.append(text),
                stats=types.SimpleNamespace(refresh=lambda: None),
                paint=lambda: None, write_log=lambda r_, g_, p_=True: mt_app.App.write_log(fake_self, r_, g_, p_),
            )
            r = types.SimpleNamespace(
                before=snap(3), after=snap(after_mb), pdh_ok=pdh_ok, purged=True,
                elapsed=1.2, mode=mt_app.MODE_STD, trim_count=0, trimmed=0,
            )
            with mock.patch.object(mt_app, "LOGFILE", log_file):
                if os.path.exists(log_file):
                    os.remove(log_file)
                mt_app.App.done(fake_self, r)
            written = open(log_file, encoding="utf-8").read() if os.path.exists(log_file) else ""
            return results[0][0], logs, written

        # 3 -> 5：增加 2 MB，显示让出 2，日志 +2
        msg, logs, wlog = run_case(5)
        assert "没有变化" not in msg and "2 MB" in msg, msg
        assert any("纯空闲" in l and "+2 MB" in l for l in logs), logs
        assert "(+2 MB)" in wlog, wlog

        # 3 -> 3：持平，显示没有变化
        msg0, logs0, _ = run_case(3)
        assert "纯空闲没有变化" in msg0, msg0

        # 3 -> 1：下降 2 MB，必须显示减少而不是“没有变化”，日志和文件日志记 -2 而不是 +0
        msg1, logs1, wlog1 = run_case(1)
        assert "没有变化" not in msg1 and ("减少" in msg1 or "下降" in msg1) and "2 MB" in msg1, msg1
        assert any("纯空闲" in l and "-2 MB" in l and "+0" not in l for l in logs1), logs1
        assert "(-2 MB)" in wlog1 and "(+0" not in wlog1, wlog1

        # PDH 失效分支：avail 下降也不记成 +0
        _, _, wlog_pd = run_case(1, pdh_ok=False)
        assert "(-2 MB)" in wlog_pd and "(+0" not in wlog_pd, wlog_pd

    print("[自检通过] 53 前值3→5 显示增加+2、3→3 显示没有变化、3→1 显示减少2且界面/文件日志均记 -2 而非 +0")


def main():
    apply_patches()
    selftest()
    print("\n全部修复与隔离自检已完成（未清理真实内存，未写仓库使用记录.log）。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print("\n修复或自检失败: %s" % e)
        sys.exit(1)
