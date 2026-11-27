"""Socket layer: one TCP connection between the server (Player A) and the client (Player B).

A reader thread decodes newline-delimited JSON messages and pushes them into a queue,
so the game loop never blocks on the network. `None` in the queue means the peer closed
the connection; a ProtocolError object means an undecodable line was received.
"""

from __future__ import annotations

import queue
import socket
import threading
import time

from .protocol import LineDecoder, Message, encode


class Connection:
    def __init__(self, sock: socket.socket, peer: str) -> None:
        self.sock = sock
        self.peer = peer
        self.inbox: "queue.Queue" = queue.Queue()
        self._send_lock = threading.Lock()
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, name="net-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        dec = LineDecoder()
        try:
            while True:
                data = self.sock.recv(4096)
                if not data:
                    break
                for msg in dec.feed(data):
                    self.inbox.put(msg)
        except OSError:
            pass
        finally:
            self.inbox.put(None)

    def send(self, msg: Message) -> None:
        if self._closed:
            return
        with self._send_lock:
            try:
                self.sock.sendall(encode(msg))
            except OSError:
                self._closed = True

    def close(self) -> None:
        self._closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


def serve(host: str, port: int, on_listen=None) -> Connection:
    """Server role (Player A): listen and accept exactly one client."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(1)
    if on_listen:
        on_listen(srv.getsockname())
    try:
        sock, addr = srv.accept()
    finally:
        srv.close()
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return Connection(sock, f"{addr[0]}:{addr[1]}")


def connect(host: str, port: int, retry_for: float = 15.0) -> Connection:
    """Client role (Player B): connect to the server, retrying while it starts up."""
    deadline = time.monotonic() + retry_for
    while True:
        try:
            sock = socket.create_connection((host, port), timeout=5)
            sock.settimeout(None)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            return Connection(sock, f"{host}:{port}")
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)
