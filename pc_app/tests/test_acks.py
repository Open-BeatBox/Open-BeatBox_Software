"""Acks from MAIN are matched with the frames they answer."""

import logging

from beatbox_protocol import BeatBoxMessage

from beatbox.comm.serial_com import BeatBoxCommunicator
from beatbox.gui.bb_logging import logger


def _ack(seq):
    return BeatBoxMessage.from_parts('ack', seq, 'set')


def _communicator():
    com = BeatBoxCommunicator()
    com._write = lambda _b: None
    com.sequence = 1          # as after a handshake with ready:x00
    return com


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


def test_in_order_acks_raise_no_warning(caplog):
    caplog.set_level(logging.DEBUG, logger=logger.name)
    com = _communicator()
    for _ in range(3):
        com.send_message('set', [0, 1])
    for seq in (1, 2, 3):
        com.handle_ack(_ack(seq))
    assert _warnings(caplog) == []


def test_ack_after_several_sends_matches_its_own_frame(caplog):
    # Two frames in flight before the first ack arrives.
    caplog.set_level(logging.DEBUG, logger=logger.name)
    com = _communicator()
    com.send_message('set', [0, 1])
    com.send_message('set', [0, 2])
    com.handle_ack(_ack(1))
    com.handle_ack(_ack(2))
    assert _warnings(caplog) == []


def test_a_frame_never_acked_is_reported(caplog):
    caplog.set_level(logging.DEBUG, logger=logger.name)
    com = _communicator()
    for _ in range(3):
        com.send_message('set', [0, 1])
    com.handle_ack(_ack(1))
    com.handle_ack(_ack(3))       # 2 was lost
    assert _warnings(caplog) == ['No ack from MAIN for frame seq 2.']


def test_unexpected_ack_is_reported(caplog):
    caplog.set_level(logging.DEBUG, logger=logger.name)
    com = _communicator()
    com.send_message('set', [0, 1])
    com.handle_ack(_ack(7))
    assert len(_warnings(caplog)) == 1 and 'seq 7' in _warnings(caplog)[0]
