"""Packet timeline graph (lecture-style segment exchange diagram) with matplotlib.

Two vertical lines (A left, B right), time going down, one slanted arrow per move.
Styles: normal = black, retransmission = blue, ERROR = red, WAIT = gray dotted,
cancelled = light gray dashed + "(cancelled)", the impossible packet outlined in red
after resolution, timeouts and score changes annotated at the side.
"""

from __future__ import annotations

import math
import os
import subprocess
import sys

import matplotlib

matplotlib.use("Agg")  # file output only; works without a display and never blocks
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

XA, XB = 0.0, 1.0
STEP = 1.0     # vertical distance between moves
SLANT = 0.75   # how far an arrow travels down while crossing


def _style(m) -> dict:
    if m.cancelled:
        return dict(color="#b0b0b0", ls=(0, (5, 3)), lw=1.3, text="#9a9a9a")
    if m.kind == "ERROR":
        return dict(color="#d62728", ls="-", lw=2.0, text="#d62728")
    if m.kind == "WAIT":
        return dict(color="#7f7f7f", ls=":", lw=1.6, text="#6f6f6f")
    if m.retransmission:
        return dict(color="#1f5fd6", ls="-", lw=1.6, text="#1f5fd6")
    return dict(color="black", ls="-", lw=1.4, text="black")


def render(moves, path: str, title: str = "TCP Game – packet timeline", final_score=None) -> str:
    n = len(moves)
    height = max(4.5, 1.8 + 0.62 * n)
    fig, ax = plt.subplots(figsize=(11, height))
    top, bottom = 0.6, -(n * STEP + SLANT + 0.4)
    ax.set_xlim(-0.75, 1.75)
    ax.set_ylim(bottom, top + 0.6)
    ax.axis("off")

    for x, name in ((XA, "A (server)"), (XB, "B (client)")):
        ax.plot([x, x], [top, bottom], color="#333333", lw=2.2, zorder=1)
        ax.text(x, top + 0.25, name, ha="center", va="bottom", fontsize=11, fontweight="bold")
    ax.text(1.72, bottom + 0.1, "time ↓", ha="right", va="bottom", fontsize=8, color="#666666")

    fig.canvas.draw()  # fix the layout so label angles can be computed in display space

    def angle(x0, y0, x1, y1):
        (a, b), (c, d) = ax.transData.transform([(x0, y0), (x1, y1)])
        deg = math.degrees(math.atan2(d - b, c - a))
        if deg > 90:      # keep text readable (left to right) for B→A arrows
            deg -= 180
        elif deg < -90:
            deg += 180
        return deg

    for i, m in enumerate(moves):
        y0 = -i * STEP
        y1 = y0 - SLANT
        sx, rx = (XA, XB) if m.side == "A" else (XB, XA)
        side_x, side_ha = (XA - 0.06, "right") if m.side == "A" else (XB + 0.06, "left")

        if m.kind == "TIMEOUT":
            ax.plot([sx], [y0 - SLANT / 2], marker="X", color="#ff7f0e", ms=9, zorder=4)
            ax.text(side_x, y0 - SLANT / 2, f"#{m.n} TIMEOUT – {m.side} −1",
                    ha=side_ha, va="center", fontsize=8, color="#ff7f0e", fontweight="bold")
            continue

        st = _style(m)
        if m.impossible:
            # red outline under the (gray) arrow: this packet was the impossible one
            ax.annotate("", xy=(rx, y1), xytext=(sx, y0), zorder=2,
                        arrowprops=dict(arrowstyle="-|>", color="#d62728", lw=st["lw"] + 4,
                                        alpha=0.35, shrinkA=0, shrinkB=0))
        ax.annotate("", xy=(rx, y1), xytext=(sx, y0), zorder=3,
                    arrowprops=dict(arrowstyle="-|>", color=st["color"], lw=st["lw"],
                                    linestyle=st["ls"], shrinkA=0, shrinkB=0, mutation_scale=14))

        label = m.label()
        if m.kind == "PKT" and m.probe:
            label += "  (probe)"
        if m.kind == "PKT" and m.retransmission and not m.cancelled:
            label += "  (retx)"
        if m.cancelled:
            label += "  (cancelled)"
        mx, my = (sx + rx) / 2, (y0 + y1) / 2
        bbox = dict(boxstyle="round,pad=0.18", fc="white", ec="none", alpha=0.9)
        if m.impossible:
            bbox = dict(boxstyle="round,pad=0.25", fc="#fff2f2", ec="#d62728", lw=1.4)
            label += "  IMPOSSIBLE"
        ax.text(mx, my + 0.08, label, ha="center", va="bottom", fontsize=8, color=st["text"],
                rotation=angle(sx, y0, rx, y1), rotation_mode="anchor", bbox=bbox, zorder=5,
                transform_rotates_text=False)

        notes = []
        if m.impossible and m.reason:
            notes.append(("impossible: " + _wrap(m.reason, 42), "#d62728"))
        if m.note and m.kind != "TIMEOUT":
            notes.append((m.note, "#d62728" if "−" in m.note or "-1" in m.note else "#2ca02c"))
        if m.score_delta:
            notes.append((f"score A {m.score_after[0]} – {m.score_after[1]} B", "#444444"))
        for j, (txt, col) in enumerate(notes):
            # score/scenario notes next to the receiving end of the arrow
            nx, nha = (XB + 0.06, "left") if rx == XB else (XA - 0.06, "right")
            ax.text(nx, y1 - 0.05 - j * 0.28, txt, ha=nha, va="top", fontsize=7.5, color=col,
                    fontweight="bold" if j < 2 else "normal")
        if m.impossible:
            # the reason goes next to the sender so it does not collide with score notes
            pass

    legend = [
        Line2D([0], [0], color="black", lw=1.4, label="packet"),
        Line2D([0], [0], color="#1f5fd6", lw=1.6, label="retransmission"),
        Line2D([0], [0], color="#d62728", lw=2.0, label="ERROR"),
        Line2D([0], [0], color="#7f7f7f", lw=1.6, ls=":", label="WAIT"),
        Line2D([0], [0], color="#b0b0b0", lw=1.3, ls="--", label="cancelled"),
        Line2D([0], [0], color="#d62728", lw=5, alpha=0.35, label="impossible packet"),
        Line2D([0], [0], color="#ff7f0e", marker="X", lw=0, label="timeout"),
    ]
    ax.legend(handles=legend, loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=7,
              fontsize=8, frameon=False)
    sc = f"   ·   final score A {final_score[0]} – {final_score[1]} B" if final_score else ""
    ax.set_title(title + sc, fontsize=12)
    fig.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


def _wrap(text: str, width: int) -> str:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\n".join(lines[:4]) + (" …" if len(lines) > 4 else "")


def open_file(path: str) -> None:
    """Open the PNG with the OS viewer without blocking the game."""
    if os.environ.get("TCPGAME_NO_OPEN"):
        return
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
