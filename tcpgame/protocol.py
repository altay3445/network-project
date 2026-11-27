"""Wire protocol: message dataclasses and newline-delimited JSON framing.

Every message is one JSON object on one line (UTF-8, terminated by "\\n").
TCP is a byte stream, so the newline is our message delimiter; `LineDecoder`
re-assembles lines that arrive split over several recv() calls.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Union

PROTOCOL_VERSION = 1


class ProtocolError(ValueError):
    """Raised when a line cannot be decoded into a known message."""


@dataclass(frozen=True)
class Hello:
    version: int = PROTOCOL_VERSION
    time_limit: int = 60
    peer_kind: str = "human"  # "human" or "bot": the kind of player running the sending program


@dataclass(frozen=True)
class Packet:
    """A game TCP segment. Every packet carries data (length >= 1 is a validity rule)."""

    seq: int
    ack: int
    rwnd: int
    length: int

    def short(self) -> str:
        return f"seq={self.seq} ack={self.ack} rwnd={self.rwnd} len={self.length}"


@dataclass(frozen=True)
class ErrorMsg:
    """ERROR notification – carries no seq/ack/rwnd/len."""


@dataclass(frozen=True)
class Wait:
    """Game-level WAIT (not a TCP segment); only allowed when the mover's usable window <= 0."""


@dataclass(frozen=True)
class Timeout:
    side: str


@dataclass(frozen=True)
class Sync:
    score: tuple  # (score_A, score_B)
    hash: str
    move: int = 0  # number of moves in the log when the hash was taken


@dataclass(frozen=True)
class Quit:
    pass


Message = Union[Hello, Packet, ErrorMsg, Wait, Timeout, Sync, Quit]

# Moves are the messages that go through GameEngine.apply_move.
Move = Union[Packet, ErrorMsg, Wait, Timeout]


def to_dict(msg: Message) -> dict:
    if isinstance(msg, Hello):
        return {"type": "HELLO", "version": msg.version, "time_limit": msg.time_limit,
                "peer_kind": msg.peer_kind}
    if isinstance(msg, Packet):
        return {"type": "PKT", "seq": msg.seq, "ack": msg.ack, "rwnd": msg.rwnd, "len": msg.length}
    if isinstance(msg, ErrorMsg):
        return {"type": "ERROR"}
    if isinstance(msg, Wait):
        return {"type": "WAIT"}
    if isinstance(msg, Timeout):
        return {"type": "TIMEOUT", "side": msg.side}
    if isinstance(msg, Sync):
        return {"type": "SYNC", "score": list(msg.score), "hash": msg.hash, "move": msg.move}
    if isinstance(msg, Quit):
        return {"type": "QUIT"}
    raise TypeError(f"not a protocol message: {msg!r}")


def _int(d: dict, key: str) -> int:
    v = d.get(key)
    if not isinstance(v, int) or isinstance(v, bool):
        raise ProtocolError(f"field {key!r} must be an integer, got {v!r}")
    return v


def from_dict(d: dict) -> Message:
    if not isinstance(d, dict):
        raise ProtocolError("message must be a JSON object")
    t = d.get("type")
    if t == "HELLO":
        kind = d.get("peer_kind", "human")
        if kind not in ("human", "bot"):
            raise ProtocolError(f"bad peer_kind {kind!r}")
        return Hello(version=_int(d, "version"), time_limit=_int(d, "time_limit"), peer_kind=kind)
    if t == "PKT":
        return Packet(_int(d, "seq"), _int(d, "ack"), _int(d, "rwnd"), _int(d, "len"))
    if t == "ERROR":
        return ErrorMsg()
    if t == "WAIT":
        return Wait()
    if t == "TIMEOUT":
        side = d.get("side")
        if side not in ("A", "B"):
            raise ProtocolError(f"bad side {side!r}")
        return Timeout(side)
    if t == "SYNC":
        score = d.get("score")
        if (not isinstance(score, list) or len(score) != 2
                or not all(isinstance(x, int) for x in score)):
            raise ProtocolError("SYNC score must be a list of two integers")
        h = d.get("hash")
        if not isinstance(h, str):
            raise ProtocolError("SYNC hash must be a string")
        return Sync(tuple(score), h, d.get("move", 0) if isinstance(d.get("move", 0), int) else 0)
    if t == "QUIT":
        return Quit()
    raise ProtocolError(f"unknown message type {t!r}")


def encode(msg: Message) -> bytes:
    return (json.dumps(to_dict(msg), separators=(",", ":")) + "\n").encode("utf-8")


def decode(line: str | bytes) -> Message:
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    try:
        d = json.loads(line)
    except json.JSONDecodeError as e:
        raise ProtocolError(f"invalid JSON: {e}") from None
    return from_dict(d)


class LineDecoder:
    """Accumulates bytes from the stream and yields complete decoded messages."""

    def __init__(self) -> None:
        self._buf = b""

    def feed(self, data: bytes) -> list:
        """Returns a list of Message or ProtocolError (bad lines are reported, not raised)."""
        self._buf += data
        out: list = []
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            if not line.strip():
                continue
            try:
                out.append(decode(line))
            except ProtocolError as e:
                out.append(e)
        return out
