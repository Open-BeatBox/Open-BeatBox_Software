"""Generic line-oriented serial transport. No protocol knowledge.

Latency probes (bb_profile.PROF):
  ser_tx_write : UART write() of one message
  ser_tx_wait  : send_message() enqueue -> written
  ser_rx_cb    : dispatch of one received line to the callbacks
  ser_lag      : how late the handler task woke beyond its period

Optional hooks (bench mode, None = off, one None check per site):
  line_filter(line) -> bool   consume a line before the callbacks
  hook_rx(t_read, n)          line received (t = UART read that contained it)
  hook_txq(t, n)              line queued
  hook_tx(t, n)               line written
"""

import asyncio

from bb_profile import PROF, SER_LAG, SER_RX_CB, SER_TX_WAIT, SER_TX_WRITE
from bb_ticks import ticks_diff, ticks_us

# Poll period of the handler task: bounds the latency of a line from the app
# (worst case one period) and of queued replies.
_PERIOD_S = 0.005
_PERIOD_US = 5_000
_IDLE_US = 1_000_000
_RX_MAX = 1024          # drop a partial line that never gets a newline


class SerialManager:
    def __init__(self, serial=None):
        self.tx_queue = []              # (bytes, enqueue_tick) tuples
        self.command_callbacks = []
        self.last_activity = ticks_us()
        self.serial = serial
        self.rx_buffer = ""
        self.running = False            # True once serial_handler_task is live
        self.status = "OK"              # OK / STARTED / ERROR, informational only
        self.line_filter = None
        self.hook_rx = None
        self.hook_txq = None
        self.hook_tx = None

    def register_rx_callback(self, callback):
        self.command_callbacks.append(callback)

    def send_message(self, message):
        """Queue message for transmission (newline is added in the writer)."""
        if not isinstance(message, bytes):
            message = str(message).encode()
        t = ticks_us()
        self.tx_queue.append((message, t))
        h = self.hook_txq
        if h is not None:
            h(t, len(message))

    def _write_to_data_port(self, message):
        try:
            if self.serial is not None:
                if isinstance(message, str):
                    message = message.encode()
                if not message.endswith(b"\n"):
                    if not message.endswith(b"\r"):
                        message += b"\r"
                    message += b"\n"
                self.serial.write(message)
                return True
        except Exception as exc:
            print("Data port write error: %s" % exc)
        return False

    def _read_from_data_port(self):
        try:
            if self.serial and self.serial.any():
                data = self.serial.read()
                if isinstance(data, bytes):
                    return data.decode()
                if data is None:
                    return ""
                return str(data)
        except Exception as exc:
            print("Data port read error: %s" % exc)
        return ""

    def _dispatch_line(self, line, t_read):
        f = self.line_filter
        if f is not None and f(line):
            return
        h = self.hook_rx
        if h is not None:
            h(t_read, len(line))
        prof = PROF
        t0 = ticks_us()
        for callback in self.command_callbacks:
            try:
                callback(line)
            except Exception as exc:
                self.status = "ERROR"
                print("Error in command callback: %s" % exc)
        if prof.end(SER_RX_CB, t0) > prof.thresh[SER_RX_CB]:
            self.status = "ERROR"

    async def serial_handler_task(self):
        print("Serial Handler started")
        self.running = True
        self.status = "STARTED"
        prof = PROF

        while True:
            try:
                # ── TX: drain the queue, yielding between lines ──
                while self.tx_queue:
                    msg, t_enq = self.tx_queue.pop(0)
                    t0 = ticks_us()
                    ok = self._write_to_data_port(msg)
                    if prof.end(SER_TX_WRITE, t0) > prof.thresh[SER_TX_WRITE]:
                        self.status = "ERROR"
                    prof.end(SER_TX_WAIT, t_enq)
                    h = self.hook_tx
                    if h is not None:
                        h(ticks_us(), len(msg))
                    if not ok:
                        print("Error sending message")
                    await asyncio.sleep(0)   # let CAN tasks run, not measured

                # ── RX: split complete lines, dispatch each ──────
                incoming = self._read_from_data_port()
                if incoming:
                    t_read = ticks_us()
                    self.rx_buffer += incoming
                    self.last_activity = t_read
                    while "\n" in self.rx_buffer:
                        line, self.rx_buffer = self.rx_buffer.split("\n", 1)
                        line = line.strip()
                        if line:
                            self._dispatch_line(line, t_read)
                    if len(self.rx_buffer) > _RX_MAX:
                        print("Serial RX: dropped %d bytes without newline"
                              % len(self.rx_buffer))
                        self.rx_buffer = ""
                        self.status = "ERROR"

                if ticks_diff(ticks_us(), self.last_activity) > _IDLE_US:
                    self.status = "STARTED"

                # ── period wait + lateness probe ─────────────────
                t_sleep = ticks_us()
                await asyncio.sleep(_PERIOD_S)
                prof.end(SER_LAG, t_sleep, _PERIOD_US)   # lateness only

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print("Serial handler error: %s" % exc)
                await asyncio.sleep(_PERIOD_S)   # don't spin if the error repeats
