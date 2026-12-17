"""What the app runs, for the logs and the session CSV.

MAIN's side comes from its handshake frame
(``ready:handshake(status=RECEIVED,proto=...,build=...,mpy=...)``), see
``beatbox.comm.serial_com.handshake_fields``.
"""

import subprocess
from functools import lru_cache
from importlib import metadata
from pathlib import Path

import beatbox_protocol

PROTOCOL_VERSION = getattr(beatbox_protocol, '__version__', 'unknown')


@lru_cache(maxsize=None)
def app_revision() -> str:
    """git revision of the checkout the app runs from ('-dirty' = uncommitted
    changes), or the installed package version outside a checkout."""
    try:
        out = subprocess.run(['git', '-C', str(Path(__file__).resolve().parent),
                              'describe', '--always', '--dirty', '--tags'],
                             capture_output=True, text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        return metadata.version('beatbox')
    except metadata.PackageNotFoundError:
        return 'unknown'


def _major_minor(version: str):
    parts = str(version).split('.')
    if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return int(parts[0]), int(parts[1])


def protocol_mismatch(main_proto, app_proto: str = PROTOCOL_VERSION) -> str | None:
    """Warning text if MAIN and the app may not speak the same protocol, else None.

    Versions are compatible when their major.minor match (patch releases do not
    change the wire format). Only a warning for now; refusing to run on a
    mismatch is on the roadmap.
    """
    if main_proto in (None, '', 'unknown'):
        return (f'MAIN did not report its beatbox_protocol version (firmware older than '
                f'the version report): cannot check it against the app\'s {app_proto}')
    main_mm, app_mm = _major_minor(main_proto), _major_minor(app_proto)
    if main_mm is None or app_mm is None or main_mm != app_mm:
        return (f'beatbox_protocol version mismatch: MAIN {main_proto}, app {app_proto}. '
                'Update the one that is behind (MAIN: redeploy; app: reinstall the package).')
    return None
