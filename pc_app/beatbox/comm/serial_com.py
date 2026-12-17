import collections
import logging
import re
import threading
import time
from datetime import datetime

import serial
from PyQt5 import QtCore
from PyQt5.QtCore import pyqtSignal
from serial.tools import list_ports

from beatbox_protocol import BeatBoxMessage
from beatbox.comm.ftdi_latency import ensure_low_latency
from beatbox.version import PROTOCOL_VERSION, app_revision, protocol_mismatch
from beatbox.gui.bb_logging import logger  # shared logger

IN_TEST = 'pytest' in globals()
DEBUG = True

# MAIN answers every frame it receives (ack, error, done...). If a frame sent
# after the handshake gets no reply at all for this long, the link is
# considered lost even though the serial port is still open (MAIN hung, FTDI
# still powered). Only checked while a reply is pending: an idle link with
# nothing sent is never timed out.
REPLY_TIMEOUT_S = 30
_REPLY_CHECK_MS = 1000


# Known BeatBox-compatible USB identifiers
_BEATBOX_USB_IDS: set[tuple[int, int]] = {
    (0x2341, 0x0042),  # Arduino SA — Mega 2560 R3 (protocol v2 board)
    (0x2A03, 0x0042),  # dog hunter AG — Mega 2560 Rev3
}

# Broader fallback: any board from these vendors
_FTDI_VID = 0x0403  # FTDI — always included regardless of PID or other matches
_KNOWN_USB_SERIAL_VIDS: set[int] = {
    0x2341,  # Arduino SA
    0x2A03,  # dog hunter AG / Arduino.org
    0x1A86,  # CH340 (cheap clones)
    _FTDI_VID,
    0x10C4,  # Silicon Labs CP210x
}


def get_platform_serial_ports(beatbox_only: bool = True) -> list:
    """Return serial ports, optionally filtered to BeatBox-compatible devices.

    Parameters
    ----------
    beatbox_only : bool
        If True, only return ports matching known BeatBox USB VID/PID pairs.
        Falls back to known microcontroller / USB-serial vendor IDs if no exact matches found.
        If False, return all serial ports.
    """
    all_ports = list_ports.comports()

    if not beatbox_only:
        return all_ports

    # Try exact VID/PID match first
    candidates = [p for p in all_ports
             if p.vid is not None and (p.vid, p.pid) in _BEATBOX_USB_IDS]

    # Always include FTDI ports (any PID), merged with exact matches.
    ftdi_ports = [p for p in all_ports if p.vid == _FTDI_VID]
    combined = list({p.device: p for p in candidates + ftdi_ports}.values())
    if combined:
        return combined

    # Fall back to known microcontroller / USB-serial vendors
    vendor = [p for p in all_ports
              if p.vid is not None and p.vid in _KNOWN_USB_SERIAL_VIDS]
    if vendor:
        return vendor

    # Last resort: return everything (user can pick manually)
    return all_ports

def handshake_fields(payload) -> dict:
    """key=value fields of MAIN's ``ready:handshake(status=...,proto=...,build=...,mpy=...)``.

    proto: MAIN's beatbox_protocol version, build: id of the code deployed on
    MAIN (deploy_module.py), mpy: its MicroPython release. Older firmware
    sends only status, or nothing.
    """
    return dict(re.findall(r'([A-Za-z_]+)=([^,()\s]*)', str(payload)))


def handshake_status(payload) -> str | None:
    """Status in MAIN's ``ready:handshake(status=...)`` frame.

    'WAITING' (MAIN has not received the app's ready yet), 'RECEIVED'
    (confirmed), '' (firmware before the confirmed handshake), or None.
    """
    return handshake_fields(payload).get('status')


class BeatBoxCommunicator(QtCore.QObject):  # needs to inherit from QObject to use signals and slots
    """
    Class to handle serial communication with the BeatBox.
    This class manages the serial port connection, reading and writing messages,
    and handling the handshake process.
    The messages are encoded and decoded using the BeatBoxMessage class (see above).

    Signals:
    - messageReceived: emitted when a complete message is received.
    - errorOccurred: emitted when an error occurs during communication.
    - handshakeCompleted: emitted when the handshake is completed successfully.
    - connected: emitted when the serial port is successfully connected.
    - connectionLost: emitted once per connection, with a reason, when the link
      to MAIN goes down after connecting (serial I/O error, e.g. the USB cable
      unplugged or the board powered off, the reader thread stopping, or no
      reply from MAIN for REPLY_TIMEOUT_S after sending a frame).

    Attributes:
    - baud_rate: the baud rate for the serial connection (default is 115200).
    - serial_timeout: timeout of each serial read, in seconds. A read returns
      as soon as bytes arrive, so this only bounds how long the reader thread
      takes to notice close().
    - handshake_timeout: how long handshake() waits for MAIN's ready, in
      seconds (MAIN may still be booting).
    - serial_port: the serial port object (initialized to None).
    - rx_buffer: the buffer for received data (initialized to an empty byte string).
    - sequence: the current sequence number for messages (initialized to 0).
    - last_message: the last message sent or received (initialized to an empty byte string).
    - verbose: whether to print debug messages (default is True).
    """
    # Signals for communication events.
    messageReceived = pyqtSignal(object)  # Emitting a BeatBoxMessage object
    errorOccurred = pyqtSignal(str)
    handshakeCompleted = pyqtSignal()
    connected = pyqtSignal()
    connectionLost = pyqtSignal(str)  # reason, emitted once per connection
    stateValueReceived = pyqtSignal(int)  # the word representing the state of the BeatBox digital inputs

    def __init__(self, baud_rate=115200, serial_timeout=0.1, port='', parent=None,
                 handshake_timeout=10):
        super().__init__(parent)
        self.baud_rate = baud_rate
        self.serial_timeout = serial_timeout
        self.handshake_timeout = handshake_timeout
        self.serial_port = None
        self.rx_buffer = b""
        self.sequence = 0
        # Sequence numbers of frames sent after the handshake and not acked yet,
        # oldest first. MAIN acks every frame in order.
        self._unacked = collections.deque(maxlen=64)
        self.last_message = b""
        self._stop_flag = False
        self._reader_thread = None
        self.latency_timer_ms = None   # FTDI latency timer read back at connect (Linux), see ftdi_latency
        self.main_version = {}         # proto/build/mpy from MAIN's handshake (empty: old firmware)
        self._link_lost = False
        self._link_lock = threading.Lock()  # reader thread and writes may both report a loss
        self._awaiting_reply_since = None   # time.monotonic() of the oldest unanswered frame
        self._reply_watchdog = QtCore.QTimer(self)
        self._reply_watchdog.setInterval(_REPLY_CHECK_MS)
        self._reply_watchdog.timeout.connect(self._check_reply_timeout)
        self.verbose = DEBUG

        if port:
            self.connect_port(port)

    def connect_port(self, port_name: str):
        logger.debug(f"Connecting to {port_name}...")
        try:
            self.serial_port = serial.Serial(
                port=port_name,
                baudrate=self.baud_rate,
                timeout=self.serial_timeout)
            self.latency_timer_ms = ensure_low_latency(self.serial_port)
            self._link_lost = False
            self._stop_flag = False
            self._awaiting_reply_since = None
            self._reply_watchdog.start()
            # self.flush()
            self.connected.emit()
            logger.debug(f"Connection established to {port_name}, starting reader thread.")
        except Exception as e:
            if IN_TEST:
                logging.warning(f"Error connecting to {port_name}: {e}")
            else:
                self.errorOccurred.emit(f"Error connecting to {port_name}: {e}")

    def start_reader_thread(self):
        self._stop_flag = False
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._reader_thread.start()

    def _next_sequence(self) -> int:
        seq = self.sequence
        self.sequence = (self.sequence + 1) % 256  # Wrap around at 256  (FIXME: derive from n_bytes_seq and seq_format)
        return seq

    def send_message(self, command_name: str, payload: str | list[int] = ""):
        seq = self._next_sequence()
        self.last_message = BeatBoxMessage.from_parts(command_name, seq, payload)
        self._unacked.append(seq)
        self._write(self.last_message.to_bytes())

    def _write(self, message: bytes):
        if self._link_lost:
            # Already reported once; do not raise one error per write.
            logger.debug(f"Link lost, dropping: {message.decode()}")
            return
        if self.serial_port and self.serial_port.is_open:
            try:
                self.serial_port.write(message)
                logger.debug(f"Sent: {message.decode()}")
                if self._awaiting_reply_since is None:
                    self._awaiting_reply_since = time.monotonic()
            except (serial.SerialException, OSError) as e:
                self._report_connection_lost(f"write failed: {e}")
            except Exception as e:
                self.errorOccurred.emit(f"Error sending message: {e}")
        else:
            self.errorOccurred.emit("Serial port not open.")

    def _check_reply_timeout(self):
        """Called every second by the watchdog timer (Qt main thread)."""
        since = self._awaiting_reply_since
        if since is None or self._link_lost or self._stop_flag:
            return
        if time.monotonic() - since >= REPLY_TIMEOUT_S:
            self._report_connection_lost(f"no reply from MAIN for {REPLY_TIMEOUT_S} s")

    def _report_connection_lost(self, reason: str):
        """Close the port and emit ``connectionLost`` once for this connection.

        Called from the reader thread or from a write, so it must be idempotent.
        ``close()`` sets the stop flag first, so a deliberate close is never
        reported as a lost link.
        """
        with self._link_lock:
            if self._link_lost or self._stop_flag:
                return
            self._link_lost = True
            self._stop_flag = True
        port_name = self.serial_port.port if self.serial_port else '?'
        logger.error(f"Serial connection lost on {port_name}: {reason}")
        try:
            if self.serial_port:
                self.serial_port.close()
        except Exception:
            pass
        self.connectionLost.emit(reason)

    def _record_main_version(self, payload) -> None:
        fields = handshake_fields(payload)
        self.main_version = {k: fields.get(k, 'unknown') for k in ('proto', 'build', 'mpy')}
        logger.info(self.versions_text())
        warning = protocol_mismatch(self.main_version['proto'])
        if warning:
            logger.warning(warning)

    def versions_text(self) -> str:
        """One line with what the app and MAIN run (logs and session CSV)."""
        main = self.main_version or {'proto': 'unknown', 'build': 'unknown', 'mpy': 'unknown'}
        return (f"Versions: app {app_revision()}, beatbox_protocol {PROTOCOL_VERSION}; "
                f"MAIN build {main['build']}, beatbox_protocol {main['proto']}, "
                f"MicroPython {main['mpy']}")

    def handshake(self) -> bool:
        # Flush input buffer
        if not (self.serial_port and self.serial_port.is_open):
            if IN_TEST:
                logging.warning("Serial port not open for handshake.")
            else:
                self.errorOccurred.emit("Serial port not open for handshake.")
            return False

        # Clear out any junk already in the buffer
        self.rx_buffer = b''
        self.serial_port.reset_input_buffer()

        # MAIN takes the sequence number of this ready as the reference for
        # the next frame (bb_v2_comm._sync_seq_on_ready).
        seq = self._next_sequence()
        self._unacked.clear()
        command = str(BeatBoxMessage.from_parts('ready', seq)).encode()
        try:
            self.serial_port.write(command)
            logger.debug(f"Sent handshake: {command.decode()}")
            start = datetime.now().timestamp()

            while (datetime.now().timestamp() - start) < self.handshake_timeout:
                data = self.serial_port.read(self.serial_port.in_waiting or 1)
                if data:
                    # Some USB-UART adapters inject NUL bytes around line endings.
                    self.rx_buffer += data.replace(b'\x00', b'')

                while b'\n' in self.rx_buffer:
                    line, self.rx_buffer = self.rx_buffer.split(b'\n', 1)
                    line = line.strip(b'\r\n')
                    if not line:
                        continue

                    # Boot noise must not abort the handshake: skip anything unparsable.
                    try:
                        text = line.decode()
                        msg = BeatBoxMessage(text)
                    except Exception as e:  # UnicodeDecodeError, ValueError, IndexError…
                        logger.debug(f"Ignoring unparsable pre-handshake line {line!r}: {e}")
                        continue

                    if msg.command == "ready":
                        status = handshake_status(msg.payload)
                        if status == 'WAITING':
                            # MAIN has not received our ready (it was booting when
                            # we sent it): send it again until MAIN confirms.
                            self.serial_port.write(command)
                            logger.debug(f"MAIN still waiting ({text}), sent handshake again.")
                            continue
                        if status != 'RECEIVED':
                            # Firmware before the confirmed handshake: status always empty.
                            logger.warning(f'MAIN does not confirm the handshake ("{text}"): '
                                           'update MAIN\'s firmware. Outputs may not respond '
                                           'if MAIN was still booting.')
                        logger.debug(f"Received handshake response: {text}")
                        self._record_main_version(msg.payload)
                        self.handshakeCompleted.emit()
                        self.start_reader_thread()
                        return True
                    if msg.command in ('starting', 'inited'):
                        logger.debug(f"MCU startup frame: {text}")
                        continue
                    logger.debug(f"Ignoring pre-handshake frame: {text}")

                time.sleep(0.02)

            if IN_TEST:
                logging.error("Handshake timeout.")
            else:
                self.errorOccurred.emit("Handshake timeout.")
            return False
        except Exception as e:
            if IN_TEST:
                logging.critical(f"Error during handshake: {e}")
            else:
                self.errorOccurred.emit(f"Error during handshake: {e}")
            return False

    def flush(self):
        """Flush the serial port input buffer."""
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.reset_input_buffer()
            self.rx_buffer = b""
            logger.debug("Serial port input buffer flushed.")
        else:
            logger.error("Serial port not open, cannot flush input buffer.")

    def _read_loop(self):
        """Dedicated thread function that blocks on reading incoming data.

        Any exit not requested by ``close()`` means nothing is read from MAIN
        any more, so it is reported as a lost connection.
        """
        try:
            self._read_lines()
        finally:
            self._report_connection_lost("serial reader stopped (see the log for the last error)")

    def _read_lines(self):
        while not self._stop_flag:
            line = None  # For error reporting
            message = None  # For error reporting
            try:
                # blocks until at least one byte is available or timeout occurs.
                data = self.serial_port.read(self.serial_port.in_waiting or 1)
                if not data:
                    raise BufferError("No byte available or EOF reached.")

                # Some USB-UART adapters inject NUL bytes around line endings.
                self.rx_buffer += data.replace(b'\x00', b'')

                # Process complete lines
                while b'\n' in self.rx_buffer:
                    line = None  # For error reporting
                    message = None  # For error reporting
                    line, self.rx_buffer = self.rx_buffer.split(b'\n', 1)
                    line = line.strip()
                    if not line:
                        continue # empty line
                    # A corrupted line is dropped, not fatal. It may have been a
                    # state frame (a sensor event), so it is logged as a warning.
                    try:
                        message = BeatBoxMessage.from_bytes(line)
                        error = None if message.is_valid() else message.get_error()
                    except (ValueError, IndexError, UnicodeDecodeError) as e:
                        error = e
                    if error is not None:
                        logger.warning(f"Dropped invalid line from MAIN: {line!r} ({error})")
                        continue

                    logger.debug(f"Received: {line.decode()}")
                    self._awaiting_reply_since = None  # MAIN is alive
                    # TODO: refactor using switch case
                    if message.command == 'ack':
                        self.handle_ack(message)
                    elif message.command == 'ready':
                        # MAIN repeats its handshake frame until it has seen ours:
                        # one may arrive after we finished. Answering it used to
                        # start a ready / ready:loop exchange that killed this thread.
                        logger.debug(f'Ignoring late handshake frame "{line.decode()}".')
                    elif message.command in ('starting', 'inited'):
                        # Only sent at boot: MAIN restarted under us and reset its
                        # outputs. Not recovered silently, the session must stop.
                        self._report_connection_lost(
                            f"MAIN restarted (got '{message.command}' after the handshake)")
                        break
                    elif message.command == 'error':
                        # e.g. "Seq mismatch(...)": a frame was lost or corrupted on the way to MAIN
                        logger.warning(f"MAIN reported an error: {line.decode()}")
                    else:
                        if message.command == 'state':
                            state_value = message.decode_payload()[0]
                            self.stateValueReceived.emit(state_value)  # tell the ExperimentMgr
                        else:
                            self.messageReceived.emit(message)

            except BufferError as e:
                pass # FIXME: not sure if this exception is really needed
                # logger.debug(f"Serial read_loop: {e}")

            except (serial.SerialException, OSError) as e:
                # Port gone (cable unplugged, board off) or closed under us.
                self._report_connection_lost(f"read failed: {e}")
                break

            except Exception as e:  # Detailed error message for debugging
                html = f"""
                <b>Error reading serial:</b>
                <ul>
                    <li><b>Exception:</b> {e}</li>
                    <li><b>Context:</b>
                        <ul>
                            <li><b>Buffer:</b> {self.rx_buffer.decode() if self.rx_buffer else 'empty buffer'}</li>
                            <li><b>Latest line:</b> {line.decode() if line is not None else 'N/A'}</li>
                            <li><b>Latest message:</b> {message if message is not None else 'N/A'}</li>
                        </ul>
                    </li>
                </ul>
                """

                self.errorOccurred.emit(html)
                break  # or continue, depending on how you want to handle persistent errors
            time.sleep(0.001)  # slight delay to avoid busy looping

    @staticmethod
    def _is_handshake_ack(message: BeatBoxMessage) -> bool:
        return str(message.payload).startswith('ready')

    def handle_ack(self, message: BeatBoxMessage):
        """Match an ack with the frame it answers.

        MAIN answers frames in order, so frames older than the acked one that
        are still waiting were never acked: they are reported as such.
        """
        seq = message.sequence
        if self._is_handshake_ack(message):
            # MAIN acks a ready it received while already running (reconnect);
            # handshake frames are not tracked in _unacked.
            logger.debug(f"Ack for handshake (seq {seq}).")
            return
        if seq not in self._unacked:
            logger.warning(f"Ack for seq {seq} matches no frame waiting for one "
                           f"(waiting: {list(self._unacked)})")
            return
        while self._unacked:
            waiting = self._unacked.popleft()
            if waiting == seq:
                logger.debug(f"Ack for seq {seq}.")
                return
            logger.warning(f"No ack from MAIN for frame seq {waiting}.")
    # def send_set_command(self, checked_pins, rgb_values):
    #     bitmask = sum(2**i for i, checked in enumerate(checked_pins) if checked)
    #
    #     payload = [bitmask >> 8, bitmask & 0xff]
    #
    #     if rgb_values is not None:
    #         payload.extend(rgb_values)
    #     self.send_message('set', payload)

    @QtCore.pyqtSlot(list)  # NEW
    def send_set_payload(self, payload: list[int]):
        """Wire-ready helper for ExperimentManagers."""
        self.send_message('set', payload)

    def close(self):
        """Stop the reader thread and close the serial port."""
        self._stop_flag = True
        self._reply_watchdog.stop()
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=1)
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.close()


class SetPayloadOutputBus(QtCore.QObject):
    """
    Collects masks from the experiment logic.
    This assumes a payload of 2 bytes, where the first byte is the high byte
    This is meant to be used for sending 'set' commands to the BeatBox.

    The messages are sent from the client code using the `sendMessage` signal.

    if `flush=True`:
        send immediately.
    else:
        OR them for ≤merge_ms and send once.
    """
    sendMessage = pyqtSignal(list)        # hi/lo bytes

    def __init__(self, merge_ms=5, parent=None):
        """
        Initialize the SetPayloadOutputBus with a merge delay in milliseconds.

        Parameters
        ----------
        merge_ms : int
            The time in milliseconds to wait before sending the accumulated messages.
            If set to 0, messages are sent immediately without merging (same as flush=True).
        parent : QObject, optional
            The parent QObject for this SetPayloadOutputBus. Defaults to None.
        """
        super().__init__(parent)
        self._pending = None                 # type: list[int] | None
        self._timer   = QtCore.QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._on_timeout)
        self.merge_ms = merge_ms

    #@QtCore.pyqtSlot(list, bool)
    def post(self, payload: list[int], flush: bool = False):
        """
        Post a payload to the SetPayloadOutputBus.
        If `flush` is True, send the payload immediately.
        If `flush` is False, accumulate the payloads for `merge_ms` milliseconds
        using a `or` operation on the masks.
        """
        if flush or self.merge_ms == 0:
            self.sendMessage.emit(payload)
            return

        if self._pending is None:
            self._pending = payload[:]       # copy
            self._timer.start(self.merge_ms)
        else:                                # OR the masks
            self._pending[0] |= payload[0]
            self._pending[1] |= payload[1]

    def _on_timeout(self):
        if self._pending is not None:
            self.sendMessage.emit(self._pending)
            self._pending = None


class HandshakeWorker(QtCore.QObject):
    """
    Runs BeatBoxCommunicator.handshake() in a separate thread so the
    Qt event-loop never blocks.  Emits one signal when finished.
    """
    finished = pyqtSignal(bool)          # True = success

    def __init__(self, communicator: BeatBoxCommunicator):
        super().__init__()
        self._comm = communicator

    @QtCore.pyqtSlot()
    def run(self):
        ok = self._comm.handshake()             # <-- your existing blocking call
        self.finished.emit(ok)
