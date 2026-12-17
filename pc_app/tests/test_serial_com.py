"""Integration tests using MockDevice (real pty serial ports)."""

import time

from beatbox.comm.serial_com import BeatBoxCommunicator

from beatbox.gui.bb_logging import logger, QtHandler

# Remove Qt handler to avoid signal issues in non-Qt tests
for h in logger.handlers[:]:
    if isinstance(h, QtHandler):
        logger.removeHandler(h)
        h.close()


def test_serial_com_handshake_and_set(qtbot, fake_controller_device):
    com = BeatBoxCommunicator(baud_rate=fake_controller_device.baud_rate,
                              serial_timeout=fake_controller_device.serial_timeout)
    received, errors = [], []
    com.messageReceived.connect(received.append)
    com.errorOccurred.connect(errors.append)

    com.connect_port(fake_controller_device.slave_path)
    time.sleep(0.2)
    assert com.handshake(), 'Handshake failed'

    com.send_set_payload([0x02, 0x01])

    # The device got the word, and its 'done' came back through the reader thread
    qtbot.waitUntil(lambda: any(m.command == 'done' for m in received), timeout=3000)
    sets = [m for m in fake_controller_device.received if m.command == 'set']
    assert sets and sets[-1].decode_payload() == [0x02, 0x01]
    assert errors == []

    com.close()
