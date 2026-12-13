# TCP Game – Computer Networks Term Project

This file is the single source of truth for the project. Read it fully before every task.
The original assignment files (`docs/Project_Document.docx`, `docs/Term_Project.pptx`) are the
official reference; if this file and the assignment disagree, the assignment wins – tell me.

## Conventions
- Language: **Python 3.10+**. Only extra dependency: `matplotlib` (plus `pytest` for tests).
- Code, comments, log messages, README and report: **English**.
- Keep the TCP/game logic **pure** (no sockets, no input(), no printing) so it is unit-testable.
- Every rule implemented in the validator must have a short comment with its TCP reasoning
  (we need this for the report and to answer questions in the demo).
- Run `pytest -q` after every change. Never leave failing tests.
- Do not add features that are not in this file without asking.

## What the game is
Two programs talk over a TCP socket. Each program is one player.
- **Server = Player A** (listens), **Client = Player B** (connects). No separate game server; localhost is fine.
- **A sends first.** Play is turn-based: moves alternate.
- A packet carries 4 integers: `seq`, `ack`, `rwnd`, `length`. Every packet carries data (`length >= 1`).
- Start state for both sides: `seq=0, ack=0, rwnd=100`, score `0–0`.
- Each side has its own byte stream. `seq` numbers the sender's bytes; `ack` = next byte expected from the peer.
- Each program is either **human** (text input) or **bot** (auto mode).
  - Auto mode = one program human, the other bot.  Two-player mode = both human.
- Text UI: a human enters `seq ack rwnd len` (e.g. `10 20 100 5`), or `E` for ERROR, `W` for WAIT
  (only when allowed), `g` to show/save the timeline graph, `s` for score, `h` for history, `q` to quit.
- The game has no time limit; it ends when a player quits. Score is always displayed.

## Hidden validation (Rule 1 + Rule 2)
Both programs validate **every** outgoing and incoming packet in the background but **never show
validity** to anyone (not even the player who typed it) until a scenario is resolved.
A packet is impossible only if it is *definitely* impossible in TCP given the history.
When in doubt, the packet is **valid** (permissive). An ERROR on a valid packet costs a point.

### Per-side state (kept for both A and B by the shared engine)
| field | meaning | init |
|---|---|---|
| `snd_base` | latest (highest) ack received from peer = oldest unacked byte | 0 |
| `snd_next` | seq of the next byte this side would send | 0 |
| `snd_max` | highest byte ever sent + 1 | 0 |
| `rcv_next` | ack value this side last sent = next in-order byte expected | 0 |
| `my_rwnd` | rwnd this side last advertised | 100 |
| `peer_ack`, `peer_rwnd` | ack / rwnd in the latest packet received from peer | 0, 100 |
| `ack_count` | how many times `snd_base` has been received as ack (first time counts as 1) | 1 |
| `fast_retx_pending` | True after the 3rd duplicate ACK until the retransmission is sent | False |
| `received_since_last_send` | packets received since this side last sent a packet | [] |

`usable_window = peer_ack + peer_rwnd - snd_next` (may be <= 0).

### Validity checks for a packet P sent by side S (in this order, first failure = impossible)
1. **Length**: `length >= 1`; all fields are non-negative integers. *(fixed by the assignment)*
2. **Sequence number**:
   - if `S.fast_retx_pending`: `seq == S.snd_base` (fast retransmit must start exactly now – "not later").
   - else: `seq == S.snd_next`. There is no retransmission timeout, so going back before the 3rd
     duplicate ACK is impossible ("not earlier"), and a gap (`seq > snd_next`) is impossible.
3. **Flow control**: `seq + length <= S.peer_ack + S.peer_rwnd` (sender never exceeds the advertised window).
   Exception – **window probe**: if `usable_window <= 0`, a 1-byte packet (`length == 1`, `seq == snd_next`)
   is allowed (TCP persist / zero-window probe).
4. **Acknowledgment (Go-Back-N receiver)**: let `r0 = S.rcv_next`; walk the packets in
   `S.received_since_last_send` in order; each packet whose `seq == r_i` extends the chain
   `r_{i+1} = seq + length`, the first out-of-order one stops it. `ack` must be one of `{r0, r1, ..., rk}`.
   - `ack == r0` while an in-order packet arrived = **pretending loss** (legal, 0 points).
   - Anything else (ack going backwards, acking unsent bytes, acking out-of-order data) is impossible:
     a GBN receiver does not buffer out-of-order segments, so the cumulative ack can only be one of these.
5. **rwnd** *(fixed by the assignment)*: `rwnd >= S.my_rwnd - (sum of lengths in S.received_since_last_send)`.
   It may be any larger number. (Count received bytes even if the packet was "pretended lost" – permissive.)

### Applying a packet (state update, done for valid AND for not-yet-detected impossible packets)
- Sender S: `snd_max = max(snd_max, seq+length)`; `snd_next = seq + length` (a window probe also advances
  `snd_next` only if later acked – simplest: probe sets `snd_next` unchanged, and whenever a received
  `ack > snd_next`, set `snd_next = ack`); `rcv_next = ack`; `my_rwnd = rwnd`;
  if this was the fast retransmission: `fast_retx_pending = False`, `ack_count = 1`;
  clear `received_since_last_send`.
- Receiver R: append P to `received_since_last_send`; `peer_ack = ack`, `peer_rwnd = rwnd`;
  if `ack > snd_base`: `snd_base = ack`, `ack_count = 1`;
  elif `ack == snd_base and snd_max > snd_base`: `ack_count += 1`; if `ack_count == 4`
  (same ack received four times = 3 duplicates): `fast_retx_pending = True`.
- Go-Back-N: after the retransmission, `snd_next = snd_base + length`, so the sender continues from there
  and re-sends everything up to `snd_max` again, one packet per turn (segment sizes may differ).
- Duplicate ACK counting follows the assignment literally ("same ack number received four times");
  TCP's "no data, same window" condition is dropped because every game packet carries data.

### Worked example that MUST validate (from the assignment) – use as a unit test
| # | dir | seq | ack | rwnd | len | note |
|---|---|---|---|---|---|---|
| 1 | A→B | 0 | 0 | 100 | 10 | |
| 2 | B→A | 0 | 10 | 100 | 20 | |
| 3 | A→B | 10 | 20 | 100 | 10 | |
| 4 | B→A | 20 | 10 | 100 | 5 | B pretends 3 lost, dup #1 |
| 5 | A→B | 20 | 25 | 100 | 10 | |
| 6 | B→A | 25 | 10 | 100 | 5 | out of order, dup #2 |
| 7 | A→B | 30 | 30 | 100 | 10 | |
| 8 | B→A | 30 | 10 | 100 | 5 | dup #3 → A must retransmit |
| 9 | A→B | 10 | 35 | 100 | 10 | fast retransmit |
| 10 | B→A | 35 | 20 | 100 | 5 | B accepts |
| 11 | A→B | 20 | 40 | 100 | 10 | Go-Back-N resend (A re-sends 20–29, then 30–39) |
Impossible variants to test: packet 9 with `seq=40` (too late), packet 7 with `seq=10` (too early),
and the slide example: `A:0/0/100/10`, `B:0/10/100/20`, then `A:10/20/50/10` is impossible (rwnd < 80),
`A:10/20/80/10` is valid.

## Scenarios and scoring (Rule 2)
The engine tracks at most one **pending error**: the first impossible packet that nobody has reported yet
(offender = its sender, victim = the other side). While an error is pending, later packets are applied
but not validated (they will be cancelled anyway).
| situation | result |
|---|---|
| victim answers the impossible packet with ERROR (scenario 1) | victim +1 |
| victim sends a normal packet / WAIT, then offender sends ERROR (scenario 2) | offender +1 |
| victim sends a normal packet / WAIT, offender also sends a normal packet (scenario 3) | both −1 |
| ERROR while no error is pending (wrong ERROR) | sender of ERROR −1; ERROR is void; the same player must now send a proper packet |
| no response within the time limit (Rule 3) | side that must send −1 |
| pretending a loss | 0 |
After scenarios 1–3: **roll back** to the snapshot taken right before the impossible packet, mark all
moves from the impossible packet onward as `cancelled` (keep them in the log/graph), and give the turn
to the offender ("A sends again from the last valid state"). Only then both programs announce the
scenario result, the reason the packet was impossible, and the new score.

### Score agreement
Both programs run the **same deterministic engine** on the **same ordered move list** (a replicated
state machine), so they compute the same score by construction. After every score change each
program sends `SYNC {score, state_hash}`; on mismatch print a loud warning and log it.

## Time limit and rwnd = 0 (Rule 3) – our design decision
- Default limit 60 s, adjustable with `--time-limit SECONDS` (server's value is sent in HELLO and used by both).
- The timer runs for the side whose turn it is. Its own program detects the timeout and sends `TIMEOUT`;
  both engines apply −1 to that side; it stays that side's turn and the timer restarts.
- **WAIT move** (game-level message, not a TCP segment): allowed only when the mover's
  `usable_window <= 0` (e.g. the peer advertised rwnd = 0). It passes the turn.
- If the mover's `usable_window <= 0`, a timeout is **not** penalized: the program sends WAIT automatically.
  Exception: if the previous move was the peer's WAIT (both sides stuck), the mover must send a
  1-byte window probe (or a packet), and a timeout **is** penalized.
- Consequence (what we explain in the report): if B advertises rwnd = 0, A cannot send data, so A is
  not the side that must send; A WAITs without penalty, and **B – the side that closed the window – must
  send the next packet (window update, rwnd > 0) and receives the time penalty** if it does not. This is
  the TCP idea that the receiver is responsible for re-opening the window; the probe rule mirrors the
  TCP persist timer and prevents deadlock.
- Note: the rules allow one side to effectively move twice in a row here – the assignment says this is
  allowed "if the rules make it necessary".

## Wire protocol (newline-delimited JSON over one TCP socket)
- `{"type":"HELLO","version":1,"time_limit":60,"peer_kind":"human|bot"}` (both directions at start)
- `{"type":"PKT","seq":0,"ack":0,"rwnd":100,"len":10}`
- `{"type":"ERROR"}` – carries no seq/ack/rwnd/len
- `{"type":"WAIT"}`
- `{"type":"TIMEOUT","side":"A"}`
- `{"type":"SYNC","score":[0,0],"hash":"..."}`
- `{"type":"QUIT"}`
A message arriving when it is not the sender's turn is a protocol fault: log it, ignore it, and tell the user
(FAQ: "handle it gracefully").

## Auto mode (bot)
The bot owns its own copy of the engine, so it always knows the truth.
- On receiving an impossible packet it **always** sends ERROR. It never sends a wrong ERROR.
- Otherwise it builds a valid packet: correct seq (incl. fast retransmit / GBN), ack = longest valid chain,
  rwnd = `--bot-rwnd` (default 100) clamped to the rule, length = `min(--bot-len (default 10), usable window)`;
  WAIT / probe when the window is 0, following the rules above.
- `--traps on|off`: with probability `--trap-prob` (default 0.2) send an impossible packet on purpose
  (mutate one field, verify with the validator that it is impossible). If the human misses it, the bot
  sends ERROR (scenario 2) with probability 0.5, otherwise continues (scenario 3).
- `--pretend on|off`: with probability `--pretend-prob` (default 0.2) pretend a loss (repeat previous ack).
- `--seed` for reproducibility. **The demo runs with `--traps off --pretend off`.**

## CLI
```
python -m tcpgame server [--host 127.0.0.1] [--port 5000] [--player human|bot] [options]
python -m tcpgame client [--host 127.0.0.1] [--port 5000] [--player human|bot] [options]
options: --time-limit N  --traps on|off --pretend on|off --trap-prob P --pretend-prob P
         --bot-len N --bot-rwnd N --seed N --script FILE --log-dir DIR --ui on|off
```
`--script FILE` feeds human input lines from a file (rehearsal / sample run / e2e tests); each line is
consumed when it is that player's turn.
After each move print: the move, a short history table, and the score – never validity.

## Timeline graph (mandatory)
`matplotlib`: two vertical lines (A left, B right), time going down, one slanted arrow per move, label
`#n seq=.. ack=.. rwnd=.. len=..`. Colors/styles: normal = black, retransmission = blue, ERROR = red,
WAIT = gray dotted, cancelled moves = light gray dashed with "(cancelled)", the impossible packet outlined
in red after resolution, timeouts and score changes annotated at the side. `g` saves and opens the PNG;
on quit both programs save `timeline_<side>_<timestamp>.png` and a JSON + text log in `--log-dir`.

## Game window
`--ui on|off` (default: on for a human, off for a bot). `gui.py` is a tkinter window that opens when
the two programs are connected. It shows the timeline, score, timer and announcements live, and sends
the same input lines as the terminal, which keeps working next to it.
It is only a view: no game logic, and it never shows validity before a scenario is resolved.
tkinter needs the main thread, so the game loop runs in a second thread; they talk through queues.
Pillow (installed with matplotlib) draws the arrows. `TCPGAME_NO_OPEN=1` disables the window (tests).
The PNG graph stays as described above.

## Layout
```
tcpgame/
  __main__.py   # argparse entry
  protocol.py   # message dataclasses, JSON framing
  state.py      # SideState + apply logic
  validator.py  # 5 checks, returns Valid / Impossible(reason)
  engine.py     # GameEngine: moves, turn, pending error, scoring, rollback, timeouts, snapshots, hash
  net.py        # server/client socket, reader thread -> queue
  cli.py        # human input with timeout (stdin reader thread), display
  bot.py        # auto player
  timeline.py   # matplotlib graph
  gui.py        # game window (tkinter)
  logger.py
tests/          # pytest: validator, engine scenarios, bot, e2e with scripts
scripts/demo/   # input scripts for the six graded cases in both modes
docs/           # assignment files, report
```

## Graded demo cases (must all work in auto mode with traps/pretend off, and in two-player mode)
1 normal exchange · 2 three duplicate ACKs (retransmit exactly after the 3rd) · 3 Go-Back-N ·
4 small rwnd and rwnd = 0 incl. time penalty side · 5 ERROR caught (+1) and wrong ERROR (−1) ·
6 missed error, scenario 2 and 3 (two-player only).
Rules: the code that is submitted must produce exactly the demo output; report is mandatory (PDF);
source zip must contain run instructions.
