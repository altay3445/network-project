"""Entry point:

    python -m tcpgame server [--host 127.0.0.1] [--port 5000] [--player human|bot] [options]
    python -m tcpgame client [--host 127.0.0.1] [--port 5000] [--player human|bot] [options]
"""

from __future__ import annotations

import argparse
import os
import sys

from . import net
from .cli import GameSession


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tcpgame",
                                description="TCP Game – server = Player A, client = Player B")
    p.add_argument("role", choices=["server", "client"])
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--player", choices=["human", "bot"], default="human")
    p.add_argument("--time-limit", type=int, default=60,
                   help="response time limit in seconds (the server's value is used by both)")
    p.add_argument("--traps", choices=["on", "off"], default="on",
                   help="bot sends impossible packets on purpose (demo: off)")
    p.add_argument("--pretend", choices=["on", "off"], default="on",
                   help="bot pretends packet loss (demo: off)")
    p.add_argument("--trap-prob", type=float, default=0.2)
    p.add_argument("--pretend-prob", type=float, default=0.2)
    p.add_argument("--bot-len", type=int, default=10)
    p.add_argument("--bot-rwnd", type=int, default=100)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--script", default=None, help="feed human input lines from a file")
    p.add_argument("--log-dir", default="logs")
    p.add_argument("--ui", choices=["on", "off"], default=None,
                   help="game window (default: on for a human, off for a bot)")
    return p


def open_window(args, session):
    """The game window, or None for terminal-only play (the terminal always works as well)."""
    wanted = args.ui == "on" or (args.ui is None and args.player == "human")
    if not wanted or os.environ.get("TCPGAME_NO_OPEN"):
        return None
    try:
        from .gui import GameWindow
        return GameWindow(session.input.submit, session.side,
                          same_pc=session.conn.peer.startswith(("127.", "localhost")))
    except Exception as e:  # no tkinter or no display: the game must still be playable
        print(f"Game window not available ({e}) – continuing in the terminal.", file=sys.stderr)
        return None


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.time_limit < 1:
        print("--time-limit must be at least 1 second", file=sys.stderr)
        return 2
    try:
        if args.role == "server":
            conn = net.serve(args.host, args.port, on_listen=lambda a: print(
                f"Player A (server) listening on {a[0]}:{a[1]} – waiting for Player B …", flush=True))
            side = "A"
        else:
            print(f"Player B (client) connecting to {args.host}:{args.port} …", flush=True)
            conn = net.connect(args.host, args.port)
            side = "B"
    except OSError as e:
        print(f"Network error: {e}", file=sys.stderr)
        return 1
    print(f"Connected to {conn.peer}.", flush=True)
    session = GameSession(side, conn, args)
    session.ui = open_window(args, session)
    return session.ui.run(session.run) if session.ui else session.run()


if __name__ == "__main__":
    sys.exit(main())
