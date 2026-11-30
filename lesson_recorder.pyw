# -*- coding: utf-8 -*-
"""הקלטת שיעור – החלון. הפעלה: לחיצה כפולה על "הקלטת שיעור" בשולחן העבודה."""
import os, sys, json, math, time, queue, ctypes, shutil, traceback, collections, webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tkinter as tk
from tkinter import messagebox, filedialog

import lesson_core as core

SETTINGS = os.path.join(core.WORK_ROOT, 'settings.json')
RLM = '‏'   # סימן כיוון: שומר סימני פיסוק בסוף משפט עברי בצד הנכון

BG, CARD, INK, MUTED, LINE = '#EEF0F6', '#FFFFFF', '#171B2E', '#687086', '#E1E4EE'
ACCENT, ACCENT_H, ACCENT_SOFT, ACCENT_SOFT_H = '#4338CA', '#3730A3', '#EEF0FF', '#E0E3FF'
AMBER, AMBER_H = '#B7791F', '#946200'
SOFT, SOFT_H = '#F1F3F8', '#E5E8F0'
GREEN, GREEN_H, GREEN_SOFT = '#15803D', '#116530', '#EAF6EE'
RED, RED_H = '#E5484D', '#C9363B'
BLUE, BLUE_H = ACCENT, ACCENT_H
HOVER, OFF, DISABLED = '#F6F7FB', '#CDD2DE', '#B3B9C8'
F, FB, FL = 'Segoe UI', 'Segoe UI Semibold', 'Segoe UI Light'
_FONTS = {}


def font_px(spec, text):
    """רוחב טקסט בפיקסלים (למרכוז טקסט עם סמל בכפתור)."""
    import tkinter.font as tkf
    if spec not in _FONTS:
        _FONTS[spec] = tkf.Font(family=spec[0], size=spec[1])
    return _FONTS[spec].measure(text)


def mix(c1, c2, t):
    """ערבוב שני צבעים: t=0 הראשון, t=1 השני."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return '#%02x%02x%02x' % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def keep_awake(on):
    """מונע מהמחשב להירדם באמצע שיעור."""
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))
    except Exception:
        pass


def load_settings():
    try:
        with open(SETTINGS, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d):
    try:
        with open(SETTINGS, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:
        pass


def rrect(c, x1, y1, x2, y2, r, **kw):
    r = max(1, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


# ---------- רכיבים ----------

class RoundCard(tk.Canvas):
    """כרטיס עם פינות מעוגלות. התוכן נכנס ל-self.inner, והגובה מתעדכן לבד לפי התוכן."""

    def __init__(self, master, s, pad=12, padx=None, radius=16, fill=CARD, outline=LINE):
        super().__init__(master, width=int(40 * s), height=int(20 * s), bg=master['bg'], highlightthickness=0, bd=0)
        self.s, self.fill, self.outline, self.radius = s, fill, outline, radius
        self.px, self.py = int((pad if padx is None else padx) * s), int(pad * s)
        self.inner = tk.Frame(self, bg=fill)
        self.win = self.create_window(self.px, self.py, window=self.inner, anchor='nw')
        self.bind('<Configure>', self._on_canvas)
        self.inner.bind('<Configure>', self._on_inner)

    def _on_canvas(self, e):
        self.itemconfig(self.win, width=max(1, e.width - 2 * self.px))
        self.redraw()

    def _on_inner(self, e):
        h = self.inner.winfo_reqheight() + 2 * self.py
        if h != int(float(self['height'])):
            self.config(height=h)
        self.redraw()

    def set_outline(self, color):
        self.outline = color
        self.redraw()

    def redraw(self):
        self.delete('shape')
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        rrect(self, 1, 1, w - 1, h - 1, self.radius * self.s, fill=self.fill, outline=self.outline,
              width=max(1, round(self.s)), tags='shape')
        self.tag_lower('shape')


class RoundButton(tk.Canvas):
    def __init__(self, master, s, text, color, hover, command, height=52, size=14, fg='white', border=None,
                 icon=None, pill=False):
        # width קטן: הרוחב בפועל נקבע לפי fill/expand, ולא לפי ברירת המחדל של Canvas שמנפחת את החלון
        super().__init__(master, width=int(40 * s), height=int(height * s), bg=master['bg'],
                         highlightthickness=0, bd=0, cursor='hand2')
        self.s, self.text, self.color, self.hover_c, self.fg = s, text, color, hover, fg
        self.size, self.command, self.border, self.icon, self.pill = size, command, border, icon, pill
        self.enabled, self.hover, self.pressed = True, False, False
        self.bind('<Configure>', lambda e: self.draw())
        self.bind('<Enter>', lambda e: self._h(True))
        self.bind('<Leave>', lambda e: self._h(False))
        self.bind('<ButtonPress-1>', self._press)
        self.bind('<ButtonRelease-1>', self._release)

    def _press(self, e):
        if self.enabled:
            self.pressed = True          # משוב לחיצה: הכפתור "שוקע" מעט
            self.draw()

    def _release(self, e):
        was = self.pressed
        self.pressed = False
        self.draw()
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        if was and inside and self.enabled and self.command:
            self.command()

    def _h(self, v):
        self.hover = v
        self.draw()

    def set(self, text=None, color=None, hover=None, enabled=None, icon='keep', fg=None, border='keep'):
        if text is not None:
            self.text = text
        if color is not None:
            self.color = color
        if hover is not None:
            self.hover_c = hover
        if icon != 'keep':
            self.icon = icon
        if fg is not None:
            self.fg = fg
        if border != 'keep':
            self.border = border
        if enabled is not None:
            self.enabled = enabled
            self.config(cursor='hand2' if enabled else 'arrow')
        self.draw()

    def draw(self):
        self.delete('all')
        w, h, s = self.winfo_width(), self.winfo_height(), self.s
        if w < 4:
            return
        col = (self.hover_c if self.hover else self.color) if self.enabled else mix(DISABLED, '#FFFFFF', 0.35)
        k = 1.5 * s if self.pressed else 0          # כמו scale(0.97) באתר
        r = (h / 2) if self.pill else 12 * s
        rrect(self, 1 + k, 1 + k, w - 1 - k, h - 1 - k, r - k, fill=col, outline=self.border or col,
              width=max(1, round(s)))
        fg = self.fg if self.enabled else ('white' if self.fg == 'white' else DISABLED)
        spec = (FB, self.size)
        tw = font_px(spec, self.text)
        isz = self.size * 1.05 * s if self.icon else 0
        gap = 9 * s if self.icon else 0
        x0 = w / 2 - (tw + gap + isz) / 2                  # טקסט משמאל, הסמל מימינו (מימין לשמאל)
        self.create_text(x0 + tw / 2, h / 2, text=self.text, fill=fg, font=spec)
        if self.icon:
            self._icon(x0 + tw + gap + isz / 2, h / 2, isz, fg)

    def _icon(self, cx, cy, a, fg):
        if self.icon == 'rec':
            r = a * 0.4
            self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fg, outline=fg)
        elif self.icon == 'pause':
            bw = a * 0.24
            for dx in (-a * 0.2, a * 0.2):
                rrect(self, cx + dx - bw / 2, cy - a * 0.38, cx + dx + bw / 2, cy + a * 0.38, bw / 2, fill=fg, outline=fg)
        elif self.icon == 'play':
            self.create_polygon(cx - a * 0.3, cy - a * 0.4, cx - a * 0.3, cy + a * 0.4, cx + a * 0.4, cy,
                                fill=fg, outline=fg, joinstyle='round')
        elif self.icon == 'stop':
            q = a * 0.34
            rrect(self, cx - q, cy - q, cx + q, cy + q, q * 0.35, fill=fg, outline=fg)


class Switch(tk.Canvas):
    def __init__(self, master, s, value, command):
        super().__init__(master, width=int(46 * s), height=int(26 * s), bg=master['bg'],
                         highlightthickness=0, bd=0, cursor='hand2')
        self.s, self.value, self.command, self.enabled = s, value, command, True
        self.pos = 1.0 if value else 0.0          # 0 = כבוי, 1 = פועל; זז בהדרגה בלחיצה
        self.bind('<Button-1>', lambda e: self.toggle())
        self.draw()

    def draw(self):
        self.delete('all')
        w, h, s = int(self['width']), int(self['height']), self.s
        col = mix(OFF, ACCENT, self.pos) if self.enabled else '#E4E7EE'
        rrect(self, 1, 1, w - 1, h - 1, h / 2, fill=col, outline=col)
        pad = 3 * s
        d = h - 2 * pad
        x = (w - pad - d) + ((pad) - (w - pad - d)) * self.pos   # מימין לשמאל: "פועל" = העיגול בצד שמאל
        self.create_oval(x, pad, x + d, pad + d, fill='white', outline='white')

    def _animate(self):
        target = 1.0 if self.value else 0.0
        if abs(self.pos - target) < 0.01:
            self.pos = target
            self.draw()
            return
        self.pos += (target - self.pos) * 0.45
        self.draw()
        self.after(16, self._animate)

    def toggle(self):
        if not self.enabled:
            return
        self.value = not self.value
        self._animate()
        self.command(self.value)

    def set_enabled(self, en):
        self.enabled = en
        self.config(cursor='hand2' if en else 'arrow')
        self.pos = 1.0 if self.value else 0.0
        self.draw()


class Tile(tk.Canvas):
    """כרטיס קורס שלוחצים עליו."""

    def __init__(self, master, s, text, on_click):
        super().__init__(master, width=int(40 * s), height=int(46 * s), bg=master['bg'],
                         highlightthickness=0, bd=0, cursor='hand2')
        self.s, self.text, self.selected, self.enabled, self.hover = s, text, False, True, False
        self.bind('<Configure>', lambda e: self.style())
        self.bind('<Button-1>', lambda e: self.enabled and on_click(text))
        self.bind('<Enter>', lambda e: self._h(True))
        self.bind('<Leave>', lambda e: self._h(False))

    def _h(self, v):
        self.hover = v
        self.style()

    def style(self):
        self.delete('all')
        w, h, s = self.winfo_width(), self.winfo_height(), self.s
        self.config(cursor='hand2' if self.enabled else 'arrow')
        if w < 10:
            return
        if self.selected:
            fill, line, lw = ACCENT_SOFT, ACCENT, max(1, round(1.5 * s))
        else:
            fill, line, lw = (HOVER if (self.hover and self.enabled) else CARD), LINE, max(1, round(s))
        rrect(self, 1, 1, w - 1, h - 1, 12 * s, fill=fill, outline=line, width=lw)
        r, cx, cy = 7 * s, w - 17 * s, h / 2
        if self.selected:
            self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=ACCENT, outline=ACCENT)
            self.create_line(cx - r * 0.45, cy, cx - r * 0.1, cy + r * 0.38, cx + r * 0.5, cy - r * 0.35,
                             fill='white', width=max(1.5, 1.6 * s), capstyle='round', joinstyle='round')
        else:
            self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fill, outline=OFF if self.enabled else LINE,
                             width=max(1, 1.4 * s))
        fg = INK if (self.enabled or self.selected) else DISABLED
        self.create_text(w - 31 * s, cy, text=self.text, anchor='e', justify='right', width=w - 44 * s, fill=fg,
                         font=(FB if self.selected else F, 10))


# ---------- החלון ----------

class App:
    def __init__(self, root):
        self.root = root
        self.rec = self.pipe = None
        self.bg = None          # עיבוד של שיעור קודם שלא הסתיים
        self.bg_queue = []
        self.settings = load_settings()
        self.levels = collections.deque([0.0] * 46, maxlen=46)
        self.pulse = 0
        self.just_done = False
        self.after_done = False        # מסך סיום: מחכים ללחיצה על "שיעור חדש"
        self.cmds = queue.Queue()      # פקודות מהתצוגה החיה (השהה / המשך / סיים)
        s = self.s = root.winfo_fpixels('1i') / 96.0
        P = lambda v: int(v * s)

        root.title('הקלטת שיעור')
        root.configure(bg=BG)
        root.resizable(False, False)
        ico = os.path.join(core.APP_DIR, 'icon.ico')
        if os.path.exists(ico):
            try:
                root.iconbitmap(ico)
            except Exception:
                pass

        # כותרת: בהירה, עם סימן ההקלטה ומספר הגרסה (כך רואים אם המחשב התעדכן)
        head = tk.Frame(root, bg=BG, padx=P(22), pady=P(14))
        head.pack(fill='x')
        ic = tk.Canvas(head, width=P(40), height=P(40), bg=BG, highlightthickness=0)
        ic.pack(side='right')
        ic.create_oval(P(2), P(2), P(38), P(38), fill=mix(RED, '#FFFFFF', 0.82), outline='')
        ic.create_oval(P(10), P(10), P(30), P(30), fill=RED, outline='')
        ht = tk.Frame(head, bg=BG)
        ht.pack(side='right', padx=(0, P(10)))
        tk.Label(ht, text='הקלטת שיעור', font=(FB, 16), bg=BG, fg=INK).pack(anchor='e')
        tk.Label(ht, text='תמלול חי, סיכום ועוזר לכל שיעור בזום', font=(F, 9), bg=BG, fg=MUTED).pack(anchor='e')
        self.ver_lbl = tk.Label(head, text='גרסה ' + core.app_version(), font=(F, 8), bg=BG, fg=MUTED)
        self.ver_lbl.pack(side='left', anchor='n', pady=(P(4), 0))

        body = tk.Frame(root, bg=BG, padx=P(20), pady=P(2))
        body.pack(fill='both', expand=True)
        tk.Frame(body, bg=BG, width=P(400), height=0).pack()   # רוחב קבוע

        # קורסים
        self.sem = self.settings.get('semester')
        if not self.sem or not os.path.isdir(self.sem):
            self.sem = core.SEMESTER_DIR
        self.q_lbl = tk.Label(body, text='איזה שיעור?' + RLM, font=(FB, 11), bg=BG, fg=INK)
        self.q_lbl.pack(anchor='e', pady=(0, P(6)))
        self.topic_lbl = tk.Label(body, text='', font=(F, 10), bg=BG, fg=MUTED)
        self.tiles_box = tk.Frame(body, bg=BG)
        self.tiles_box.pack(fill='x')
        self.tiles_box.columnconfigure(0, weight=1, uniform='c')
        self.tiles_box.columnconfigure(1, weight=1, uniform='c')
        self.tiles = {}
        self.course = None
        self.newc = RoundCard(body, s, pad=5, padx=6, radius=12)
        self.newc.pack(fill='x', pady=(P(2), 0))
        self.cph = 'חיפוש או קורס חדש…' + RLM
        self.add_btn = RoundButton(self.newc.inner, s, '+ קורס חדש', ACCENT, ACCENT_H, self.add_course, height=34,
                                   size=10)
        self.add_btn.config(width=P(110))
        self.add_btn.pack(side='left')
        self.cent = tk.Entry(self.newc.inner, justify='right', font=(F, 11), relief='flat', bd=0, bg=CARD, fg=MUTED,
                             insertbackground=INK)
        self.cent.pack(side='right', fill='x', expand=True, padx=(0, P(8)))
        self.cent.insert(0, self.cph)
        self.cent.bind('<FocusIn>', lambda e: self._cph(True))
        self.cent.bind('<FocusOut>', lambda e: self._cph(False))
        self.cent.bind('<KeyRelease>', lambda e: e.keysym != 'Return' and self.refresh_courses(self.course_text()))
        self.cent.bind('<Return>', lambda e: self.add_course())
        self.dest_lbl = tk.Label(body, text='', font=(F, 9), bg=BG, fg=ACCENT, cursor='hand2', anchor='e', justify='right')
        self.dest_lbl.pack(fill='x', pady=(P(5), 0))
        self.dest_lbl.config(wraplength=P(400))
        self.dest_lbl.bind('<Button-1>', lambda e: self.open_dest())
        self.cent.bind('<FocusIn>', lambda e: self.newc.set_outline(ACCENT), add='+')
        self.cent.bind('<FocusOut>', lambda e: self.newc.set_outline(LINE), add='+')

        # מתגים
        self.opts = RoundCard(body, s, pad=4, padx=4)
        self.opts.pack(fill='x', pady=(P(10), 0))
        opts = self.opts.inner
        self.mic_sw = self._switch_row(opts, 'להקליט גם אותי', 'המיקרופון שלך, גם כשאתה על השתק בזום',
                                       self.settings.get('mic', True), self.on_mic)
        tk.Frame(opts, bg=LINE, height=max(1, round(s))).pack(fill='x', padx=P(10))
        self.ai = core.ai_ready()
        self.live_sw = self._switch_row(opts, 'עוזר חכם',
                                        'מתקן את התמליל, סיכום חי והצלבה עם חומר הקורס' if self.ai else
                                        'זמין עם Claude או מפתח Gemini. בינתיים: תמליל חי ותמליל מלא בסוף',
                                        self.settings.get('live', True) and self.ai, self.on_live)
        if not self.ai:
            self.live_sw.set_enabled(False)

        # נושא
        self.ph = 'נושא השיעור (לא חובה)'
        ef = self.ef = RoundCard(body, s, pad=10, padx=14, radius=12)
        ef.pack(fill='x', pady=(P(10), 0))
        self.topic = tk.Entry(ef.inner, justify='right', font=(F, 11), relief='flat', bd=0, bg=CARD, fg=MUTED,
                              insertbackground=INK)
        self.topic.pack(fill='x')
        self.topic.insert(0, self.ph)
        self.topic.bind('<FocusIn>', self._ph_in)
        self.topic.bind('<FocusOut>', self._ph_out)
        self.topic.bind('<FocusIn>', lambda e: self.ef.set_outline(ACCENT), add='+')
        self.topic.bind('<FocusOut>', lambda e: self.ef.set_outline(LINE), add='+')

        # כפתור ראשי
        self.btn = RoundButton(body, s, 'התחל הקלטה', RED, RED_H, self.toggle, height=56, size=14, icon='rec',
                               pill=True)
        self.btn.pack(fill='x', pady=(P(14), 0))

        # כרטיס חי (מופיע מתחילת ההקלטה)
        self.live_card = RoundCard(body, s, pad=16, radius=20)
        card = self.live_card.inner
        top = tk.Frame(card, bg=CARD)
        top.pack(fill='x')
        self.timer = tk.Label(top, text='00:00:00', font=(FL, 28), bg=CARD, fg=INK)
        self.timer.pack(side='left')
        st = tk.Frame(top, bg=CARD)
        st.pack(side='right', pady=P(10))
        self.state_dot = tk.Canvas(st, width=P(12), height=P(12), bg=CARD, highlightthickness=0)
        self.state_dot.pack(side='right', padx=(P(6), 0))
        self.state_lbl = tk.Label(st, text='מקליט', font=(FB, 11), bg=CARD, fg=RED)
        self.state_lbl.pack(side='right')
        self.where_lbl = tk.Label(card, text='', font=(F, 9), bg=CARD, fg=ACCENT, cursor='hand2', anchor='e',
                                  justify='right')
        self.where_lbl.pack(fill='x')
        self.where_lbl.config(wraplength=P(360))
        self.where_lbl.bind('<Button-1>', lambda e: self.open_where())
        self.meter = tk.Canvas(card, width=P(40), height=P(40), bg=CARD, highlightthickness=0)
        self.meter.pack(fill='x', pady=(P(6), P(4)))
        # שליטה בהקלטה: סיום, השהיה, ומחיקה (כשהתחילו בטעות)
        self.ctrl = tk.Frame(card, bg=CARD)
        self.ctrl.pack(fill='x', pady=(P(4), P(2)))
        self.stop_btn = RoundButton(self.ctrl, s, 'סיים שיעור', RED, RED_H, self.finish, height=46, size=12,
                                    icon='stop', pill=True)
        self.stop_btn.pack(side='right', fill='x', expand=True)
        self.pause_btn = RoundButton(self.ctrl, s, 'השהה', SOFT, SOFT_H, self.toggle_pause, height=46, size=12,
                                     fg=INK, border=LINE, icon='pause', pill=True)
        self.pause_btn.pack(side='right', fill='x', expand=True, padx=(0, P(8)))
        self.discard_lbl = tk.Label(card, text='התחלתי בטעות – בטל ומחק את ההקלטה', font=(F, 9, 'underline'),
                                    bg=CARD, fg=MUTED, cursor='hand2')
        self.discard_lbl.pack(anchor='e', pady=(P(6), 0))
        self.discard_lbl.bind('<Button-1>', lambda e: self.discard())
        self.steps = tk.Canvas(card, width=P(40), height=P(40), bg=CARD, highlightthickness=0)
        self.steps.pack(fill='x', pady=(P(4), 0))
        self.steps.bind('<Configure>', lambda e: self.draw_steps(self._step, self._step_err))
        self._step, self._step_err = 0, False
        self.status = tk.Label(card, text='', font=(F, 10), bg=CARD, fg=MUTED, justify='right', anchor='e')
        self.status.pack(fill='x', pady=(P(6), 0))
        self.status.config(wraplength=P(360))   # רוחב קבוע: רוחב התוכן פחות השוליים של הכרטיס
        self.view_btn = RoundButton(card, s, 'תצוגה חיה: תמליל וסיכום', ACCENT_SOFT, ACCENT_SOFT_H, self.open_view,
                                    height=42, size=11, fg=ACCENT)
        self.view_btn.pack(fill='x', pady=(P(10), 0))
        self.done_row = tk.Frame(card, bg=CARD)
        self.open_sum = RoundButton(self.done_row, s, 'פתח את הסיכום', ACCENT, ACCENT_H,
                                    lambda: self._open(self.pipe and self.pipe.summary_path()), height=42, size=11)
        self.open_sum.pack(side='right', fill='x', expand=True)
        self.open_dir = RoundButton(self.done_row, s, 'פתח תיקייה', SOFT, SOFT_H,
                                    lambda: self._open(self.pipe and self.pipe.lesson_dir), height=42, size=11,
                                    fg=INK, border=LINE)
        self.open_dir.pack(side='right', fill='x', expand=True, padx=(0, P(8)))
        self.del_lbl = tk.Label(card, text='מחק את השיעור הזה', font=(F, 9, 'underline'), bg=CARD, fg=MUTED,
                                cursor='hand2')
        self.del_lbl.bind('<Button-1>', lambda e: self.delete_lesson())

        self.bg_status = tk.Label(body, text='', font=(F, 9), bg=BG, fg=MUTED, justify='right', anchor='e')
        self.bg_status.pack(fill='x', pady=(P(6), 0))
        self.bg_status.config(wraplength=P(400))

        # שורה תחתונה
        self.sem_lbl = tk.Label(body, text='', font=(F, 8), bg=BG, fg=MUTED, cursor='hand2')
        self.sem_lbl.pack(anchor='e', pady=(P(4), 0))
        self.sem_lbl.bind('<Button-1>', lambda e: self.pick_semester())

        self.refresh_courses()
        root.protocol('WM_DELETE_WINDOW', self.on_close)

        try:
            self.server = core.LiveServer(self.state, ask=self.ask, mark=self.mark, control=self.control)
        except Exception:
            core.log('live server failed: ' + traceback.format_exc())
            self.server = None

        problems = core.check_setup()
        if problems:
            self.show_card()
            self.status.config(text='חסר במחשב הזה:\n' + '\n'.join(problems), fg=RED)
            if any('Claude' not in p for p in problems):
                self.btn.set(enabled=False)
        root.after(300, self.first_run)
        root.after(500, self.check_pending)
        self.tick()
        # עדכון אוטומטי: "עליתי בהצלחה" (המפעיל מחכה לזה לפני שהוא מאשר גרסה חדשה), והודעה אם התוכנה עודכנה
        core.write_startup_ok()
        note = core.take_update_note()
        if note:
            self.bg_status.config(text=note, fg=GREEN)

    # ---------- בניית רכיבים ----------

    def _switch_row(self, parent, title, sub, value, command):
        P = lambda v: int(v * self.s)
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill='x', padx=P(10), pady=P(8))
        sw = Switch(row, self.s, value, command)
        sw.pack(side='right')
        txt = tk.Frame(row, bg=CARD)
        txt.pack(side='right', fill='x', expand=True, padx=(0, P(10)))
        t = tk.Label(txt, text=title, font=(FB, 11), bg=CARD, fg=INK, cursor='hand2')
        t.pack(anchor='e')
        tk.Label(txt, text=sub, font=(F, 9), bg=CARD, fg=MUTED).pack(anchor='e')
        t.bind('<Button-1>', lambda e: sw.toggle())
        return sw

    def _ph_in(self, e):
        if self.topic.get() == self.ph:
            self.topic.delete(0, 'end')
            self.topic.config(fg=INK)

    def _ph_out(self, e):
        if not self.topic.get().strip():
            self.topic.delete(0, 'end')
            self.topic.insert(0, self.ph)
            self.topic.config(fg=MUTED)

    def topic_text(self):
        t = self.topic.get().strip()
        return '' if t == self.ph else t

    def collapse(self, on, meta=None):
        """בזמן שיעור: רשימת הקורסים ושדה הנושא מתקפלים לשורה אחת, כדי שהחלון לא יגלוש מהמסך."""
        P = lambda v: int(v * self.s)
        if on:
            self.tiles_box.pack_forget()
            self.newc.pack_forget()
            self.ef.pack_forget()
            self.sem_lbl.pack_forget()
            self.dest_lbl.pack_forget()
            self.q_lbl.config(text=meta['course'], font=(FB, 15))
            if meta.get('topic'):
                self.topic_lbl.config(text=meta['topic'])
                self.topic_lbl.pack(anchor='e', after=self.q_lbl)
        else:
            self.topic_lbl.pack_forget()
            self.q_lbl.config(text='איזה שיעור?' + RLM, font=(FB, 12))
            self.tiles_box.pack(fill='x', after=self.q_lbl)
            self.newc.pack(fill='x', pady=(P(2), 0), after=self.tiles_box)
            self.dest_lbl.pack(fill='x', pady=(P(5), 0), after=self.newc)
            self.ef.pack(fill='x', pady=(P(12), 0), after=self.opts)
            self.sem_lbl.pack(anchor='e', pady=(P(4), 0), after=self.bg_status)

    def show_card(self):
        if not self.live_card.winfo_ismapped():
            self.live_card.pack(fill='x', pady=(int(12 * self.s), 0), before=self.bg_status)

    # ---------- קורסים ותיקייה ----------

    def refresh_courses(self, flt=''):
        for w in self.tiles_box.winfo_children():
            w.destroy()
        self.courses = core.courses(self.sem) if self.sem else []
        self.tiles = {}
        g = int(3 * self.s)
        recent = [c for c in self.settings.get('recent', []) if c in self.courses]
        order = recent + [c for c in self.courses if c not in recent]
        if flt:
            order = [c for c in order if flt.strip() in c]
        shown = order[:4]                       # עד 4 כפתורים – שהחלון לא יגלוש גם במסך קטן
        if self.course in self.courses and self.course not in shown and not flt:
            shown = [self.course] + shown[:3]
        for i, c in enumerate(shown):
            t = Tile(self.tiles_box, self.s, c, self.select_course)
            col = 1 - i % 2                      # מימין לשמאל: הראשון בעמודה הימנית
            t.grid(row=i // 2, column=col, sticky='nsew', pady=(0, 2 * g),
                   padx=(g, 0) if col == 1 else (0, g))
            self.tiles[c] = t
        parts = os.path.normpath(self.sem).split(os.sep) if self.sem else []
        self.sem_lbl.config(text=(f'הקורסים מתוך התיקייה "{parts[-1]}"   (לשינוי – לחצו כאן)') if self.sem
                            else 'עוד לא נבחרה תיקייה ראשית לקורסים – לחצו כאן')
        last = self.course or self.settings.get('course')
        self.course = None
        if last in self.tiles:
            self.select_course(last)
        else:
            for t in self.tiles.values():
                t.style()
        if not self.courses:
            self.bg_status.config(text='אין עדיין קורסים. כתבו שם של קורס ולחצו "+ קורס חדש".', fg=MUTED)

    def dest_text(self):
        if not self.course or not self.sem:
            return ''
        sub = core.lessons_sub()
        parts = [os.path.basename(os.path.normpath(self.sem)), self.course] + ([sub] if sub else [])
        return 'השיעורים נשמרים ב: ' + ' › '.join(parts)

    def open_dest(self):
        if self.course and self.sem:
            sub = core.lessons_sub()
            d = os.path.join(self.sem, self.course, sub) if sub else os.path.join(self.sem, self.course)
            self._open(d if os.path.isdir(d) else os.path.join(self.sem, self.course))

    def open_where(self):
        pipe = self.pipe
        if pipe is not None:
            self._open(pipe.lesson_dir if pipe.lesson_dir and os.path.isdir(pipe.lesson_dir)
                       else core.lesson_where(pipe.meta)[1])

    def show_where(self):
        pipe = self.pipe
        if pipe is None:
            return
        txt = core.lesson_where(pipe.meta)[0]
        self.where_lbl.config(text=('נשמר ב: ' if pipe.finished and pipe.ok else 'יישמר ב: ') + txt)

    def select_course(self, c):
        self.course = c
        rec = [x for x in self.settings.get('recent', []) if x != c]
        self.settings['recent'] = ([c] + rec)[:12]
        for name, t in self.tiles.items():
            t.selected = (name == c)
            t.style()
        self.dest_lbl.config(text=self.dest_text())

    def set_tiles_enabled(self, en):
        for t in self.tiles.values():
            t.enabled = en
            t.style()
        self.cent.config(state='normal' if en else 'disabled')
        self.add_btn.set(enabled=en)

    def _cph(self, focus):
        if focus and self.cent.get() == self.cph:
            self.cent.delete(0, 'end')
            self.cent.config(fg=INK)
        elif not focus and not self.cent.get().strip():
            self.cent.delete(0, 'end')
            self.cent.insert(0, self.cph)
            self.cent.config(fg=MUTED)

    def course_text(self):
        t = self.cent.get().strip()
        return '' if t == self.cph else t

    def add_course(self):
        """מה שהוקלד: קורס קיים ← בוחרים בו; שם דומה לקיים ← שואלים; אחרת ← יוצרים תיקייה חדשה."""
        name = ' '.join(self.course_text().split())
        if not name:
            self.cent.focus_set()
            return False
        if not self.sem or not os.path.isdir(self.sem):
            self.first_pick()
            if not self.sem or not os.path.isdir(self.sem):
                return False
        allc = core.courses(self.sem)
        exact = [c for c in allc if c == name]
        if exact:
            chosen = exact[0]
        else:
            sim = core.similar_course(name, allc)
            if sim and messagebox.askyesno('הקלטת שיעור', f'כבר יש קורס בשם "{sim}".\nהתכוונת אליו?' + RLM):
                chosen = sim
            else:
                try:
                    chosen = core.create_course(self.sem, name)
                except Exception as e:
                    messagebox.showinfo('הקלטת שיעור', f'לא הצלחתי ליצור את הקורס: {e}')
                    return False
                self.bg_status.config(text=f'נוצרה תיקייה לקורס "{chosen}". אפשר לשים בה סילבוס ומאמרים, והעוזר ישתמש בהם.',
                                      fg=GREEN)
        self.cent.delete(0, 'end')
        self.course = chosen
        self.refresh_courses()
        self.select_course(chosen)
        self.root.focus_set()
        return True

    def first_run(self):
        if core.profile() is None:
            self.ask_profile()
        if not self.settings.get('semester') and not self.courses:
            self.first_pick()

    def ask_profile(self):
        """היכרות ראשונה: השם (לסימון הדובר מהמיקרופון), מה לומד/ת, ולשון זכר/נקבה לניסוחים."""
        P = lambda v: int(v * self.s)
        d = tk.Toplevel(self.root, bg=BG, padx=P(22), pady=P(18))
        d.title('היכרות')
        d.resizable(False, False)
        d.transient(self.root)
        d.grab_set()
        tk.Label(d, text='שלום! כמה פרטים, פעם אחת בלבד', font=(FB, 14), bg=BG, fg=INK).pack(anchor='e')
        try:
            d.iconbitmap(os.path.join(core.APP_DIR, 'icon.ico'))
        except Exception:
            pass
        tk.Label(d, text='כך הסיכומים והעוזר יפנו בצורה הנכונה, והתוכנה תזהה מתי את/ה מדבר/ת', font=(F, 9), bg=BG,
                 fg=MUTED).pack(anchor='e', pady=(0, P(12)))
        fields = {}
        for key, label, ph in (('name', 'השם הפרטי', ''), ('about', 'מה את/ה לומד/ת', 'למשל: סטודנטית שנה א\' לפסיכולוגיה')):
            tk.Label(d, text=label, font=(FB, 11), bg=BG, fg=INK).pack(anchor='e')
            e = tk.Entry(d, justify='right', font=(F, 12), relief='solid', bd=1, width=30)
            e.pack(fill='x', pady=(P(3), P(10)), ipady=P(3))
            if ph:
                tk.Label(d, text=ph, font=(F, 9), bg=BG, fg=MUTED).pack(anchor='e', pady=(0, P(8)))
            fields[key] = e
        g = tk.StringVar(value='')
        tk.Label(d, text='פנייה בלשון', font=(FB, 11), bg=BG, fg=INK).pack(anchor='e')
        row = tk.Frame(d, bg=BG)
        row.pack(anchor='e', pady=(P(3), P(14)))
        for val, txt in (('f', 'נקבה'), ('m', 'זכר')):
            tk.Radiobutton(row, text=txt, variable=g, value=val, font=(F, 11), bg=BG,
                           activebackground=BG).pack(side='right', padx=(P(10), 0))
        msg = tk.Label(d, text='', font=(F, 9), bg=BG, fg=RED)
        msg.pack(anchor='e')

        def ok():
            name = fields['name'].get().strip()
            if not name or not g.get():
                msg.config(text='צריך שם ובחירת לשון')
                return
            core.save_profile({'name': name[:30], 'about': fields['about'].get().strip()[:80], 'gender': g.get()})
            d.destroy()
        RoundButton(d, self.s, 'שמירה', ACCENT, ACCENT_H, ok, height=44, size=12, pill=True).pack(fill='x', pady=(P(6), 0))
        fields['name'].focus_set()
        d.bind('<Return>', lambda e: ok())
        d.protocol('WM_DELETE_WINDOW', lambda: None)   # חובה למלא פעם אחת
        self.root.wait_window(d)

    def first_pick(self):
        messagebox.showinfo('הקלטת שיעור', 'פעם אחת בלבד: בחרו את התיקייה הראשית של הקורסים (למשל "סמסטר א").\n'
                                          'בתוכה יש תיקייה לכל קורס, וקורס חדש אפשר ליצור ישר מהתוכנה.\n'
                                          'חומרים שתשימו בתיקיית הקורס (גם בתתי-תיקיות כמו "מצגות וחומרים") '
                                          'ישמשו את העוזר, וההקלטות יישמרו בתיקייה "הקלטות זום" בתוך הקורס.')
        self.pick_semester()

    def pick_semester(self):
        if self.rec is not None:
            return
        d = filedialog.askdirectory(title='בחרו את התיקייה הראשית של הקורסים (למשל "סמסטר א")',
                                    initialdir=os.path.dirname(self.sem) if self.sem else os.path.expanduser('~'),
                                    mustexist=True)
        if not d:
            return
        d = os.path.normpath(d)
        self.sem = d
        self.settings['semester'] = d
        save_settings(self.settings)
        self.refresh_courses()

    # ---------- פעולות ----------

    def _open(self, p):
        if p and os.path.exists(p):
            os.startfile(p)

    def open_view(self):
        if self.server:
            webbrowser.open(self.server.url)

    def on_mic(self, v):
        self.settings['mic'] = bool(v)
        save_settings(self.settings)
        if self.rec is not None:
            self.rec.mic_on = bool(v)

    def on_live(self, v):
        self.settings['live'] = bool(v)
        save_settings(self.settings)

    def toggle(self):
        if self.after_done:
            self.reset_view()
        elif self.rec is None:
            self.start()

    def reset_view(self):
        """חוזרים ממסך הסיום למסך הרגיל של בחירת קורס."""
        self.after_done = False
        self.live_card.pack_forget()
        self.collapse(False)
        self.btn.set(text='התחל הקלטה', color=RED, hover=RED_H, enabled=True, icon='rec')
        self.bg_status.config(text='')

    def finish(self, ask=True):
        rec = self.rec
        if rec is None or rec.stop_evt.is_set():
            return
        if ask and not messagebox.askyesno('סיום שיעור', 'לסיים את ההקלטה ולהכין סיכום?' + RLM):
            return
        rec.stop()
        self._ctrl_enabled(False)

    def toggle_pause(self):
        rec = self.rec
        if rec is None or rec.finished or rec.stop_evt.is_set():
            return
        if rec.paused:
            rec.resume()
        else:
            rec.pause()
        self._pause_style()

    def _pause_style(self):
        paused = bool(self.rec and self.rec.paused)
        if paused:
            self.pause_btn.set(text='המשך הקלטה', color=GREEN, hover=GREEN_H, fg='white', border=None, icon='play')
        else:
            self.pause_btn.set(text='השהה', color=SOFT, hover=SOFT_H, fg=INK, border=LINE, icon='pause')

    def _ctrl_enabled(self, en):
        self.stop_btn.set(enabled=en)
        self.pause_btn.set(enabled=en)
        self.discard_lbl.config(fg=MUTED if en else DISABLED, cursor='hand2' if en else 'arrow')

    def discard(self):
        """התחילו בטעות: עוצרים, ולא נשמר כלום – לא הקלטה, לא תמליל ולא סיכום."""
        rec, pipe = self.rec, self.pipe
        if rec is None or pipe is None or rec.stop_evt.is_set():
            return
        if not messagebox.askyesno('מחיקת הקלטה', 'לעצור ולמחוק את ההקלטה הזו?' + RLM + '\n'
                                   'לא יישמרו תמליל או סיכום. אי אפשר לבטל את המחיקה.', icon='warning', default='no'):
            return
        pipe.cancel()
        rec.stop()
        self._ctrl_enabled(False)

    def delete_lesson(self):
        """מוחק את תיקיית השיעור שנשמר זה עתה (סיכום ותמליל)."""
        pipe = self.pipe
        d = pipe.lesson_dir if pipe else None
        if not d or not os.path.isdir(d):
            return
        if not messagebox.askyesno('מחיקת שיעור', f'למחוק את השיעור "{os.path.basename(d)}"?' + RLM + '\n'
                                   'הסיכום והתמליל שלו יימחקו מתיקיית הקורס.', icon='warning', default='no'):
            return
        shutil.rmtree(d, ignore_errors=True)
        core.log(f'lesson deleted by user: {d}')
        self.reset_view()
        self.bg_status.config(text='השיעור נמחק.', fg=MUTED)

    def control(self, d):
        """פקודה מהתצוגה החיה. מתבצעת בלולאה הראשית של החלון."""
        act = str(d.get('action') or '')
        if act not in ('pause', 'resume', 'stop'):
            return {'ok': False}
        self.cmds.put(act)
        return {'ok': True}

    def start(self):
        if self.course_text() and not self.add_course():
            return
        if not self.course:
            messagebox.showinfo('הקלטת שיעור', 'בחר קודם שיעור מהרשימה.')
            return
        if self.pipe is not None and not self.pipe.finished:
            messagebox.showinfo('הקלטת שיעור', 'השיעור הקודם עדיין בעיבוד. חכה שיסתיים.')
            return
        self.settings['course'] = self.course
        save_settings(self.settings)
        live = bool(self.live_sw.value) and core.ai_ready()
        work, meta = core.new_lesson(self.course, self.topic_text(), self.sem, self.mic_sw.value, live)
        self.rec = core.Recorder(work, use_mic=bool(self.mic_sw.value))
        self.rec.start()
        self.pipe = core.Pipeline(work, meta, self.rec)
        self.pipe.start()
        keep_awake(True)
        self.levels.extend([0.0] * self.levels.maxlen)
        self.set_tiles_enabled(False)
        self.topic.config(state='disabled')
        self.collapse(True, meta)
        self.live_sw.set_enabled(False)
        self.btn.pack_forget()                      # בזמן הקלטה השליטה עוברת לכרטיס החי
        self.done_row.pack_forget()
        self.del_lbl.pack_forget()
        if not self.meter.winfo_ismapped():
            self.meter.pack(fill='x', pady=(int(6 * self.s), int(4 * self.s)), before=self.status)
            self.ctrl.pack(fill='x', pady=(int(4 * self.s), int(2 * self.s)), before=self.status)
            self.discard_lbl.pack(anchor='e', pady=(int(2 * self.s), 0), before=self.status)
            self.steps.pack(fill='x', pady=(int(4 * self.s), 0), before=self.status)
        self._ctrl_enabled(True)
        self._pause_style()
        self.open_sum.set(enabled=True)
        self.view_btn.pack(fill='x', pady=(int(10 * self.s), 0))
        self.show_card()
        self.status.config(text='מקליט...', fg=MUTED)
        self.bg_status.config(text='')
        self.show_where()

    def check_pending(self):
        pend = core.pending_lessons()
        if not pend:
            return
        names = '\n'.join(f'• {m["course"]} – {m["date"]}' for _, m in pend)
        ans = messagebox.askyesnocancel(
            'שיעורים שלא סוכמו',
            f'נמצאו שיעורים שההקלטה שלהם שמורה אבל העיבוד לא הסתיים:\n{names}\n\n'
            'כן – לתמלל ולסכם אותם עכשיו ברקע.\nלא – למחוק אותם (למשל הקלטה שנוצרה בטעות).\nביטול – להחליט אחר כך.')
        if ans is True:
            self.bg_queue = pend
            self._next_bg()
        elif ans is False and messagebox.askyesno('מחיקת הקלטות', f'למחוק {len(pend)} הקלטות שלא סוכמו?' + RLM + '\n'
                                                  'אי אפשר לבטל את המחיקה.', icon='warning', default='no'):
            for work, m in pend:
                shutil.rmtree(work, ignore_errors=True)
                core.log(f'pending lesson deleted by user: {m.get("id")}')
            self.bg_status.config(text='ההקלטות שלא סוכמו נמחקו.', fg=MUTED)

    def _next_bg(self):
        if not self.bg_queue:
            self.bg = None
            return
        work, meta = self.bg_queue.pop(0)
        self.bg = core.Pipeline(work, meta, None)
        self.bg.start()
        keep_awake(True)

    # ---------- מצב לתצוגה החיה ----------

    def ask(self, q):
        pipe = self.pipe
        if pipe is None:
            return {'ok': False, 'error': 'אין שיעור פעיל'}
        return pipe.ask(q)

    def mark(self, d):
        pipe = self.pipe
        return pipe.mark(d) if pipe is not None else {'ok': False}

    def state(self):
        rec, pipe = self.rec, self.pipe
        if pipe is None:
            return {'active': False}
        m = pipe.meta
        recording = rec is not None and not rec.finished and not rec.stop_evt.is_set()
        paused = bool(recording and rec.paused)
        if pipe.cancelled:
            return {'active': False}
        if recording:
            phase = 'paused' if paused else 'recording'
        elif pipe.finished:
            phase = 'done' if pipe.ok else 'error'
        else:
            phase = 'summarize' if pipe.phase == 'summarize' else 'transcribe'
        return {'active': True, 'course': m['course'], 'date': m['date'], 'topic': m.get('topic', ''),
                'started': m.get('started', '')[11:16], 'user': (core.profile() or {}).get('name', ''),
                'recording': recording, 'paused': paused, 'elapsed': rec.elapsed() if rec else 0, 'phase': phase,
                'status': pipe.status, 'mic_on': bool(rec and rec.mic_on), 'live': pipe.snapshot(),
                'where': core.lesson_where(m)[0]}

    # ---------- ציור ----------

    def draw_meter(self, color):
        c = self.meter
        c.delete('all')
        w, h = c.winfo_width(), c.winfo_height()
        if w < 10 or not any(self.levels):          # אין הקלטה – אין גל
            return
        n = self.levels.maxlen
        step = w / n
        bw = max(2, step * 0.5)
        for i, v in enumerate(self.levels):
            x = w - (i + 0.5) * step          # החדש מימין
            bh = max(1.5 * self.s, v * (h - bw - 2))
            col = mix(color, CARD, min(0.75, i / n * 0.9))
            c.create_line(x, h / 2 - bh / 2, x, h / 2 + bh / 2, fill=col, width=bw, capstyle='round')

    def draw_steps(self, cur, err=False):
        """פס התקדמות בארבעה חלקים: מקליט, מתמלל, מסכם, מוכן."""
        self._step, self._step_err = cur, err
        c, s = self.steps, self.s
        c.delete('all')
        w = c.winfo_width()
        if w < 10:
            return
        names = ['מקליט', 'מתמלל', 'מסכם', 'מוכן']
        gap, lw = 8 * s, 5 * s
        seg = (w - 3 * gap - lw) / 4
        y = 6 * s
        for i in range(4):
            x2 = w - lw / 2 - i * (seg + gap)
            x1 = x2 - seg
            if i < cur or (i == cur == 3):
                col, fg, fnt = ACCENT, INK, (F, 9)
            elif i == cur:
                col = RED if (err or cur == 0) else ACCENT
                if not err and cur > 0 and self.pulse % 6 >= 3:      # השלב הנוכחי "נושם"
                    col = mix(col, CARD, 0.45)
                fg, fnt = (RED if err or cur == 0 else ACCENT), (FB, 9)
            else:
                col, fg, fnt = LINE, MUTED, (F, 9)
            c.create_line(x1, y, x2, y, fill=col, width=lw, capstyle='round')
            c.create_text(x2, y + 16 * s, text=names[i], anchor='e', fill=fg, font=fnt)

    def set_state_label(self, text, color, blink=False):
        self.state_lbl.config(text=text, fg=color)
        c = self.state_dot
        c.delete('all')
        if not blink or self.pulse % 4 < 2:
            sz = int(c['width'])
            c.create_oval(1, 1, sz - 1, sz - 1, fill=color, outline=color)

    # ---------- עדכון המסך ----------

    def tick(self):
        try:
            self._tick()
        except Exception:
            core.log('tick error: ' + traceback.format_exc())
        self.root.after(200, self.tick)

    def _tick(self):
        self.pulse += 1
        rec, pipe = self.rec, self.pipe
        while not self.cmds.empty():                 # פקודות מהתצוגה החיה
            act = self.cmds.get()
            if rec is not None and not rec.finished and not rec.stop_evt.is_set():
                if act == 'stop':
                    self.finish(ask=False)
                elif (act == 'pause') != rec.paused:
                    self.toggle_pause()
        if rec is not None and not rec.finished:
            stopping = rec.stop_evt.is_set()
            paused = rec.paused and not stopping
            e = rec.elapsed()
            self.timer.config(text=core.fmt_t(e), fg=INK if not (stopping or paused) else MUTED)
            if not paused:
                db = 20 * math.log10(rec.level + 1e-9)
                self.levels.appendleft(max(0.0, min(1.0, (db + 60) / 60)))
            self.draw_meter(OFF if (stopping or paused) else RED)
            if stopping:
                self.set_state_label('מוחק' if (pipe and pipe.cancelled) else 'מסיים', MUTED)
            elif paused:
                self.set_state_label('מושהה', AMBER)
            else:
                self.set_state_label('מקליט', RED, blink=True)
            self.draw_steps(0)
            if rec.err:
                self.status.config(text=rec.err, fg=RED)
            elif paused:
                self.status.config(text='ההקלטה מושהית. מה שנאמר עכשיו לא מוקלט ולא מתומלל.\n'
                                        'לחצו "המשך הקלטה" כדי לחזור.', fg=AMBER)
            elif e > 45 and time.time() - rec.last_sound > 45 and not stopping:
                self.status.config(text='לא נשמע קול מהזום כבר יותר מ-45 שניות. בדוק שהזום פתוח ושהקול יוצא '
                                        'מהרמקולים או מהאוזניות של המחשב הזה (זה בסדר אם המרצה פשוט שותק).', fg=RED)
            else:
                lines = ['מקליט את הזום' + (' ואותך' if rec.mic_on else ', בלי המיקרופון שלך')]
                if rec.mic_on and rec.mic_err:
                    lines[0] = rec.mic_err
                if pipe:
                    lines.append(pipe.status)
                    if pipe.live_on:
                        lines.append('עוזר חכם: ' + pipe.live_status)
                self.status.config(text='\n'.join(lines), fg=MUTED)
        elif pipe is not None:
            if not pipe.finished:
                self.levels.appendleft(0.0)
                self.draw_meter(OFF)
                summarizing = pipe.phase == 'summarize'
                self.set_state_label('מסכם' if summarizing else 'מתמלל', BLUE, blink=True)
                self.draw_steps(2 if summarizing else 1)
                self.status.config(text=pipe.status, fg=MUTED)
            elif self.rec is not None:   # העיבוד הסתיים זה עתה
                self.rec = None
                keep_awake(self.bg is not None)
                self.after_done = not pipe.cancelled
                if pipe.cancelled:
                    self.collapse(False)
                self.set_tiles_enabled(True)
                self.topic.config(state='normal')
                self.topic.delete(0, 'end')
                self._ph_out(None)
                self.live_sw.set_enabled(self.ai)
                if self.after_done:
                    self.btn.set(text='שיעור חדש', color=ACCENT, hover=ACCENT_H, enabled=True, icon=None)
                else:
                    self.btn.set(text='התחל הקלטה', color=RED, hover=RED_H, enabled=True, icon='rec')
                self.btn.pack(fill='x', pady=(int(14 * self.s), 0), before=self.live_card)
                for w in (self.ctrl, self.discard_lbl):
                    w.pack_forget()
                if pipe.cancelled:
                    self.live_card.pack_forget()
                    for w in (self.meter, self.steps):
                        w.pack_forget()
                    self.pipe = None
                    self.bg_status.config(text='ההקלטה נמחקה. לא נשמר כלום.', fg=MUTED)
                elif pipe.ok:
                    self.set_state_label('מוכן', GREEN)
                    self.show_where()
                    for w in (self.meter, self.steps, self.view_btn):   # בסוף שיעור – רק מה שצריך
                        w.pack_forget()
                    self.status.config(text=pipe.status, fg=GREEN)
                    self.done_row.pack(fill='x', pady=(int(10 * self.s), 0))
                    self.del_lbl.pack(anchor='e', pady=(int(8 * self.s), 0))
                    self._open(pipe.summary_path())
                else:
                    self.set_state_label('שגיאה', RED)
                    self.draw_steps(2 if pipe.phase == 'summarize' else 1, err=True)
                    self.status.config(text=pipe.status, fg=RED)
                    if pipe.lesson_dir:
                        self.done_row.pack(fill='x', pady=(int(10 * self.s), 0))
                        self.open_sum.set(enabled=False)
        bg = self.bg
        if bg is not None:
            if bg.finished:
                done = f'{bg.meta["course"]} {bg.meta["date"]}: ' + ('סוכם ונשמר.' if bg.ok else bg.status)
                self.bg_status.config(text='שיעור קודם – ' + done)
                self._next_bg()
                if self.bg is None and self.rec is None:
                    keep_awake(False)
            else:
                self.bg_status.config(text=f'ברקע – {bg.meta["course"]} {bg.meta["date"]}: {bg.status}')

    def on_close(self):
        if self.rec is not None and not self.rec.finished:
            messagebox.showwarning('הקלטת שיעור', 'ההקלטה עדיין פועלת. קודם לחצו "סיים שיעור", או "בטל ומחק" אם התחלתם בטעות.')
            return
        busy = (self.pipe is not None and not self.pipe.finished) or (self.bg is not None and not self.bg.finished)
        if busy and not messagebox.askyesno(
                'הקלטת שיעור', 'הסיכום עדיין בהכנה. אם תסגור עכשיו, ההקלטה שמורה והעיבוד ימשיך '
                               'בפעם הבאה שתפתח את התוכנה.\nלסגור?' + RLM):
            return
        keep_awake(False)
        self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    # מופע אחד בלבד
    ctypes.windll.kernel32.CreateMutexW(None, False, 'Local\\LessonRecorderApp')
    if ctypes.windll.kernel32.GetLastError() == 183:
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo('הקלטת שיעור', 'התוכנה כבר פתוחה.')
        return
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        core.log('fatal: ' + traceback.format_exc())
        raise
