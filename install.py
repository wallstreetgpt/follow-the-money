#!/usr/bin/env python3
"""Install Follow the Money for Claude Code.

Copies every bot in skills/ into your Claude Code skills folder (~/.claude/skills), so they
work in every project. Running it again updates them. Nothing else is installed.

  python install.py            # install or update
  python install.py --check    # show what is installed, change nothing
"""

import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "skills")
SKILLS = ["follow-the-money-setup", "the-x-ray", "the-pollster", "the-matchmaker"]
RETIRED = ["copy-investor-setup", "the-tracker", "the-watchdog", "the-scoreboard"]  # earlier test versions, removed on update


def target_dir():
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    return os.path.join(base, "skills")


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if sys.version_info < (3, 8):
        print("Python 3.8 or newer is needed (this is %d.%d)." % sys.version_info[:2])
        return 1
    dest = target_dir()
    if "--check" in argv:
        for s in SKILLS:
            ok = os.path.isfile(os.path.join(dest, s, "SKILL.md"))
            print("%s  %s" % ("installed" if ok else "missing  ", s))
        return 0
    missing = [s for s in SKILLS if not os.path.isfile(os.path.join(SOURCE, s, "SKILL.md"))]
    if missing:
        print("This folder is incomplete (missing %s). Download the whole repository again." % ", ".join(missing))
        return 1
    os.makedirs(dest, exist_ok=True)
    for s in SKILLS:
        out = os.path.join(dest, s)
        if os.path.isdir(out):
            shutil.rmtree(out)
        shutil.copytree(os.path.join(SOURCE, s), out, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for s in RETIRED:
        old = os.path.join(dest, s)
        if os.path.isfile(os.path.join(old, "copykit.py")):  # only ever remove our own old folders
            shutil.rmtree(old)
    print("Installed Follow the Money into %s:" % dest)
    print("  The X-Ray (/the-x-ray), The Pollster (/the-pollster), The Matchmaker (/the-matchmaker),")
    print("  and /follow-the-money-setup.")
    print()
    print("Next: start the follow-the-money-setup skill. It checks Python and the data sources, asks once")
    print("for the name and email the SEC requires, then shows what each bot does.")
    print("If the skills don't show up yet, start a new Claude Code session.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
