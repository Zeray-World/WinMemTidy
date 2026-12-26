# -*- coding: utf-8 -*-
"""深色 / 浅色两套配色，沿用原项目深蓝 + 亮蓝主色。"""

F_UI = ("Microsoft YaHei UI", 10)
F_SM = ("Microsoft YaHei UI", 9)
F_TINY = ("Microsoft YaHei UI", 8)
F_BOLD = ("Microsoft YaHei UI", 10, "bold")
F_NUM = ("Consolas", 21, "bold")
F_BTN = ("Microsoft YaHei UI", 12, "bold")
F_CLOCK = ("Consolas", 15, "bold")
F_LIVE = ("Microsoft YaHei UI", 11, "bold")

THEMES = {
    "dark": {
        "name": "dark",
        "is_light": False,
        "bg": "#0F1116",
        "sidebar": "#12151C",
        "sidebar_border": "#1C212B",
        "card": "#171A20",
        "card2": "#20242C",
        "card3": "#13161C",
        "border": "#262C38",
        "txt": "#E9ECF2",
        "sub": "#868D9B",
        "dim": "#59606D",
        "accent": "#4C8DFF",
        "accent_hi": "#6BA3FF",
        "accent_dim": "#1C3157",
        "used": "#FF6B57",
        "standby": "#E0A23C",
        "free": "#35D0A5",
        "indigo": "#343A8F",
        "indigo_hi": "#454CB5",
        "lavender": "#D8D6FF",
        "lavender_hi": "#ECEAFF",
        "nav_active": "#1A2435",
        "nav_hover": "#171C26",
        "btn_hover": "#282D37",
        "tile_hover": "#2C3444",
        "outline_hover": "#3A4456",
        "grid": "#222834",
        "chart_fill": "#15243C",
        "top_track": "#242A35",
        "rank_tail_1": "#7C8CA8",
        "rank_tail_2": "#4A5364",
        "log_bg": "#13161C",
        "modal": "#151922",
        "modal_border": "#2B3341",
        "modal_shadow": "#05070B",
        "modal_input": "#13161C",
        "modal_close_hover": "#20242C",
        "overlay_brightness": 0.52,
        "dot_off": "#20242C",
    },
    "light": {
        "name": "light",
        "is_light": True,
        "bg": "#EEF2F8",
        "sidebar": "#FFFFFF",
        "sidebar_border": "#DDE4EF",
        "card": "#FFFFFF",
        "card2": "#EDF1F8",
        "card3": "#F3F6FB",
        "border": "#D8E0EC",
        "txt": "#1A2230",
        "sub": "#5E6A7D",
        "dim": "#93A0B4",
        "accent": "#3B7BF6",
        "accent_hi": "#5B93FF",
        "accent_dim": "#DCE8FF",
        "used": "#E85642",
        "standby": "#C9851A",
        "free": "#12A57D",
        "indigo": "#3B3F9E",
        "indigo_hi": "#4A50BC",
        "lavender": "#D8D4FF",
        "lavender_hi": "#ECEAFF",
        "nav_active": "#E7EFFF",
        "nav_hover": "#F2F6FD",
        "btn_hover": "#E2E8F2",
        "tile_hover": "#E4EAF4",
        "outline_hover": "#B9C5D8",
        "grid": "#E2E8F1",
        "chart_fill": "#DCE8FF",
        "top_track": "#E4E9F2",
        "rank_tail_1": "#7D8CA4",
        "rank_tail_2": "#B4BFD0",
        "log_bg": "#F3F6FB",
        "modal": "#FFFFFF",
        "modal_border": "#CBD5E5",
        "modal_shadow": "#AAB6C8",
        "modal_input": "#F3F6FB",
        "modal_close_hover": "#EEF2F8",
        "overlay_brightness": 0.78,
        "dot_off": "#D9E1ED",
    },
}

# 求 Star 弹窗：跟随当前主题（深色玻璃 / 浅色玻璃），不再硬编码深色
STAR_THEMES = {
    "dark": {
        "shadow": "#03060B",
        "card": "#1E2432",
        "card_border": "#3C4558",
        "card_highlight": "#2A3244",
        "white": "#F4F6FB",
        "cill": "#D5DCEA",
        "muted": "#929BB0",
        "link": "#6FA8FF",
        "link_hover": "#93BFFF",
        "btn": "#3A4252",
        "btn_hover": "#4A5468",
        "btn_fg": "#E8ECF5",
        "go": "#A9E6D2",
        "go_hover": "#C3F2E2",
        "go_fg": "#1D2B28",
    },
    "light": {
        "shadow": "#A8B6C9",
        "card": "#F8FBFF",
        "card_border": "#C9D5E6",
        "card_highlight": "#FFFFFF",
        "white": "#17202E",
        "cill": "#5D6B80",
        "muted": "#6A768A",
        "link": "#2E6FE0",
        "link_hover": "#4C84EA",
        "btn": "#E6EDF7",
        "btn_hover": "#D7E2F1",
        "btn_fg": "#2D3B4E",
        "go": "#A9E6D2",
        "go_hover": "#BDEFE0",
        "go_fg": "#173A30",
    },
}


def get_theme(name):
    return dict(THEMES.get(name, THEMES["dark"]))


def get_star_colors(name):
    return dict(STAR_THEMES.get(name, STAR_THEMES["dark"]))
