"""Game window (tkinter): live packet timeline, score, timer and the form for the next move.

The window is only a *view* of the GameSession; it contains no game logic.

Threads: tkinter must run in the main thread, so the game loop runs in a second thread.
They talk through two queues and never touch each other's objects:
- game -> window: publish(state) after every change; the window reads the queue every 50 ms;
- window -> game: on_command(line) sends the same input line a player would type in the terminal.

Pillow (installed together with matplotlib) draws the arrows and packet boxes with smooth edges.
"""

from __future__ import annotations

import math
import queue
import signal
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox
from typing import Callable, Optional

from PIL import Image, ImageDraw, ImageTk

PETROL, PETROL_DARK, AQUA, AQUA_LINE = "#0b4a58", "#083945", "#e2f3f4", "#a9d3d7"
PAGE, WHITE, INK, MUTED, LINE = "#f1f6f7", "#ffffff", "#12262c", "#52676e", "#d3e0e2"
BLUE, RED, GREEN, ORANGE, GRAY = "#1f5fd6", "#c62828", "#1d7a3e", "#b85c00", "#6b7c82"

ROW, SLANT, TOP = 66, 38, 30     # timeline geometry (before display scaling)
SMOOTH = 3                       # images are drawn 3x larger and reduced = smooth edges


def build_state(engine, side: str, player: str, peer_kind: str, time_limit: float,
                notices: list, over: bool = False) -> dict:
    """Everything the window may know. Rule 2: validity stays hidden, so engine.pending is never
    included; a MoveRecord only says `impossible` after its scenario is resolved."""
    return {
        "side": side, "player": player, "peer_kind": peer_kind, "time_limit": time_limit,
        "turn": engine.turn, "score": engine.score_tuple(),
        "moves": [m.to_dict() for m in engine.moves],
        "notices": list(notices), "over": over,
    }


def packet_line(values: list) -> tuple:
    """(input line, None) if all four fields are whole numbers, else (None, index of the bad field)."""
    for i, v in enumerate(values):
        try:
            int(v)
        except ValueError:
            return None, i
    return " ".join(v.strip() for v in values), None


def minus(n) -> str:
    """A minus sign that the number font contains."""
    return str(n).replace("-", "–").replace("−", "–")


def look(m: dict) -> dict:
    """Colors of one move: arrow, dash pattern (pixels on/off), packet box, remark above the box."""
    def s(arrow, dash, body, border, accent, text, remark=""):
        return dict(arrow=arrow, dash=dash, body=body, border=border, accent=accent, text=text, remark=remark)
    if m["impossible"]:
        return s(RED, (8, 5), "#fdecec", RED, RED, "#8e1c1c", "impossible, cancelled")
    if m["cancelled"]:
        return s("#9aa8ad", (8, 5), "#f4f6f6", "#c3cdd0", "#86959a", "#6f7f85", "cancelled")
    if m["kind"] == "ERROR":
        return s(RED, None, RED, RED, "#9c1c1c", WHITE)
    if m["kind"] == "WAIT":
        return s(GRAY, (2, 5), WHITE, GRAY, GRAY, MUTED)
    if m["probe"]:
        return s(INK, None, AQUA, PETROL, PETROL, INK, "window probe")
    if m["retransmission"]:
        return s(BLUE, None, "#e8f0fe", BLUE, BLUE, INK, "retransmission")
    return s(INK, None, AQUA, PETROL, PETROL, INK)


# ----------------------------------------------------------------- pictures
def arrow_image(w: int, h: int, pad: int, color: str, dash, to_right: bool, k: float = 1.0) -> Image.Image:
    """A slanted arrow that has covered the fraction k of its way across the link."""
    img = Image.new("RGBA", (w * SMOOTH, (h + 2 * pad) * SMOOTH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    length = math.hypot(w, h) * k
    ux, uy = w / math.hypot(w, h), h / math.hypot(w, h)      # direction of the arrow

    def at(dist, side=0.0):
        return ((ux * dist - uy * side) * SMOOTH, (pad + uy * dist + ux * side) * SMOOTH)
    head = pad * 1.5
    on, off = dash or (length, 0)
    pos = 0.0
    while pos < length - head * .7:
        d.line([at(pos), at(min(pos + on, length - head * .7))], fill=color, width=round(pad * .22 * SMOOTH))
        pos += on + off or length
    if length > head:
        d.polygon([at(length), at(length - head, -pad * .62), at(length - head, pad * .62)], fill=color)
    img = img.resize((w, h + 2 * pad), Image.LANCZOS)
    return img if to_right else img.transpose(Image.FLIP_LEFT_RIGHT)


def box_image(w: int, h: int, radius: int, fill: str, border: str, thick: float,
              accent: str = "", accent_w: int = 0, halo: int = 0) -> Image.Image:
    """Rounded box; optionally with a colored block on its left side and a white edge around it."""
    img = Image.new("RGBA", ((w + 2 * halo) * SMOOTH, (h + 2 * halo) * SMOOTH), (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    if halo:
        d.rectangle((0, 0, *img.size), fill=WHITE)
    o = halo * SMOOTH
    rect = (o, o, o + w * SMOOTH - 1, o + h * SMOOTH - 1)
    d.rounded_rectangle(rect, radius * SMOOTH, fill=fill, outline=border, width=round(thick * SMOOTH))
    if accent_w:
        d.rounded_rectangle((o, o, o + accent_w * SMOOTH, rect[3]), radius * SMOOTH, fill=accent,
                            corners=(True, False, False, True))
    return img.resize((w + 2 * halo, h + 2 * halo), Image.LANCZOS)


def sharp_on_windows() -> None:
    """Without this Windows enlarges the finished window on scaled displays and it looks blurred."""
    if sys.platform.startswith("win"):
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


# ------------------------------------------------------------------- window
class GameWindow:
    def __init__(self, on_command: Callable[[str], None], side: str, same_pc: bool = False) -> None:
        sharp_on_windows()
        self.on_command = on_command
        self.side = side
        self.same_pc = same_pc      # the other player is on this computer
        self.inbox: "queue.Queue" = queue.Queue()   # (state, deadline) or None when the game ended
        self.state: Optional[dict] = None
        self.deadline: Optional[float] = None
        self.ended = False
        self.result = 0
        self.follow = True          # keep the newest packet visible until the player scrolls up
        self.drawn = 0              # moves already on the canvas; only a new one is animated
        self.last_notice = 0
        self.animation = None
        self.images: dict = {}      # tkinter needs a reference to every picture that is shown

        self.root = tk.Tk()
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.root.title("TCP Game")
        self.root.configure(bg=WHITE)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(self.px(1240), sw - 40), min(self.px(800), sh - self.px(100))
        self.root.geometry(f"{w}x{h}+{(sw - w) // 2}+{self.px(16)}")
        self.root.minsize(self.px(760), self.px(540))
        families = set(tkfont.families(self.root))
        self.text_family = "Segoe UI" if "Segoe UI" in families else tkfont.nametofont("TkDefaultFont").actual("family")
        self.num_family = "Bahnschrift" if "Bahnschrift" in families else self.text_family
        self.fonts: dict = {}
        self._build_link()
        self._build_panel()
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.root.protocol("WM_DELETE_WINDOW", self.close_clicked)

    # --------------------------------------------------------------- helpers
    def px(self, n: float) -> int:
        return round(n * self.scale)

    def font(self, size: int, bold: bool = False, num: bool = False, strike: bool = False) -> tkfont.Font:
        key = (size, bold, num, strike)
        if key not in self.fonts:
            self.fonts[key] = tkfont.Font(
                self.root, family=self.num_family if num else self.text_family, size=-self.px(size),
                weight="bold" if bold else "normal", overstrike=strike)
        return self.fonts[key]

    def image(self, make: Callable, *args):
        key = (make.__name__, *args)
        if key not in self.images:
            self.images[key] = ImageTk.PhotoImage(make(*args), master=self.root)
        return self.images[key]

    def _button(self, parent, text: str, command, fg=INK, bg=WHITE, border="#9db5ba",
                hover=AQUA, hover_fg=None, font=None) -> tk.Button:
        frame = tk.Frame(parent, bg=border, padx=1, pady=1)     # the frame is the button's border
        b = tk.Button(frame, text=text, command=command, font=font or self.font(15), fg=fg, bg=bg,
                      activeforeground=hover_fg or fg, activebackground=hover, relief="flat", bd=0,
                      disabledforeground="#a3b2b6", cursor="hand2", pady=self.px(6), takefocus=True)
        b.pack(fill="both", expand=True)
        b.frame = frame
        b.bind("<Enter>", lambda e: b["state"] == "normal" and b.configure(bg=hover, fg=hover_fg or fg))
        b.bind("<Leave>", lambda e: b.configure(bg=b.normal_bg, fg=fg))
        b.bind("<Return>", lambda e: b.invoke())
        b.normal_bg = bg
        return b

    # ---------------------------------------------------------------- layout
    def _build_link(self) -> None:
        """Left side: the two players with their scores and the timeline between them."""
        left = tk.Frame(self.root, bg=WHITE)
        left.grid(row=0, column=0, sticky="nsew")
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        self.top = tk.Canvas(left, height=self.px(112), bg=WHITE, highlightthickness=0)
        self.top.grid(row=0, column=0, sticky="ew")
        self.canvas = tk.Canvas(left, bg=WHITE, highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.bar = tk.Scrollbar(left, command=lambda *a: self._scroll(*a))
        self.bar.grid(row=1, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=self._scrolled)
        self.latest = self._button(left, "Jump to latest", lambda: self._scroll("moveto", 1),
                                   fg=WHITE, bg=PETROL, border=PETROL, hover=PETROL_DARK)
        self.canvas.bind("<Configure>", lambda e: self.draw())
        self.canvas.bind("<MouseWheel>", lambda e: self._scroll("scroll", -1 if e.delta > 0 else 1, "units"))
        self.canvas.bind("<Button-4>", lambda e: self._scroll("scroll", -1, "units"))   # Linux
        self.canvas.bind("<Button-5>", lambda e: self._scroll("scroll", 1, "units"))
        self.canvas.configure(yscrollincrement=self.px(33))

        legend = tk.Frame(left, bg=WHITE)
        legend.grid(row=2, column=0, columnspan=2, pady=self.px(8))
        for text, color in (("packet", PETROL), ("retransmission", BLUE), ("ERROR", RED), ("WAIT", GRAY),
                            ("cancelled", "#b4c0c3"), ("impossible", "#f0a9a9"), ("timeout", ORANGE)):
            tk.Frame(legend, bg=color, width=self.px(16), height=self.px(10)).pack(side="left", padx=(self.px(10), self.px(5)))
            tk.Label(legend, text=text, bg=WHITE, fg=MUTED, font=self.font(13)).pack(side="left")

    def _build_panel(self) -> None:
        """Right side: the form for the next move and the announcements."""
        pad = self.px(22)
        self.panel = tk.Frame(self.root, bg=PAGE)
        side = self.form = tk.Frame(self.panel, bg=PAGE, width=self.px(350))
        self.title = tk.Label(side, text="TCP Game", bg=PAGE, fg=INK, font=self.font(25, True, True), anchor="w")
        self.title.pack(fill="x", padx=pad, pady=(self.px(16), 0))
        self.mode = tk.Label(side, bg=PAGE, fg=MUTED, font=self.font(15), anchor="w")
        self.mode.pack(fill="x", padx=pad)

        # The form has the shape of a packet: four cells in a row.
        self.segment = tk.Frame(side, bg=PETROL, padx=2, pady=2)
        self.segment.pack(fill="x", padx=pad, pady=(self.px(14), self.px(10)))
        self.entries, self.heads = [], []
        numbers = self.font(23, False, True)
        for i, name in enumerate(("seq", "ack", "rwnd", "len")):
            self.segment.columnconfigure(i, weight=1, uniform="cells")
            gap = (0 if i == 0 else 1, 0)
            h = tk.Label(self.segment, text=name, bg=AQUA, fg=PETROL, font=self.font(14, True))
            h.grid(row=0, column=i, sticky="ew", padx=gap)
            e = tk.Entry(self.segment, width=1, justify="center", font=numbers, relief="flat", bd=0, bg=WHITE,
                         fg=INK, disabledbackground=PAGE, highlightthickness=self.px(2),
                         highlightbackground=WHITE, highlightcolor="#5aa9d6")
            e.grid(row=1, column=i, sticky="ew", padx=gap, pady=(1, 0), ipady=self.px(7))
            e.bind("<Return>", lambda ev: self.send_clicked())
            e.bind("<space>", lambda ev, n=i: self._next_field(n))     # as in "10 20 100 5"
            e.bind("<<Paste>>", self._paste)
            self.heads.append(h)
            self.entries.append(e)
        self.send = self._button(side, "Send packet", self.send_clicked, fg=WHITE, bg=PETROL, border=PETROL,
                                 hover=PETROL_DARK, font=self.font(18, True, True))
        self.send.frame.pack(fill="x", padx=pad)
        row = tk.Frame(side, bg=PAGE)
        row.pack(fill="x", padx=pad, pady=self.px(10))
        self.error = self._button(row, "ERROR", lambda: self.on_command("E"), fg=RED, border=RED,
                                  hover=RED, hover_fg=WHITE, font=self.font(15, True))
        self.wait = self._button(row, "WAIT", lambda: self.on_command("W"))
        self._pair(row, self.error, self.wait)
        self.hint = tk.Label(side, bg=PAGE, fg=MUTED, font=self.font(14), anchor="nw", justify="left",
                             wraplength=self.px(300), height=2)
        self.hint.pack(fill="x", padx=pad)

        side = self.log = tk.Frame(self.panel, bg=PAGE)
        tools = tk.Frame(side, bg=PAGE)
        tools.pack(side="bottom", fill="x", padx=pad, pady=self.px(14))
        self.png = self._button(tools, "Save graph (PNG)", lambda: self.on_command("g"))
        self.quit = self._button(tools, "Quit game", self.quit_clicked)
        self._pair(tools, self.png, self.quit)

        tk.Frame(side, bg=LINE, height=1).pack(fill="x")
        tk.Label(side, text="Announcements", bg=PAGE, fg=INK, font=self.font(18, True, True),
                 anchor="w").pack(fill="x", padx=pad, pady=(self.px(10), self.px(2)))
        self.news = tk.Text(side, bg=PAGE, fg=MUTED, font=self.font(14), relief="flat", bd=0, wrap="word",
                            highlightthickness=0, cursor="arrow", state="disabled", takefocus=False,
                            width=1, height=1)
        self.news.pack(fill="both", expand=True, padx=pad)
        self.news.tag_configure("head", font=self.font(15, True, True), foreground=INK, spacing1=self.px(8))
        self.news.tag_configure("alert", foreground=RED)

        self.stacked = None
        self.root.bind("<Configure>", lambda e: e.widget is self.root and self._arrange(e.width))
        self._arrange(self.px(1240))

    def _arrange(self, width: int) -> None:
        """Wide window: panel on the right. Narrow (two windows side by side): panel below."""
        stacked = width < self.px(1080)
        if stacked == self.stacked:
            return
        self.stacked = stacked
        for f in (self.form, self.log):
            f.grid_forget()
        self.panel.grid(row=1 if stacked else 0, column=0 if stacked else 1, sticky="nsew")
        self.form.grid(row=0, column=0, sticky="nsew")
        self.log.grid(row=0 if stacked else 1, column=1 if stacked else 0, sticky="nsew")
        self.panel.columnconfigure(0, weight=1, minsize=self.px(350), uniform="half" if stacked else "")
        self.panel.columnconfigure(1, weight=1 if stacked else 0, uniform="half" if stacked else "")
        self.panel.rowconfigure(0, weight=0)
        self.panel.rowconfigure(1, weight=0 if stacked else 1)

    def _pair(self, parent, a: tk.Button, b: tk.Button) -> None:
        for i, w in enumerate((a, b)):
            parent.columnconfigure(i, weight=1, uniform="pair")
            w.frame.grid(row=0, column=i, sticky="ew", padx=(0, self.px(5)) if i == 0 else (self.px(5), 0))

    # ----------------------------------------------------------------- input
    def _next_field(self, i: int) -> str:
        if self.entries[i].get():
            e = self.entries[min(i + 1, 3)]
            e.focus_set()
            e.select_range(0, "end")
        return "break"

    def _paste(self, event):
        try:
            parts = self.root.clipboard_get().replace(",", " ").split()
        except tk.TclError:
            return "break"
        if len(parts) != 4:
            return None         # a single number: normal paste
        for e, v in zip(self.entries, parts):
            e.delete(0, "end")
            e.insert(0, v)
        return "break"

    def send_clicked(self) -> None:
        if self.send["state"] == "disabled":
            return
        line, bad = packet_line([e.get() for e in self.entries])
        if line is None:
            self.say(f"Enter a whole number for {self.heads[bad]['text']}.", True)
            self.entries[bad].focus_set()
            return
        for e in self.entries:
            e.delete(0, "end")
        self.entries[0].focus_set()
        self.on_command(line)

    def quit_clicked(self) -> None:
        if messagebox.askyesno("TCP Game", "End the game for both players?", parent=self.root):
            self.on_command("q")

    def close_clicked(self) -> None:
        if self.ended or (self.state and self.state["over"]):
            self.root.destroy()
        else:
            self.quit_clicked()     # the window stays open to show the final result

    def say(self, text: str, bad: bool = False) -> None:
        self.hint.configure(text=text, fg=RED if bad else MUTED)

    # ------------------------------------------------------- game -> window
    def publish(self, state: dict, remaining: Optional[float] = None) -> None:
        """Called by the game thread."""
        self.inbox.put((state, None if remaining is None else time.monotonic() + remaining))

    def run(self, game: Callable[[], int]) -> int:
        """Run `game` in a second thread and show the window until the player closes it."""
        def work():
            try:
                self.result = game()
            finally:
                self.inbox.put(None)
        worker = threading.Thread(target=work, daemon=True, name="game")
        worker.start()
        signal.signal(signal.SIGINT, lambda *a: self.root.destroy() if self.ended else self.on_command("q"))
        self._tick()
        self.root.mainloop()
        worker.join(20)             # let the log and the PNG be written completely
        return self.result

    def _tick(self) -> None:
        self.root.after(50, self._tick)     # first, so that a drawing error can never freeze the window
        while True:
            try:
                item = self.inbox.get_nowait()
            except queue.Empty:
                break
            if item is None:
                self._game_ended()
            else:
                self.show(*item)
        self._draw_clock()

    def _game_ended(self) -> None:
        self.ended = True
        if not (self.state and self.state["over"]):
            self._enable(False)
            self.say("The game program stopped. See the terminal for details.", True)

    def _enable(self, mine: bool) -> None:
        for w in (*self.entries, self.send, self.error, self.wait):
            w.configure(state="normal" if mine else "disabled")
        for e in self.entries:
            e.configure(highlightbackground=WHITE if mine else PAGE)
        self.segment.configure(bg=PETROL if mine else "#b4c6ca")
        for h in self.heads:
            h.configure(bg=AQUA if mine else "#e9eff0", fg=PETROL if mine else MUTED)
        for b, on, off in ((self.send, PETROL, "#8aa8af"), (self.error, WHITE, PAGE), (self.wait, WHITE, PAGE)):
            b.normal_bg = on if mine else off
            b.configure(bg=b.normal_bg)
        self.send.configure(disabledforeground="#e3edef")
        self.send.frame.configure(bg=PETROL if mine else "#8aa8af")
        self.error.frame.configure(bg=RED if mine else "#d9c3c3")

    def show(self, s: dict, deadline: Optional[float]) -> None:
        before, self.state, self.deadline = self.state, s, deadline
        human = s["player"] == "human"
        mine = human and not s["over"] and s["turn"] == s["side"]
        peer = "B" if s["side"] == "A" else "A"
        self.title.configure(text=f"You are Player {s['side']}" if human else f"Machine plays {s['side']}")
        self.mode.configure(text="Two-player mode" if human and s["peer_kind"] == "human" else
                            "Auto mode, against the machine" if s["peer_kind"] == "bot" else
                            f"Auto mode, against a human ({peer})")
        what = "● Your move" if mine else "Game over" if s["over"] else f"Waiting for {s['turn']}"
        self.root.title(f"{what} · Player {s['side']} · TCP Game")

        if before is None and self.same_pc and human and s["peer_kind"] == "human":
            # Both players use this screen: A takes the left half, B the right half.
            half = self.root.winfo_screenwidth() // 2
            frame = self.px(8)      # window border
            self.root.geometry(f"{half - 2 * frame}x{self.root.winfo_screenheight() - self.px(100)}"
                               f"+{0 if s['side'] == 'A' else half}+0")
        key = ("turn", "over")
        if before is None or len(before["moves"]) != len(s["moves"]) or any(before[k] != s[k] for k in key):
            self._enable(mine)
            if mine:
                self.entries[0].focus_set()
                self.say("Type four numbers, then press Enter.")
            elif s["over"]:
                self.png.configure(state="disabled")
                self.quit.configure(text="Close window", command=self.root.destroy)
                self.say("The game has ended. The log and graph are saved in the log folder.")
            else:
                self.say(f"Wait for {peer}. The form opens on your turn." if human else "The machine plays by itself.")
        self._show_notices(s["notices"])
        self._draw_players()
        self.draw()

    def _show_notices(self, notices: list) -> None:
        fresh = [n for n in notices if n["id"] > self.last_notice]
        if fresh:
            self.last_notice = fresh[-1]["id"]
            if fresh[-1]["kind"] == "input":        # this player's input was refused
                self.say(fresh[-1]["text"], True)
        self.news.configure(state="normal")
        self.news.delete("1.0", "end")
        shown = [n for n in notices if n["kind"] != "input"]
        for n in reversed(shown):
            cut = min((i for i in (n["text"].find(": "), n["text"].find(". ")) if i > 0), default=len(n["text"]))
            head, body = n["text"][:cut], n["text"][cut + 2:]
            self.news.insert("end", head + "\n", ("head", "alert") if n["kind"] == "alert" else "head")
            if body:
                self.news.insert("end", body[0].upper() + body[1:] + "\n")
        if not shown:
            self.news.insert("end", "Scenario results and penalties appear here.")
        self.news.configure(state="disabled")

    # --------------------------------------------------------------- drawing
    def _lanes(self) -> tuple:
        """(width, margin) of the timeline; the lifelines stand at margin and width - margin."""
        w = self.canvas.winfo_width()
        return w, min(self.px(230), round(w * .225))

    def _draw_players(self) -> None:
        c, s, f = self.top, self.state, self.font
        c.delete("all")
        w, margin = self._lanes()
        if w < self.px(100):        # not on the screen yet; <Configure> draws it with the real size
            return
        bw, bh, top = min(self.px(200), 2 * margin - self.px(12)), self.px(96), self.px(16)
        for i, (side, x, role) in enumerate((("A", margin, "server"), ("B", w - margin, "client"))):
            active = not s["over"] and s["turn"] == side
            c.create_line(x, top + bh - 4, x, self.px(112), fill=INK, width=self.px(3))
            c.create_image(x, top + bh // 2, image=self.image(
                box_image, bw, bh, self.px(11), PETROL if active else PAGE, PETROL if active else INK, 2 * self.scale))
            fg = WHITE if active else INK
            left, right, mid = x - bw // 2 + self.px(16), x + bw // 2 - self.px(14), top + bh // 2
            if side == s["side"]:
                role += ", you" if s["player"] == "human" else ", machine"
            elif s["peer_kind"] == "bot":
                role += ", machine"
            c.create_text(left, mid - self.px(11), text=f"Player {side}", anchor="w", fill=fg, font=f(19, True, True))
            c.create_text(left, mid + self.px(14), text=role, anchor="w", fill="#c5e2e6" if active else MUTED, font=f(14))
            c.create_text(right, mid, text=minus(s["score"][i]), anchor="e", fill=fg, font=f(46, True, True))
        mine = s["player"] == "human" and s["turn"] == s["side"]
        c.create_text(w // 2, self.px(32), font=f(18, True, True), fill=INK,
                      text="Game over" if s["over"] else "Your move" if mine else f"Waiting for {s['turn']}")

    def _draw_clock(self) -> None:
        c, s = self.top, self.state
        c.delete("clock")
        if s is None or s["over"] or self.ended or self.deadline is None:
            return
        left = max(0.0, self.deadline - time.monotonic())
        color = RED if left <= min(10, s["time_limit"] / 3) else PETROL
        x, y, half = self.canvas.winfo_width() // 2, self.px(90), self.px(66)
        c.create_text(x, self.px(63), text=f"{math.ceil(left)} s", tags="clock",
                      fill=RED if color == RED else INK, font=self.font(29, True, True))
        c.create_rectangle(x - half, y, x + half, y + self.px(5), fill=LINE, width=0, tags="clock")
        share = min(1.0, left / s["time_limit"])
        c.create_rectangle(x - half, y, x - half + round(2 * half * share), y + self.px(5), fill=color,
                           width=0, tags="clock")

    def _packet(self, m: dict, st: dict, cx: int, cy: int, tag: str) -> None:
        """One packet: its number, then the four cells seq / ack / rwnd / len (or ERROR / WAIT)."""
        c, p = self.canvas, self.px
        small = self.font(13)
        off = m["cancelled"] and not m["impossible"]
        value = self.font(16, True, True, strike=off)
        cells = ([("seq", m["seq"]), ("ack", m["ack"]), ("rwnd", m["rwnd"]), ("len", m["length"])]
                 if m["kind"] == "PKT" else [("", m["kind"])])
        gap, inner = p(9) if m["kind"] == "PKT" else p(18), p(5)
        widths = [2 * gap + (small.measure(n) + inner if n else 0) + value.measure(minus(v)) for n, v in cells]
        no_w, h = p(34), p(31)
        w = no_w + sum(widths)
        c.create_image(cx, cy, tags=tag, image=self.image(
            box_image, w, h, p(6), st["body"], st["border"], 1.5 * self.scale, st["accent"], no_w, p(4)))
        x = cx - w // 2
        c.create_text(x + no_w // 2, cy, text=m["n"], fill=WHITE, font=self.font(14, True, True), tags=tag)
        x += no_w
        for i, ((name, v), cw) in enumerate(zip(cells, widths)):
            if i:
                c.create_line(x, cy - h // 2 + p(2), x, cy + h // 2 - p(2), fill="#d5dfe1" if off else AQUA_LINE, tags=tag)
            tx = x + gap
            if name:
                c.create_text(tx, cy, text=name, anchor="w", fill=MUTED if not m["impossible"] else "#8e4a4a",
                              font=small, tags=tag)
                tx += small.measure(name) + inner
            c.create_text(tx, cy, text=minus(v), anchor="w", fill=st["text"], font=value, tags=tag)
            x += cw
        if st["remark"]:
            c.create_text(cx + w // 2, cy - h // 2 - p(3), text=st["remark"], anchor="se", tags=tag,
                          fill=RED if m["impossible"] else BLUE if st["arrow"] == BLUE else MUTED,
                          font=self.font(12, True))

    def draw(self) -> None:
        if self.state is None or self.canvas.winfo_width() < self.px(100):      # see _draw_players
            return
        self._draw_players()
        c, p, moves = self.canvas, self.px, self.state["moves"]
        if self.animation:
            self.root.after_cancel(self.animation)
            self.animation = None
        c.delete("all")
        w, margin = self._lanes()
        xa, xb, row, slant, pad = margin, w - margin, p(ROW), p(SLANT), p(9)
        free = {"A": 0, "B": 0}         # next free y beside each lifeline, so notes never overlap

        def note(side: str, y: int, parts: list, gap: int = p(14)) -> None:
            x, anchor = (xa - gap, "ne") if side == "A" else (xb + gap, "nw")
            y = max(y, free[side])
            for text, color, font in parts:
                t = c.create_text(x, y, text=text, fill=color, font=font, anchor=anchor, width=margin - p(26),
                                  justify="right" if side == "A" else "left")
                y = c.bbox(t)[3]
            free[side] = y + p(8)
        head, plain = self.font(15, True, True), self.font(13)

        for i, m in enumerate(moves):
            y, side, to = p(TOP) + i * row, m["side"], "B" if m["side"] == "A" else "A"
            score = f"Score {minus(m['score_after'][0])} : {minus(m['score_after'][1])}"
            if m["kind"] == "TIMEOUT":
                x, r = xa if side == "A" else xb, p(11)
                c.create_image(x, y + p(17), image=self.image(box_image, 2 * r, 2 * r, r, ORANGE, ORANGE, 1),
                               tags="front")
                c.create_text(x, y + p(17), text="✕", fill=WHITE, font=self.font(13, True), tags="front")
                note(side, y + p(6), [(f"Timeout: {side} {minus(-1)}", ORANGE, head), (score, MUTED, plain)], p(20))
                continue
            st = look(m)
            args = (xb - xa, slant, pad, st["arrow"], st["dash"], side == "A")
            arrow = c.create_image(xa, y - pad, anchor="nw", image=self.image(arrow_image, *args))
            self._packet(m, st, (xa + xb) // 2, y + slant // 2, f"m{i}")
            if m["impossible"]:
                reason = m["reason"].split("): ", 1)[-1]        # without "check 5 (rwnd): "
                note(to, y + slant - p(12), [("Impossible packet", RED, head), (reason, INK, plain)])
            if m["note"]:
                text = m["note"][0].upper() + m["note"][1:]
                note(to, y + slant - p(12), [(minus(text), RED if "−" in text else GREEN, head), (score, MUTED, plain)])
            if i == len(moves) - 1 and len(moves) == self.drawn + 1:
                self._animate(arrow, f"m{i}", args, 1 if side == "A" else -1)

        height = max(c.winfo_height(), p(TOP) + len(moves) * row + p(24), *free.values())
        for x in (xa, xb):
            c.tag_lower(c.create_line(x, 0, x, height, fill=INK, width=p(3)))
        c.tag_raise("front")
        if not moves:
            c.create_text(w // 2, p(110), text="No packets yet. A sends first.", fill=MUTED, font=self.font(16))
        c.configure(scrollregion=(0, 0, w, height))
        self.drawn = len(moves)
        if self.follow:
            c.yview_moveto(1)

    def _animate(self, arrow: int, tag: str, args: tuple, direction: int) -> None:
        """The newest packet travels across the link (about half a second)."""
        c, start = self.canvas, time.monotonic()
        half = [direction * args[0] / 2, args[1] / 2]      # way of the box: from the sender to the middle
        shift = [-half[0], -half[1]]
        c.move(tag, *shift)

        def step() -> None:
            t = min(1.0, (time.monotonic() - start) / .5)
            k = 1 - (1 - t) ** 3
            back = min(1.0, 2 * k) - 1                      # -1 at the sender, 0 in the middle
            new = [half[0] * back, half[1] * back]
            c.move(tag, new[0] - shift[0], new[1] - shift[1])
            shift[:] = new
            if t < 1:
                self.moving = ImageTk.PhotoImage(arrow_image(*args, max(k, .02)), master=self.root)
                c.itemconfigure(arrow, image=self.moving)
                self.animation = self.root.after(16, step)
            else:
                c.itemconfigure(arrow, image=self.image(arrow_image, *args))
                self.animation = None
        step()

    def _scroll(self, *how) -> None:
        """The player scrolled the timeline."""
        self.canvas.yview(*how)
        self.follow = self.canvas.yview()[1] > .995

    def _scrolled(self, first: str, last: str) -> None:
        self.bar.set(first, last)
        if float(last) > .995:
            self.latest.frame.place_forget()
        else:
            self.latest.frame.place(relx=.5, rely=.9, anchor="center")
