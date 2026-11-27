"""Run the full two-player sample run (all six graded cases) and store logs + timeline in docs/sample_run."""

import glob
import os
import shutil
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "docs", "sample_run")


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = str(s.getsockname()[1])
    env = dict(os.environ, PYTHONUNBUFFERED="1", TCPGAME_NO_OPEN="1", PYTHONIOENCODING="utf-8")
    demo = os.path.join(ROOT, "scripts", "demo")
    base = [sys.executable, "-m", "tcpgame"]
    with open(os.path.join(OUT, "console_A.txt"), "w", encoding="utf-8") as fa, \
         open(os.path.join(OUT, "console_B.txt"), "w", encoding="utf-8") as fb:
        srv = subprocess.Popen(base + ["server", "--port", port, "--time-limit", "3", "--log-dir", OUT,
                                       "--script", os.path.join(demo, "full_sample_A.txt")],
                               cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=fa, stderr=subprocess.STDOUT)
        time.sleep(0.3)
        cli = subprocess.Popen(base + ["client", "--port", port, "--log-dir", OUT,
                                       "--script", os.path.join(demo, "full_sample_B.txt")],
                               cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=fb, stderr=subprocess.STDOUT)
        cli.wait(120)
        srv.wait(30)
    # stable names for the report
    for side in "AB":
        for pat, name in ((f"timeline_{side}_*.png", f"timeline_{side}.png"),
                          (f"game_{side}_*.json", f"game_{side}.json"),
                          (f"game_{side}_*.log", f"game_{side}.log")):
            for f in glob.glob(os.path.join(OUT, pat)):
                os.replace(f, os.path.join(OUT, name))
    print("Sample run saved in", OUT)
    for f in sorted(os.listdir(OUT)):
        print("  ", f)


if __name__ == "__main__":
    main()
