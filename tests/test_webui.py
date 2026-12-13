"""Live timeline window: the HTTP side, and the rule that it never reveals hidden validity."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from helpers import P, play
from tcpgame.engine import GameEngine
from tcpgame.protocol import ErrorMsg
from tcpgame.webui import WebUI, build_state


def state_of(engine, over=False):
    return build_state(engine, "B", "human", "human", 60, [], over)


@pytest.fixture
def ui():
    lines = []
    u = WebUI(lines.append)
    u.lines = lines
    yield u
    u.close(wait=0)


def get(ui, path, **headers):
    with urllib.request.urlopen(urllib.request.Request(ui.url + path, headers=headers), timeout=5) as r:
        return r.read()


def post(ui, body, **headers):
    req = urllib.request.Request(ui.url + "command", data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status


def test_hidden_validity_is_not_sent_before_resolution():
    e, _ = play([("A", P("0 0 100 10")), ("B", P("0 10 100 20")), ("A", P("10 20 50 10"))])
    assert e.pending is not None
    s = state_of(e)
    assert "pending" not in s
    assert not any(m["impossible"] or m["reason"] or m["note"] for m in s["moves"])
    e.apply_move("B", ErrorMsg())
    m = state_of(e)["moves"][2]
    assert m["impossible"] and m["cancelled"] and "rwnd 50 < 80" in m["reason"]


def test_page_and_state(ui):
    ui.publish(state_of(GameEngine()), remaining=60)
    assert b"<title>TCP Game</title>" in get(ui, "")
    s = json.loads(get(ui, "state?v=-1"))
    assert s["turn"] == "A" and s["score"] == [0, 0] and 59 < s["remaining"] <= 60


def test_waiting_request_gets_the_next_move(ui):
    e = GameEngine()
    ui.publish(state_of(e))
    v = json.loads(get(ui, "state?v=-1"))["version"]
    got = []
    t = threading.Thread(target=lambda: got.append(json.loads(get(ui, f"state?v={v}"))))
    t.start()
    e.apply_move("A", P("0 0 100 10"))
    ui.publish(state_of(e))
    t.join(5)
    assert got and len(got[0]["moves"]) == 1


def test_command_reaches_the_game(ui):
    assert post(ui, b"0 10 100 20", **{"X-TCPGame": "1"}) == 204
    assert ui.lines == ["0 10 100 20"]


def test_foreign_pages_are_refused(ui):
    ui.publish(state_of(GameEngine()))
    for call in (lambda: post(ui, b"q"),                                     # no custom header
                 lambda: post(ui, b"q", **{"X-TCPGame": "1", "Host": "evil.example"}),
                 lambda: get(ui, "state?v=-1", Host="evil.example")):
        with pytest.raises(urllib.error.HTTPError):
            call()
    assert ui.lines == []
