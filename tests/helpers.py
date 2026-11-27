from tcpgame.engine import GameEngine
from tcpgame.protocol import Packet

# The 11-packet worked example from the assignment / CLAUDE.md.
EXAMPLE = [
    ("A", Packet(0, 0, 100, 10)),
    ("B", Packet(0, 10, 100, 20)),
    ("A", Packet(10, 20, 100, 10)),
    ("B", Packet(20, 10, 100, 5)),   # B pretends 3 lost, dup #1
    ("A", Packet(20, 25, 100, 10)),
    ("B", Packet(25, 10, 100, 5)),   # out of order, dup #2
    ("A", Packet(30, 30, 100, 10)),
    ("B", Packet(30, 10, 100, 5)),   # dup #3 -> A must retransmit
    ("A", Packet(10, 35, 100, 10)),  # fast retransmit
    ("B", Packet(35, 20, 100, 5)),   # B accepts
    ("A", Packet(20, 40, 100, 10)),  # Go-Back-N resend
]


def P(s: str) -> Packet:
    return Packet(*map(int, s.split()))


def play(moves, engine=None):
    """Apply (side, move) pairs; returns (engine, list of all events)."""
    e = engine or GameEngine()
    events = []
    for side, mv in moves:
        events += e.apply_move(side, mv)
    return e, events
