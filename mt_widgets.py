# -*- coding: utf-8 -*-
"""Canvas 圆角矩形与通用按钮。"""

from mt_theme import F_UI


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
    def __init__(self, cv, tag, x, y, w, h, text, cmd, fill="#20242C",
                 hover="#282D37", fg="#868D9B", hover_fg=None, font=F_UI,
                 radius=10, outline="", hover_outline=None, width=1,
                 disabled_fill="#141821", disabled_fg="#59606D"):
        self.cv = cv
        self.tag = tag
        self.fill = fill
        self.hover = hover
        self.fg = fg
        self.hover_fg = hover_fg or fg
        self.outline = outline or fill
        self.hover_outline = hover_outline or self.outline
        self.cmd = cmd
        self.disabled_fill = disabled_fill
        self.disabled_fg = disabled_fg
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
            self.cv.itemconfig(self.rect, fill=self.disabled_fill,
                               outline=self.disabled_fill)
            self.cv.itemconfig(self.label, fill=self.disabled_fg)

    def set_text(self, t):
        self.cv.itemconfig(self.label, text=t)
