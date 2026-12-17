"""The reader thread survives what MAIN may legitimately send after the handshake."""

import logging

import serial
from beatbox_protocol import BeatBoxMessage

from beatbox.comm.serial_com import BeatBoxCommunicator
from beatbox.gui.bb_logging import logger


class ScriptedPort:
    """Serves the given chunks, then fails so the read loop returns."""

    port = '/dev/fake'

    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.is_open = True
        self.in_waiting = 0
        self.written = []

    def read(self, _n=1):
        if self.chunks:
            return self.chunks.pop(0)
        raise serial.SerialException('end of script')

    def write(self, data):
        self.written.append(data)

    def close(self):
        self.is_open = False


def _state(byte, seq=1):
    return BeatBoxMessage.from_parts('state', seq, [byte]).to_bytes()


def _run(chunks):
    port = ScriptedPort(chunks)
    com = BeatBoxCommunicator()
    com.serial_port = port
    states, lost = [], []
    com.stateValueReceived.connect(states.append)
    com.connectionLost.connect(lost.append)
    com._read_loop()
    return port, states, lost


def test_late_handshake_frames_are_ignored():
    port, states, lost = _run([b'ready:r00handshake(status=)\r\n',
                               b'ready:sloop13\r\nready:r00handshake(status=)\r\n',
                               _state(0x1F)])
    assert port.written == []          # never answered
    assert states == [0x1F]            # the reader kept going
    assert lost == ['read failed: end of script']


def test_invalid_lines_are_dropped_with_a_warning(caplog):
    caplog.set_level(logging.WARNING, logger=logger.name)
    corrupted = bytearray(_state(0x1E))
    corrupted[6] ^= 0x01               # flip a bit: CRC no longer matches
    _port, states, _lost = _run([bytes(corrupted), b'\xff\xfe garbage\r\n', b'sloop13\r\n',
                                 _state(0x1F)])
    assert states == [0x1F]
    dropped = [r.getMessage() for r in caplog.records if 'Dropped invalid line' in r.getMessage()]
    assert len(dropped) == 3


def test_nul_bytes_from_the_adapter_are_ignored():
    _port, states, _lost = _run([b'\x00' + _state(0x1F) + b'\x00'])
    assert states == [0x1F]


def test_main_restarting_is_a_lost_connection():
    port, states, lost = _run([b'starting:r00\r\ninited:r00\r\n', _state(0x1F)])
    assert len(lost) == 1 and 'MAIN restarted' in lost[0]
    assert states == []                # nothing read after the restart
    assert port.written == []


def test_close_stops_the_reader_promptly():
    import time

    class IdlePort(ScriptedPort):
        def read(self, _n=1):          # behaves like a read timeout with no data
            time.sleep(com.serial_timeout)
            return b''

    com = BeatBoxCommunicator()
    com.serial_port = IdlePort([])
    com.start_reader_thread()
    t0 = time.monotonic()
    com.close()
    assert not com._reader_thread.is_alive()
    assert time.monotonic() - t0 < 1
