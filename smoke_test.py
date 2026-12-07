"""Smoke test: drives every game end-to-end without any network.

The checks live in smoke/s*.py; this file prepares the environment and runs them in
one shared namespace, in file order. A failed check is collected and the run goes on.

Run with:  python smoke_test.py
It monkeypatches persistence (no disk writes) and Telegram delivery (no
network), so it exercises game logic + the refactored api.py handlers only.
"""
if __name__ != "__main__":
    import unittest
    raise unittest.SkipTest("run smoke_test.py as a script, not during pytest collection")

import api


def _read_common_sources():
    """static/common.js plus the files moved out of it: seabattle.js and i18n.js."""
    return "\n".join(open(f"static/{n}").read() for n in ("common.js", "seabattle.js", "i18n.js"))


def _read_api_sources():
    """api.py plus the api_<game>.py modules its handlers were split into."""
    import glob
    parts = [open(f).read() for f in ["api.py"] + sorted(glob.glob("api_*.py"))]
    return "\n".join(parts)

import persist
import notifications
from pathlib import Path
from game import Game as _G, MINE, MINE_HIT

# Never touch disk (persist.json) or the network during the test.
api.save = lambda: None
api.flush = lambda: None
persist.save = lambda: None
persist.flush = lambda: None
_real_send_telegram_message = notifications.send_telegram_message
notifications.send_telegram_message = lambda *a, **k: True


def unwrap(out):
    """Handlers may return a dict or a (dict, pending...) tuple."""
    return out[0] if isinstance(out, tuple) else out


_FAILURES = []


def check(cond, label):
    """Record a failed check and carry on, so one run reports every broken check."""
    if not cond:
        _FAILURES.append(label)
        print(f"  FAILED: {label}")
        return
    print(f"  ok: {label}")


import glob as _glob
import traceback as _traceback

for _path in sorted(_glob.glob("smoke/s*.py")):
    print(f"\n=== {_path} ===")
    try:
        with open(_path, encoding="utf-8") as _f:
            exec(compile(_f.read(), _path, "exec"), globals())
    except Exception:
        # a section crashed (usually because an earlier check it builds on failed)
        _traceback.print_exc()
        _FAILURES.append(f"{_path} crashed: {_traceback.format_exc().strip().splitlines()[-1]}")

if _FAILURES:
    print(f"\n{len(_FAILURES)} SMOKE CHECK(S) FAILED:")
    for _label in _FAILURES:
        print(f"  - {_label}")
    raise SystemExit(1)
print("\nALL SMOKE TESTS PASSED")
