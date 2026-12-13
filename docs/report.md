# TCP Game – Project Report

Computer Networks – Term Project

## 1. Introduction & Architecture

The TCP Game is a turn-based game between two programs that talk over one real TCP socket. Each
program is one player. The players exchange simplified TCP segments with four integers:
`seq`, `ack`, `rwnd` and `length`. Each player tries to send packets that are valid for the
connection, to catch impossible packets from the peer, and to manage flow control with `rwnd`.

**Client–server.** The architecture is client–server, not peer-to-peer, and there is no separate game
server. The server program is Player A: it listens on a TCP port and accepts exactly one connection.
The client program is Player B and connects to it. Both can run on localhost. A sends first, and
moves alternate.

**Implementation.** The project is written in Python 3.10+. Its only extra dependency is
`matplotlib` (plus `pytest` for the tests). The code is modular. The TCP and game logic is *pure*
(no sockets, no input, no printing), so it can be unit tested on its own:

| module | responsibility |
|---|---|
| `protocol.py` | message dataclasses, newline-delimited JSON encoding/decoding |
| `state.py` | per-side TCP state (`SideState`) and the send/receive state updates |
| `validator.py` | the five validity checks; returns `Valid` or `Impossible(check, reason)` |
| `engine.py` | `GameEngine`: turns, hidden validation, scenarios, rollback, timeouts, state hash |
| `bot.py` | the machine player of auto mode |
| `net.py` | server/client sockets; a reader thread pushes decoded messages into a queue |
| `cli.py` | text interface, stdin reader thread, `--script` input, game loop, SYNC check |
| `timeline.py`, `logger.py` | matplotlib timeline graph; text and JSON logs |
| `webui.py`, `webui.html` | live timeline window in the browser (standard library only) |

**Game loop.** Each program runs one loop:

1. Handle incoming network messages from the reader-thread queue.
2. Check the response timer (Rule 3).
3. Handle local input from the stdin reader thread, a script file, or the bot.

Neither the network nor the keyboard ever blocks the other. Every move, local or remote, goes through
`GameEngine.apply_move(side, move)`.

**Live timeline window.** Each human player also gets a browser window that shows the timeline,
the score, the remaining time and the announcements, updated after every move. The program serves
this page to its own player on 127.0.0.1. The page asks for the next state and the program answers
when something has changed, so a move appears immediately. Moves entered there go through the same
input path as the terminal. The window contains no game logic, and it is separate from the game
socket: the two players still communicate only with the messages in Section 2. It receives no
validity information until a scenario is resolved.

**How to run** (two terminals, server first):

```
python -m tcpgame server [--player human|bot] [--port 5000] [--time-limit 60] ...
python -m tcpgame client [--player human|bot] [--host 127.0.0.1] [--port 5000] ...
```

- **Auto mode:** one side runs with `--player bot`. The demo setting is `--traps off --pretend off`.
- **Two-player mode:** both sides are human.
- **Human input:** a human types `seq ack rwnd len`, or one of `E` (ERROR), `W` (WAIT),
  `g` (graph), `s` (score), `h` (history) or `q` (quit).

The README in the source zip lists every option.

## 2. Message Format

Every message is one JSON object on one line, terminated by `\n`. TCP is a byte stream, so the
newline is the message delimiter. The receiver buffers bytes until it has a complete line
(`LineDecoder`).

| message | exact JSON | when |
|---|---|---|
| HELLO | `{"type":"HELLO","version":1,"time_limit":60,"peer_kind":"human"}` | both directions at start; the server's `time_limit` is used by both |
| PKT | `{"type":"PKT","seq":0,"ack":0,"rwnd":100,"len":10}` | a game packet (TCP segment) |
| ERROR | `{"type":"ERROR"}` | the player thinks the peer's packet is impossible; carries no seq/ack/rwnd/len |
| WAIT | `{"type":"WAIT"}` | game-level pass, only allowed when the mover's usable window is 0 |
| TIMEOUT | `{"type":"TIMEOUT","side":"A"}` | the side to move did not respond within the time limit |
| SYNC | `{"type":"SYNC","score":[0,0],"hash":"3f2a…","move":12}` | after every score change |
| QUIT | `{"type":"QUIT"}` | a player quits; both programs end |

PKT, ERROR, WAIT and TIMEOUT are *moves*: they enter the replicated move list. HELLO, SYNC and QUIT
are control messages. If a move arrives when it is not the sender's turn, the program treats it as a
protocol fault: it logs the fault, ignores the move and tells the user. The same happens with an
undecodable line.

## 3. Validity Rules

The validator (`validator.py`) receives the packet and the sender's state. Both engines keep the state
of *both* sides (table below), updated by `state.py` for every packet. A packet is impossible only if it
is definitely impossible in TCP; when in doubt it is valid, because an ERROR on a valid packet costs a
point. The five checks run in order, and the first failure makes the packet impossible. Its check number
and a readable reason are kept hidden until the scenario is resolved.

| state field | meaning |
|---|---|
| `snd_base` | highest ack received = oldest unacknowledged byte |
| `snd_next` / `snd_max` | next byte to send / highest byte ever sent + 1 |
| `rcv_next` | ack this side last sent (next in-order byte expected) |
| `my_rwnd` | rwnd this side last advertised |
| `peer_ack`, `peer_rwnd` | ack/rwnd of the latest packet received |
| `ack_count`, `fast_retx_pending` | duplicate-ACK counter; set after the 3rd duplicate |
| `received_since_last_send` | packets received since this side last sent |

**Check 1 – Length** *(fixed by the assignment)*. `length >= 1`, and all fields must be non-negative.
Every game packet carries data, and sequence numbers and windows are byte counts.

**Check 2 – Sequence number.**

- If a fast retransmit is pending, the packet must start exactly at `snd_base`. After the third
  duplicate ACK, TCP retransmits the oldest unacknowledged segment immediately, so later is
  impossible ("not later").
- Otherwise the packet must start exactly at `snd_next`. There is no retransmission timeout, so going
  back before the third duplicate ACK is impossible ("not earlier"). A byte stream has no holes, so
  `seq > snd_next` (a gap) is also impossible.
- After a retransmission `snd_next = snd_base + length`, so the sender must walk forward again over
  all old data. This is Go-Back-N.

**Check 3 – Flow control.** `seq + length <= peer_ack + peer_rwnd`: a sender never sends beyond the
right edge of the window the receiver advertised. Exception (our design decision): if the usable window
`peer_ack + peer_rwnd - snd_next` is `<= 0`, a 1-byte packet is allowed. This is the TCP zero-window
probe sent by the persist timer. A probe does not advance `snd_next` until it is acknowledged.

**Check 4 – Acknowledgment (Go-Back-N receiver).**

1. Start from `r0 = rcv_next`, the ack this side last sent.
2. Walk the received packets in order. Each packet that starts exactly at `r_i` extends the chain to
   `r_{i+1} = seq + length`. The first out-of-order packet stops the chain.
3. The ack must be one of `{r0, …, rk}`.

A GBN receiver does not buffer out-of-order segments, so its cumulative ack can only stay where it
was or move to the end of in-order data it just received. These cases are therefore impossible:

- an ack going backwards;
- an ack for bytes that were never sent;
- an ack that covers out-of-order data;
- an ack inside a segment.

`ack == r0` after an in-order packet arrived is a *pretended loss*. It is legal and earns no points.

**Check 5 – rwnd** *(fixed by the assignment)*. `rwnd >= my_rwnd - (bytes received since the last
send)`: the free buffer can shrink only by the data that just arrived. It may grow by any amount,
because the application may read data at any time. Received bytes count even if the packet was
"pretended lost", which is the permissive choice.

**Duplicate ACKs and fast retransmit** (receiver-side update):

- An ack equal to `snd_base` while data is outstanding increments `ack_count`.
- At four identical acks (the original plus three duplicates), `fast_retx_pending` becomes true.
- A larger ack slides the window and resets the counter.
- TCP's "no data, same window" condition for duplicates is dropped, because every game packet
  carries data. The assignment defines the trigger literally: the same ack number received four times.

**Worked example.** The 11-packet example of the assignment is a unit test. Every packet must be
valid, and the state after every packet must match the expected values. Other tests check the
listed impossible variants:

- the retransmission too early (packet 7 with `seq=10`) and too late (packet 9 with `seq=40`);
- the slide example (`rwnd 50 < 80`).

## 4. rwnd = 0 (Rule 3) – our design decision

The assignment leaves this decision to us. Normally the side whose turn it is must send, and it loses
a point if it does not respond within the time limit (default 60 s, adjustable with `--time-limit`).
If B advertises `rwnd = 0`, A *cannot* send data, so A is not the side that must send.

- **WAIT move.** A side whose usable window is `<= 0` may send `WAIT`. WAIT is a game move, not a
  TCP segment, and it passes the turn. If such a side lets its time run out, its program sends WAIT
  automatically **without penalty**.
- **The receiver must reopen the window.** B, the side that closed the window, must send the next
  packet: a window update with `rwnd > 0`, or more data. If B does not respond in time, **B receives
  the time penalty** (−1, and it stays B's turn). This is the TCP idea that the receiver re-opens the
  window by sending a window update once its application has read data. While the window is closed,
  the receiver is the only side that can make progress.
- **Both sides stuck.** If both windows are closed and the peer has just sent WAIT, WAIT is no
  longer allowed. The mover must send a 1-byte zero-window probe, and its timeout is penalized. This
  mirrors the TCP persist timer, which prevents a deadlock when a window update is lost.
- **Two moves in a row.** These rules may let one side effectively move twice in a row. The
  assignment allows that "if the rules make it necessary".

The timer is local to the program of the side to move. That program detects the timeout and sends
`TIMEOUT`, and both engines apply −1 to that side.

## 5. Scoring

Each program validates every outgoing and incoming packet in the background but shows nothing until a
scenario is resolved. The engine keeps at most one *pending error*: the first impossible packet that
nobody has reported yet. Its sender is the offender and the other side is the victim. While an error
is pending, later packets are applied but not validated, because they will be cancelled anyway.

| situation | result |
|---|---|
| victim answers the impossible packet with ERROR (Scenario 1) | victim +1 |
| victim answers normally (packet/WAIT), offender then sends ERROR (Scenario 2) | offender +1 |
| victim answers normally, offender also continues normally (Scenario 3) | both −1 |
| ERROR while no error is pending (wrong ERROR) | sender −1, the ERROR is void, the same player must send a proper packet |
| no response within the time limit | side that must send −1 |
| pretending a loss | 0 |

**Rollback.** After Scenarios 1–3, the engine restores the snapshot taken right before the impossible
packet. It marks every move from the impossible packet onward as cancelled; they stay in the log and
the graph. The turn goes to the offender, which sends again from the last valid state. Only then do
both programs announce the scenario, the reason the packet was impossible, and the new score.

**Agreement.** Both programs run the same deterministic engine on the same ordered move list, so they
compute the same score by construction; it works as a replicated state machine. This holds because the
game is turn-based, and TCP delivers the moves in order and reliably. As an extra safety net, each
program sends `SYNC {score, hash, move}` after every score change. The hash is a SHA-256 of the
canonical engine state; `move` says after which move it was taken. The receiver compares it with its
own value for that move and prints a loud warning on a mismatch. The 500-move bot-vs-bot soak test
and every end-to-end test assert that the two engines always agree.

## 6. Auto Mode

The bot (`bot.py`) owns its own copy of the engine, so it always knows the hidden truth.

- **Detecting errors.** If the peer's last packet is pending as impossible, the bot always answers
  `ERROR` (Scenario 1). It never sends a wrong ERROR, because it only sends ERROR when the engine
  has a pending error.
- **Building a valid packet:**
  - `seq = snd_base` if a fast retransmit is pending, otherwise `snd_next`. This automatically gives
    fast retransmit exactly after the 3rd duplicate ACK, followed by Go-Back-N.
  - `ack` = the end of the longest in-order chain, i.e. the correct cumulative ack.
  - `rwnd = max(--bot-rwnd, minimum allowed by Rule 1)`.
  - `length = min(--bot-len, peer_ack + peer_rwnd - seq)`, which respects the advertised window.
  - If the window is closed, the bot sends WAIT, or a 1-byte probe when both sides are stuck.
- **Traps** (`--traps on`, probability `--trap-prob`, default 0.2). The bot mutates one field of a
  valid packet: a seq gap, too-early retransmission, ack beyond the chain, ack backwards, too-small
  rwnd, zero length or window overflow. It keeps the result only if the validator confirms it is
  impossible. If the human misses the trap, the bot reports it with probability 0.5 (Scenario 2) or
  continues (Scenario 3).
- **Pretending** (`--pretend on`, probability `--pretend-prob`). The bot repeats its previous ack
  instead of acknowledging new in-order data.
- **Reproducibility and demo setting.** `--seed` makes runs reproducible. With
  `--traps off --pretend off` (the demo setting), the bot receives everything correctly and always
  sends valid packets.

A 0.5 s delay before each bot move lets a human follow the game. The bot's moves are printed like a
human's.

## 7. Sample Run

The sample run is a two-player game that covers all six graded cases. It was produced by
`scripts/run_sample.py` with the input scripts `scripts/demo/full_sample_A.txt` and
`full_sample_B.txt`, using `--time-limit 3` to keep the recording short. The complete logs are in
`docs/sample_run/`. Excerpt of A's console (moves and announcements):

```
--> move #1 A→B  seq=0 ack=0 rwnd=100 len=10          | case 1: normal exchange
--> move #2 B→A  seq=0 ack=10 rwnd=100 len=20
--> move #3 A→B  seq=10 ack=20 rwnd=100 len=10
--> move #4 B→A  seq=20 ack=20 rwnd=100 len=10
--> move #5 A→B  seq=20 ack=30 rwnd=100 len=10
--> move #6 B→A  seq=30 ack=20 rwnd=100 len=5         | case 2: B pretends loss, dup #1
--> move #7 A→B  seq=30 ack=35 rwnd=100 len=10
--> move #8 B→A  seq=35 ack=20 rwnd=100 len=5         | dup #2
--> move #9 A→B  seq=40 ack=40 rwnd=100 len=10
--> move #10 B→A  seq=40 ack=20 rwnd=100 len=5        | dup #3
--> move #11 A→B  seq=20 ack=45 rwnd=100 len=10       | case 3: fast retransmit
--> move #12 B→A  seq=45 ack=30 rwnd=100 len=5
--> move #13 A→B  seq=30 ack=50 rwnd=100 len=10       | Go-Back-N
--> move #14 B→A  seq=50 ack=40 rwnd=100 len=5
--> move #15 A→B  seq=40 ack=55 rwnd=100 len=10       | Go-Back-N
--> move #16 B→A  seq=55 ack=50 rwnd=100 len=5
--> move #17 A→B  seq=50 ack=60 rwnd=100 len=80       | case 4
--> move #18 B→A  seq=60 ack=130 rwnd=20 len=10       | small window
--> move #19 A→B  seq=130 ack=70 rwnd=100 len=20      | fills exactly 20 bytes
--> move #20 B→A  seq=70 ack=150 rwnd=0 len=10        | zero window
--> move #21 A→B  WAIT                                 | A's timer expired: automatic WAIT, no penalty
--> move #22 B  TIMEOUT
*** Time limit exceeded: B must send and did not respond in time. B loses 1 point.
--> move #23 B→A  seq=80 ack=150 rwnd=60 len=10       | window update
--> move #24 A→B  seq=150 ack=90 rwnd=100 len=10
--> move #25 B→A  seq=90 ack=170 rwnd=60 len=10       | case 5
--> move #26 A→B  ERROR
*** Scenario 1 – A caught the error: packet #25 from B was impossible. A gains 1 point.
    Reason: check 4 (acknowledgment): ack=170 acknowledges bytes B never received in order;
    highest possible ack is 160 (possible acks: 150, 160). Cancelled: #25.
--> move #27 B→A  seq=90 ack=160 rwnd=60 len=10
--> move #28 A→B  ERROR
*** Wrong ERROR by A: no impossible packet was sent. A loses 1 point.
--> move #29 A→B  seq=160 ack=100 rwnd=100 len=10
--> move #30 B→A  seq=100 ack=170 rwnd=30 len=10      | case 6
--> move #31 A→B  seq=170 ack=110 rwnd=100 len=10
--> move #32 B→A  ERROR
*** Scenario 2 – A missed the error and B reported it: packet #30 from B was impossible.
    B gains 1 point. Reason: check 5 (rwnd): rwnd 30 < 50: B's rwnd was 60 and it received
    10 bytes. Cancelled: #30–#31.
--> move #33 B→A  seq=100 ack=170 rwnd=60 len=10
--> move #34 A→B  seq=170 ack=105 rwnd=100 len=10
--> move #35 B→A  seq=110 ack=180 rwnd=60 len=10
--> move #36 A→B  seq=180 ack=120 rwnd=100 len=10
*** Scenario 3 – nobody noticed: packet #34 from A was impossible. A and B both lose 1 point.
    Reason: check 4 (acknowledgment): ack=105 is not on a packet boundary of the in-order data.
--> move #37 A→B  seq=170 ack=110 rwnd=100 len=10
--> move #38 B→A  seq=110 ack=180 rwnd=60 len=10
FINAL SCORE: A -1 – -1 B      (identical on both programs, no SYNC mismatch)
```

The score changes are B −1 (timeout), A +1 (Scenario 1), A −1 (wrong ERROR), B +1 (Scenario 2), and
A −1 and B −1 (Scenario 3), giving a final score of A −1, B −1.

**Reading the timeline graph** (below):

- Time goes down, with one slanted arrow per move.
- Normal packets are black, retransmissions blue, ERROR red, and WAIT gray dotted.
- Cancelled moves are light gray dashed, and the impossible packet is outlined in red with its
  reason next to it.
- Timeouts and score changes are annotated at the side.

![Timeline graph of the sample run](sample_run/timeline_A.png)

## 8. Member Contributions

| member | student ID | tasks |
|---|---|---|
| _name_ | _id_ | _e.g. protocol and networking (protocol.py, net.py)_ |
| _name_ | _id_ | _e.g. TCP state and validator (state.py, validator.py)_ |
| _name_ | _id_ | _e.g. game engine, scoring, Rule 3 (engine.py)_ |
| _name_ | _id_ | _e.g. bot, timeline graph, logs (bot.py, timeline.py, logger.py)_ |
| _name_ | _id_ | _e.g. tests, demo scripts, report_ |
