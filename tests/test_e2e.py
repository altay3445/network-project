"""End-to-end: real server and client subprocesses on a free port, driven by the demo scripts."""

import os
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "scripts", "demo")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_game(server_args, client_args, tmp_path, timeout=90):
    port = str(free_port())
    env = dict(os.environ, PYTHONUNBUFFERED="1", TCPGAME_NO_OPEN="1", TCPGAME_BOT_DELAY="0.05",
               PYTHONIOENCODING="utf-8")
    common = ["--port", port, "--log-dir", str(tmp_path)]
    srv = subprocess.Popen([sys.executable, "-m", "tcpgame", "server", *common, *server_args],
                           cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    time.sleep(0.3)
    cli = subprocess.Popen([sys.executable, "-m", "tcpgame", "client", *common, *client_args],
                           cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # Read both outputs at the same time: a full, unread pipe would block the program that prints.
    srv_out = []
    reader = threading.Thread(target=lambda: srv_out.append(srv.communicate()[0]), daemon=True)
    reader.start()
    try:
        out_c, _ = cli.communicate(timeout=timeout)
        reader.join(15)
        assert srv_out, "the server did not exit after the client"
        out_s = srv_out[0]
    finally:
        for p in (srv, cli):
            if p.poll() is None:
                p.kill()
    return out_s.decode("utf-8", "replace"), out_c.decode("utf-8", "replace")


def final(out):
    m = re.search(r"FINAL SCORE: A (-?\d+) – (-?\d+) B", out)
    assert m, out[-3000:]
    return int(m.group(1)), int(m.group(2))


def check_common(out_s, out_c, score):
    assert final(out_s) == score and final(out_c) == score
    for out in (out_s, out_c):
        assert "MISMATCH" not in out and "protocol fault" not in out
        assert "Timeline saved" in out


BOT = ["--player", "bot", "--traps", "off", "--pretend", "off", "--seed", "1"]


def auto(name):
    return ["--script", os.path.join(DEMO, "auto", name)]


def tp(case, side):
    return ["--script", os.path.join(DEMO, "two_player", f"case{case}_{side}.txt")]


def test_auto_case1(tmp_path):
    s, c = run_game(BOT, auto("case1_normal.txt"), tmp_path)
    check_common(s, c, (0, 0))
    assert "move #7 A→B  seq=30 ack=50 rwnd=100 len=10" in c


def test_auto_case2_and_3(tmp_path):
    s, c = run_game(BOT, auto("case2_dupack.txt"), tmp_path)
    check_common(s, c, (0, 0))
    assert "move #9 A→B  seq=10 ack=35 rwnd=100 len=10" in c   # right after the 3rd dup
    s, c = run_game(BOT, auto("case3_gbn.txt"), tmp_path)
    check_common(s, c, (0, 0))
    for line in ("move #9 A→B  seq=10 ack=35", "move #11 A→B  seq=20 ack=40",
                 "move #13 A→B  seq=30 ack=45", "move #15 A→B  seq=40 ack=50"):
        assert line in c


def test_auto_case4_rwnd(tmp_path):
    s, c = run_game(BOT + ["--bot-len", "30", "--time-limit", "3"], auto("case4_rwnd.txt"), tmp_path)
    check_common(s, c, (0, -1))
    assert "move #7 A→B  seq=90 ack=30 rwnd=100 len=10" in c   # respects rwnd=10
    assert "move #9 A→B  WAIT" in c
    assert "Time limit exceeded: B must send" in c


def test_auto_case5_error(tmp_path):
    s, c = run_game(BOT, auto("case5_error.txt"), tmp_path)
    check_common(s, c, (1, -1))
    assert "Scenario 1 – A caught the error" in c and "Wrong ERROR by B" in c


@pytest.mark.parametrize("case,score", [(1, (0, 0)), (2, (0, 0)), (3, (0, 0)), (5, (0, 0)), (6, (0, -1))])
def test_two_player(case, score, tmp_path):
    s, c = run_game(tp(case, "A"), tp(case, "B"), tmp_path)
    check_common(s, c, score)
    if case == 5:
        assert "Scenario 1 – B caught the error" in s and "Wrong ERROR by B" in s
    if case == 6:
        assert "Scenario 2 – B missed the error and A reported it" in s
        assert "Scenario 3 – nobody noticed" in s


def test_two_player_case4(tmp_path):
    s, c = run_game(tp(4, "A") + ["--time-limit", "3"], tp(4, "B"), tmp_path)
    check_common(s, c, (0, -1))
    assert "WAIT is sent automatically (no penalty)" in s
    assert "Time limit exceeded: B must send" in c


def test_full_sample_run(tmp_path):
    s, c = run_game(["--script", os.path.join(DEMO, "full_sample_A.txt"), "--time-limit", "3"],
                    ["--script", os.path.join(DEMO, "full_sample_B.txt")], tmp_path)
    check_common(s, c, (-1, -1))
    for kind in ("Scenario 1", "Scenario 2", "Scenario 3", "Wrong ERROR", "Time limit exceeded"):
        assert kind in s and kind in c
    assert os.path.exists(os.path.join(tmp_path)) and any(
        f.startswith("timeline_A_") for f in os.listdir(tmp_path))
