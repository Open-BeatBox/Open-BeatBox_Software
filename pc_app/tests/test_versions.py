"""What the app and MAIN run is logged and written to the session CSV."""

import logging

from beatbox.comm.serial_com import BeatBoxCommunicator, handshake_fields, handshake_status
from beatbox.version import protocol_mismatch
from tests.test_handshake import MainPort

NEW = b'ready:r00handshake(status=RECEIVED,proto=0.2.1,build=1a2b3c4d,mpy=1.28.0-preview.27.g8fb848f3aa)\r\n'
OLD = b'ready:r00handshake(status=RECEIVED)\r\n'


def _connect(frame):
    com = BeatBoxCommunicator(handshake_timeout=0.5)
    com.start_reader_thread = lambda: None
    com.serial_port = MainPort([frame])
    assert com.handshake()
    return com


def test_fields_of_the_handshake_frame():
    assert handshake_fields('handshake(status=RECEIVED,proto=0.2.1,build=1a2b3c4d,mpy=1.28.0)') == {
        'status': 'RECEIVED', 'proto': '0.2.1', 'build': '1a2b3c4d', 'mpy': '1.28.0'}
    assert handshake_status('handshake(status=RECEIVED,proto=0.2.1)') == 'RECEIVED'
    assert handshake_fields('handshake') == {}


def test_main_versions_are_kept_from_the_handshake():
    com = _connect(NEW)
    assert com.main_version == {'proto': '0.2.1', 'build': '1a2b3c4d',
                                'mpy': '1.28.0-preview.27.g8fb848f3aa'}
    assert 'MAIN build 1a2b3c4d, beatbox_protocol 0.2.1' in com.versions_text()


def test_old_firmware_versions_are_unknown():
    com = _connect(OLD)
    assert com.main_version == {'proto': 'unknown', 'build': 'unknown', 'mpy': 'unknown'}


def test_compatibility_is_major_minor():
    assert protocol_mismatch('0.2.1', '0.2.5') is None
    assert 'mismatch' in protocol_mismatch('0.3.0', '0.2.1')
    assert 'mismatch' in protocol_mismatch('1.2.1', '0.2.1')
    assert 'did not report' in protocol_mismatch('unknown', '0.2.1')
    assert 'did not report' in protocol_mismatch(None, '0.2.1')


def test_mismatch_is_logged_but_does_not_refuse(caplog):
    with caplog.at_level(logging.WARNING, logger='beatbox'):
        com = _connect(NEW.replace(b'proto=0.2.1', b'proto=9.9.0'))
    assert com.main_version['proto'] == '9.9.0'          # connected anyway
    assert any('mismatch' in r.getMessage() for r in caplog.records)


def test_session_csv_gets_versions(qtbot):
    from beatbox.gui.bb_device_widget import BBDeviceWidget

    com = _connect(NEW.replace(b'proto=0.2.1', b'proto=9.9.0'))
    widget = BBDeviceWidget(stage='S1', name='Box 1', communicator=com)
    qtbot.addWidget(widget)
    widget.experiment_manager.start_experiment = lambda: None
    logged = []
    widget.experiment_manager.log = lambda level, message, **_kw: logged.append((level, message))
    widget.start_experiment()
    infos = [m for level, m in logged if level == logging.INFO and m.startswith('Versions:')]
    assert len(infos) == 1 and 'MAIN build 1a2b3c4d' in infos[0] and 'app ' in infos[0]
    assert any(level == logging.WARNING and 'mismatch' in m for level, m in logged)
