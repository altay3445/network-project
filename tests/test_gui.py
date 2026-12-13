"""Game window: the pure parts, and the rule that it never reveals hidden validity."""

import pytest

pytest.importorskip("tkinter")

from helpers import P, play
from tcpgame.gui import arrow_image, build_state, look, packet_line
from tcpgame.protocol import ErrorMsg, Wait


def moves_of(engine):
    return build_state(engine, "B", "human", "human", 60, [])["moves"]


def test_hidden_validity_is_not_shown_before_resolution():
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 100 20")), ("A", P("10 20 50 10"))])
    assert e.pending is not None
    state = build_state(e, "B", "human", "human", 60, [])
    assert "pending" not in state
    assert not any(m["impossible"] or m["reason"] or m["note"] for m in state["moves"])
    assert look(state["moves"][2]) == look(state["moves"][0])      # looks like any other packet
    e.apply_move("B", ErrorMsg())
    m = moves_of(e)[2]
    assert "rwnd 50 < 80" in m["reason"] and look(m)["remark"] == "impossible, cancelled"


def test_look_of_each_kind_of_move():
    e, _ = play([("A", P("0 0 100 100")), ("B", P("0 100 0 10")), ("A", Wait())])
    assert look(moves_of(e)[2])["dash"]
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 100 5")), ("A", P("10 5 100 10")), ("B", P("5 10 100 5")),
                 ("A", P("20 10 100 10")), ("B", P("10 10 100 5")), ("A", P("30 15 100 10")),
                 ("B", P("15 10 100 5")), ("A", P("10 20 100 10"))])
    assert look(moves_of(e)[-1])["remark"] == "retransmission"


def test_form_input():
    assert packet_line(["10", " 20", "100 ", "5"]) == ("10 20 100 5", None)
    assert packet_line(["10", "", "100", "5"]) == (None, 1)
    assert packet_line(["-1", "0", "0", "0"])[0] == "-1 0 0 0"     # impossible, but the player may send it


def test_arrow_points_to_the_receiver():
    for to_right in (True, False):
        img = arrow_image(300, 38, 9, "#000000", None, to_right)
        assert img.size == (300, 56)
        end = [img.getpixel((x, 45))[3] for x in (range(285, 300) if to_right else range(0, 15))]
        assert max(end) > 200       # the head is at the lower end, on the receiver's side


def test_window_survives_a_state_that_arrives_before_it_is_on_the_screen():
    """The canvas is 1 pixel wide until then; drawing on it once froze the window for the whole game."""
    import tkinter
    from tcpgame.gui import GameWindow
    try:
        w = GameWindow(lambda line: None, "B")
    except tkinter.TclError:
        pytest.skip("no display")
    try:
        e, _ = play([("A", P("0 0 100 10"))])
        w.publish(build_state(e, "B", "human", "human", 60, []), 60)
        w._tick()
        w.root.update()
        assert w.send["state"] == "normal"      # B's turn: the form is open
        assert w.top.find_all() and w.canvas.find_all()
    finally:
        w.root.destroy()
