"""Per-side TCP state and the state update ("apply") logic.

Pure code: no sockets, no input, no printing. The engine keeps one SideState for A
and one for B and updates both for every packet, so each program knows the full
truth about both ends of the connection.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

from .protocol import Packet

INITIAL_RWND = 100


@dataclass
class SideState:
    snd_base: int = 0          # highest ack received from the peer = oldest unacked byte
    snd_next: int = 0          # seq of the next byte this side would send
    snd_max: int = 0           # highest byte ever sent + 1
    rcv_next: int = 0          # ack value this side last sent = next in-order byte expected
    my_rwnd: int = INITIAL_RWND   # rwnd this side last advertised
    peer_ack: int = 0          # ack in the latest packet received from the peer
    peer_rwnd: int = INITIAL_RWND  # rwnd in the latest packet received from the peer
    ack_count: int = 0         # how often snd_base has been received as ack (0 = not received yet)
    fast_retx_pending: bool = False  # True after the 3rd duplicate ACK until the retransmission
    received_since_last_send: list = field(default_factory=list)  # list[Packet]

    def to_dict(self) -> dict:
        d = asdict(self)
        d["received_since_last_send"] = [
            [p.seq, p.ack, p.rwnd, p.length] for p in self.received_since_last_send
        ]
        return d

    def copy(self) -> "SideState":
        c = SideState(**{k: v for k, v in self.__dict__.items() if k != "received_since_last_send"})
        c.received_since_last_send = list(self.received_since_last_send)
        return c


def usable_window(s: SideState) -> int:
    """Bytes this side may still send: right edge of the peer's window minus snd_next."""
    return s.peer_ack + s.peer_rwnd - s.snd_next


def received_bytes(s: SideState) -> int:
    return sum(p.length for p in s.received_since_last_send)


def min_rwnd(s: SideState) -> int:
    """Smallest rwnd this side may advertise now (Rule 1: shrink only by data just received)."""
    return s.my_rwnd - received_bytes(s)


def ack_chain(s: SideState) -> list:
    """Possible cumulative ack values [r0, r1, ..., rk] of a Go-Back-N receiver.

    r0 is the ack last sent. Every received packet that starts exactly at r_i is accepted
    in order and moves the expected byte to seq + length; the first out-of-order packet
    is discarded (GBN keeps no buffer), so the chain stops there.
    """
    chain = [s.rcv_next]
    r = s.rcv_next
    for p in s.received_since_last_send:
        if p.seq == r:
            r = p.seq + p.length
            chain.append(r)
        else:
            break
    return chain


def is_retransmission(s: SideState, p: Packet) -> bool:
    """A packet re-sends old bytes if it starts below the highest byte ever sent."""
    return p.seq < s.snd_max


def is_window_probe(s: SideState, p: Packet) -> bool:
    """1-byte packet sent while the usable window is closed (TCP persist / zero-window probe)."""
    return usable_window(s) <= 0 and p.length == 1 and not s.fast_retx_pending


def apply_send(sender: SideState, p: Packet) -> dict:
    """Update the sender's state after it sends packet p. Returns info flags for the log."""
    retx = is_retransmission(sender, p)
    probe = is_window_probe(sender, p)
    fast = sender.fast_retx_pending
    sender.snd_max = max(sender.snd_max, p.seq + p.length)
    if probe:
        # A probe does not advance snd_next: the byte only counts as sent once it is acked
        # (apply_receive moves snd_next forward when an ack beyond it arrives).
        pass
    else:
        # Go-Back-N: after a (fast) retransmission snd_next = snd_base + length, so the
        # sender continues from there and re-sends everything up to snd_max again.
        sender.snd_next = p.seq + p.length
    if fast:
        sender.fast_retx_pending = False
        sender.ack_count = 1
    sender.rcv_next = p.ack
    sender.my_rwnd = p.rwnd
    sender.received_since_last_send = []
    return {"retransmission": retx, "probe": probe, "fast_retransmit": fast}


def apply_receive(receiver: SideState, p: Packet) -> None:
    """Update the receiver's state after packet p arrives."""
    receiver.received_since_last_send.append(p)
    receiver.peer_ack = p.ack
    receiver.peer_rwnd = p.rwnd
    if p.ack > receiver.snd_base:
        # New data acknowledged: the window slides.
        receiver.snd_base = p.ack
        receiver.ack_count = 1
    elif p.ack == receiver.snd_base and receiver.ack_count == 0:
        # First time this ack is received at all (only possible for ack 0 at the start: the
        # initial state ack=0 was never received). It is the original ack, not a duplicate,
        # so a lost first packet also needs the same ack four times before fast retransmit.
        receiver.ack_count = 1
    elif p.ack == receiver.snd_base and receiver.snd_max > receiver.snd_base:
        # Same ack again while data is outstanding = duplicate ACK. The assignment says
        # "same ack number received four times" (first + 3 duplicates) -> fast retransmit.
        # TCP's "no data, same window" condition is dropped: every game packet carries data.
        receiver.ack_count += 1
        if receiver.ack_count == 4:
            receiver.fast_retx_pending = True
    if p.ack > receiver.snd_next:
        # An acked window probe: the probe byte is now really sent.
        receiver.snd_next = p.ack
