import asyncio
import gc

from canio import Message
from machine import Pin, UART

import bb_events
import bb_intents as intents
from bb_frontends import CliFrontend, V2Frontend
from bb_profile import PROF
from bb_ticks import ticks_diff, ticks_us
from beatbox_module import ModuleManager
from serial_manager import SerialManager

try:
    import bb_bench
except ImportError:
    bb_bench = None

BAUD_RATE = 921600
# True: debug logs and a human-readable copy of every CAN event on the USB REPL
# (formatting + USB print on each frame, so it costs latency; off in production).
DEBUG = False
# Deploy-time mode selection. CLI_MODE=True gives the validation CLI
# (tools/bb_cli.py) the UART; False runs the legacy BB Mega V2 emulation.
CLI_MODE = False

# Idle garbage collection: a collection costs ~19 ms on MAIN (V0.0.beta bench
# report, 07_tests_and_measurements). Running it when the links have been quiet for a while makes it less
# likely that MicroPython collects on its own in the middle of an event.
GC_CHECK_S = 0.1
GC_QUIET_US = 50_000           # no serial RX / CAN RX for this long
GC_MIN_INTERVAL_US = 1_000_000  # at most one idle collection per second


class MainModule(ModuleManager):
    def __init__(self, module_name="MAIN"):
        super().__init__(module_name=module_name)      # builds can_manager, tasks, bench agent
        self.can_manager.reset_filters()
        self.can_manager.register_rx_callback(self.can_msg_handler)

        # Bench timeline hooks: set by BenchFrontend only while a trace is armed.
        self.bench_hook_intent = None
        self.bench_hook_rx = None
        self.bench_hook_evt = None

        uart = UART(0, baudrate=BAUD_RATE, tx=Pin(0), rx=Pin(1))
        self.serial_manager = SerialManager(serial=uart)

        self.frontends = []
        if CLI_MODE:
            self.frontends.append(CliFrontend(self.serial_manager, self.send_intent))
        else:
            self.frontends.append(V2Frontend(self.serial_manager, self.send_intent))
            if DEBUG:
                # human-readable mirror on the USB REPL, no UART traffic
                self.frontends.append(CliFrontend(self.serial_manager, self.send_intent,
                                                  send_line=print, rx=False))
        if self.bench is not None:
            self.frontends.append(bb_bench.BenchFrontend(self, self.serial_manager))

        for frontend in self.frontends:
            for coro in frontend.tasks():
                self.tasks.append(asyncio.create_task(coro))
        self.tasks.append(
            asyncio.create_task(self.serial_manager.serial_handler_task()))
        self.tasks.append(asyncio.create_task(PROF.report_task()))
        self.tasks.append(asyncio.create_task(self._idle_gc_task()))
        PROF.on_alert = self._on_latency_alert

        self.scan_modules()

    # ─── outbound ────────────────────────────────────────────

    def send_intent(self, intent):
        if DEBUG:
            self.log("CAN_TX: ID=0x%03X data=%s" % (intent.can_id, list(intent.payload)))
        h = self.bench_hook_intent
        if h is not None:
            h(ticks_us(), intent.can_id)
        self.can_manager.send_normal(can_id=intent.can_id, data=intent.payload)

    def scan_modules(self):
        """Scan CAN bus for modules."""
        self.log("Scanning for modules...")
        self.send_intent(intents.scan())

    # ─── inbound ─────────────────────────────────────────────

    def can_msg_handler(self, msg):
        if not isinstance(msg, Message):
            self.log("CAN_RX: dropped non-Message %r" % (msg,))
            return
        self._handle_can_message(msg)

    def _handle_can_message(self, msg):
        h = self.bench_hook_rx
        if h is not None:
            h(self.can_manager.rx_t_last, msg.id)      # arrival + handler entry
        event = bb_events.decode(msg.id, msg.data)
        if DEBUG:
            self.log("CAN_RX: %r" % (event,))
        for frontend in self.frontends:
            try:
                frontend.on_event(event)
            except Exception as exc:
                print("Frontend error on %r: %s" % (event, exc))
        h = self.bench_hook_evt
        if h is not None:
            h(ticks_us(), msg.id)

    async def _idle_gc_task(self):
        """Collect garbage when neither the UART nor the CAN bus is busy."""
        last_gc = ticks_us()
        while True:
            await asyncio.sleep(GC_CHECK_S)
            now = ticks_us()
            if ticks_diff(now, last_gc) < GC_MIN_INTERVAL_US:
                continue
            if self.serial_manager.tx_queue:
                continue
            if ticks_diff(now, self.serial_manager.last_activity) < GC_QUIET_US:
                continue
            if ticks_diff(now, self.can_manager.rx_t_last) < GC_QUIET_US:
                continue
            gc.collect()
            last_gc = ticks_us()

    def _on_latency_alert(self, probe, count, worst_us, thresh_us):
        for frontend in self.frontends:
            hook = getattr(frontend, "on_latency_alert", None)
            if hook is not None:
                hook(probe, count, worst_us, thresh_us)

    def log(self, message):
        """Debug logs stay on the USB REPL; the UART carries protocol only."""
        if DEBUG:
            print(message)


def main(role="MAIN", instance=0):
    beatbox = MainModule(module_name=role)
    print("Main Module started")
    asyncio.run(beatbox.start_managers())


# Boot goes through the generic main.py dispatcher; importing this module
# (tests, REPL) must not touch the hardware.
if __name__ == "__main__":
    main()