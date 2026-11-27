"""GameEngine: the replicated, deterministic game state machine.

Both programs feed the *same ordered list of moves* (their own and the peer's) into
their own GameEngine, so both compute the same TCP state, the same hidden validity
results and the same score by construction.

Responsibilities: turn order, hidden validation, the pending error, scenarios 1–3,
wrong ERROR, rollback to the last valid state, timeouts / WAIT (Rule 3), snapshots and
the state hash used by SYNC. Pure code – no sockets, no input, no printing.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from .protocol import ErrorMsg, Move, Packet, Timeout, Wait
from .state import SideState, apply_receive, apply_send, usable_window
from .validator import CHECK_NAMES, Impossible, validate

SIDES = ("A", "B")


def other(side: str) -> str:
    return "B" if side == "A" else "A"


class IllegalMove(Exception):
    """A move that the game itself does not allow (wrong turn, WAIT not allowed).

    This is a local/protocol fault, *not* a TCP validity question: it never reveals
    anything about whether a packet is possible in TCP.
    """


@dataclass
class MoveRecord:
    n: int                      # 1-based move number
    side: str                   # sender
    kind: str                   # "PKT", "ERROR", "WAIT", "TIMEOUT"
    seq: Optional[int] = None
    ack: Optional[int] = None
    rwnd: Optional[int] = None
    length: Optional[int] = None
    retransmission: bool = False
    probe: bool = False
    fast_retransmit: bool = False
    cancelled: bool = False     # set when a scenario rolls the game back
    impossible: bool = False    # revealed only after the scenario is resolved
    reason: str = ""            # why it was impossible (revealed after resolution)
    note: str = ""              # scenario / penalty text attached to this move
    score_after: tuple = (0, 0)
    score_delta: dict = field(default_factory=dict)  # e.g. {"B": +1}

    def label(self) -> str:
        if self.kind == "PKT":
            return f"#{self.n} seq={self.seq} ack={self.ack} rwnd={self.rwnd} len={self.length}"
        if self.kind == "TIMEOUT":
            return f"#{self.n} TIMEOUT {self.side}"
        return f"#{self.n} {self.kind}"

    def to_dict(self) -> dict:
        return dict(self.__dict__, score_after=list(self.score_after))


@dataclass
class PendingError:
    move_index: int     # index into GameEngine.moves of the impossible packet
    offender: str
    victim: str
    check: int
    reason: str
    snapshot: dict      # engine state right before the impossible packet
    responded: bool = False  # victim has already answered with a normal packet / WAIT


@dataclass
class Event:
    """Something both programs announce (only produced when a scenario/penalty happens)."""
    kind: str      # "scenario1", "scenario2", "scenario3", "wrong_error", "timeout", "auto_wait"
    text: str
    score: tuple


class GameEngine:
    def __init__(self) -> None:
        self.sides: dict = {"A": SideState(), "B": SideState()}
        self.turn: str = "A"            # A sends first
        self.score: dict = {"A": 0, "B": 0}
        self.moves: list = []           # list[MoveRecord], including cancelled ones
        self.pending: Optional[PendingError] = None
        # (side, kind) of the last real move (PKT/WAIT/ERROR that was not void); timeouts and
        # wrong ERRORs do not count. Used for the "both sides stuck" WAIT rule.
        self.last_move: Optional[tuple] = None

    # ------------------------------------------------------------------ queries
    def usable_window(self, side: str) -> int:
        return usable_window(self.sides[side])

    def wait_allowed(self, side: str) -> tuple:
        """(allowed, reason). WAIT is a game move, not a TCP segment (our Rule 3 design)."""
        if usable_window(self.sides[side]) > 0:
            return False, f"WAIT is only allowed when your usable window is 0 (it is {self.usable_window(side)})"
        if self.last_move == (other(side), "WAIT"):
            # Both sides are stuck: somebody must send a 1-byte window probe (TCP persist
            # timer), otherwise the game would deadlock.
            return False, "the peer just sent WAIT: both windows are closed, send a 1-byte window probe"
        return True, ""

    def check(self, side: str, p: Packet):
        """Hidden validity of p if `side` sent it now (does not change anything)."""
        return validate(p, self.sides[side], side)

    def on_timer_expired(self, side: str) -> Move:
        """What the program of `side` sends when its response time is over (Rule 3).

        If the side cannot send (usable window <= 0) it is not the side that must send:
        it WAITs automatically without penalty. Otherwise it is penalized with TIMEOUT.
        """
        if self.wait_allowed(side)[0]:
            return Wait()
        return Timeout(side)

    def score_tuple(self) -> tuple:
        return (self.score["A"], self.score["B"])

    # ---------------------------------------------------------------- snapshot
    def _snapshot(self) -> dict:
        return {"sides": {k: v.copy() for k, v in self.sides.items()},
                "turn": self.turn, "last_move": self.last_move}

    def _restore(self, snap: dict) -> None:
        self.sides = {k: v.copy() for k, v in snap["sides"].items()}
        self.turn = snap["turn"]
        self.last_move = snap["last_move"]

    def canonical_state(self) -> dict:
        return {
            "sides": {k: v.to_dict() for k, v in self.sides.items()},
            "turn": self.turn,
            "score": self.score_tuple(),
            "moves": len(self.moves),
            "cancelled": [m.n for m in self.moves if m.cancelled],
            "pending": None if self.pending is None else
            [self.pending.move_index, self.pending.offender, self.pending.responded],
            "last_move": self.last_move,
        }

    def state_hash(self) -> str:
        blob = json.dumps(self.canonical_state(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()[:16]

    # ------------------------------------------------------------------- moves
    def apply_move(self, side: str, move: Move) -> list:
        """Apply one move by `side`. Returns a list of Event (empty for a quiet move).

        Raises IllegalMove for game-level faults (wrong turn, WAIT not allowed)."""
        if side not in SIDES:
            raise IllegalMove(f"unknown side {side!r}")
        if isinstance(move, Timeout):
            if move.side != side:
                raise IllegalMove(f"{side} cannot report a timeout for {move.side}")
            if side != self.turn:
                raise IllegalMove(f"TIMEOUT from {side}, but it is {self.turn}'s turn")
            return self._timeout(side)
        if side != self.turn:
            raise IllegalMove(f"it is {self.turn}'s turn, not {side}'s")
        if isinstance(move, Packet):
            return self._packet(side, move)
        if isinstance(move, ErrorMsg):
            return self._error(side)
        if isinstance(move, Wait):
            ok, why = self.wait_allowed(side)
            if not ok:
                raise IllegalMove(why)
            return self._wait(side)
        raise IllegalMove(f"not a move: {move!r}")

    def _record(self, side: str, kind: str, p: Optional[Packet] = None, **flags) -> MoveRecord:
        rec = MoveRecord(n=len(self.moves) + 1, side=side, kind=kind, **flags)
        if p is not None:
            rec.seq, rec.ack, rec.rwnd, rec.length = p.seq, p.ack, p.rwnd, p.length
        rec.score_after = self.score_tuple()
        self.moves.append(rec)
        return rec

    def _deliver(self, side: str, p: Packet) -> dict:
        info = apply_send(self.sides[side], p)
        apply_receive(self.sides[other(side)], p)
        return info

    def _packet(self, side: str, p: Packet) -> list:
        if self.pending is None:
            result = self.check(side, p)
            snap = self._snapshot()
            info = self._deliver(side, p)
            self._record(side, "PKT", p, **info)
            if isinstance(result, Impossible):
                # Hidden: remember the first impossible packet, tell nobody yet.
                self.pending = PendingError(len(self.moves) - 1, side, other(side),
                                            result.check, result.reason, snap)
            self.turn = other(side)
            self.last_move = (side, "PKT")
            return []
        return self._normal_while_pending(side, "PKT", p)

    def _wait(self, side: str) -> list:
        if self.pending is None:
            self._record(side, "WAIT")
            self.turn = other(side)
            self.last_move = (side, "WAIT")
            return []
        return self._normal_while_pending(side, "WAIT", None)

    def _normal_while_pending(self, side: str, kind: str, p: Optional[Packet]) -> list:
        pe = self.pending
        if side == pe.victim and not pe.responded:
            # The victim did not notice: apply without validating (it will be cancelled anyway).
            pe.responded = True
            info = self._deliver(side, p) if p is not None else {}
            self._record(side, kind, p, **info)
            self.turn = other(side)
            self.last_move = (side, kind)
            return []
        # Offender continues normally after the victim missed it -> Scenario 3.
        self._record(side, kind, p)
        self.score[pe.offender] -= 1
        self.score[pe.victim] -= 1
        text = (f"Scenario 3 – nobody noticed: packet #{self._imp_n()} from {pe.offender} was impossible. "
                f"A and B both lose 1 point.")
        return [self._resolve("scenario3", text, {pe.offender: -1, pe.victim: -1}, "Scenario 3: A −1, B −1")]

    def _error(self, side: str) -> list:
        pe = self.pending
        if pe is None:
            # Wrong ERROR: no impossible packet was sent. The ERROR is void, the sender loses a
            # point and must now send a proper packet (turn does not change).
            rec = self._record(side, "ERROR")
            self.score[side] -= 1
            rec.score_after = self.score_tuple()
            rec.score_delta = {side: -1}
            rec.note = f"wrong ERROR: {side} −1"
            return [Event("wrong_error",
                          f"Wrong ERROR by {side}: no impossible packet was sent. {side} loses 1 point; "
                          f"the ERROR is void and {side} must now send a proper packet.",
                          self.score_tuple())]
        self._record(side, "ERROR")
        if side == pe.victim and not pe.responded:
            self.score[side] += 1
            text = f"Scenario 1 – {side} caught the error: packet #{self._imp_n()} from {pe.offender} was impossible. {side} gains 1 point."
            return [self._resolve("scenario1", text, {side: +1}, f"Scenario 1: {side} +1")]
        # side == offender and the victim already answered normally.
        self.score[side] += 1
        text = (f"Scenario 2 – {pe.victim} missed the error and {side} reported it: packet #{self._imp_n()} "
                f"from {side} was impossible. {side} gains 1 point.")
        return [self._resolve("scenario2", text, {side: +1}, f"Scenario 2: {side} +1")]

    def _imp_n(self) -> int:
        return self.moves[self.pending.move_index].n

    def _resolve(self, kind: str, text: str, delta: dict, note: str) -> Event:
        """Common end of scenarios 1–3: reveal, cancel, roll back, give the turn to the offender."""
        pe = self.pending
        imp = self.moves[pe.move_index]
        imp.impossible = True
        imp.reason = f"check {pe.check} ({CHECK_NAMES[pe.check]}): {pe.reason}"
        last = self.moves[-1]
        for m in self.moves[pe.move_index:]:
            # Everything sent from the impossible packet onward is cancelled. The resolving
            # ERROR stays visible as ERROR; timeouts (penalties) are not undone.
            if m.kind in ("PKT", "WAIT") or (m.kind == "ERROR" and m is not last):
                m.cancelled = True
        self._restore(pe.snapshot)
        self.turn = pe.offender
        self.pending = None
        last.score_after = self.score_tuple()
        last.score_delta = delta
        cancelled = [m.n for m in self.moves if m.cancelled and m.n >= imp.n]
        rng = f"#{cancelled[0]}" if len(cancelled) == 1 else f"#{cancelled[0]}–#{cancelled[-1]}"
        last.note = note
        full = (f"{text} Reason: {imp.reason}. Cancelled: {rng}. "
                f"{pe.offender} sends again from the last valid state.")
        return Event(kind, full, self.score_tuple())

    def _timeout(self, side: str) -> list:
        self.score[side] -= 1
        rec = self._record(side, "TIMEOUT")
        rec.score_after = self.score_tuple()
        rec.score_delta = {side: -1}
        rec.note = f"timeout: {side} −1"
        return [Event("timeout", f"Time limit exceeded: {side} must send and did not respond in time. "
                                 f"{side} loses 1 point; it is still {side}'s turn.", self.score_tuple())]

    # ----------------------------------------------------------------- display
    def history_rows(self, last: Optional[int] = None) -> list:
        rows = self.moves if last is None else self.moves[-last:]
        out = []
        for m in rows:
            d = ("A→B" if m.side == "A" else "B→A") if m.kind != "TIMEOUT" else f"{m.side}  "
            if m.kind == "PKT":
                vals = f"{m.seq:>5} {m.ack:>5} {m.rwnd:>5} {m.length:>4}"
            else:
                vals = f"{m.kind:^23}"
            tags = []
            if m.cancelled:
                tags.append("(cancelled)")
            if m.impossible:
                tags.append("IMPOSSIBLE")
            if m.note:
                tags.append(m.note)
            out.append(f"{m.n:>3}  {d}  {vals}  {' '.join(tags)}")
        return out


class TurnTimer:
    """Per-turn response timer (Rule 3). `clock` is injectable so tests use a fake clock."""

    def __init__(self, limit: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.clock = clock
        self.start = clock()

    def restart(self) -> None:
        self.start = self.clock()

    def remaining(self) -> float:
        return max(0.0, self.limit - (self.clock() - self.start))

    def expired(self) -> bool:
        return self.clock() - self.start >= self.limit
