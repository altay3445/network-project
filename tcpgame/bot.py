"""Auto player (machine side of auto mode).

The bot owns its own GameEngine (the same replicated engine as every program), so it
always knows the hidden truth: it catches every impossible packet, never sends a wrong
ERROR, and builds valid packets from the exact TCP state.
"""

from __future__ import annotations

import random
from typing import Optional

from .engine import GameEngine
from .protocol import ErrorMsg, Move, Packet, Wait
from .state import ack_chain, min_rwnd
from .validator import Impossible, Valid


class Bot:
    def __init__(self, side: str, traps: bool = False, pretend: bool = False,
                 trap_prob: float = 0.2, pretend_prob: float = 0.2,
                 bot_len: int = 10, bot_rwnd: int = 100, seed: Optional[int] = None) -> None:
        self.side = side
        self.traps = traps
        self.pretend = pretend
        self.trap_prob = trap_prob
        self.pretend_prob = pretend_prob
        self.bot_len = max(1, bot_len)
        self.bot_rwnd = max(0, bot_rwnd)
        self.rng = random.Random(seed)

    # ------------------------------------------------------------------ public
    def choose_move(self, engine: GameEngine) -> Move:
        pe = engine.pending
        if pe is not None:
            if pe.victim == self.side and not pe.responded:
                # The peer's last packet is impossible: always catch it (Scenario 1).
                return ErrorMsg()
            if pe.offender == self.side and pe.responded:
                # Our trap was missed. Report it (Scenario 2) or carry on (Scenario 3).
                if self.rng.random() < 0.5:
                    return ErrorMsg()
                return self.valid_move(engine, allow_pretend=False)
        move = self.valid_move(engine)
        if (self.traps and pe is None and isinstance(move, Packet)
                and self.rng.random() < self.trap_prob):
            trap = self.make_trap(engine, move)
            if trap is not None:
                return trap
        return move

    def valid_move(self, engine: GameEngine, allow_pretend: bool = True) -> Move:
        s = engine.sides[self.side]
        # Sequence number: fast retransmit starts exactly at snd_base; otherwise continue at
        # snd_next (which, after a retransmission, walks forward again = Go-Back-N).
        seq = s.snd_base if s.fast_retx_pending else s.snd_next
        # Ack: the longest in-order chain (cumulative ack), or pretend the newest data was lost.
        chain = ack_chain(s)
        ack = chain[-1]
        if (allow_pretend and self.pretend and len(chain) > 1
                and self.rng.random() < self.pretend_prob):
            ack = chain[0]  # repeat the previous ack: a legal pretended loss
        # rwnd: the configured value, but never below what Rule 1 allows.
        rwnd = max(self.bot_rwnd, min_rwnd(s), 0)
        # Length: as much as the advertised window allows, at most bot_len.
        avail = s.peer_ack + s.peer_rwnd - seq
        if avail <= 0:
            if engine.wait_allowed(self.side)[0]:
                return Wait()
            length = 1  # both sides stuck: 1-byte zero-window probe (TCP persist)
        else:
            length = min(self.bot_len, avail)
        p = Packet(seq, ack, rwnd, length)
        if engine.pending is None:  # while an error is pending, packets are not validated
            assert isinstance(engine.check(self.side, p), Valid), engine.check(self.side, p)
        return p

    def make_trap(self, engine: GameEngine, good: Packet) -> Optional[Packet]:
        """Mutate one field of a valid packet so that it becomes definitely impossible."""
        s = engine.sides[self.side]
        k = self.rng.randint(1, 15)
        right_edge = s.peer_ack + s.peer_rwnd
        candidates = [
            Packet(good.seq + k, good.ack, good.rwnd, good.length),          # seq gap
            Packet(max(0, good.seq - k), good.ack, good.rwnd, good.length),  # too-early retransmission
            Packet(good.seq, good.ack + k, good.rwnd, good.length),          # ack for unsent/unreceived bytes
            Packet(good.seq, max(0, good.ack - k), good.rwnd, good.length),  # ack going backwards
            Packet(good.seq, good.ack, max(0, min_rwnd(s) - k), good.length),  # rwnd shrinks too much
            Packet(good.seq, good.ack, good.rwnd, 0),                        # zero length
            Packet(good.seq, good.ack, good.rwnd, max(2, right_edge - good.seq + k)),  # window overflow
        ]
        self.rng.shuffle(candidates)
        for c in candidates:
            if isinstance(engine.check(self.side, c), Impossible):
                return c
        return None
