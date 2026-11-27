"""Engine tests: hidden validation, scenarios 1–3, wrong ERROR, rollback, turn order."""

import pytest

from helpers import EXAMPLE, P, play
from tcpgame.engine import GameEngine, IllegalMove
from tcpgame.protocol import ErrorMsg, Packet, Wait
from tcpgame.validator import Valid

E = ErrorMsg()

# Prefix + one impossible packet, for each offender.
# A offender: the slide example (rwnd 50 < 80).
A_PREFIX = [("A", P("0 0 100 10")), ("B", P("0 10 100 20"))]
A_BAD = ("A", P("10 20 50 10"))
A_FIX = ("A", P("10 20 80 10"))
# B offender: B acks bytes that were never sent.
B_PREFIX = [("A", P("0 0 100 10"))]
B_BAD = ("B", P("0 15 100 20"))
B_FIX = ("B", P("0 10 100 20"))


def cases():
    return [("A", A_PREFIX, A_BAD, A_FIX), ("B", B_PREFIX, B_BAD, B_FIX)]


def test_turn_order():
    e = GameEngine()
    with pytest.raises(IllegalMove):
        e.apply_move("B", P("0 0 100 10"))  # A sends first
    e.apply_move("A", P("0 0 100 10"))
    assert e.turn == "B"
    with pytest.raises(IllegalMove):
        e.apply_move("A", P("10 0 100 10"))  # no two in a row
    e.apply_move("B", P("0 10 100 10"))
    assert e.turn == "A" and len(e.moves) == 2


def test_impossible_is_hidden_until_resolved():
    e, ev = play(A_PREFIX + [A_BAD])
    assert ev == [] and e.pending is not None
    assert not any(m.impossible for m in e.moves)  # nothing revealed yet
    assert e.score_tuple() == (0, 0)


@pytest.mark.parametrize("off,prefix,bad,fix", cases())
def test_scenario1(off, prefix, bad, fix):
    vic = "B" if off == "A" else "A"
    e, ev = play(prefix + [bad, (vic, E)])
    assert [x.kind for x in ev] == ["scenario1"]
    assert e.score[vic] == 1 and e.score[off] == 0
    assert e.turn == off and e.pending is None
    imp = e.moves[len(prefix)]
    assert imp.impossible and imp.cancelled and imp.reason
    assert not e.moves[-1].cancelled and e.moves[-1].kind == "ERROR"
    # rolled back to the state before the impossible packet: the fix is valid and play goes on
    assert isinstance(e.check(*fix), Valid)
    e.apply_move(*fix)
    assert e.turn == vic


@pytest.mark.parametrize("off,prefix,bad,fix", cases())
def test_scenario2(off, prefix, bad, fix):
    vic = "B" if off == "A" else "A"
    e, _ = play(prefix + [bad])
    # victim answers with something normal (here: pretend loss / whatever, not validated)
    vs = e.sides[vic]
    e.apply_move(vic, Packet(vs.snd_next, vs.rcv_next, 100, 1))
    ev = e.apply_move(off, E)
    assert [x.kind for x in ev] == ["scenario2"]
    assert e.score[off] == 1 and e.score[vic] == 0
    assert e.turn == off
    assert [m.cancelled for m in e.moves[len(prefix):]] == [True, True, False]
    assert isinstance(e.check(*fix), Valid)
    e.apply_move(*fix)


@pytest.mark.parametrize("off,prefix,bad,fix", cases())
def test_scenario3(off, prefix, bad, fix):
    vic = "B" if off == "A" else "A"
    e, _ = play(prefix + [bad])
    vs = e.sides[vic]
    e.apply_move(vic, Packet(vs.snd_next, vs.rcv_next, 100, 1))
    os_ = e.sides[off]
    ev = e.apply_move(off, Packet(os_.snd_next, os_.rcv_next, 100, 1))
    assert [x.kind for x in ev] == ["scenario3"]
    assert e.score_tuple() == (-1, -1)
    assert e.turn == off
    assert all(m.cancelled for m in e.moves[len(prefix):])
    before = play(prefix)[0]
    assert {k: v.to_dict() for k, v in e.sides.items()} == {k: v.to_dict() for k, v in before.sides.items()}
    e.apply_move(*fix)
    assert e.turn == vic


@pytest.mark.parametrize("side", ["A", "B"])
def test_wrong_error(side):
    e = GameEngine()
    if side == "B":
        e.apply_move("A", P("0 0 100 10"))
    ev = e.apply_move(side, E)
    assert [x.kind for x in ev] == ["wrong_error"]
    assert e.score[side] == -1
    assert e.turn == side  # must now send a proper packet
    e.apply_move(side, P("0 10 100 10") if side == "B" else P("0 0 100 10"))
    assert e.turn != side


def test_wrong_error_against_pretended_loss():
    # pretending a loss is legal: ERROR against it is a wrong ERROR
    e, _ = play(EXAMPLE[:4])
    ev = e.apply_move("A", E)
    assert ev[0].kind == "wrong_error" and e.score_tuple() == (-1, 0)


def test_error_on_example_after_rollback_continues_example():
    # an impossible packet in the middle of the worked example, caught, then the example goes on
    e, _ = play(EXAMPLE[:6])
    e.apply_move("A", P("10 30 100 10"))  # too-early retransmission
    ev = e.apply_move("B", E)
    assert ev[0].kind == "scenario1" and e.score_tuple() == (0, 1)
    e, _ = play(EXAMPLE[6:], e)  # the rest of the example is still valid
    assert e.pending is None and e.score_tuple() == (0, 1)


def test_only_first_impossible_counts():
    e, _ = play(A_PREFIX + [A_BAD])
    e.apply_move("B", P("999 999 0 0"))  # also impossible, but not validated while pending
    ev = e.apply_move("A", E)
    assert ev[0].kind == "scenario2" and e.score_tuple() == (1, 0)
    assert "rwnd 50 < 80" in ev[0].text


def test_both_engines_agree_hash():
    a, _ = play(EXAMPLE)
    b, _ = play(EXAMPLE)
    assert a.state_hash() == b.state_hash()
    b.apply_move("B", E)
    assert a.state_hash() != b.state_hash()


def test_wait_is_a_normal_response_for_scenario():
    # B closes the window with an impossible packet; A WAITs (did not notice), B reports -> sc 2
    e, _ = play([("A", P("0 0 100 100"))])
    e.apply_move("B", P("0 100 0 0"))   # len 0: impossible; window 0
    e.apply_move("A", Wait())
    ev = e.apply_move("B", E)
    assert ev[0].kind == "scenario2" and e.score_tuple() == (0, 1)
