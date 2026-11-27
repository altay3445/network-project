"""Hidden validity check (Rule 1).

validate() decides whether a packet is *definitely impossible* in TCP given the
history (summarised in the sender's SideState). When in doubt a packet is valid:
an ERROR on a valid packet costs a point, so the checks are deliberately permissive.

The five checks run in order; the first failure makes the packet impossible.
"""

from __future__ import annotations

from dataclasses import dataclass

from .protocol import Packet
from .state import SideState, ack_chain, min_rwnd, received_bytes, usable_window


@dataclass(frozen=True)
class Valid:
    ok: bool = True


@dataclass(frozen=True)
class Impossible:
    check: int    # 1..5, which rule failed
    reason: str   # human readable explanation
    ok: bool = False


CHECK_NAMES = {1: "length", 2: "sequence number", 3: "flow control",
               4: "acknowledgment", 5: "rwnd"}


def validate(p: Packet, s: SideState, sender: str = "A") -> Valid | Impossible:
    """Check packet p sent by side `sender` whose current state is `s`."""
    peer = "B" if sender == "A" else "A"

    # Check 1 – length (fixed by the assignment): every game packet carries data, so
    # length >= 1. Sequence/ack numbers and windows are byte counts and can never be negative.
    for name, v in (("seq", p.seq), ("ack", p.ack), ("rwnd", p.rwnd), ("len", p.length)):
        if not isinstance(v, int) or v < 0:
            return Impossible(1, f"{name}={v} is negative; TCP numbers are non-negative")
    if p.length < 1:
        return Impossible(1, f"len={p.length}: every packet must carry at least 1 byte")

    # Check 2 – sequence number.
    if s.fast_retx_pending:
        # The same ack has arrived four times (3 duplicates): TCP fast retransmit re-sends the
        # oldest unacked byte immediately, so the very next packet must start at snd_base
        # ("not later"). New data now would mean the retransmission was skipped.
        if p.seq != s.snd_base:
            return Impossible(2, f"seq={p.seq}, but {sender} received the 3rd duplicate ACK "
                                 f"(ack={s.snd_base} four times) and must retransmit from seq={s.snd_base} now")
    elif p.seq != s.snd_next:
        if p.seq < s.snd_next:
            # There is no retransmission timeout; the only trigger for going back is the 3rd
            # duplicate ACK, which has not happened yet ("not earlier").
            return Impossible(2, f"seq={p.seq} goes back to already sent bytes, but {sender} has not "
                                 f"received 3 duplicate ACKs (no retransmission timeout); expected seq={s.snd_next}")
        # A TCP byte stream has no holes: the sender cannot skip bytes.
        return Impossible(2, f"seq={p.seq} skips bytes {s.snd_next}–{p.seq - 1}; expected seq={s.snd_next}")

    # Check 3 – flow control: the sender never sends beyond the right edge of the window the
    # receiver advertised (last ack + last rwnd received from the peer).
    right_edge = s.peer_ack + s.peer_rwnd
    if p.seq + p.length > right_edge:
        if usable_window(s) <= 0 and p.length == 1:
            # TCP persist timer: with a closed window the sender may send a 1-byte
            # zero-window probe so a lost window update cannot deadlock the connection.
            pass
        else:
            return Impossible(3, f"bytes {p.seq}–{p.seq + p.length - 1} exceed {peer}'s window: "
                                 f"{peer} advertised ack={s.peer_ack} rwnd={s.peer_rwnd}, so the last "
                                 f"allowed byte is {right_edge - 1}")

    # Check 4 – acknowledgment (Go-Back-N receiver). A GBN receiver accepts only in-order
    # data and keeps no buffer, so its cumulative ack is either unchanged (nothing new
    # accepted, or a pretended loss) or the end of a run of in-order packets it just got.
    # Anything else – an ack going backwards, acking bytes never sent, or acking data that
    # arrived out of order – cannot happen.
    chain = ack_chain(s)
    if p.ack not in chain:
        if p.ack < chain[0]:
            why = f"ack={p.ack} goes backwards; {sender} already acknowledged up to {chain[0]}"
        elif p.ack > chain[-1]:
            why = (f"ack={p.ack} acknowledges bytes {sender} never received in order; "
                   f"highest possible ack is {chain[-1]}")
        else:
            why = f"ack={p.ack} is not on a packet boundary of the in-order data"
        return Impossible(4, f"{why} (possible acks: {', '.join(map(str, chain))})")

    # Check 5 – rwnd (fixed by the assignment): the free buffer can shrink only by the data
    # that just arrived (the application may read data at any time, so it may grow freely).
    low = min_rwnd(s)
    if p.rwnd < low:
        return Impossible(5, f"rwnd {p.rwnd} < {low}: {sender}'s rwnd was {s.my_rwnd} and it "
                             f"received {received_bytes(s)} bytes")

    return Valid()
