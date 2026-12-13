"""Text user interface and the game loop of one program.

- Human input never blocks the network: a stdin reader thread feeds a queue.
- `--script FILE` lines are consumed one by one when it is this player's turn.
- After every move the program prints the move, a short history and the score –
  never whether a packet is valid. Validity is only announced when a scenario ends.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from collections import deque
from typing import Optional

from .bot import Bot
from .engine import GameEngine, IllegalMove, TurnTimer, other
from .logger import GameLogger
from .protocol import (ErrorMsg, Hello, Packet, ProtocolError, Quit, Sync, Timeout, Wait)
from . import timeline, webui

HELP = ("Controls: 'seq ack rwnd len' (e.g. 10 20 100 5) sends a packet · E = ERROR · "
        "W = WAIT (only when your window is closed) · g = graph · s = score · h = history · q = quit")


# ----------------------------------------------------------------- parsing
def parse_command(line: str):
    """Parse one line of human input.

    Returns a tuple: ("packet", Packet) | ("error",) | ("wait",) | ("graph",) | ("score",) |
    ("history",) | ("quit",) | ("help",) | ("empty",) | ("invalid", hint).
    Invalid syntax is rejected locally – it is not an ERROR and costs nothing.
    """
    s = line.strip()
    if not s or s.startswith("#"):
        return ("empty",)
    low = s.lower()
    simple = {"e": "error", "error": "error", "w": "wait", "wait": "wait", "g": "graph",
              "s": "score", "h": "history", "q": "quit", "quit": "quit", "?": "help", "help": "help"}
    if low in simple:
        return (simple[low],)
    parts = s.replace(",", " ").split()
    if len(parts) != 4:
        return ("invalid", "enter exactly four integers 'seq ack rwnd len' (e.g. 10 20 100 5), "
                           "or E / W / g / s / h / q")
    try:
        seq, ack, rwnd, length = (int(x) for x in parts)
    except ValueError:
        return ("invalid", "seq, ack, rwnd and len must be whole numbers (e.g. 10 20 100 5)")
    return ("packet", Packet(seq, ack, rwnd, length))


def load_script(path: str) -> list:
    with open(path, encoding="utf-8") as f:
        return [ln.rstrip("\n") for ln in f]


# ------------------------------------------------------------------- input
class HumanInput:
    """Merges interactive stdin (any time) and script lines (only on this player's turn)."""

    def __init__(self, script: Optional[list] = None, use_stdin: bool = True) -> None:
        self.script = deque(script or [])
        self.q: "queue.Queue" = queue.Queue()
        self.pause_until = 0.0
        if use_stdin:
            threading.Thread(target=self._stdin_loop, daemon=True, name="stdin-reader").start()

    def _stdin_loop(self) -> None:
        while True:
            try:
                line = sys.stdin.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            self.q.put((line, False))

    def submit(self, line: str) -> None:
        """Input from the live window (called by its HTTP thread); same path as typed input."""
        self.q.put((line, True))

    def poll(self, my_turn: bool):
        """Return (line, echo) or (None, False). echo = the line is not visible in the terminal yet."""
        try:
            return self.q.get_nowait()
        except queue.Empty:
            pass
        while my_turn and self.script and time.monotonic() >= self.pause_until:
            line = self.script.popleft().strip()
            if not line or line.startswith("#"):
                continue
            if line.lower().startswith("pause"):
                # script-only directive for rehearsals/tests: stay silent for N seconds
                try:
                    secs = float(line.split()[1])
                except (IndexError, ValueError):
                    secs = 1.0
                self.pause_until = time.monotonic() + secs
                return None, False
            return line, True
        return None, False


# ------------------------------------------------------------------ session
class GameSession:
    def __init__(self, side: str, conn, args, out=None) -> None:
        self.side = side
        self.peer = other(side)
        self.conn = conn
        self.args = args
        self.kind = args.player
        self.out = out or (lambda t="": print(t, flush=True))
        self.engine = GameEngine()
        self.log = GameLogger(args.log_dir, side, echo=self.out)
        self.time_limit = float(args.time_limit)
        self.peer_kind = "?"
        self.hashes: dict = {0: (self.engine.score_tuple(), self.engine.state_hash())}
        self.peer_syncs: dict = {}
        self.sync_mismatches = 0
        self.running = True
        self.need_prompt = True
        self.warned = False
        self.bot: Optional[Bot] = None
        if self.kind == "bot":
            self.bot = Bot(side, traps=args.traps == "on", pretend=args.pretend == "on",
                           trap_prob=args.trap_prob, pretend_prob=args.pretend_prob,
                           bot_len=args.bot_len, bot_rwnd=args.bot_rwnd, seed=args.seed)
        self.bot_delay = float(os.environ.get("TCPGAME_BOT_DELAY", "0.5"))
        script = load_script(args.script) if args.script else None
        self.input = HumanInput(script, use_stdin=True)
        self.timer = TurnTimer(self.time_limit)
        self.turn_started = time.monotonic()
        self.notices: list = []          # announcements and input errors shown in the live window
        self.ui: Optional[webui.WebUI] = None
        if args.ui == "on" or (args.ui is None and self.kind == "human"):
            try:
                self.ui = webui.WebUI(self.input.submit)
            except OSError as e:         # the game must work without the window
                self.say(f"Live timeline not available: {e}")

    # --------------------------------------------------------------- helpers
    def update_ui(self, over: bool = False) -> None:
        if self.ui:
            self.ui.publish(webui.build_state(self.engine, self.side, self.kind, self.peer_kind,
                                              self.time_limit, self.notices, over),
                            None if over else self.timer.remaining())

    def notice(self, text: str, kind: str = "info") -> None:
        """kind: "info" = announcement, "input" = this player's input was refused, "alert" = fault."""
        self.notices.append({"id": len(self.notices) + 1, "kind": kind, "text": text})

    def refuse(self, text: str) -> None:
        self.say(f"  ! {text}")
        self.notice(text, "input")
        self.update_ui()

    def say(self, text: str = "") -> None:
        self.log.log(text)

    def score_line(self) -> str:
        a, b = self.engine.score_tuple()
        return f"Score: A {a} – {b} B"

    def prompt(self) -> None:
        if self.kind != "human":
            return
        if self.engine.turn == self.side:
            secs = int(round(self.timer.remaining()))
            sys.stdout.write(f"[{self.side}] your move ({secs}s) > ")
        else:
            sys.stdout.write(f"[{self.side}] waiting for {self.peer} … (g/s/h/q available) > ")
        sys.stdout.flush()

    def show_history(self, last: Optional[int] = 8) -> None:
        rows = self.engine.history_rows(last)
        self.say("    #  dir      seq   ack  rwnd  len  notes")
        for r in rows:
            self.say("  " + r)

    def save_graph(self, open_it: bool) -> str:
        path = timeline.render(self.engine.moves, self.log.png_path,
                               title=f"TCP Game – timeline ({self.side})",
                               final_score=self.engine.score_tuple())
        if open_it:
            timeline.open_file(path)
        return path

    # ------------------------------------------------------------- handshake
    def handshake(self) -> bool:
        self.conn.send(Hello(time_limit=int(self.time_limit), peer_kind=self.kind))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                msg = self.conn.inbox.get(timeout=0.2)
            except queue.Empty:
                continue
            if msg is None:
                self.say("Connection closed during handshake.")
                return False
            if isinstance(msg, Hello):
                self.peer_kind = msg.peer_kind
                if self.side == "B":
                    self.time_limit = float(msg.time_limit)  # the server's limit is used by both
                    self.timer = TurnTimer(self.time_limit)
                return True
            self.say(f"Protocol fault: expected HELLO, got {msg!r} – ignored.")
        self.say("No HELLO from the peer.")
        return False

    # ------------------------------------------------------------------- run
    def run(self) -> int:
        if not self.handshake():
            self.conn.close()
            return 1
        mode = "two-player mode" if self.kind == self.peer_kind == "human" else "auto mode"
        role = "server" if self.side == "A" else "client"
        self.say(f"=== TCP Game – you are Player {self.side} ({role}, {self.kind}) vs "
                 f"{self.peer} ({self.peer_kind}) – {mode} ===")
        self.say(f"Start: seq=0 ack=0 rwnd=100 on both sides · time limit {int(self.time_limit)}s · A sends first")
        if self.kind == "human":
            self.say(HELP)
        self.say(self.score_line())
        self.timer.restart()
        self.turn_started = time.monotonic()
        if self.ui:
            self.update_ui()
            self.say(f"Live timeline: {self.ui.url}")
            self.ui.open()
        try:
            while self.running:
                self.step()
        except KeyboardInterrupt:
            self.say("Interrupted – quitting.")
            self.conn.send(Quit())
        self.finish()
        return 0

    def step(self) -> None:
        # 1) network messages first, so the local view is up to date
        try:
            msg = self.conn.inbox.get(timeout=0.05)
            self.handle_remote(msg)
            return
        except queue.Empty:
            pass
        my_turn = self.engine.turn == self.side
        # 2) response time limit (Rule 3) – only the program of the side to move checks it
        if my_turn:
            rem = self.timer.remaining()
            if self.kind == "human" and rem <= 10 and not self.warned and self.time_limit > 15:
                self.warned = True
                self.say(f"\n[{self.side}] {int(rem)}s left!")
                self.need_prompt = True
            if self.timer.expired():
                mv = self.engine.on_timer_expired(self.side)
                if isinstance(mv, Wait):
                    self.say(f"\nTime is up, but {self.side}'s usable window is closed – "
                             f"{self.side} cannot send, so WAIT is sent automatically (no penalty).")
                self.local_move(mv)
                return
        # 3) local input
        if self.kind == "bot":
            if my_turn and time.monotonic() - self.turn_started >= self.bot_delay:
                self.local_move(self.bot.choose_move(self.engine))
            line, _ = self.input.poll(False)  # still allow q/g/s/h on the bot's console
            if line is not None:
                self.handle_line(line, allow_moves=False)
            return
        if self.need_prompt:
            self.need_prompt = False
            self.prompt()
        line, echo = self.input.poll(my_turn)
        if line is not None:
            if echo:
                self.out(line.strip())
            self.handle_line(line)
            if self.running:
                self.need_prompt = True

    def handle_line(self, line: str, allow_moves: bool = True) -> None:
        cmd = parse_command(line)
        k = cmd[0]
        if k == "empty":
            return
        if k == "invalid":
            self.refuse(cmd[1])
            return
        if k == "help":
            self.say(HELP)
            return
        if k == "score":
            self.say(self.score_line())
            return
        if k == "history":
            self.show_history(None)
            return
        if k == "graph":
            self.say(f"Timeline saved: {self.save_graph(open_it=True)}")
            return
        if k == "quit":
            self.say(f"{self.side} quits.")
            self.conn.send(Quit())
            self.running = False
            return
        if not allow_moves:
            return
        if self.engine.turn != self.side:
            self.refuse(f"not your turn – waiting for {self.peer}")
            return
        if k == "packet":
            self.local_move(cmd[1])
        elif k == "error":
            self.local_move(ErrorMsg())
        elif k == "wait":
            self.local_move(Wait())

    # ----------------------------------------------------------------- moves
    def local_move(self, move) -> None:
        try:
            events = self.engine.apply_move(self.side, move)
        except IllegalMove as e:
            self.refuse(f"not allowed: {e}")
            return
        self.conn.send(move)
        self.after_move(self.side, events)

    def handle_remote(self, msg) -> None:
        if msg is None:
            if self.running:
                self.say(f"\nConnection to {self.peer} closed.")
                self.notice(f"Connection to {self.peer} closed.", "alert")
            self.running = False
            return
        if isinstance(msg, ProtocolError):
            self.say(f"\n  ! protocol fault: undecodable message from {self.peer} ({msg}) – ignored")
            self.notice(f"Protocol fault: undecodable message from {self.peer} – ignored", "alert")
            self.update_ui()
            self.need_prompt = True
            return
        if isinstance(msg, Quit):
            self.say(f"\n{self.peer} quit the game.")
            self.notice(f"{self.peer} quit the game.")
            self.running = False
            return
        if isinstance(msg, Sync):
            self.peer_syncs[msg.move] = (tuple(msg.score), msg.hash)
            self.check_syncs()
            return
        if isinstance(msg, Hello):
            return
        if isinstance(msg, (Packet, ErrorMsg, Wait, Timeout)):
            try:
                events = self.engine.apply_move(self.peer, msg)
            except IllegalMove as e:
                # FAQ: handle gracefully – log it, ignore it, tell the user.
                self.say(f"\n  ! protocol fault: {self.peer} sent {msg!r} out of turn/not allowed ({e}) – ignored")
                self.notice(f"Protocol fault: {self.peer} sent a message out of turn – ignored", "alert")
                self.update_ui()
                self.need_prompt = True
                return
            self.after_move(self.peer, events)

    def after_move(self, mover: str, events: list) -> None:
        before = self.hashes[max(self.hashes)][0]
        m = self.engine.moves[-1]
        arrow = ("A→B" if m.side == "A" else "B→A") if m.kind != "TIMEOUT" else f"{m.side}"
        if m.kind == "PKT":
            desc = f"seq={m.seq} ack={m.ack} rwnd={m.rwnd} len={m.length}"
        else:
            desc = m.kind
        self.say(f"\n--> move #{m.n} {arrow}  {desc}")
        for ev in events:
            self.log.event(ev.kind, ev.text, ev.score)
            self.notice(ev.text)
            if ev.kind == "timeout":
                self.say(f"*** {ev.text}")
            else:
                self.say("*" * 72)
                self.say(f"*** {ev.text}")
                self.say("*" * 72)
        self.show_history(8)
        self.say(self.score_line())
        n = len(self.engine.moves)
        self.hashes[n] = (self.engine.score_tuple(), self.engine.state_hash())
        if self.engine.score_tuple() != before:
            self.conn.send(Sync(self.engine.score_tuple(), self.hashes[n][1], n))
        self.check_syncs()
        self.timer.restart()
        self.turn_started = time.monotonic()
        self.warned = False
        self.need_prompt = True
        self.update_ui()

    def check_syncs(self) -> None:
        for n in list(self.peer_syncs):
            if n in self.hashes:
                theirs = self.peer_syncs.pop(n)
                mine = self.hashes[n]
                if theirs != mine:
                    self.sync_mismatches += 1
                    self.say("!" * 72)
                    self.say(f"!!! SCORE/STATE MISMATCH after move {n}: mine {mine}, {self.peer}'s {theirs}")
                    self.say("!" * 72)
                    self.notice(f"SCORE/STATE MISMATCH after move {n}", "alert")
                    self.update_ui()
                else:
                    self.log.log(f"SYNC ok after move {n}: score {mine[0]} hash {mine[1]}", show=False)

    # ---------------------------------------------------------------- finish
    def finish(self) -> None:
        self.say("\n=== Game over ===")
        self.show_history(None)
        a, b = self.engine.score_tuple()
        self.say(f"FINAL SCORE: A {a} – {b} B")
        meta = {"side": self.side, "player": self.kind, "peer_kind": self.peer_kind,
                "time_limit": self.time_limit, "sync_mismatches": self.sync_mismatches,
                "args": {k: v for k, v in vars(self.args).items()}}
        try:
            png = self.save_graph(open_it=False)
            self.say(f"Timeline saved: {png}")
        except Exception as e:  # never lose the log because of the graph
            self.say(f"Could not draw timeline: {e}")
        self.say(f"Log saved: {self.log.save_json(self.engine, meta)} and {self.log.text_path}")
        self.log.close()
        self.conn.close()
        if self.ui:
            self.update_ui(over=True)
            self.ui.close()
