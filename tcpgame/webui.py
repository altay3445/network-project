"""Live timeline window: a small web page served by the program to its own player.

Standard library only. The page is a *view* of the GameSession: it draws the moves and can
send the same input lines a player would type in the terminal. It contains no game logic.

How it works:
- The game loop calls publish(state) after every change; each state gets a version number.
- The page asks GET /state?v=<last version>. The request waits until there is something newer
  ("long polling"), so a move appears immediately without reloading the page.
- POST /command hands one input line to the game loop, which treats it like terminal input.

This HTTP connection is local (127.0.0.1) and separate from the game socket: the two players
still talk only through the protocol in protocol.py.
"""

from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webui.html")
POLL_SECONDS = 10.0     # an unanswered /state request returns after this long and is repeated
MAX_BODY = 1000         # an input line is short; refuse anything bigger


def build_state(engine, side: str, player: str, peer_kind: str, time_limit: float,
                notices: list, over: bool = False) -> dict:
    """Everything the page may know. Rule 2: validity stays hidden, so engine.pending is never
    included; a MoveRecord only says `impossible` after its scenario is resolved."""
    return {
        "side": side, "player": player, "peer_kind": peer_kind, "time_limit": time_limit,
        "turn": engine.turn, "score": list(engine.score_tuple()),
        "moves": [m.to_dict() for m in engine.moves],
        "notices": list(notices), "over": over,
    }


class WebUI:
    def __init__(self, on_command: Callable[[str], None]) -> None:
        self.on_command = on_command
        self._cond = threading.Condition()
        self._state: dict = {}
        self._version = 0
        self._deadline: Optional[float] = None   # when the current turn's time is over
        self._delivered = 0                      # newest version a page has received
        self._last_seen = 0.0                    # when a page last talked to us
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/"
        threading.Thread(target=self._server.serve_forever, daemon=True, name="web-ui").start()

    def open(self) -> None:
        if not os.environ.get("TCPGAME_NO_OPEN"):
            threading.Thread(target=webbrowser.open, args=(self.url,), daemon=True).start()

    def publish(self, state: dict, remaining: Optional[float] = None) -> None:
        with self._cond:
            self._state = state
            self._deadline = None if remaining is None else time.monotonic() + remaining
            self._version += 1
            self._cond.notify_all()

    def close(self, wait: float = 3.0) -> None:
        """Stop serving, but first let an open page receive the final state."""
        end = time.monotonic() + wait
        with self._cond:
            if time.monotonic() - self._last_seen < POLL_SECONDS + 2:
                while self._delivered < self._version and time.monotonic() < end:
                    self._cond.wait(0.1)
        self._server.shutdown()
        self._server.server_close()

    # ------------------------------------------------------------------ HTTP
    def _wait_state(self, known: int) -> tuple:
        with self._cond:
            self._last_seen = time.monotonic()
            self._cond.wait_for(lambda: self._version != known, timeout=POLL_SECONDS)
            self._last_seen = time.monotonic()
            left = None if self._deadline is None else max(0.0, self._deadline - time.monotonic())
            return self._version, dict(self._state, version=self._version, remaining=left)

    def _mark_delivered(self, version: int) -> None:
        with self._cond:
            self._delivered = max(self._delivered, version)
            self._cond.notify_all()

    def _handler_class(ui):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass  # keep the terminal free for the game

            def _reply(self, code: int, body: bytes = b"", ctype: str = "text/plain") -> None:
                self.send_response(code)
                self.send_header("Content-Type", f"{ctype}; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _local(self) -> bool:
                # Another website must not be able to read or play the game through the browser.
                if self.headers.get("Host") in (f"127.0.0.1:{ui.port}", f"localhost:{ui.port}"):
                    return True
                self._reply(403)
                return False

            def do_GET(self) -> None:
                if not self._local():
                    return
                url = urlparse(self.path)
                try:
                    if url.path == "/":
                        with open(PAGE, "rb") as f:
                            self._reply(200, f.read(), "text/html")
                    elif url.path == "/state":
                        v = parse_qs(url.query).get("v", ["-1"])[0]
                        version, state = ui._wait_state(int(v) if v.isdecimal() else -1)
                        self._reply(200, json.dumps(state).encode(), "application/json")
                        ui._mark_delivered(version)
                    else:
                        self._reply(404)
                except ConnectionError:
                    pass  # the page was closed or reloaded

            def do_POST(self) -> None:
                # Read the body before any answer: closing with unread data resets the connection.
                length = self.headers.get("Content-Length", "")
                size_ok = length.isdecimal() and int(length) <= MAX_BODY
                line = self.rfile.read(int(length)).decode("utf-8", "replace") if size_ok else ""
                if not self._local():
                    return
                # A custom header cannot be sent by a foreign page without permission (CORS).
                if self.path != "/command" or self.headers.get("X-TCPGame") != "1" or not size_ok:
                    self._reply(400)
                    return
                ui.on_command(" ".join(line.split()))
                self._reply(204)

        return Handler
