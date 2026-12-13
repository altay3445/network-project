# TCP Game – Computer Networks Term Project

A turn-based game played over a real TCP socket by two programs. Each program is one player and
sends simplified TCP segments `seq ack rwnd len`. The server is **Player A**, the client is **Player B**,
and A sends first. Both programs check every packet in the background against TCP rules
(Go-Back-N, fast retransmit after 3 duplicate ACKs, flow control, rwnd rule) and keep the score
in agreement.

## Requirements

- Python **3.10+**
- `matplotlib` (timeline graph) and `pytest` (tests)

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Running

Open two terminals in the project folder. Start the server first; the client retries for 15 s while it connects.

**Two-player mode** (human vs human):

```bash
python -m tcpgame server
python -m tcpgame client
```

**Auto mode** (human vs machine). The demo setting turns traps and pretending off:

```bash
python -m tcpgame server --player bot --traps off --pretend off
python -m tcpgame client
```

Either side can be the bot, for example `server` as a human and `client --player bot`.

### Game window

Each human player gets a window (tkinter). It opens by itself when the two programs are connected.
The timeline, score and remaining time update after every move. Moves can be entered in the window
or in the terminal, and both always show the same game. If both players use the same computer, the
two windows open side by side. After the game the window shows the final result until it is closed.
Use `--ui off` to play in the terminal only, or `--ui on` to open a window for the bot's side too.
tkinter comes with the normal Python installer (on Linux: `sudo apt install python3-tk`).

### Options

| option | default | meaning |
|---|---|---|
| `--host` | 127.0.0.1 | address to listen on / connect to |
| `--port` | 5000 | TCP port |
| `--player human\|bot` | human | who plays this side |
| `--time-limit N` | 60 | response time limit in seconds (the server's value is sent in HELLO and used by both) |
| `--traps on\|off` | on | bot sends impossible packets on purpose (probability `--trap-prob`, default 0.2) |
| `--pretend on\|off` | on | bot pretends packet loss (probability `--pretend-prob`, default 0.2) |
| `--bot-len N` | 10 | bot's segment size (limited by the usable window) |
| `--bot-rwnd N` | 100 | rwnd the bot advertises (never below what Rule 1 allows) |
| `--seed N` | none | random seed for reproducible bot behaviour |
| `--script FILE` | none | read the human's input lines from a file (one line per turn) |
| `--log-dir DIR` | logs | where logs and timeline PNGs are written |
| `--ui on\|off` | on for a human, off for a bot | game window |

### Controls (human player)

| input | action |
|---|---|
| `seq ack rwnd len` (e.g. `10 20 100 5`) | send a packet |
| `E` | send ERROR (you think the peer's last packet is impossible) |
| `W` | WAIT. Allowed only when your usable window is 0 and the peer did not just WAIT |
| `g` | save and open the timeline graph (PNG) |
| `s` | show the score |
| `h` | show the full history |
| `q` | quit (ends both programs) |

The program never shows whether a packet is valid until a scenario is resolved. When one is resolved,
both programs announce the scenario, which packet was impossible and why, and the new score.
On quit, each program saves `timeline_<side>_<time>.png`, `game_<side>_<time>.json` and `.log` in `--log-dir`.

## Tests

```bash
python -m pytest -q
```

The suite has unit tests for the protocol, validator, engine, Rule 3, the game window and the bot (including a 500-move
bot-vs-bot soak test). It also has end-to-end tests that start a real server and client as subprocesses
and play every demo script (about 40 s).

## Demo scripts

`scripts/demo/` holds input scripts for all six graded cases in auto mode and two-player mode, plus a
full sample run that covers all six cases in one game. See [scripts/demo/README.md](scripts/demo/README.md).
To regenerate the sample run used in the report (output goes to `docs/sample_run/`):

```bash
python scripts/run_sample.py
```

## Design summary

```
tcpgame/
  protocol.py   message dataclasses, newline-delimited JSON framing
  state.py      per-side TCP state (SideState) and the send/receive update
  validator.py  the 5 validity checks -> Valid | Impossible(check, reason)
  engine.py     GameEngine: turn order, hidden validation, scenarios, rollback, timeouts, hash
  bot.py        auto player (owns an engine, so it always knows the truth)
  net.py        server/client socket, reader thread -> queue
  cli.py        text UI, stdin reader thread, script input, game loop, SYNC check
  timeline.py   matplotlib timeline graph (PNG)
  gui.py        game window (tkinter): live timeline, score, timer, move form
  logger.py     text + JSON logs
```

- **Replicated state machine:** both programs feed the same ordered move list into the same
  deterministic engine, so they compute the same score. After every score change each program sends
  `SYNC {score, hash}`, and a mismatch prints a loud warning.
- **Validity checks**, in order: length, sequence number (including fast retransmit), flow control
  (including the 1-byte zero-window probe), Go-Back-N cumulative ack, and the rwnd rule.
- **rwnd = 0:** the side that cannot send WAITs without penalty. The side that closed the window
  must send the window update and gets the time penalty if it does not.

See `docs/report.pdf` for the full report.

## Building the submission

```bash
python make_submission.py      # -> dist/tcpgame_source.zip
```
# network-project
