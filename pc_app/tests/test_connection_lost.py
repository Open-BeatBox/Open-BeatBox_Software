"""A dead serial link is reported once, stops the experiment and allows reconnecting."""

import logging

import serial

from beatbox.comm.serial_com import BeatBoxCommunicator


class FakePort:
    """Stands in for serial.Serial: reads/writes can be made to fail."""

    port = '/dev/fake'

    def __init__(self, read_error=None, write_error=None):
        self.is_open = True
        self.in_waiting = 0
        self.read_error = read_error
        self.write_error = write_error
        self.written = []

    def read(self, _n=1):
        if self.read_error:
            raise self.read_error
        return b''

    def write(self, data):
        if self.write_error:
            raise self.write_error
        self.written.append(data)

    def close(self):
        self.is_open = False


def _communicator(port):
    com = BeatBoxCommunicator()
    com.serial_port = port
    lost, errors = [], []
    com.connectionLost.connect(lost.append)
    com.errorOccurred.connect(errors.append)
    return com, lost, errors


def test_unplugged_port_reports_connection_lost_once():
    port = FakePort(read_error=serial.SerialException('device disconnected'))
    com, lost, errors = _communicator(port)

    com._read_loop()          # what the reader thread runs
    com.send_message('set', [0, 0])
    com.send_message('set', [0, 1])

    assert len(lost) == 1 and 'device disconnected' in lost[0]
    assert errors == []       # no dialog per failed write
    assert not port.is_open


def test_failed_write_reports_connection_lost():
    port = FakePort(write_error=serial.SerialException('write failed'))
    com, lost, _errors = _communicator(port)

    com.send_message('set', [0, 0])
    com.send_message('set', [0, 1])

    assert len(lost) == 1


def test_reader_stopped_by_an_error_is_a_lost_connection():
    port = FakePort(read_error=ValueError('unparsable'))
    com, lost, errors = _communicator(port)

    com._read_loop()

    assert len(errors) == 1   # the detailed parse error, as before
    assert len(lost) == 1


def test_close_is_not_a_lost_connection():
    port = FakePort(read_error=serial.SerialException('port closed'))
    com, lost, _errors = _communicator(port)

    com.close()
    com._read_loop()

    assert lost == []


def test_reconnecting_rearms_the_report(monkeypatch):
    port = FakePort(read_error=serial.SerialException('gone'))
    com, lost, _errors = _communicator(port)
    com._read_loop()

    monkeypatch.setattr(serial, 'Serial', lambda **_kw: FakePort(read_error=serial.SerialException('gone again')))
    com.connect_port('/dev/fake')
    com._read_loop()

    assert len(lost) == 2


def test_device_widget_stops_and_allows_reconnecting(qtbot):
    from beatbox.gui.bb_device_widget import BBDeviceWidget

    com = BeatBoxCommunicator()
    widget = BBDeviceWidget(stage='S1', name='Box 1', communicator=com)
    qtbot.addWidget(widget)
    widget.port = '/dev/fake'
    widget._serial_connected = True
    widget.connect_button.setEnabled(False)
    stopped = []
    widget.experiment_manager.start_experiment = lambda: None
    widget.experiment_manager.end_experiment = lambda: stopped.append(True)
    logged = []
    widget.experiment_manager.log = lambda level, message, **_kw: logged.append((level, message))
    widget.start_experiment()
    assert (logging.INFO, 'FTDI latency timer: unknown (not set: only supported on Linux with an FTDI port; driver setting applies)') in logged

    status, messages = [], []
    widget.connectionStatusChanged.connect(status.append)
    widget.connectionLost.connect(messages.append)

    com.connectionLost.emit('read failed: device disconnected')

    assert stopped == [True]
    errors = [message for level, message in logged if level == logging.ERROR]
    assert len(errors) == 1
    assert 'Serial connection lost' in errors[0] and 'device disconnected' in errors[0]
    assert status == [False]
    assert len(messages) == 1
    assert 'Box 1' in messages[0] and '/dev/fake' in messages[0]
    assert 'experiment was stopped' in messages[0]
    assert widget.connect_button.isEnabled()
    assert not widget.experiment_state_btn.isEnabled()
    assert widget.experiment_state_btn.text() == 'Start Experiment'
    assert widget.claimed_port == ''

    com.connectionLost.emit('again')   # a second report changes nothing
    assert len(messages) == 1


# ─── reply timeout ───────────────────────────────────────────────────

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


def _timed_communicator(monkeypatch, port):
    import beatbox.comm.serial_com as serial_com
    clock = _Clock()
    monkeypatch.setattr(serial_com.time, 'monotonic', clock.monotonic)
    com, lost, _errors = _communicator(port)
    return com, lost, clock, serial_com.REPLY_TIMEOUT_S


def test_no_reply_within_timeout_is_a_lost_connection(monkeypatch):
    com, lost, clock, timeout_s = _timed_communicator(monkeypatch, FakePort())
    com.send_message('set', [0, 1])

    clock.now += timeout_s - 1
    com._check_reply_timeout()
    assert lost == []

    clock.now += 1
    com._check_reply_timeout()
    assert len(lost) == 1 and str(timeout_s) in lost[0]


def test_any_frame_from_main_clears_the_pending_reply(monkeypatch):
    from beatbox_protocol import BeatBoxMessage

    class ReplyPort(FakePort):
        """Serves one ack, then fails so the read loop returns."""
        def __init__(self):
            super().__init__()
            self.replies = [BeatBoxMessage.from_parts('ack', 0, 'set').to_bytes()]

        def read(self, _n=1):
            if self.replies:
                return self.replies.pop(0)
            raise serial.SerialException('end of test')

    com, _lost, clock, timeout_s = _timed_communicator(monkeypatch, ReplyPort())
    com.send_message('set', [0, 1])
    assert com._awaiting_reply_since == clock.now

    com._read_lines()

    assert com._awaiting_reply_since is None


def test_idle_link_never_times_out(monkeypatch):
    com, lost, clock, timeout_s = _timed_communicator(monkeypatch, FakePort())
    clock.now += 10 * timeout_s
    com._check_reply_timeout()
    assert lost == []
