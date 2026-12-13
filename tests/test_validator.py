"""Validator + state tests (Rule 1, checks 1–5)."""

import pytest

from helpers import EXAMPLE, P, play
from tcpgame.engine import GameEngine
from tcpgame.protocol import Packet
from tcpgame.validator import Impossible, Valid

# expected sender/receiver state after each packet of the worked example:
# (side, snd_base, snd_next, rcv_next, ack_count, fast_retx_pending)
EXPECTED = [
    [("A", 0, 10, 0, 0, False), ("B", 0, 0, 0, 1, False)],
    [("B", 0, 20, 10, 1, False), ("A", 10, 10, 0, 1, False)],
    [("A", 10, 20, 20, 1, False), ("B", 20, 20, 10, 1, False)],
    [("B", 20, 25, 10, 1, False), ("A", 10, 20, 20, 2, False)],
    [("A", 10, 30, 25, 2, False), ("B", 25, 25, 10, 1, False)],
    [("B", 25, 30, 10, 1, False), ("A", 10, 30, 25, 3, False)],
    [("A", 10, 40, 30, 3, False), ("B", 30, 30, 10, 1, False)],
    [("B", 30, 35, 10, 1, False), ("A", 10, 40, 30, 4, True)],
    [("A", 10, 20, 35, 1, False), ("B", 35, 35, 10, 1, False)],
    [("B", 35, 40, 20, 1, False), ("A", 20, 20, 35, 1, False)],
    [("A", 20, 30, 40, 1, False), ("B", 40, 40, 20, 1, False)],
]


def test_worked_example_all_valid_and_states():
    e = GameEngine()
    for i, (side, p) in enumerate(EXAMPLE):
        assert isinstance(e.check(side, p), Valid), (i + 1, e.check(side, p))
        assert e.apply_move(side, p) == []
        for name, base, nxt, rcv, cnt, frp in EXPECTED[i]:
            s = e.sides[name]
            assert (s.snd_base, s.snd_next, s.rcv_next, s.ack_count, s.fast_retx_pending) == \
                   (base, nxt, rcv, cnt, frp), (i + 1, name, s)
    assert e.pending is None and e.score_tuple() == (0, 0)
    # the retransmission (#9) and the GBN resend (#11) are flagged as retransmissions
    assert [m.n for m in e.moves if m.retransmission] == [9, 11]
    assert e.moves[8].fast_retransmit


def state_before(n):
    """Engine after the first n-1 packets of the example."""
    return play(EXAMPLE[:n - 1])[0]


def test_retransmission_too_late():
    e = state_before(9)
    r = e.check("A", P("40 35 100 10"))
    assert isinstance(r, Impossible) and r.check == 2


def test_retransmission_too_early():
    e = state_before(7)
    r = e.check("A", P("10 30 100 10"))
    assert isinstance(r, Impossible) and r.check == 2


def test_go_back_n_must_resend_not_skip():
    e = state_before(11)
    assert isinstance(e.check("A", P("40 40 100 10")), Impossible)   # skipping old data
    assert isinstance(e.check("A", P("20 40 100 10")), Valid)
    assert isinstance(e.check("A", P("20 40 100 15")), Valid)        # segment sizes may differ


def test_receiver_ack_advances_only_with_retransmitted_data():
    e = state_before(10)
    assert isinstance(e.check("B", P("35 20 100 5")), Valid)
    assert isinstance(e.check("B", P("35 30 100 5")), Impossible)  # 20-29 not yet resent
    assert isinstance(e.check("B", P("35 40 100 5")), Impossible)


def test_slide_rwnd_example():
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 100 20"))])
    r = e.check("A", P("10 20 50 10"))
    assert isinstance(r, Impossible) and r.check == 5
    assert r.reason == "rwnd 50 < 80: A's rwnd was 100 and it received 20 bytes"
    assert isinstance(e.check("A", P("10 20 80 10")), Valid)
    assert isinstance(e.check("A", P("10 20 500 10")), Valid)  # may grow freely


def test_rwnd_assignment_example_20_minus_10():
    # last rwnd 20, receive 10 bytes -> next rwnd >= 10 (5 impossible)
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 90 10")), ("A", P("10 10 100 10")),
                 ("B", P("10 20 90 10"))])
    e, _ = play([("A", P("20 20 100 10")), ("B", P("20 30 80 10")), ("A", P("30 30 100 10"))], e)
    # B advertised 80 and received 10 -> min 70
    assert isinstance(e.check("B", P("30 40 69 10")), Impossible)
    assert isinstance(e.check("B", P("30 40 70 10")), Valid)


def test_length_zero_and_negative():
    e = GameEngine()
    assert e.check("A", P("0 0 100 0")).check == 1
    assert e.check("A", Packet(0, 0, -1, 10)).check == 1
    assert e.check("A", Packet(-1, 0, 100, 10)).check == 1


def test_seq_gap():
    e = GameEngine()
    r = e.check("A", P("5 0 100 10"))
    assert isinstance(r, Impossible) and r.check == 2 and "skips" in r.reason


def test_ack_backwards_unsent_and_out_of_order():
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 100 20")), ("A", P("10 20 100 10"))])
    # B last acked 10; got 10-19 -> possible acks {10, 20}
    assert e.check("B", P("20 5 100 5")).check == 4        # backwards
    assert e.check("B", P("20 30 100 5")).check == 4       # bytes never sent
    assert e.check("B", P("20 15 100 5")).check == 4       # inside a segment
    e2 = state_before(6)  # B received packet 5 out of order (seq 20, expected 10)
    assert e2.check("B", P("25 30 100 5")).check == 4      # acking out-of-order data
    assert isinstance(e2.check("B", P("25 10 100 5")), Valid)
    e3 = GameEngine()
    assert e3.check("A", P("0 1 100 10")).check == 4       # A has received nothing


def test_window_overflow_and_exact_fit():
    e = GameEngine()
    assert e.check("A", P("0 0 100 101")).check == 3
    assert isinstance(e.check("A", P("0 0 100 100")), Valid)


def test_window_probe_when_window_is_zero():
    e, _ = play([("A", P("0 0 100 100")), ("B", P("0 100 0 10"))])  # B closes the window
    assert e.usable_window("A") == 0
    assert isinstance(e.check("A", P("100 10 100 1")), Valid)        # 1-byte probe
    assert e.check("A", P("100 10 100 2")).check == 3               # more is a violation
    e.apply_move("A", P("100 10 100 1"))
    assert e.sides["A"].snd_next == 100  # probe does not advance snd_next
    # B may accept the probe byte (ack 101) or not (ack 100)
    assert isinstance(e.check("B", P("10 101 0 5")), Valid)
    assert isinstance(e.check("B", P("10 100 0 5")), Valid)
    e.apply_move("B", P("10 101 50 5"))
    assert e.sides["A"].snd_next == 101  # the acked probe byte is now sent
    assert isinstance(e.check("A", P("101 15 100 10")), Valid)


def test_small_rwnd_respected():
    # B received 95 bytes, so it may advertise rwnd 5 (100 - 95)
    e, _ = play([("A", P("0 0 100 95")), ("B", P("0 95 5 10"))])
    assert e.pending is None and e.usable_window("A") == 5
    assert e.check("A", P("95 10 100 6")).check == 3
    assert isinstance(e.check("A", P("95 10 100 5")), Valid)


def test_pretending_loss_is_valid():
    e, _ = play([("A", P("0 0 100 10"))])
    assert isinstance(e.check("B", P("0 0 100 20")), Valid)  # repeat previous ack 0


def test_fast_retransmit_needs_four_identical_acks():
    # dup #2 only: still no retransmission allowed
    e = state_before(7)
    assert e.sides["A"].ack_count == 3 and not e.sides["A"].fast_retx_pending
    e = state_before(9)
    assert e.sides["A"].fast_retx_pending


def test_first_packet_lost_needs_four_identical_acks():
    # B pretends A's very first packet was lost: A has never received ack 0 before, so B's
    # first ack=0 is the original and three more are needed ("received four times").
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 0 100 10")),
                 ("A", P("10 10 100 10")), ("B", P("10 0 100 10")),
                 ("A", P("20 20 100 10")), ("B", P("20 0 100 10"))])
    assert e.pending is None
    assert e.sides["A"].ack_count == 3 and not e.sides["A"].fast_retx_pending
    assert isinstance(e.check("A", P("30 30 100 10")), Valid)       # new data still allowed
    assert e.check("A", P("0 30 100 10")).check == 2                # retransmission too early
    e.apply_move("A", P("30 30 100 10"))
    e.apply_move("B", P("30 0 100 10"))                              # 3rd duplicate
    assert e.sides["A"].fast_retx_pending
    assert e.check("A", P("40 40 100 10")).check == 2               # too late
    assert isinstance(e.check("A", P("0 40 100 10")), Valid)        # fast retransmit now


def test_first_packet_of_b_lost_needs_four_identical_acks():
    # A pretends B's first packet was lost. B already received ack 0 in A's packet #1
    # (the original), so A's three repeats of ack 0 are the three duplicates.
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 100 10")),
                 ("A", P("10 0 100 10")), ("B", P("10 20 100 10")),
                 ("A", P("20 0 100 10")), ("B", P("20 30 100 10"))])
    assert not e.sides["B"].fast_retx_pending
    e.apply_move("A", P("30 0 100 10"))                              # 3rd duplicate
    assert e.pending is None and e.sides["B"].fast_retx_pending
    assert isinstance(e.check("B", P("0 40 100 10")), Valid)
