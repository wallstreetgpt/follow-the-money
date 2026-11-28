#!/usr/bin/env python3
"""Follow the Money setup: check everything is ready.

  python setup.py            # the checklist
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import copykit as ck  # noqa: E402

SKILLS = ["the-x-ray", "the-pollster", "the-matchmaker"]


def installed():
    """The other skills that sit next to this one (they do in both a plugin and a copied install)."""
    parent = os.path.dirname(HERE)
    return [s for s in SKILLS if os.path.isfile(os.path.join(parent, s, "SKILL.md"))]


def main(argv=None):
    ck.setup_console()
    good, lines = ck.check()
    print("\n".join(lines))
    found = installed()
    print("OK   Skills installed: %s" % ", ".join(found) if found else "FIX  No other Follow the Money found next to this one")
    print("\nReady." if good and found else "\nFix the lines marked FIX, then run this again.")
    return 0 if good and found else 1


if __name__ == "__main__":
    sys.exit(main())
