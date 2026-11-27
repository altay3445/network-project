import pytest

from tcpgame.protocol import (ErrorMsg, Hello, LineDecoder, Packet, ProtocolError, Quit, Sync,
                              Timeout, Wait, decode, encode)
from tcpgame.cli import parse_command

ALL = [Hello(1, 60, "human"), Hello(1, 10, "bot"), Packet(0, 0, 100, 10), ErrorMsg(), Wait(),
       Timeout("A"), Sync((1, -1), "abc", 7), Quit()]


@pytest.mark.parametrize("msg", ALL)
def test_roundtrip(msg):
    raw = encode(msg)
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    assert decode(raw) == msg


def test_exact_json():
    assert encode(Packet(0, 0, 100, 10)) == b'{"type":"PKT","seq":0,"ack":0,"rwnd":100,"len":10}\n'
    assert encode(ErrorMsg()) == b'{"type":"ERROR"}\n'
    assert encode(Wait()) == b'{"type":"WAIT"}\n'


def test_stream_reassembly():
    dec = LineDecoder()
    raw = b"".join(encode(m) for m in ALL)
    out = []
    for i in range(0, len(raw), 7):  # arbitrary chunking, like TCP may deliver
        out += dec.feed(raw[i:i + 7])
    assert out == ALL


@pytest.mark.parametrize("bad", [b"nope", b'{"type":"XX"}', b'{"type":"PKT","seq":"1","ack":0,"rwnd":1,"len":1}',
                                 b'{"type":"TIMEOUT","side":"C"}'])
def test_bad_messages(bad):
    with pytest.raises(ProtocolError):
        decode(bad)
    assert isinstance(LineDecoder().feed(bad + b"\n")[0], ProtocolError)


def test_parse_command():
    assert parse_command("10 20 100 5") == ("packet", Packet(10, 20, 100, 5))
    assert parse_command(" E ") == ("error",)
    assert parse_command("w") == ("wait",)
    for c, k in (("g", "graph"), ("s", "score"), ("h", "history"), ("q", "quit")):
        assert parse_command(c) == (k,)
    assert parse_command("1 2 3")[0] == "invalid"
    assert parse_command("a b c d")[0] == "invalid"
    assert parse_command("")[0] == "empty"
    # negative / zero values are syntactically fine – validity is hidden, not a syntax error
    assert parse_command("0 0 100 0") == ("packet", Packet(0, 0, 100, 0))
