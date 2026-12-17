"""What this board runs, as recorded by tools/deploy_module.py.

deploy_module.py writes ``deploy.json`` on every board it deploys:
``build`` is a short hash of exactly the files copied to that board (two boards
with the same build run identical code), ``git`` the repository revision they
came from (``-dirty`` = uncommitted changes), ``deployed`` the UTC date.
The per-file hashes are in ``deploy_files.json``, which is never read at boot.
``mpy`` is the MicroPython firmware release of the board itself.
"""

import json
import os

BUILD = "unknown"
GIT = "unknown"
DEPLOYED = "unknown"
try:
    with open("deploy.json") as _f:
        _d = json.load(_f)
    BUILD = _d.get("build", BUILD)
    GIT = _d.get("git", GIT)
    DEPLOYED = _d.get("deployed", DEPLOYED)
    del _d
except (OSError, ValueError):
    pass  # deployed before the manifest existed, or copied by hand

MPY = os.uname().release


def describe():
    return "build=%s git=%s deployed=%s mpy=%s" % (BUILD, GIT, DEPLOYED, MPY)


def build16():
    """First 16 bits of the build id (0 if unknown): fits in a CAN payload."""
    try:
        return int(BUILD[:4], 16)
    except ValueError:
        return 0
