"""Create the source zip for Blackboard: code + README + scripts + tests (no venv/caches/logs)."""

import os
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
INCLUDE = ["tcpgame", "tests", "scripts", "README.md", "requirements.txt", "make_submission.py",
           "CLAUDE.md", "docs/report.md", "docs/report.pdf", "docs/build_report.py", "docs/sample_run"]
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".venv", "logs"}


def main(out="dist/tcpgame_source.zip"):
    out = os.path.join(ROOT, out)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for item in INCLUDE:
            path = os.path.join(ROOT, item)
            if os.path.isfile(path):
                z.write(path, os.path.join("tcpgame_project", item))
                n += 1
            elif os.path.isdir(path):
                for dirpath, dirnames, files in os.walk(path):
                    dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                    for f in files:
                        if f.endswith(".pyc"):
                            continue
                        full = os.path.join(dirpath, f)
                        z.write(full, os.path.join("tcpgame_project", os.path.relpath(full, ROOT)))
                        n += 1
    print(f"wrote {out} ({n} files)")


if __name__ == "__main__":
    main()
