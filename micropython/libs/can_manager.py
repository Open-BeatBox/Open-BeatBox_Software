"""
CAN manager for MicroPython + MCP2515.

The RX path is two-stage:

  1. Acquisition: empty the MCP2515 RX buffers (only 2 in hardware) as soon as
     possible into a preallocated ring. No allocation, no callbacks.
  2. Processing: decode and dispatch from the ring in budgeted slices,
     re-draining the controller between frames.

Wake-up uses the MCP2515 INT pin (falling edge, hard IRQ -> ThreadSafeFlag)
when PinMap.CAN_INT is defined. Otherwise the task polls every
rx_schedule_period.

The fast path uses the driver's rx_pending / read_rx_raw / decode_raw /
take_overflow. If they are missing it falls back to read_message().

Latency probes and loss counters go through bb_profile.PROF. Losses are
always reported, at every profiling level.
"""

import asyncio
from machine import Pin, SPI

from MCP2515 import MCP2515 as CAN
from canio import BusState, Message

from bb_mpy_module import Led
from bb_pin_map import PinMap
from bb_profile import (
    PROF,
    CAN_RX_READ, CAN_RX_CB, CAN_RX_LAG, CAN_RX_WAKE, CAN_RX_QUEUE, CAN_RX_LOSS,
    CAN_TX_SEND, CAN_TX_WAIT,
)
from bb_ticks import ticks_diff, ticks_us

try:
    import micropython
    micropython.alloc_emergency_exception_buf(100)   # readable IRQ tracebacks
except (ImportError, AttributeError):
    pass


_RAW_LEN = 13          # SIDH SIDL EID8 EID0 DLC D0..D7
_SLOT = 16             # slot stride in the backing buffer
_OVF_CHECK_US = 100_000
_TICK_MASK = 0x3FFFFFFF


class RxRing:
    """Fixed-capacity FIFO of raw MCP2515 RX buffer images.

    Nothing is allocated after __init__ (ticks_us() values are small ints).
    Single producer / single consumer, both in the CAN RX task. NOT safe if
    the producer moves into an IRQ or a micropython.schedule() callback.
    """

    def __init__(self, n=32):
        self.n = n
        self._buf = bytearray(n * _SLOT)
        mv = memoryview(self._buf)
        self.slots = [mv[i * _SLOT:i * _SLOT + _RAW_LEN] for i in range(n)]
        self.objs = [None] * n            # legacy path: already-decoded frame
        self.t_rx = [0] * n               # arrival tick per slot
        self._scratch = memoryview(bytearray(_RAW_LEN))   # sink when full
        self.head = 0
        self.tail = 0
        self.count = 0
        self.dropped = 0

    def write_slot(self):
        """Buffer for the next raw frame (scratch sink if the ring is full)."""
        if self.count == self.n:
            return self._scratch
        return self.slots[self.head]

    def commit(self, t, obj=None):
        """Publish the slot returned by write_slot(). Full ring: drop newest, count."""
        if self.count == self.n:
            self.dropped += 1
            return False
        h = self.head
        self.t_rx[h] = t
        self.objs[h] = obj
        h += 1
        self.head = 0 if h == self.n else h
        self.count += 1
        return True

    def pop(self):
        """Release the oldest slot. Decode it BEFORE calling this."""
        t = self.tail
        self.objs[t] = None
        t += 1
        self.tail = 0 if t == self.n else t
        self.count -= 1


class CanManager:
    def __init__(
        self,
        tx_schedule_period=0.002,
        rx_schedule_period=0.005,
        can_id=None,
        matches=None,
        cs_pin=None,
        spi_baudrate=7_812_500,
        can_baudrate=1_000_000,
        loopback=False,
        silent=False,
        led: Led | None = None,
        debug=False,               # True makes the driver print during RX/filter setup
        rx_ring_len=32,            # frames buffered in software (about 512 B)
        rx_slice_us=2_000,         # processing budget before yielding
        rx_redrain_every=1,        # poll mode: re-drain after N processed frames
        rx_fallback_ms=10,         # IRQ mode: periodic safety wake-up
        int_pin=None,              # defaults to PinMap.CAN_INT if defined
        use_irq=True,
    ):
        """
        CAN manager for MicroPython using an MCP2515.

        - tx_schedule_period: target seconds between TX task iterations
        - rx_schedule_period: poll period in seconds when no INT pin is used
        """
        self.spi = None
        self.can_bus = None
        self.can_id = can_id
        self.matches = matches
        self.cs_pin = cs_pin if cs_pin is not None else PinMap.CAN_CS
        self.spi_baudrate = spi_baudrate
        self.can_baudrate = can_baudrate
        self.led = led
        self.loopback = loopback
        self.silent = silent
        self.debug = debug
        self.init_can_bus()

        # TX queues hold (Message, enqueue_tick) tuples
        self.urgent_tx_queue = []
        self.normal_tx_queue = []
        self.tx_task_period = tx_schedule_period
        self._last_tx_diag_us = 0

        # RX
        self.rx_callbacks = []
        self.rx_task_period = rx_schedule_period
        self.rx_slice_us = rx_slice_us
        self.rx_redrain_every = max(1, rx_redrain_every)
        self.rx_fallback_ms = rx_fallback_ms
        self.ring = RxRing(rx_ring_len)
        self.rx_stats = {"messages": 0, "dropped": 0, "overflows": 0}
        self._rx1_first = False
        self._fast_rx = self._probe_fast_rx()
        self._has_ovf = hasattr(self.can_bus, "take_overflow")
        self.rx_t_last = 0  # arrival tick of the frame being dispatched
        self.hook_tx = None  # bench: callable(t_us, can_id) after send()

        # INT pin wake-up (optional)
        self._irq_state = [0, 0]  # [last edge tick, edge count]
        self._rx_flag = None
        self._rx_tick = None
        self.int_pin = None
        if use_irq:
            if int_pin is None:
                int_pin = getattr(PinMap, "CAN_INT", None)
            self._init_rx_irq(int_pin)

    # ─── LED ─────────────────────────────────────────────────

    def led_on(self):
        if self.led:
            self.led.on()

    def led_off(self):
        if self.led:
            self.led.off()

    # ─── setup ───────────────────────────────────────────────

    def init_can_bus(self):
        """Initialize the SPI bus and the MCP2515 controller."""
        self.spi = SPI(
            1,
            baudrate=self.spi_baudrate,
            polarity=0,
            phase=0,
            sck=Pin(PinMap.CAN_SCK),
            mosi=Pin(PinMap.CAN_MOSI),
            miso=Pin(PinMap.CAN_MISO),
        )
        self.can_bus = CAN(
            1,
            self.cs_pin,
            spi_bus=self.spi,
            baudrate=self.can_baudrate,
            loopback=self.loopback,
            silent=self.silent,
            debug=self.debug,
        )
        if self.matches is not None:
            self.can_bus.configure_filters(self.matches)

    def _probe_fast_rx(self):
        bus = self.can_bus
        for name in ("rx_pending", "read_rx_raw", "decode_raw"):
            if not hasattr(bus, name):
                print("CAN RX: driver lacks %s, using read_message() path" % name)
                return False
        return True

    def _init_rx_irq(self, pin_id):
        flag_cls = getattr(asyncio, "ThreadSafeFlag", None)
        if pin_id is None or flag_cls is None:
            return
        try:
            flag = flag_cls()
            state = self._irq_state

            def _on_int(_pin):              # hard IRQ: no allocation, no SPI
                state[0] = ticks_us()
                state[1] = (state[1] + 1) & _TICK_MASK
                flag.set()

            pin = Pin(pin_id, Pin.IN, Pin.PULL_UP)
            pin.irq(_on_int, trigger=Pin.IRQ_FALLING, hard=True)
        except Exception as e:
            print("CAN INT setup failed, falling back to polling:", e)
            return
        self._rx_flag = flag
        self.int_pin = pin

    def deinit_rx_irq(self):
        if self.int_pin is not None:
            self.int_pin.irq(handler=None)
            self.int_pin = None
            self._rx_flag = None

    def rx_irq_edges(self):
        """MCP2515 INT falling edges counted since boot (0 in poll mode)."""
        return self._irq_state[1]

    def configure_filters(self, matches=None):
        """Configure CAN acceptance filters (remembered across controller restarts)."""
        self.matches = matches
        self.can_bus.configure_filters(matches)

    def reset_filters(self):
        """Accept every frame, standard and extended."""
        self.matches = None
        self.can_bus.deinit_filtering_registers()

    def register_rx_callback(self, callback):
        """Register a callback for received CAN messages.

        Callbacks run in the processing stage and receive one Message. Keep
        them short: while a callback runs the MCP2515 cannot be drained, and
        it overflows after ~2 back-to-back frames (~130-270 us at 1 Mbit/s).
        """
        self.rx_callbacks.append(callback)

    # ─── TX ──────────────────────────────────────────────────

    def _prepare_message(self, can_id, data):
        if can_id is None:
            if self.can_id is not None:
                can_id = self.can_id
            else:
                raise ValueError("CAN ID must be specified")
        return Message(can_id, data)

    def send_urgent(self, data, can_id=None):
        """Queue a high-priority CAN message."""
        self.urgent_tx_queue.append((self._prepare_message(can_id, data), ticks_us()))

    def send_normal(self, data, can_id=None):
        """Queue a normal-priority CAN message."""
        self.normal_tx_queue.append((self._prepare_message(can_id, data), ticks_us()))

    async def can_tx_task(self):
        """Transmit at most one urgent and one normal message per iteration, then yield."""
        print("CAN TX task started")
        while True:
            try:
                if self.urgent_tx_queue:
                    await self._tx_one(self.urgent_tx_queue, "urgent")
                if self.normal_tx_queue:
                    await self._tx_one(self.normal_tx_queue, "normal")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print("CAN TX error:", e)
            await asyncio.sleep(self.tx_task_period)

    async def _tx_one(self, queue, label):
        msg, t_enq = queue.pop(0)
        self.led_on()
        t0 = ticks_us()
        sent = self._try_send(msg)
        PROF.end(CAN_TX_SEND, t0)
        self.led_off()
        if sent:
            PROF.end(CAN_TX_WAIT, t_enq)
            h = self.hook_tx
            if h is not None and callable(h):
                h(ticks_us(), msg.id)
        else:
            # TODO: retry with backoff; for now log and drop to avoid blocking
            print("Failed to send %s message: ID=0x%03X data=%s"
                  % (label, msg.id, list(msg.data)))
            self._tx_diag()
            await asyncio.sleep(0.01)

    def _try_send(self, msg):
        try:
            return bool(self.can_bus.send(msg))
        except RuntimeError:
            return False

    def _tx_diag(self):
        """Rate-limited bus diagnostics after a failed send."""
        now = ticks_us()
        if ticks_diff(now, self._last_tx_diag_us) <= 500_000:
            return
        self._last_tx_diag_us = now
        try:
            state = self.can_bus.state
            print("CAN TX stalled: state=%s TEC=%d REC=%d" % (
                state,
                self.can_bus.transmit_error_count,
                self.can_bus.receive_error_count,
            ))
            if state == BusState.BUS_OFF:
                print("CAN BUS_OFF detected, restarting controller")
                self.can_bus.restart()        # driver re-applies its filters
        except Exception as e:
            print("CAN TX diagnostics error:", e)

    # ─── RX stage 1: acquisition ─────────────────────────────

    def _drain(self):
        """Move every frame currently held by the controller into the ring."""
        t0 = ticks_us()
        n = self._drain_fast() if self._fast_rx else self._drain_legacy()
        if n:
            PROF.end(CAN_RX_READ, t0)
        return n

    def _drain_fast(self):
        ring = self.ring
        bus = self.can_bus
        n = 0
        # Bounded so continuous full-load traffic cannot starve processing.
        for _ in range(ring.n):
            st = bus.rx_pending()
            if not st:
                self._rx1_first = False      # both empty: next frame lands in RXB0
                return n
            t = ticks_us()
            if st == 0x03:
                # Rollover ordering: if the previous pass ended by reading RXB0,
                # RXB1 filled during that read and holds the older frame.
                first, last = (1, 0) if self._rx1_first else (0, 1)
                bus.read_rx_raw(first, ring.write_slot())
                ring.commit(t)
                bus.read_rx_raw(last, ring.write_slot())
                ring.commit(t)
                n += 2
            else:
                last = 0 if st & 0x01 else 1
                bus.read_rx_raw(last, ring.write_slot())
                ring.commit(t)
                n += 1
            self._rx1_first = (last == 0)
        return n

    def _drain_legacy(self):
        ring = self.ring
        bus = self.can_bus
        n = 0
        for _ in range(ring.n):
            msg = bus.read_message()
            if msg is None:
                break
            ring.commit(ticks_us(), msg)
            n += 1
        return n

    def _check_losses(self):
        lost = self.ring.dropped
        self.ring.dropped = 0
        ovf = self.can_bus.take_overflow() if self._has_ovf else 0   # lower bound
        if lost or ovf:
            self.rx_stats["dropped"] += lost
            self.rx_stats["overflows"] += ovf
            PROF.bump(CAN_RX_LOSS, lost + ovf)

    # ─── RX stage 2: processing ──────────────────────────────

    def _dispatch(self, msg):
        t0 = ticks_us()
        for callback in self.rx_callbacks:
            try:
                callback(msg)
            except Exception as e:
                print("CAN RX callback error:", e)
        PROF.end(CAN_RX_CB, t0)

    async def _process_ring(self):
        ring = self.ring
        if not ring.count:
            return
        decode = self.can_bus.decode_raw if self._fast_rx else None
        pin = self.int_pin
        since_drain = 0
        self.led_on()
        t_slice = ticks_us()
        while ring.count:
            i = ring.tail
            obj = ring.objs[i]
            msg = obj if obj is not None else decode(ring.slots[i])
            t_rx = ring.t_rx[i]
            self.rx_t_last = t_rx  # callbacks can read the acquisition tick
            ring.pop()                    # slot free: msg owns its data

            self._dispatch(msg)
            PROF.end(CAN_RX_QUEUE, t_rx)  # arrival -> processed
            self.rx_stats["messages"] += 1

            # Acquisition preempts processing between frames.
            if pin is not None:
                if pin.value() == 0:      # INT asserted: a frame is waiting
                    self._drain()
            else:
                since_drain += 1
                if since_drain >= self.rx_redrain_every:
                    since_drain = 0
                    self._drain()

            if ticks_diff(ticks_us(), t_slice) > self.rx_slice_us:
                self.led_off()
                await asyncio.sleep(0)    # let TX / serial run
                self._drain()
                self.led_on()
                t_slice = ticks_us()
        self.led_off()

    # ─── RX task ─────────────────────────────────────────────

    async def _rx_tick_task(self):
        """IRQ-mode safety net: periodic wake for missed edges and loss checks."""
        flag = self._rx_flag
        period_s = self.rx_fallback_ms / 1000
        while flag is self._rx_flag:
            await asyncio.sleep(period_s)
            flag.set()

    async def can_rx_task(self):
        irq = self._rx_flag is not None
        print("CAN RX task started (%s wake, %s path, ring=%d)" % (
            "irq" if irq else "poll",
            "fast" if self._fast_rx else "legacy",
            self.ring.n,
        ))
        if irq:
            self._rx_tick = asyncio.create_task(self._rx_tick_task())

        period_us = int(self.rx_task_period * 1_000_000)
        irq_state = self._irq_state
        seen_edges = irq_state[1]
        t_ovf = ticks_us()

        while True:
            try:
                if irq and self._rx_flag is not None:
                    await self._rx_flag.wait()
                    edges = irq_state[1]
                    if edges != seen_edges:
                        seen_edges = edges
                        # INT edge -> task running. Upper bound: includes time
                        # spent processing if the edge arrived mid-batch.
                        PROF.end(CAN_RX_WAKE, irq_state[0])
                else:
                    t_sleep = ticks_us()
                    await asyncio.sleep(self.rx_task_period)
                    PROF.end(CAN_RX_LAG, t_sleep, period_us)   # lateness only

                self._drain()
                await self._process_ring()
                now = ticks_us()
                if ticks_diff(now, t_ovf) > _OVF_CHECK_US:
                    t_ovf = now
                    self._check_losses()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print("CAN RX error:", e)
                await asyncio.sleep(0.01)    # don't spin if the error repeats