"""Rule 3: time limit, WAIT, rwnd = 0 (fake clock, no sleeping)."""

import pytest

from helpers import P, play
from tcpgame.engine import GameEngine, IllegalMove, TurnTimer
from tcpgame.protocol import Timeout, Wait


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_timer_with_fake_clock():
    c = FakeClock()
    t = TurnTimer(60, clock=c)
    c.t = 59.9
    assert not t.expired() and t.remaining() == pytest.approx(0.1)
    c.t = 60
    assert t.expired()
    t.restart()
    assert not t.expired() and t.remaining() == 60


def test_normal_timeout_penalty():
    e = GameEngine()
    mv = e.on_timer_expired("A")
    assert mv == Timeout("A")
    ev = e.apply_move("A", mv)
    assert ev[0].kind == "timeout" and e.score_tuple() == (-1, 0)
    assert e.turn == "A"  # still A's turn
    with pytest.raises(IllegalMove):
        e.apply_move("B", Timeout("B"))  # only the side to move can time out


def close_window():
    # A fills B's window (100 bytes); B advertises rwnd = 0
    return play([("A", P("0 0 100 100")), ("B", P("0 100 0 10"))])[0]


def test_rwnd_zero_wait_then_receiver_penalized():
    e = close_window()
    assert e.usable_window("A") == 0
    # A cannot send data: its timeout is not penalised, it WAITs automatically
    mv = e.on_timer_expired("A")
    assert mv == Wait()
    e.apply_move("A", mv)
    assert e.score_tuple() == (0, 0) and e.turn == "B"
    # B (who closed the window) must send the window update; B's timeout is penalised
    assert not e.wait_allowed("B")[0]
    mv = e.on_timer_expired("B")
    assert mv == Timeout("B")
    e.apply_move("B", mv)
    assert e.score_tuple() == (0, -1) and e.turn == "B"
    # B re-opens the window: A can send again
    e.apply_move("B", P("10 100 50 10"))
    assert e.usable_window("A") == 50 and not e.wait_allowed("A")[0]
    e.apply_move("A", P("100 20 100 50"))


def test_wait_not_allowed_with_open_window():
    e = GameEngine()
    with pytest.raises(IllegalMove):
        e.apply_move("A", Wait())


def test_receiver_may_keep_window_closed():
    e = close_window()
    e.apply_move("A", Wait())
    e.apply_move("B", P("10 100 0 10"))   # B sends data but keeps rwnd 0 (it received nothing)
    assert e.wait_allowed("A")[0]
    e.apply_move("A", Wait())


def test_both_stuck_requires_probe():
    # Both windows closed: A fills B, B fills A, both advertise 0.
    e, _ = play([("A", P("0 0 100 100")), ("B", P("0 100 0 100"))])
    assert e.usable_window("A") == 0
    # A can WAIT; B (window closed by A? no – A advertised 100) ...
    e.apply_move("A", P("100 100 0 1"))  # A probes and advertises rwnd 0 (received 100)
    assert e.usable_window("B") <= 0
    e.apply_move("B", Wait())            # B is stuck too and WAITs
    # A is stuck and the peer just WAITed: WAIT is no longer allowed, timeout is penalised
    ok, why = e.wait_allowed("A")
    assert not ok and "probe" in why
    with pytest.raises(IllegalMove):
        e.apply_move("A", Wait())
    assert e.on_timer_expired("A") == Timeout("A")
    e.apply_move("A", P("100 100 0 1"))  # 1-byte window probe is valid
    assert e.pending is None


def test_small_rwnd_flow():
    e, _ = play([("A", P("0 0 100 80")), ("B", P("0 80 20 10"))])
    assert e.usable_window("A") == 20
    e.apply_move("A", P("80 10 100 20"))
    assert e.usable_window("A") == 0 and e.pending is None
