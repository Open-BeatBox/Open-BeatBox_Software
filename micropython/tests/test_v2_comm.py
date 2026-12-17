"""V2 serial codec on MAIN: handshake and sequence numbers."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
sys.path.insert(0, str(ROOT / "libs" / "beatbox-protocol"))
sys.path.insert(0, str(ROOT / "modules" / "main_module"))

from beatbox_protocol import BeatBoxMessage  # noqa: E402
import bb_v2_comm  # noqa: E402
from bb_v2_comm import V2WireCodec  # noqa: E402


def _app_frame(command, seq, payload=""):
    """A frame exactly as the app builds it."""
    return BeatBoxMessage.from_parts(command, seq, payload).to_bytes().decode().strip()


def _codec():
    codec = V2WireCodec()
    sent = []
    codec.send_line = sent.append
    return codec, sent


def _handshake(codec, seq=0):
    codec.process_message(_app_frame("ready", seq))
    codec.handshake_status = codec.HANDSHAKE_DONE_STATUS  # what handshaker() does next


def _errors(sent):
    return [line for line in sent if line.startswith("error:")]


def test_first_set_after_handshake_is_not_a_seq_mismatch():
    codec, sent = _codec()
    _handshake(codec, seq=0)

    for seq, word in ((1, [0, 1]), (2, [0, 2]), (3, [0, 3])):
        codec.process_message(_app_frame("set", seq, word))

    assert _errors(sent) == []
    acks = [line for line in sent if line.startswith("ack:")]
    assert [BeatBoxMessage(a).sequence for a in acks] == [1, 2, 3]


def test_handshake_seq_can_start_anywhere():
    # The app's counter keeps running across reconnects.
    codec, sent = _codec()
    _handshake(codec, seq=0x41)
    codec.process_message(_app_frame("set", 0x42, [0, 1]))
    assert _errors(sent) == []


def test_reconnect_without_reboot_resyncs_on_ready():
    codec, sent = _codec()
    _handshake(codec, seq=0)
    codec.process_message(_app_frame("set", 1, [0, 1]))

    # The app restarts (counter back to 0) while MAIN keeps running.
    codec.process_message(_app_frame("ready", 0))
    codec.process_message(_app_frame("set", 1, [0, 2]))

    assert _errors(sent) == []


def test_a_lost_frame_is_still_reported():
    codec, sent = _codec()
    _handshake(codec, seq=0)
    codec.process_message(_app_frame("set", 1, [0, 1]))
    codec.process_message(_app_frame("set", 3, [0, 3]))  # seq 2 never arrived

    assert len(_errors(sent)) == 1 and "Seq mismatch" in _errors(sent)[0]
    # ...and the codec follows the app again afterwards
    codec.process_message(_app_frame("set", 4, [0, 4]))
    assert len(_errors(sent)) == 1


def test_unframed_ready_still_completes_the_handshake():
    codec, _sent = _codec()
    codec.process_message("ready:")
    assert codec.handshake_status == codec.HANDSHAKE_RECEIVED_STATUS


def _raw_set(seq, payload_hex):
    """A set frame with an arbitrary payload and a valid CRC."""
    from beatbox_protocol.crc import crc8
    body = "set:x%02x%s" % (seq, payload_hex)
    return "%s%02x" % (body, crc8(body.encode()))


def test_malformed_set_is_rejected_not_acked():
    codec, sent = _codec()
    _handshake(codec, seq=0)
    changes = []
    codec.on_output_change = lambda states, changed: changes.append(changed)

    for bad in ("00", "0g01", "000102"):
        sent.clear()
        codec.process_message(_raw_set(codec.seq_nb, bad))
        assert [line for line in sent if line.startswith("ack:")] == [], bad
        assert len(_errors(sent)) == 1 and "Invalid payload" in _errors(sent)[0]
    assert changes == []

    # the count kept up: the next valid frame is accepted without Seq mismatch
    sent.clear()
    codec.process_message(_app_frame("set", codec.seq_nb, [0, 1]))
    assert _errors(sent) == [] and changes == [{"reward": 1}]


def test_valid_set_is_acked_then_applied():
    codec, sent = _codec()
    _handshake(codec, seq=0)
    codec.process_message(_app_frame("set", 1, [0x02, 0x01]))
    assert sent[0].startswith("ack:") and "set_from00000000000" in sent[0]
    assert sent[1].startswith("done:")
    assert codec.emulator.get_output_pin_states_as_word() == "10000000010"


# ─── handshake confirmation ─────────────────────────────────────────

def _run_handshaker(codec, steps):
    """Advance handshaker() by *steps* iterations of its 500 ms loop."""
    import types

    import bb_v2_comm

    @types.coroutine
    def no_sleep(_s):
        yield          # one loop iteration per send()

    real_sleep = bb_v2_comm.asyncio.sleep
    bb_v2_comm.asyncio.sleep = no_sleep
    try:
        coro = codec.handshaker()
        for _ in range(steps):
            try:
                coro.send(None)
            except StopIteration:
                return True
        coro.close()
        return False
    finally:
        bb_v2_comm.asyncio.sleep = real_sleep


def test_handshake_frames_say_waiting_until_the_apps_ready_arrives():
    codec, sent = _codec()
    finished = _run_handshaker(codec, steps=3)
    readies = [line for line in sent if line.startswith("ready:")]
    assert not finished
    assert readies and all("status=WAITING" in line for line in readies)


def test_handshake_confirms_with_received_then_stops():
    codec, sent = _codec()
    codec.process_message(_app_frame("ready", 0))
    assert _run_handshaker(codec, steps=3)
    readies = [line for line in sent if line.startswith("ready:")]
    assert readies[-1].startswith("ready:r00handshake(status=RECEIVED,")
    assert codec.handshake_status == codec.HANDSHAKE_DONE_STATUS


def test_ready_while_running_is_confirmed_like_at_boot():
    codec, sent = _codec()
    _handshake(codec, seq=0)
    sent.clear()
    codec.process_message(_app_frame("ready", 0))   # app restarted, MAIN did not
    assert sent[0].startswith("ack:")
    assert sent[1].startswith("ready:r00handshake(status=RECEIVED,")
    assert _errors(sent) == []


def test_handshake_frame_reports_protocol_build_and_firmware(monkeypatch):
    import re
    monkeypatch.setattr(bb_v2_comm.bb_version, "BUILD", "1a2b3c4d")
    monkeypatch.setattr(bb_v2_comm.bb_version, "MPY", "1.28.0")
    monkeypatch.setattr(bb_v2_comm, "PROTOCOL_VERSION", "0.2.1")
    codec, sent = _codec()
    codec.process_message(_app_frame("ready", 0))
    assert _run_handshaker(codec, steps=3)
    frame = [line for line in sent if "status=RECEIVED" in line][-1]
    payload = re.search(r"handshake\((.*)\)", frame).group(1)
    assert payload == "status=RECEIVED,proto=0.2.1,build=1a2b3c4d,mpy=1.28.0"
