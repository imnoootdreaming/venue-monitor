"""本地场馆提醒窗口。所有场次直接使用查询后端的场馆定义。"""
import base64
import io
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import font as tkfont, messagebox, ttk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

import monitor
from xmu_sports.session import load_session
from xmu_sports.service import ProbeError
from http_inventory import MONITOR_SESSION, VENUES

ROOT = Path(__file__).resolve().parent
PREFS = ROOT / ".runtime" / "desktop-preferences.json"
BG, WHITE, INK, MUTED, BLUE = "#f2f5f9", "#ffffff", "#192943", "#586780", "#1168eb"
FROST, FROST_HOVER = "#eff4f9", "#dbe9fa"
FONT = "微软雅黑"


def choice_indicator(root, sport, checked):
    # Draw above display resolution so the small outlines stay smooth.
    image = Image.new("RGBA", (224, 96))
    pen = ImageDraw.Draw(image)
    pen.rounded_rectangle((4, 18, 64, 78), radius=14, fill=BLUE if checked else WHITE,
                          outline=BLUE if checked else "#a7afbd", width=5)
    if checked:
        pen.line([(17, 48), (29, 59), (51, 34)], fill=WHITE, width=7, joint="curve")
    if sport == "badminton":
        edge, fill = "#276b65", "#b9f0df"
        for tip in [(143, 8), (162, 17), (177, 31)]:
            x, y = tip
            pen.polygon([(133, 67), (x-6, y+4), (x, y-2), (x+7, y), (x+10, y+8),
                         (145, 73)], fill=fill, outline=edge, width=4)
        pen.ellipse((119, 58, 149, 86), fill=fill, outline=edge, width=5)
        pen.line((128, 57, 151, 71), fill=edge, width=5)
    elif sport == "gym":
        edge, fill = "#494987", "#a5aff9"
        pen.rounded_rectangle((110, 42, 203, 54), radius=5, fill=fill, outline=edge, width=4)
        for x, y, bottom in [(115, 28, 68), (127, 16, 80), (174, 16, 80), (186, 28, 68)]:
            pen.rounded_rectangle((x, y, x+13, bottom), radius=5, fill=fill, outline=edge, width=4)
    scale = root.winfo_fpixels("1i") / 96
    if sport is None:
        image = image.crop((0, 0, 92, 96))
    elif checked is None:
        image = image.crop((105, 0, 209, 96))
    size = (round(image.width * scale / 4), round(image.height * scale / 4))
    return ImageTk.PhotoImage(image.resize(size, Image.Resampling.LANCZOS), master=root)


def reminder_icons(root):
    images = {}
    side = round(root.winfo_fpixels("1i") * 18 / 96)
    for key in ("clock", "repeat", "bell"):
        image = Image.new("RGBA", (80, 80))
        pen = ImageDraw.Draw(image)
        if key == "clock":
            pen.ellipse((8, 8, 72, 72), outline=INK, width=5)
            pen.line([(39, 20), (39, 40), (53, 48)], fill=INK, width=5)
        elif key == "repeat":
            pen.arc((9, 10, 70, 70), 196, 332, fill=INK, width=5)
            pen.line([(68, 14), (68, 29), (53, 29)], fill=INK, width=5)
            pen.arc((9, 10, 70, 70), 16, 152, fill=INK, width=5)
            pen.line([(12, 66), (12, 51), (27, 51)], fill=INK, width=5)
        else:
            pen.ellipse((36, 6, 44, 14), fill=INK)
            pen.arc((18, 12, 62, 53), 180, 360, fill=INK, width=5)
            pen.line([(20, 32), (19, 49), (12, 59), (12, 61), (68, 61),
                      (68, 59), (61, 49), (60, 32)], fill=INK, width=5, joint="curve")
            pen.arc((31, 56, 49, 74), 0, 180, fill=INK, width=5)
        images[key] = ImageTk.PhotoImage(image.resize((side, side), Image.Resampling.LANCZOS), master=root)
    return images


def save_json(path, values):
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as out:
        scratch = Path(out.name)
        try:
            json.dump(values, out, ensure_ascii=False, indent=2)
        except BaseException:
            out.close()
            scratch.unlink(missing_ok=True)
            raise
    try:
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


def label(parent, text, size=11, color=INK, **kwargs):
    return tk.Label(parent, text=text, font=(FONT, size, "bold"),
                    bg=parent["bg"], fg=color, **kwargs)


def button(parent, text, command, primary=False):
    bg = BLUE if primary else (FROST if parent["bg"] == FROST else WHITE)
    return tk.Button(parent, text=text, command=command, font=(FONT, 11, "bold"),
                     bg=bg, fg=WHITE if primary else INK, activebackground="#dae6fa",
                     relief="flat", bd=0, padx=13, pady=5, cursor="hand2")


def glass_image(parent, width, height, outside, hover=False, density=1):
    scale = parent.winfo_fpixels("1i") / 96
    # Composite a frosted tint and soft edge over the header's background.
    w, h = width * density, height * density
    rim = (density, density, w - density - 1, h - 3*density)
    radius = min(h // 2, round(9 * scale * density))
    mask = Image.new("L", (w, h))
    ImageDraw.Draw(mask).rounded_rectangle(rim, radius, fill=255)
    shadow = Image.new("L", (w, h))
    ImageDraw.Draw(shadow).rounded_rectangle((density, 2*density, w-density-1, h-density-1), radius, fill=60)
    image = Image.new("RGB", (w, h), outside)
    image.paste("#788ca5", mask=shadow.filter(ImageFilter.GaussianBlur(1.6*density)))
    tint = Image.linear_gradient("L").resize((w, h))
    frost = Image.composite(Image.new("RGB", (w, h), FROST_HOVER if hover else "#e5edf5"),
                            Image.new("RGB", (w, h), "#fcfeff"), tint)
    image.paste(frost, mask=mask)
    ImageDraw.Draw(image).rounded_rectangle(rim, radius, outline="#fbfdff", width=density)
    return ImageTk.PhotoImage(image.resize((width, height), Image.Resampling.LANCZOS), master=parent)



def glass_panel(parent, outside):
    panel = tk.Frame(parent, bg=FROST, padx=10, pady=8, bd=0)
    backdrop = tk.Label(panel, bg=outside, bd=0, highlightthickness=0)
    backdrop.place(x=0, y=0, relwidth=1, relheight=1, bordermode="outside")
    backdrop.lower()
    def resize(event):
        if event.width >= 12 and event.height >= 12:
            backdrop.image = glass_image(panel, event.width, event.height, outside)
            backdrop.configure(image=backdrop.image)
    panel.bind("<Configure>", resize)
    return panel


def account_menu_item(panel, caption, command):
    face = tkfont.Font(family=FONT, size=10)
    scale = panel.winfo_fpixels("1i") / 96
    width = face.measure(caption) + round(24 * scale)
    height = max(face.metrics("linespace") + round(10 * scale), round(32 * scale))

    normal, hover = [glass_image(panel, width, height, BG, state, density=3) for state in (False, True)]
    item = tk.Button(panel, text=caption, font=face, fg=INK, activeforeground=BLUE,
                     image=normal, compound="center", bg=BG, activebackground=BG,
                     bd=0, relief="flat", highlightthickness=0, padx=0, pady=0,
                     cursor="hand2", command=command)
    item.bind("<Enter>", lambda _: item.configure(image=hover, fg=BLUE))
    item.bind("<Leave>", lambda _: item.configure(image=normal, fg=INK))
    item.pack()


def rounded_row(parent):
    surface = tk.Canvas(parent, bg=BG, height=42, highlightthickness=0)
    surface.pack(fill="x", pady=1)
    row = tk.Frame(surface, bg=WHITE)
    inset = 12
    window = surface.create_window(inset, 4, anchor="nw", window=row)
    def resize(event):
        w, h = event.width, event.height
        surface.delete("background")
        surface.create_polygon(0, inset, 0, 0, inset, 0, w-inset, 0, w, 0,
                               w, inset, w, h-inset, w, h, w-inset, h, inset, h,
                               0, h, 0, h-inset, smooth=True, fill=WHITE, tags="background")
        surface.tag_lower("background")
        surface.itemconfigure(window, width=max(1, w-2*inset))
    surface.bind("<Configure>", resize)
    row.bind("<Configure>", lambda _: surface.configure(height=row.winfo_reqheight()+8)
             if surface.winfo_reqheight() != row.winfo_reqheight()+8 else None)
    return row


class App:
    def __init__(self, root):
        global FONT
        self.root = root
        families = set(tkfont.families(root))
        FONT = next((name for name in ("PingFang SC", "苹方-简", "微软雅黑") if name in families),
                    "Microsoft YaHei UI")
        minutes, channels, sports, campus, hours, periods = monitor.settings(PREFS if PREFS.exists() else None)
        saved = json.loads(PREFS.read_text(encoding="utf-8")) if PREFS.exists() else {}
        self.campus = campus
        self.panel = None
        self.reveal_job = None
        self.open_key = None
        self.anchors = {}
        self.slide_job = None
        root.bind("<ButtonPress-1>", self.outside, add="+")
        root.bind("<Escape>", lambda _: self.dismiss(), add="+")
        self.sports = {s: tk.BooleanVar(value=s in sports) for s in VENUES[campus]}
        self.reminders = reminder_icons(root)
        self.indicators = {s: [choice_indicator(root, s, state) for state in (False, True)]
                           for s in (*self.sports, None)}
        self.result_icons = {s: choice_indicator(root, s, None) for s in self.sports}
        self.selections = saved.get("campus_selections", {})
        self.selections[campus] = {}
        for sport, venue in VENUES[campus].items():
            matches = monitor.matching_slots([(p, *p.split("-")) for p in sorted(venue.hours)], periods.get(sport))
            self.selections[campus][sport] = [p for p, _, _ in matches]
        self.hours = [h.strftime("%H:%M") for h in hours]
        self.minutes = minutes
        self.channel_names = {"desktop":"桌面通知", "bark":"Bark", "ntfy":"ntfy", "serverchan":"Server 酱", "wecom":"企业微信"}
        self.notice = monitor.desktop_notice_profile(PREFS)
        if self.notice is None:
            self.notice = dict(channels=list(channels),
                               credentials={k: os.getenv(k, "") for fields in monitor.CREDENTIAL_FIELDS.values() for k in fields})
        self.testing_notice = False
        self.logout_pending = False
        self.proc = None
        self.events = queue.Queue()
        self.lines = deque(maxlen=160)
        self.status = tk.StringVar(value="尚未启动")
        self.detail = tk.StringVar()
        root.title("场馆提醒")
        root.configure(bg=BG)
        root.geometry(f"740x{min(790, root.winfo_screenheight()-80)}")
        root.minsize(640, 620)
        root.option_add("*Font", (FONT, 11, "bold"))
        self.snapshot = None
        self.expanded_days = set()
        viewport = tk.Canvas(root, bg=BG, bd=0, highlightthickness=0)
        viewport.pack(side="left", fill="both", expand=True)
        self.page_scroll = ttk.Scrollbar(root, command=viewport.yview)
        def scroll_range(first, last):
            self.page_scroll.set(first, last)
            if float(first) > 0 or float(last) < 1:
                self.page_scroll.pack(side="right", fill="y")
            else:
                self.page_scroll.pack_forget()
        viewport.configure(yscrollcommand=scroll_range)
        self.body = tk.Frame(viewport, bg=BG)
        window = viewport.create_window(34, 18, window=self.body, anchor="nw")
        def layout(event=None):
            width = max(1, viewport.winfo_width()-68)
            height = max(viewport.winfo_height()-36, self.body.winfo_reqheight())
            viewport.itemconfigure(window, width=width)
            viewport.configure(scrollregion=(0, 0, width+68, height+36))
        viewport.bind("<Configure>", layout)
        self.body.bind("<Configure>", layout)
        def wheel(event):
            if viewport.yview() != (0., 1.) and not isinstance(event.widget, (tk.Listbox, ttk.Treeview)):
                viewport.yview_scroll(-1 if event.delta > 0 else 1, "units")
        root.bind("<MouseWheel>", wheel, add="+")
        self.status.trace_add("write", lambda *_: self.paint_status())
        self.draw()
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.tick_job = root.after(120, self.tick)
        def cancel_callbacks(event):
            if event.widget is self.body:
                for job in (self.tick_job, self.slide_job, self.reveal_job):
                    if job:
                        root.after_cancel(job)
        self.body.bind("<Destroy>", cancel_callbacks)

    def slots(self, sport):
        data = self.selections.setdefault(self.campus, {})
        return data.setdefault(sport, sorted(VENUES[self.campus][sport].hours))

    def values(self):
        selected = [s for s, v in self.sports.items() if v.get()]
        if not selected:
            raise ValueError("请至少勾选一个运动项目。")
        windows = {}
        for s, venue in VENUES[self.campus].items():
            slots = self.slots(s)
            if s in selected and not slots:
                raise ValueError("请给" + venue.label + "至少勾选一个场次。")
            windows[s] = [] if set(slots) == venue.hours else slots
        return dict(campus=self.campus, sports=selected, slot_windows=windows,
                    campus_selections=self.selections, monitor_start=self.hours[0],
                    monitor_end=self.hours[1], interval_minutes=self.minutes, desktop_only=monitor.profile_channels(self.notice) == ("desktop",))

    def card(self):
        return rounded_row(self.body)

    def heading(self, title):
        label(self.body, title, 12).pack(anchor="w", pady=(13, 5))

    def paint_status(self):
        state = self.status.get()
        color, fill = MUTED, "#e4e9f1"
        if state == "监控中":
            color, fill = "#b32236", "#ffebec"
        elif state.startswith("等待中"):
            color, fill = "#865515", "#fff1d3"
        face = tkfont.Font(family=FONT, size=10, weight="bold")
        width = face.measure(state) + 35
        badge = self.badge
        badge.configure(width=width)
        badge.delete("all")
        badge.create_line(14, 15, width-14, 15, width=27, capstyle="round", fill=fill)
        badge.create_oval(10, 11, 18, 19, fill=color, outline="")
        badge.create_text(24, 15, text=state, anchor="w", fill=color, font=(FONT, 10, "bold"))

    def draw_account(self):
        bound = MONITOR_SESSION.is_file()
        name = "账号绑定"
        profile = {}
        self.account_photo = None
        if bound:
            try:
                session = load_session(MONITOR_SESSION)
                profile = session.get("wechat_profile") or {}
                name = profile.get("nickname") or "教练我要打羽毛球"
                if len(name) > 12:
                    name = name[:11] + "…"
            except ProbeError:
                bound = False
                name = "重新绑定"
        width = tkfont.Font(family=FONT, size=10, weight="bold").measure(name) + (115 if bound else 36)
        account = self.account
        account.delete("all")
        account.configure(width=width)
        account.create_line(18, 20, width-18, 20, width=36, capstyle="round", fill=WHITE)
        if bound:
            account.create_oval(5, 6, 33, 34, fill="#deeee9", outline="")
            if profile.get("avatar"):
                try:
                    with Image.open(io.BytesIO(base64.b64decode(profile["avatar"]))) as image:
                        face = image.convert("RGBA").resize((28, 28), Image.Resampling.LANCZOS)
                    mask = Image.new("L", face.size)
                    ImageDraw.Draw(mask).ellipse((0, 0, 27, 27), fill=255)
                    face.putalpha(mask)
                    self.account_photo = ImageTk.PhotoImage(face, master=self.root)
                except (OSError, ValueError):
                    pass
            if self.account_photo:
                account.create_image(19, 20, image=self.account_photo)
            else:
                # Feather skirt, binding and cork of a shuttlecock tilted towards the net.
                edge = "#367468"
                account.create_polygon(11, 18, 10, 12, 14, 13, 15, 10, 19, 13,
                                       21, 10, 24, 12, 26, 12, 23, 22, 19, 24,
                                       fill="#ffffff", outline=edge)
                account.create_line(14, 14, 20, 22, fill=edge)
                account.create_line(20, 13, 21, 21, fill=edge)
                account.create_oval(18, 21, 25, 28, fill="#e8bf83", outline=edge)
                account.create_line(18, 24, 24, 21, fill=edge, width=2)
        if bound:
            account.create_text(width-16, 20, text="已绑定 ▾", anchor="e", fill=MUTED, font=(FONT, 9))
        account.create_text(42 if bound else 18, 20, text=name, anchor="w", fill=INK, font=(FONT, 10, "bold"))
        self.anchors["account"] = account
        account.bind("<Motion>", lambda event: account.configure(
            cursor="arrow" if bound and event.x < 36 else "hand2"))

        def account_details(event):
            if not bound:
                self.action("bind")
                return
            if event.type == tk.EventType.ButtonPress and event.x < 36:
                return "break"
            panel = self.dropdown("account")
            if panel is not None:
                caption = "停止监控并退出账号" if self.proc else "退出账号"
                account_menu_item(panel, caption, self.logout)
        for event in ("<Button-1>", "<Return>", "<space>"):
            account.bind(event, account_details)

    def logout(self):
        self.dismiss()
        if self.proc:
            self.logout_pending = True
            if not self.stopping:
                self.stop()
            return
        try:
            MONITOR_SESSION.unlink(missing_ok=True)
        except OSError:
            self.draw()
            self.detail.set("未能移除本机绑定，请稍后重试。")
            return
        self.snapshot = None
        self.expanded_days.clear()
        self.status.set("尚未启动")
        self.draw()

    def draw(self):
        self.dismiss()
        if self.slide_job is not None:
            self.root.after_cancel(self.slide_job)
            self.slide_job = None
        for w in self.body.winfo_children():
            w.destroy()
        top = tk.Frame(self.body, bg=BG)
        top.pack(fill="x")
        label(top, "空场监控", 23).pack(side="left")
        self.badge = tk.Canvas(top, height=30, bg=BG, highlightthickness=0)
        self.badge.pack(side="left", padx=14)
        self.paint_status()
        self.account = tk.Canvas(top, height=40, bg=BG, highlightthickness=0, cursor="hand2", takefocus=1)
        self.account.pack(side="right")
        self.draw_account()
        label(self.body, "检查今天和明天的场次，有空位时通知你。", color=MUTED).pack(anchor="w", pady=(4, 13))
        row = self.card()
        label(row, "校区").pack(side="left")
        self.track = tk.Canvas(row, width=152, height=34, bg=WHITE, bd=0,
                               highlightthickness=0, highlightbackground=WHITE, takefocus=1, cursor="hand2")
        self.track.pack(side="right")
        self.campuses = list(VENUES)
        self.position = self.campuses.index(self.campus)
        self.track.create_line(17, 17, 135, 17, width=34, capstyle="round", fill="#e9eef5")
        self.thumb = self.track.create_line(17, 17, 59, 17, width=30, capstyle="round", fill=BLUE)
        self.captions = [self.track.create_text(38+76*i, 17, text=c, font=(FONT, 11, "bold"))
                         for i, c in enumerate(self.campuses)]
        self.paint_campus(self.position)
        self.track.bind("<Button-1>", lambda e: self.change_campus(self.campuses[int(e.x >= 76)]))
        self.track.bind("<Left>", lambda _: self.change_campus(self.campuses[0]))
        self.track.bind("<Right>", lambda _: self.change_campus(self.campuses[1]))
        self.heading("想去的项目和时段")
        group = self.card()
        for s, venue in VENUES[self.campus].items():
            if group.winfo_children():
                tk.Frame(group, bg="#eceef3", height=1).pack(fill="x")
            row = tk.Frame(group, bg=WHITE)
            row.pack(fill="x")
            off, on = self.indicators[s]
            tk.Checkbutton(row, text=venue.label, variable=self.sports[s], bg=WHITE, activebackground=WHITE,
                           indicatoron=False, image=off, selectimage=on, compound="left", selectcolor=WHITE,
                           relief="flat", offrelief="flat", overrelief="flat", bd=0, padx=3, pady=2,
                           cursor="hand2", fg=INK, font=(FONT, 11, "bold")).pack(side="left")
            self.anchors[s] = button(row, self.slot_summary(s), lambda s=s: self.pick(s))
            self.anchors[s].pack(side="right")
        self.heading("提醒设置")
        group = self.card()
        for icon, name, val in [("clock", "每天几点检查", " – ".join(self.hours)),
                                ("repeat", "多久检查一次", f"{self.minutes} 分钟"),
                                ("bell", "通知方式", self.notice_summary())]:
            if group.winfo_children():
                tk.Frame(group, bg="#eceef3", height=1).pack(fill="x")
            row = tk.Frame(group, bg=WHITE)
            row.pack(fill="x")
            tk.Label(row, image=self.reminders[icon], bg=WHITE).pack(side="left", padx=(3, 10))
            label(row, name).pack(side="left")
            self.anchors[icon] = button(row, val + "   ▾", lambda key=icon: self.options(key))
            self.anchors[icon].pack(side="right")
        bar = tk.Frame(self.body, bg=BG)
        bar.pack(fill="x", pady=(14, 4))
        bound = MONITOR_SESSION.is_file()
        self.main = button(bar, "开始监控" if bound else "绑定我的账号",
                           lambda: self.action("run" if MONITOR_SESSION.is_file() else "bind"), True)
        self.main.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.inspect = button(bar, "只查一次", lambda: self.action("inspect"))
        self.inspect.pack(side="right")
        self.test_button = button(bar, "测试通知", self.test_notification)
        self.test_button.pack(side="right", padx=(0, 8))
        if self.testing_notice:
            self.test_button.configure(text="测试中…", state="disabled")
        if not bound:
            self.detail.set("首次使用请先登录电脑微信，并打开一个「厦大体育」小程序窗口。")
        label(self.body, "", 9, color=MUTED, textvariable=self.detail, wraplength=600, anchor="w", justify="left").pack(fill="x")

        self.open_results()

    def slot_summary(self, sport):
        slots = self.slots(sport)
        summary = ("全部时段" if set(slots) == VENUES[self.campus][sport].hours else
                   slots[0] if len(slots) == 1 else f"已选 {len(slots)} 个时段")
        return summary + "   ▾"

    def open_results(self):
        self.results = tk.Frame(self.body, bg=WHITE, padx=13, pady=9)
        self.results.pack(fill="x", pady=(3, 0))
        self.render_results()

    def render_results(self):
        card = self.results
        for child in card.winfo_children():
            child.destroy()
        data = self.snapshot
        header = tk.Frame(card, bg=WHITE)
        header.pack(fill="x")
        label(header, "最近检查", 13).pack(side="left")
        if not data:
            label(card, "等待首次检查", 10, MUTED).pack(anchor="w", pady=4)
            return
        label(header, data["updated"][:5] + " 更新", 10, MUTED).pack(side="right")
        label(card, data["campus"] + "校区 · 仅显示你选中的时段", 10, MUTED).pack(anchor="w")
        table = tk.Frame(card, bg=WHITE)
        table.pack(fill="x", pady=(7, 0))
        for col, day in enumerate(data["days"], 1):
            table.columnconfigure(col, weight=1, uniform="day")
            _, month, number = map(int, day.split("-"))
            title = ("今天" if col == 1 else "明天") + f" · {month}月{number}日"
            label(table, title, 10).grid(row=0, column=col, sticky="w")
        for idx, (sport, observations) in enumerate(data["sports"].items()):
            row = idx*2+2
            tk.Frame(table, bg="#e5eaf0", height=1).grid(row=row-1, columnspan=3, sticky="ew", pady=4)
            label(table, VENUES[data["campus"]][sport].label, image=self.result_icons[sport],
                  compound="left", padx=4).grid(row=row, column=0, sticky="nw", padx=(0, 14))
            for col, day in enumerate(data["days"], 1):
                record = observations.get(day, {"error": "尚未返回"})
                choices = record.get("slots", [])
                key = (sport, day)
                values = choices if key in self.expanded_days else choices[:1]
                color = "#176955" if choices else MUTED
                if not values:
                    values = [record.get("error") or ("暂无空场" if sport == "badminton" else "暂无余量")]
                    if "error" in record:
                        color = "#915817"
                cell = tk.Frame(table, bg=WHITE)
                cell.grid(row=row, column=col, sticky="new")
                entry = label(cell, "\n".join(values), 10, color, justify="left", wraplength=190)
                entry.pack(anchor="w")
                cell.bind("<Configure>", lambda e, w=entry: w.configure(wraplength=max(50, e.width-5)))
                if len(choices) > 1:
                    def toggle(k=key):
                        self.expanded_days.symmetric_difference_update({k})
                        self.render_results()
                    text = "收起 ▴" if key in self.expanded_days else f"查看全部 {len(choices)} 个时段 ▾"
                    tk.Button(cell, text=text, command=toggle, fg=BLUE, bg=WHITE, bd=0,
                              font=(FONT, 9), cursor="hand2").pack(anchor="w")
        if data["deliveries"]:
            notes = []
            for channel, (ok, failed) in data["deliveries"].items():
                state = ("部分发送失败" if ok else "发送失败") if failed else "已受理"
                notes.append(self.channel_names[channel] + " " + state)
            tk.Frame(card, bg="#e5eaf0", height=1).pack(fill="x", pady=5)
            label(card, "本轮提醒   " + "  ·  ".join(notes), 9, MUTED).pack(anchor="w")

    def paint_campus(self, position):
        self.position = position
        x = 76 * position
        self.track.coords(self.thumb, x+17, 17, x+59, 17)
        for i, caption in enumerate(self.captions):
            self.track.itemconfigure(caption, fill=WHITE if abs(i-position) <= .5 else INK)

    def change_campus(self, campus):
        if self.proc or self.campus == campus:
            return
        self.dismiss()
        self.campus = campus
        for sport in self.sports:
            self.anchors[sport].configure(text=self.slot_summary(sport))
        if self.slide_job is not None:
            self.root.after_cancel(self.slide_job)
        start, end = self.position, self.campuses.index(campus)
        since = time.monotonic()
        def slide():
            t = min(1, (time.monotonic() - since) / .20)
            self.paint_campus(start + (end-start)*t*t*(3-2*t))
            self.slide_job = self.root.after(15, slide) if t < 1 else None
        slide()

    def dismiss(self):
        if self.reveal_job is not None:
            self.root.after_cancel(self.reveal_job)
            self.reveal_job = None
        if self.panel is not None:
            if self.open_key == "bell":
                self.anchors["bell"].configure(text=self.notice_summary() + "   ▾", fg=INK)
            self.panel.destroy()
            self.panel = self.open_key = None

    def outside(self, event):
        if self.panel is None or event.widget is self.page_scroll:
            return
        widget = event.widget
        while widget:
            if widget in (self.panel, self.anchors[self.open_key]):
                return
            widget = widget.master
        self.dismiss()

    def dropdown(self, key):
        previous = self.open_key
        self.dismiss()
        if previous == key or (self.proc and (key != "account" or self.mode != "run")):
            return None
        self.open_key = key
        if key == "bell":
            self.anchors[key].configure(text=self.notice_summary() + "   ▴", fg=BLUE)
        if key == "account":
            self.panel = tk.Frame(self.root, bg=BG, bd=0, highlightthickness=0)
        else:
            self.panel = glass_panel(self.root, BG)
        anchor = self.anchors[key]
        self.panel.place(in_=anchor, relx=1, rely=1, anchor="ne", bordermode="outside")
        self.panel.lift()
        return self.panel

    def dialog(self, title):
        dlg = tk.Toplevel(self.root, bg=BG, padx=20, pady=16)
        dlg.title(title)
        dlg.transient(self.root)
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.focus_set()
        dlg.bind("<Escape>", lambda _: dlg.destroy())
        return dlg

    def pick(self, sport):
        venue = VENUES[self.campus][sport]
        dlg = self.dropdown(sport)
        if dlg is None:
            return
        dlg.place_configure(height=1)
        # Keep the list and footer at full size while their parent reveals them.
        content = tk.Frame(dlg, bg=FROST)
        content.place(x=0, y=0)
        viewport = tk.Frame(content, bg=FROST)
        viewport.pack(fill="x")
        canvas = tk.Canvas(viewport, bg=FROST, bd=0, highlightthickness=0)
        scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="x", expand=True)
        canvas.configure(yscrollcommand=scrollbar.set)
        rows = tk.Frame(canvas, bg=FROST)
        canvas.create_window(0, 0, anchor="nw", window=rows)
        def scroll(event):
            if event.delta:
                steps = max(1, abs(event.delta) // 120)
                canvas.yview_scroll(-steps if event.delta > 0 else steps, "units")
            return "break"
        choices = {}
        def show_focused(event):
            top = event.widget.winfo_y()
            height = event.widget.winfo_height()
            offset = canvas.canvasy(0)
            if top < offset or top + height > offset + canvas.winfo_height():
                target = top if top < offset else top + height - canvas.winfo_height()
                canvas.yview_moveto(target / rows.winfo_reqheight())

        for p in sorted(venue.hours):
            v = choices[p] = tk.BooleanVar(value=p in self.slots(sport))
            off, on = self.indicators[None]
            check = tk.Checkbutton(rows, text=p, variable=v, image=off, selectimage=on,
                                   indicatoron=False, compound="left", anchor="w", bg=FROST,
                                   activebackground=FROST_HOVER, selectcolor=FROST, relief="flat",
                                   offrelief="flat", overrelief="flat", bd=0, cursor="hand2", padx=6, pady=3)
            check.pack(fill="x")
            check.bind("<MouseWheel>", scroll)
            check.bind("<FocusIn>", show_focused)
        for widget in (rows, canvas, scrollbar):
            widget.bind("<MouseWheel>", scroll)
        row_height = check.winfo_reqheight()
        canvas.configure(width=max(check.winfo_reqwidth(), round(2.1*self.root.winfo_fpixels("1i"))),
                         height=min(3, len(choices))*row_height,
                         yscrollincrement=row_height)
        rows.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        bar = tk.Frame(content, bg=FROST)
        bar.pack(fill="x", pady=(12, 0))
        error = tk.StringVar()
        def apply():
            selected = [p for p, v in choices.items() if v.get()]
            if not selected:
                error.set("请至少选一场")
                return
            self.selections[self.campus][sport] = selected
            self.anchors[sport].configure(text=self.slot_summary(sport))
            self.dismiss()
        def select_all():
            for variable in choices.values():
                variable.set(True)
        button(bar, "全选", select_all).pack(side="left")
        label(bar, "", 9, color=MUTED, textvariable=error).pack(side="left", padx=4)
        button(bar, "确定", apply, True).pack(side="right")
        content.update_idletasks()
        dlg.place_configure(width=content.winfo_reqwidth()+22)
        full_height = content.winfo_reqheight()+18
        started = time.monotonic()
        def reveal():
            t = min(1, (time.monotonic()-started)/0.18)
            dlg.place_configure(height=max(1, round(full_height*(1-(1-t)**3))))
            self.reveal_job = self.root.after(15, reveal) if t < 1 else None
        reveal()

    def options(self, key):
        panel = self.dropdown(key)
        if panel is None:
            return

        def finish(value):
            self.anchors[key].configure(text=value + "   ▾")
            self.dismiss()

        if key == "bell":
            self.notice_editor(panel)
            return

        panel.place_configure(height=1)
        clock = key == "clock"
        values = ([f"{h:02}:{m:02}" for h in range(24) for m in range(60)]
                  if clock else [f"{m} 分钟" for m in range(1, 61)])
        draft = list(self.hours) if clock else [f"{min(self.minutes, 60)} 分钟"]
        captions = ["开始", "结束"] if clock else [""]
        active = 0
        header = tk.Frame(panel, bg=FROST)
        header.pack(fill="x")
        if not clock:
            search_bar = tk.Frame(panel, bg=FROST)
            search_bar.pack(fill="x", pady=(0, 4))
            label(search_bar, "搜索分钟数", 10).pack(side="left", padx=(0, 6))
            query = tk.StringVar()
            search = ttk.Entry(search_bar, textvariable=query, width=9)
            search.pack(side="left", expand=True, fill="x")
        listing = tk.Frame(panel, bg=FROST)
        listing.pack(fill="x")
        off, on = self.indicators[None]
        style = ttk.Style(panel)
        style.configure("CheckMenu.Treeview", font=(FONT, 11, "bold"), background=FROST,
                        fieldbackground=FROST, borderwidth=0, rowheight=off.height()+4)
        style.map("CheckMenu.Treeview", background=[("selected", FROST_HOVER)], foreground=[("selected", INK)])
        tree = ttk.Treeview(listing, show="tree", height=3, style="CheckMenu.Treeview", selectmode="browse")
        tree.column("#0", width=220, stretch=True)
        tree.pack(side="left", fill="x", expand=True)
        scroll = ttk.Scrollbar(listing, orient="vertical", command=tree.yview)
        scroll.pack(side="right", fill="y")
        tree.configure(yscrollcommand=scroll.set)
        for value in values:
            tree.insert("", "end", iid=value, text=value, image=off)
        selectors = []
        error = tk.StringVar()

        def title(index):
            arrow = "▴" if index == active else "▾"
            return f"{captions[index]}  {draft[index]}   {arrow}".strip()

        def show(index):
            nonlocal active
            tree.item(draft[active], image=off)
            active = index
            value = draft[index]
            tree.item(value, image=on)
            tree.selection_set(value)
            tree.focus(value)
            tree.yview_moveto(max(0, values.index(value)-1)/len(values))
            for n, selector in enumerate(selectors):
                selector.configure(text=title(n))
        for n in range(len(draft)):
            selector = button(header, "", lambda n=n: show(n) if clock else query.set(""))
            selector.pack(side="left", expand=True, fill="x")
            selectors.append(selector)
        show(0)

        def choose(_):
            selection = tree.selection()
            if not clock and selection:
                save.configure(state="normal")
            if selection and selection[0] != draft[active]:
                tree.item(draft[active], image=off)
                draft[active] = selection[0]
                tree.item(draft[active], image=on)
                selectors[active].configure(text=title(active))
                error.set("")
        tree.bind("<<TreeviewSelect>>", choose)
        def apply():
            if not clock and not tree.selection():
                return
            choose(None)
            if clock:
                if draft[0] >= draft[1]:
                    error.set("开始时间须早于结束时间。")
                    return
                self.hours = draft
                finish(" – ".join(draft))
            else:
                self.minutes = int(draft[0].split()[0])
                finish(draft[0])
        tree.bind("<Return>", lambda _: apply())
        bar = tk.Frame(panel, bg=FROST)
        bar.pack(fill="x", pady=(4, 0))
        label(bar, "", 9, color=MUTED, textvariable=error).pack(side="left")
        save = button(bar, "保存", apply, True)
        save.pack(side="right")
        button(bar, "取消", self.dismiss).pack(side="right")
        if not clock:
            def filter_minutes(*_):
                term = query.get().strip().removesuffix("分钟").strip()
                matches = [value for value in values if value.split()[0].startswith(term)]
                tree.selection_remove(*tree.selection())
                tree.set_children("", *matches)
                exact = f"{term} 分钟"
                target = exact if exact in matches else draft[0]
                if target in matches:
                    tree.selection_set(target)
                    tree.focus(target)
                    tree.see(target)
                    choose(None)
                elif matches:
                    tree.yview_moveto(0)
                save.configure(state="normal" if tree.selection() else "disabled")
                error.set("" if matches else "无匹配项（1–60 分钟）")
            query.trace_add("write", filter_minutes)
            search.bind("<Return>", lambda _: apply())
            search.focus_set()
        panel.update_idletasks()
        height = panel.winfo_reqheight()
        started = time.monotonic()
        def reveal():
            t = min(1, (time.monotonic()-started)/0.18)
            panel.place_configure(height=max(1, round(height*(1-(1-t)**3))))
            self.reveal_job = self.root.after(15, reveal) if t < 1 else None
        reveal()

    def notice_summary(self):
        channels = monitor.profile_channels(self.notice)
        return " + ".join(self.channel_names[c] for c in channels) if len(channels) <= 2 else f"已选 {len(channels)} 种"

    def notice_editor(self, panel):
        active = monitor.profile_channels(self.notice)
        selected = {c: tk.BooleanVar(value=c in active) for c in self.channel_names}
        draft = {key: tk.StringVar(value=self.notice["credentials"].get(key, ""))
                 for fields in monitor.CREDENTIAL_FIELDS.values() for key in fields}
        labels = {
            "BARK_DEVICE_KEY": ("设备密钥", "从 iPhone 的 Bark 首页复制设备密钥。"),
            "NTFY_TOPIC": ("主题名", "填写手机 ntfy 已订阅的 ntfy.sh 主题。"),
            "NTFY_TOKEN": ("发布令牌（选填）", "受保护的主题需填写有发布权限的令牌。"),
            "SERVERCHAN_SENDKEY": ("SendKey", "从 Server 酱 Turbo 的 SendKey 页面复制。"),
            "WECOM_WEBHOOK": ("Webhook URL", "从企业微信群的机器人设置复制完整地址。"),
        }
        off, on = self.indicators[None]
        tick_style = dict(indicatoron=False, image=off, selectimage=on, compound="left",
                          selectcolor=FROST, bg=FROST, activebackground=FROST_HOVER, anchor="w",
                          relief="flat", offrelief="flat", overrelief="flat", bd=0, cursor="hand2")
        feedback = tk.StringVar()
        viewport = tk.Frame(panel, bg=FROST)
        viewport.pack(fill="x")
        scale = self.root.winfo_fpixels("1i") / 96
        canvas = tk.Canvas(viewport, width=round(285 * scale), height=round(174 * scale),
                           bg=FROST, bd=0, highlightthickness=0, yscrollincrement=8)
        scroll = ttk.Scrollbar(viewport, command=canvas.yview)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=scroll.set)
        rows = tk.Frame(canvas, bg=FROST)
        window = canvas.create_window(0, 0, anchor="nw", window=rows)
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        rows.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))

        def wheel(event):
            canvas.yview_scroll(-3 if event.delta > 0 else 3, "units")
            return "break"

        def reveal_field(event):
            top = event.widget.winfo_rooty() - rows.winfo_rooty()
            bottom = top + event.widget.winfo_height()
            if top < canvas.canvasy(0):
                canvas.yview_moveto(top / rows.winfo_height())
            elif bottom > canvas.canvasy(canvas.winfo_height()):
                canvas.yview_moveto((bottom - canvas.winfo_height()) / rows.winfo_height())

        for channel, name in self.channel_names.items():
            row = tk.Frame(rows, bg=FROST)
            row.pack(fill="x")
            fields = tk.Frame(row, bg=FROST)
            def toggle(key=channel, area=fields):
                if selected[key].get():
                    area.pack(fill="x", padx=(28, 9))
                else:
                    area.pack_forget()
                feedback.set("")
            tk.Checkbutton(row, text=name, variable=selected[channel], command=toggle,
                           padx=3, pady=4, **tick_style).pack(fill="x")
            for key in monitor.CREDENTIAL_FIELDS[channel]:
                field = tk.Frame(fields, bg=FROST)
                field.pack(fill="x", pady=3)
                label(field, labels[key][0], 10, MUTED).pack(side="left", padx=(0, 10))
                entry = ttk.Entry(field, textvariable=draft[key], show="•")
                entry.pack(side="left", fill="x", expand=True)
                entry.bind("<FocusIn>", reveal_field)
            toggle()
        def bind_wheel(widget):
            widget.bind("<MouseWheel>", wheel)
            for child in widget.winfo_children():
                bind_wheel(child)
        bind_wheel(viewport)
        label(panel, "", 9, color="#a91f30", textvariable=feedback).pack(anchor="w")
        bar = tk.Frame(panel, bg=FROST)
        bar.pack(fill="x")
        def submit(test):
            profile = dict(channels=[c for c in selected if selected[c].get()],
                           credentials={key: var.get().strip() for key, var in draft.items()})
            try:
                for channel in monitor.profile_channels(profile):
                    monitor.validate_credentials(channel, profile["credentials"])
                if test:
                    self.test_notification(profile)
                    return
                monitor.save_notice_profile(PREFS, profile)
            except (ValueError, OSError, RuntimeError) as exc:
                feedback.set(str(exc))
                return
            self.notice = profile
            self.anchors["bell"].configure(text=self.notice_summary() + "   ▾")
            self.dismiss()
            self.detail.set("通知配置已保存：" + self.notice_summary())
        self.draft_test = button(bar, "测试当前配置", lambda: submit(True))
        button(bar, "保存", lambda: submit(False), True).pack(side="right")
        self.draft_test.pack(side="right", padx=8)
        if self.testing_notice:
            self.draft_test.configure(state="disabled")

        def position(_):
            anchor = self.anchors["bell"]
            below = self.root.winfo_height() - (anchor.winfo_rooty() - self.root.winfo_rooty() + anchor.winfo_height())
            above = anchor.winfo_rooty() - self.root.winfo_rooty()
            upward = below < panel.winfo_reqheight() and above > below
            panel.place_configure(rely=0 if upward else 1, anchor="se" if upward else "ne")
        panel.bind("<Configure>", position, add="+")

    def test_notification(self, profile=None):
        if self.testing_notice:
            return
        profile = self.notice if profile is None else profile
        channels = monitor.profile_channels(profile)
        credentials = profile["credentials"].copy()
        venues = "、".join(VENUES[self.campus][s].name for s, var in self.sports.items() if var.get())
        self.testing_notice = True
        self.test_button.configure(text="测试中…", state="disabled")
        if self.open_key == "bell":
            self.draft_test.configure(state="disabled")
        def send():
            self.events.put(monitor.send_test_notification(venues or "场馆提醒", channels, credentials))
        threading.Thread(target=send, daemon=True).start()

    def action(self, action, *, prepared=False):
        if self.proc:
            return
        self.dismiss()
        if action == "bind":
            if not prepared and not messagebox.askokcancel("绑定本人账号", "请解锁桌面，登录电脑微信，只打开一个「厦大体育」小程序窗口。准备好后点确定。"):
                return
        elif not MONITOR_SESSION.is_file():
            messagebox.showinfo("请先绑定账号", "请先点「绑定我的账号」，完成后即可查询。")
            return
        try:
            save_json(PREFS, self.values())
            python = Path(sys.executable).with_name("python.exe")
            self.proc = subprocess.Popen([str(python), "-u", str(ROOT/"monitor.py"), action,
                                          "--preferences", str(PREFS)], cwd=ROOT,
                                         env={**os.environ, "PYTHONIOENCODING":"utf-8"},
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW)
        except (ValueError, OSError) as exc:
            messagebox.showerror("无法启动", str(exc))
            return
        self.mode = action
        self.stopping = False
        self.lines.clear()
        def disable(widget):
            for w in widget.winfo_children():
                if isinstance(w, (tk.Button, tk.Checkbutton)):
                    w.configure(state="disabled")
                disable(w)
        disable(self.body)
        if not self.testing_notice:
            self.test_button.configure(state="normal")
        if action == "run":
            self.main.configure(text="停止监控", command=self.stop, state="normal")
            self.expanded_days.clear()
        self.status.set({"bind":"正在绑定", "run":"正在启动", "inspect":"正在查询"}[action])
        self.detail.set("")
        threading.Thread(target=self.read_output, args=(self.proc,), daemon=True).start()

    def read_output(self, proc):
        with proc.stdout:
            for line in proc.stdout:
                self.events.put(line.rstrip())
        self.events.put(proc.wait())

    def stop(self):
        self.stopping = True
        self.proc.terminate()
        self.status.set("正在停止")
        self.main.configure(state="disabled")

    def binding_help(self):
        details = "\n".join(self.lines)
        heading = "账号绑定未完成"
        if "mini_program_window_not_unique_or_not_open" in details:
            heading = "请只保留一个「厦大体育」窗口"
        elif "desktop_locked" in details or "foreground_activation_failed" in details:
            heading = "请解锁桌面，并将「厦大体育」切到前台"
        dlg = self.dialog("账号绑定帮助")
        label(dlg, heading, 13).pack(anchor="w")
        for line in ("1. 在运行场馆提醒的电脑上登录微信。",
                     "2. 搜索「厦大体育」，打开小程序并登录本人账号。",
                     "3. 保留一个小程序窗口，回到这里点「重新绑定」。"):
            label(dlg, line, 10).pack(anchor="w", pady=(5, 0))
        bar = tk.Frame(dlg, bg=BG)
        bar.pack(fill="x", pady=(12, 0))
        def play():
            try:
                os.startfile(ROOT / "windows" / "账号绑定演示.mp4")
            except OSError:
                messagebox.showinfo("播放演示", "请使用视频播放器打开项目 windows 文件夹内的「账号绑定演示.mp4」。", parent=dlg)
        def retry():
            dlg.destroy()
            self.action("bind", prepared=True)
        button(bar, "观看步骤演示", play).pack(side="left")
        button(bar, "重新绑定", retry, True).pack(side="right")

    def tick(self):
        while not self.events.empty():
            item = self.events.get()
            if isinstance(item, dict):
                self.testing_notice = False
                self.test_button.configure(text="测试通知", state="normal")
                if self.open_key == "bell":
                    self.draft_test.configure(state="normal")
                results = [f"{self.channel_names[ch]}：{'已受理' if ok else '发送失败'}" for ch, ok in item.items()]
                messagebox.showinfo("测试通知结果", "\n".join(results), parent=self.root)
                continue
            if isinstance(item, str):
                self.lines.append(item)
                if self.mode == "run":
                    if "监控已启动" in item:
                        self.status.set("监控中")
                    if item.startswith("GUI_CHECK "):
                        self.snapshot = json.loads(item.removeprefix("GUI_CHECK "))
                        self.render_results()
                continue
            self.proc = None
            if self.logout_pending:
                self.logout_pending = False
                self.status.set("已停止")
                self.logout()
                continue
            self.status.set("已停止" if self.stopping else "尚未启动")
            self.detail.set("")
            self.draw()
            if self.mode == "bind" and item and not self.stopping:
                self.binding_help()
            elif self.mode == "inspect" or (item and not self.stopping):
                dlg = self.dialog("查询结果" if self.mode == "inspect" else "操作失败")
                box = tk.Text(dlg, width=68, height=18, wrap="word", padx=8, pady=8)
                box.pack()
                lines = [re.sub(r"^\d{4}-\d\d-\d\d \S+ (?:INFO|WARNING|ERROR) ", "", line)
                         for line in self.lines if "使用 HTTP 后台查询" not in line]
                box.insert("1.0", "\n".join(lines).strip() or "没有返回结果。")
                box.configure(state="disabled")
                button(dlg, "关闭", dlg.destroy).pack(anchor="e", pady=(8, 0))
            elif self.mode == "bind":
                note = "账号已绑定，可以开始监控。"
                if any("厦大体育窗口仍打开" in line for line in self.lines):
                    note += "厦大体育窗口仍打开，请手动关闭。"
                self.detail.set(note)
        if self.proc and self.mode == "run" and not self.stopping and self.status.get() != "正在启动":
            current = monitor.now().strftime("%H:%M")
            state = "监控中" if self.hours[0] <= current <= self.hours[1] else "等待中 · " + self.hours[0] + " 开始检查"
            if state != self.status.get():
                self.status.set(state)
        self.tick_job = self.root.after(180, self.tick)

    def close(self):
        if self.proc:
            if not messagebox.askokcancel("退出场馆提醒", "退出将结束当前任务。确定退出吗？"):
                return
            self.proc.terminate()
            self.proc.wait()
        try:
            save_json(PREFS, self.values())
        except ValueError:
            pass
        except OSError as exc:
            messagebox.showerror("设置未保存", str(exc))
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    try:
        checking = sys.argv[1:] == ["--check-ui"]
        if checking:
            root.withdraw()
        app = App(root)
        if checking:
            root.update_idletasks()
            root.destroy()
        else:
            root.mainloop()
    except Exception as error:
        messagebox.showerror("场馆提醒启动失败", str(error), parent=root)
        sys.exit(1)
