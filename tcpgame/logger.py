"""Game log: everything printed to the player is also written to a text log, and on
quit the full move list is saved as JSON next to the timeline PNG."""

from __future__ import annotations

import json
import os
import time


class GameLogger:
    def __init__(self, log_dir: str, side: str, echo=print) -> None:
        self.log_dir = log_dir
        self.side = side
        self.stamp = time.strftime("%Y%m%d_%H%M%S")
        self.echo = echo
        os.makedirs(log_dir, exist_ok=True)
        self.text_path = os.path.join(log_dir, f"game_{side}_{self.stamp}.log")
        self.json_path = os.path.join(log_dir, f"game_{side}_{self.stamp}.json")
        self.png_path = os.path.join(log_dir, f"timeline_{side}_{self.stamp}.png")
        self._fh = open(self.text_path, "w", encoding="utf-8")
        self.events: list = []

    def log(self, text: str = "", show: bool = True) -> None:
        if show:
            self.echo(text)
        stamp = time.strftime("%H:%M:%S")
        for line in str(text).splitlines() or [""]:
            self._fh.write(f"[{stamp}] {line}\n")
        self._fh.flush()

    def event(self, kind: str, text: str, score) -> None:
        self.events.append({"time": time.time(), "kind": kind, "text": text, "score": list(score)})

    def save_json(self, engine, meta: dict) -> str:
        data = {
            "meta": meta,
            "final_score": list(engine.score_tuple()),
            "state_hash": engine.state_hash(),
            "moves": [m.to_dict() for m in engine.moves],
            "events": self.events,
        }
        with open(self.json_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return self.json_path

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()
