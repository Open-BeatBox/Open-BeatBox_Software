"""Bring the FTDI latency timer of MAIN's serial port down to 1 ms, without root.

The FTDI chip on MAIN holds received bytes for up to ``latency_timer`` ms
(16 ms by default) before sending a partial USB packet to the PC, which delays
every event MAIN reports by up to that much. The timer is exposed in
``/sys/bus/usb-serial/devices/<ttyUSBx>/latency_timer``, but that file is
writable by root only.

Any user who can open the port may set the port's ASYNC_LOW_LATENCY flag
(the same as ``setserial <port> low_latency``), and the ``ftdi_sio`` driver
then programs the latency timer to 1 ms itself. This is tried first; the value
is then read back from sysfs (world-readable) rather than assumed. If it is
still not 1, writing the sysfs file is tried, which only works if a udev rule
granted access (see ``pc_app/udev/99-beatbox-ftdi.rules``).

Linux only. On Windows and macOS nothing is changed: a warning is logged and
``None`` is returned. There the timer is a driver setting (Windows: Device
Manager > port > Advanced > Latency Timer, admin rights needed); a
cross-platform workaround is an open issue in ROADMAP.md.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from beatbox.gui.bb_logging import logger

TARGET_MS = 1
SYSFS_USB_SERIAL = Path('/sys/bus/usb-serial/devices')
UDEV_RULE = 'pc_app/udev/99-beatbox-ftdi.rules'


def latency_timer_path(port_name: str, sysfs_root: Path = SYSFS_USB_SERIAL) -> Path:
    """sysfs latency file of a port, following /dev/serial/by-id/... symlinks."""
    device = os.path.basename(os.path.realpath(port_name))   # e.g. ttyUSB1
    return sysfs_root / device / 'latency_timer'


def read_latency_ms(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def ensure_low_latency(serial_port, sysfs_root: Path = SYSFS_USB_SERIAL) -> int | None:
    """Try to get the FTDI latency timer of an open port to 1 ms.

    Returns the latency timer read back from sysfs, in ms, or None when it
    cannot be read (not Linux, not an FTDI/usb-serial device...). Never raises.
    """
    if not sys.platform.startswith('linux'):
        logger.warning(
            f'FTDI latency timer of {serial_port.port} not set: only supported on Linux. '
            'It stays at the driver setting (16 ms by default), so events from MAIN may '
            'reach the app up to that much late. On Windows it can be set by an admin in '
            'Device Manager > port > Port Settings > Advanced > Latency Timer. '
            'See the open issue in ROADMAP.md.')
        return None

    path = latency_timer_path(serial_port.port, sysfs_root)
    if read_latency_ms(path) is None:
        logger.debug(f'FTDI latency timer: {path} not found (not a usb-serial device?).')
        return None

    # 1. Unprivileged: ASYNC_LOW_LATENCY makes ftdi_sio program 1 ms.
    try:
        serial_port.set_low_latency_mode(True)
    except (ValueError, AttributeError, OSError) as e:
        logger.debug(f'FTDI latency timer: low-latency mode refused: {e}')

    latency = read_latency_ms(path)
    if latency != TARGET_MS:
        # 2. Direct write: only possible if a udev rule made the file writable.
        try:
            path.write_text(f'{TARGET_MS}\n')
        except OSError as e:
            logger.debug(f'FTDI latency timer: cannot write {path}: {e}')
        latency = read_latency_ms(path)

    if latency == TARGET_MS:
        logger.info(f'FTDI latency timer of {serial_port.port}: {latency} ms.')
    else:
        logger.warning(
            f'FTDI latency timer of {serial_port.port} is {latency} ms, not {TARGET_MS} ms: '
            f'events from MAIN may reach the app up to {latency} ms late. '
            f'Install {UDEV_RULE} (once, as root) to fix it.')
    return latency
