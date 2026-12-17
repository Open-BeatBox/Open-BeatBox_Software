"""The handshake only succeeds once MAIN confirms it received the app's ready."""

import logging

from beatbox_protocol import BeatBoxMessage

from beatbox.comm.serial_com import BeatBoxCommunicator, handshake_status
from beatbox.gui.bb_logging import logger

WAITING = b'ready:r00handshake(status=WAITING)\r\n'
RECEIVED = b'ready:r00handshake(status=RECEIVED)\r\n'
LEGACY = b'ready:r00handshake(status=)\r\n'


class MainPort:
    """Plays MAIN: serves *frames* one read at a time, records what the app writes."""

    port = '/dev/fake'

    def __init__(self, frames):
        self.frames = list(frames)
        self.written = []
        self.is_open = True
        self.in_waiting = 0

    def reset_input_buffer(self):
        pass

    def read(self, _n=1):
        return self.frames.pop(0) if self.frames else b''

    def write(self, data):
        self.written.append(data)

    def close(self):
        self.is_open = False


def _handshake(frames, timeout=0.5):
    com = BeatBoxCommunicator(handshake_timeout=timeout)
    com.start_reader_thread = lambda: None      # the reader is not under test here
    port = MainPort(frames)
    com.serial_port = port
    return com.handshake(), port


def _readies(port):
    return [w for w in port.written if w.startswith(b'ready:')]


def test_status_is_read_from_the_frame():
    assert handshake_status('handshake(status=WAITING)') == 'WAITING'
    assert handshake_status('handshake(status=RECEIVED)') == 'RECEIVED'
    assert handshake_status('handshake(status=)') == ''
    assert handshake_status('loop') is None


def test_main_booting_after_our_ready_gets_it_again():
    # Our first ready was lost: MAIN boots, then says it is still waiting.
    ok, port = _handshake([b'starting:r00\r\n', b'inited:r00\r\n', WAITING, WAITING, RECEIVED])
    assert ok
    assert len(_readies(port)) == 3              # initial + one per WAITING
    assert len(set(_readies(port))) == 1         # the same frame each time


def test_waiting_alone_is_not_success():
    ok, port = _handshake([WAITING, WAITING], timeout=0.3)
    assert not ok


def test_confirmed_handshake_succeeds_at_once():
    ok, port = _handshake([RECEIVED])
    assert ok and len(_readies(port)) == 1


def test_old_firmware_is_accepted_with_a_warning(caplog):
    caplog.set_level(logging.WARNING, logger=logger.name)
    ok, _port = _handshake([LEGACY])
    assert ok
    assert any('update MAIN' in r.getMessage() for r in caplog.records)


def test_ack_of_a_reconnect_ready_is_not_a_warning(caplog):
    caplog.set_level(logging.WARNING, logger=logger.name)
    com = BeatBoxCommunicator()
    com.handle_ack(BeatBoxMessage.from_parts('ack', 5, 'ready'))
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
