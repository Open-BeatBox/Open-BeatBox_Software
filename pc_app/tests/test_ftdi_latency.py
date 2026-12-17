"""FTDI latency timer brought to 1 ms without root, and read back, not assumed."""

import logging
import os
import sys
from pathlib import Path

import pytest

from beatbox.comm import ftdi_latency
from beatbox.comm.ftdi_latency import ensure_low_latency, latency_timer_path
from beatbox.gui.bb_logging import logger

linux_only = pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux sysfs only')


class FakePort:
    """set_low_latency_mode does what ftdi_sio does: program 1 ms."""

    def __init__(self, port, sysfs_file, driver_honours_flag=True):
        self.port = port
        self.sysfs_file = sysfs_file
        self.driver_honours_flag = driver_honours_flag
        self.low_latency_calls = []

    def set_low_latency_mode(self, enabled):
        self.low_latency_calls.append(enabled)
        if not self.driver_honours_flag:
            raise ValueError('Failed to update ASYNC_LOW_LATENCY flag')
        self.sysfs_file.write_text('1\n')


@pytest.fixture
def sysfs(tmp_path):
    """<tmp>/sys/ttyUSB1/latency_timer = 16, and /dev-like symlinks to the tty."""
    root = tmp_path / 'sys'
    (root / 'ttyUSB1').mkdir(parents=True)
    latency = root / 'ttyUSB1' / 'latency_timer'
    latency.write_text('16\n')
    dev = tmp_path / 'dev'
    dev.mkdir()
    (dev / 'ttyUSB1').touch()
    by_id = tmp_path / 'by-id'
    by_id.mkdir()
    os.symlink(dev / 'ttyUSB1', by_id / 'usb-FTDI_FT230X_Basic_UART_D30A-if00-port0')
    return root, latency, dev / 'ttyUSB1', by_id / 'usb-FTDI_FT230X_Basic_UART_D30A-if00-port0'


@linux_only
def test_path_follows_by_id_symlinks(sysfs):
    root, latency, _dev, by_id = sysfs
    assert latency_timer_path(str(by_id), root) == latency


@linux_only
def test_low_latency_mode_sets_1ms_without_writing_sysfs(sysfs, monkeypatch, caplog):
    root, latency, dev, _by_id = sysfs
    caplog.set_level(logging.INFO, logger=logger.name)
    writes = []
    real_write = Path.write_text
    monkeypatch.setattr(Path, 'write_text',
                        lambda self, *a, **k: writes.append(self) or real_write(self, *a, **k))
    port = FakePort(str(dev), latency)

    assert ensure_low_latency(port, root) == 1
    assert port.low_latency_calls == [True]
    assert writes == [latency]          # only the fake driver wrote it
    assert any('1 ms' in r.getMessage() for r in caplog.records)


@linux_only
def test_falls_back_to_writing_sysfs_when_the_flag_is_refused(sysfs):
    root, latency, dev, _by_id = sysfs
    port = FakePort(str(dev), latency, driver_honours_flag=False)
    assert ensure_low_latency(port, root) == 1     # writable, as with the udev rule


@linux_only
def test_warns_with_the_real_value_when_nothing_works(sysfs, monkeypatch, caplog):
    root, latency, dev, _by_id = sysfs
    caplog.set_level(logging.WARNING, logger=logger.name)

    def refuse(self, *a, **k):
        raise PermissionError('root only')

    monkeypatch.setattr(Path, 'write_text', refuse)
    port = FakePort(str(dev), latency, driver_honours_flag=False)

    assert ensure_low_latency(port, root) == 16
    warning = caplog.records[-1].getMessage()
    assert '16 ms' in warning and ftdi_latency.UDEV_RULE in warning


@linux_only
def test_not_a_usb_serial_device(tmp_path):
    port = FakePort('/dev/pts/3', tmp_path / 'unused')
    assert ensure_low_latency(port, tmp_path) is None
    assert port.low_latency_calls == []


def test_other_systems_are_flagged_not_changed(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger=logger.name)
    monkeypatch.setattr(ftdi_latency.sys, 'platform', 'win32')
    port = FakePort('COM3', tmp_path / 'unused')

    assert ensure_low_latency(port, tmp_path) is None
    assert port.low_latency_calls == []
    warning = caplog.records[-1].getMessage()
    assert 'only supported on Linux' in warning and 'COM3' in warning
