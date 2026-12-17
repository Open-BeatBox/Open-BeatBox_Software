"""BeatBox bench mode, on-board side. See doc/bench_design.md.

Enabled by ``bench.json`` on the board filesystem. Without that file nothing
here runs and production behaviour is untouched. With it:

  * BenchAgent (every board) answers BENCH CTRL frames, runs on-board
    micro-benchmarks and prints results on the USB REPL as '#B ...' lines;
  * BenchFrontend (MAIN only) takes '!B ...' control lines from the PC,
    orchestrates the boards over CAN and records the MAIN timeline.

Rule: nothing on a measured path prints or allocates. Hooks write ticks into
preallocated arrays; results are printed after the run.
"""

import asyncio
import gc
import json
from array import array

from canio import Message

import bb_version
from bb_profile import N_PROBES, NAMES as PROBE_NAMES, PROF
from bb_ticks import ticks_diff, ticks_ms, ticks_us
from can_protocol import (
    BenchCommand,
    MessageType,
    ModuleMap,
    Priority,
    build_identifier,
)

try:
    from machine import freq as _machine_freq   # CPU clock, MicroPython only
except ImportError:                             # CPython host tests
    _machine_freq = None


def _cpu_freq():
    """CPU clock in Hz, or 0 when unavailable (host tests)."""
    if _machine_freq is None:
        return 0
    try:
        return _machine_freq()
    except Exception:  # noqa: BLE001
        return 0

BENCH_VERSION = 1
CONFIG_PATH = "bench.json"

BENCH_ID = ModuleMap.BENCH_ID
BROADCAST_ID = ModuleMap.BROADCAST_ID
MAIN_ID = ModuleMap.get_id("MAIN")
EVENT_NAME = "BENCH"            # must match bb_events.BENCH

# Reply kinds: payload[0] of a BenchCommand.REPLY frame
K_PONG = 1                      # phase 2
K_ACK = 2
K_DATA = 3                      # phase 3

# CTRL operations, payload = [target, op, args...]
OP_HELLO = 1
OP_MICRO = 2
OP_REPORT = 3
OP_RESET = 4
OP_SET = 5

# ACK status, payload = [K_ACK, op, status, extra...]
S_OK = 0
S_BUSY = 1
S_ERR = 2
S_UNKNOWN = 3
STATUS_NAMES = ("OK", "BUSY", "ERR", "UNKNOWN")

# OP_SET keys
KEY_ECHO = 1                    # ModuleManager.echo_rx (per-frame REPL print)
KEY_PROF = 2                    # profiler level 0..2
KEY_IDS = {"ECHO": KEY_ECHO, "PROF": KEY_PROF}

# HELLO flags
F_IRQ = 0x01
F_FAST = 0x02
F_ECHO = 0x04

# MAIN timeline stages
ST_SER_RX = 1                   # UART read that contained the line
ST_INTENT = 2                   # MainModule.send_intent
ST_CAN_TX = 3                   # frame handed to the MCP2515
ST_CAN_RX = 4                   # frame acquired from the MCP2515 (arrival tick)
ST_CAN_DISP = 5                 # MainModule handler entered
ST_EVT = 6                      # decoded and delivered to every frontend
ST_SER_TXQ = 7                  # line queued for the UART
ST_SER_TX = 8                   # line written to the UART
STAGE_NAMES = ("?", "SER_RX", "INTENT", "CAN_TX", "CAN_RX", "CAN_DISP",
               "EVT", "SER_TXQ", "SER_TX")

CTRL_CAN_ID = build_identifier(Priority.STATUS, BENCH_ID,
                               MessageType.REQUEST_MODULE, BenchCommand.CTRL)
_TICK_MASK = 0x3FFFFFFF


# ─── configuration ───────────────────────────────────────────

class Config:
    def __init__(self):
        self.enabled = False
        self.echo_rx = None         # None: keep ModuleManager.ECHO_RX
        self.profile_level = None   # None: keep profile.json
        self.results = "repl"       # MAIN result sink: "repl" | "uart"
        self.trace_len = 256
        self.mark_pin = None        # phase 4
        self.sync_pin = None        # phase 4

    def describe(self):
        if not self.enabled:
            return "bench off"
        return "bench on v%d echo_rx=%s prof=%s results=%s trace=%d" % (
            BENCH_VERSION, self.echo_rx, self.profile_level,
            self.results, self.trace_len)


CONFIG = Config()


def load_config(path=CONFIG_PATH):
    """Read bench.json. File present = bench on (unless enabled=false). Never raises."""
    global CONFIG
    cfg = Config()
    raw = None
    try:
        with open(path) as handle:
            raw = json.loads(handle.read())
    except OSError:
        pass
    except ValueError as exc:
        print("[bench] %s ignored: %s" % (path, exc))
    if isinstance(raw, dict):
        try:
            cfg.enabled = bool(raw.get("enabled", True))
            echo = raw.get("echo_rx")
            cfg.echo_rx = None if echo is None else bool(echo)
            level = raw.get("profile_level")
            if level is not None:
                cfg.profile_level = max(0, min(2, int(level)))
            if raw.get("results") in ("repl", "uart"):
                cfg.results = raw["results"]
            cfg.trace_len = max(16, min(4096, int(raw.get("trace_len", 256))))
            cfg.mark_pin = raw.get("mark_pin")
            cfg.sync_pin = raw.get("sync_pin")
        except Exception as exc:  # noqa: BLE001 - bad config must not block boot
            print("[bench] bad config, bench off:", exc)
            cfg = Config()
    if cfg.enabled and cfg.profile_level is not None:
        PROF.configure(level=cfg.profile_level)
    CONFIG = cfg
    return cfg


def ctrl_payload(target, op, args=()):
    if len(args) > 6:
        raise ValueError("CTRL takes at most 6 argument bytes")
    payload = bytearray(2 + len(args))
    payload[0] = target & 0xFF
    payload[1] = op & 0xFF
    for i, value in enumerate(args):
        payload[2 + i] = value & 0xFF
    return payload


# ─── MAIN timeline (preallocated ring) ───────────────────────

class Timeline:
    """Ring of (stage, tick, aux). rec() never allocates. Oldest entries are
    overwritten when full; `wrapped` reports how many were lost."""

    def __init__(self, n=256):
        self.n = n
        self.st = bytearray(n)
        self.t = array("i", [0] * n)
        self.aux = array("i", [0] * n)
        self.idx = 0
        self.count = 0

    def clear(self):
        self.idx = 0
        self.count = 0

    def rec(self, stage, t, aux):
        i = self.idx
        self.st[i] = stage
        self.t[i] = t & _TICK_MASK
        self.aux[i] = aux
        i += 1
        self.idx = 0 if i == self.n else i
        self.count += 1

    @property
    def size(self):
        return self.count if self.count < self.n else self.n

    @property
    def wrapped(self):
        return self.count - self.n if self.count > self.n else 0


# ─── micro-benchmark helpers ─────────────────────────────────

def _noop():
    return None


class _Hook:
    h = None


def _measure(f, n):
    """Average us and bytes per call. GC is off during the loop so the
    allocation figure is exact and no collection lands inside the timing."""
    gc.collect()
    gc.disable()
    try:
        m0 = gc.mem_free()
        t0 = ticks_us()
        for _ in range(n):
            f()
        dt = ticks_diff(ticks_us(), t0)
        used = m0 - gc.mem_free()
    finally:
        gc.enable()
    return dt / n, used / n


async def _measure_yield(n):
    worst = 0
    t_start = ticks_us()
    for _ in range(n):
        t0 = ticks_us()
        await asyncio.sleep(0)
        d = ticks_diff(ticks_us(), t0)
        if d > worst:
            worst = d
    return ticks_diff(ticks_us(), t_start) / n, worst


async def _measure_sleep_late(n, ms=1):
    total = 0
    worst = 0
    for _ in range(n):
        t0 = ticks_us()
        await asyncio.sleep_ms(ms)
        late = ticks_diff(ticks_us(), t0) - ms * 1000
        total += late
        if late > worst:
            worst = late
    return total / n, worst


# ─── agent: every board ──────────────────────────────────────

class BenchAgent:
    def __init__(self, module):
        self.module = module
        self.cm = module.can_manager
        self.role = module.module_name
        self.out = print            # result sink; MAIN may redirect to UART
        self._busy = False

    # identity

    def flags(self):
        f = 0
        if getattr(self.cm, "int_pin", None) is not None:
            f |= F_IRQ
        if getattr(self.cm, "_fast_rx", False):
            f |= F_FAST
        if getattr(self.module, "echo_rx", True):
            f |= F_ECHO
        return f

    def describe(self):
        f = self.flags()
        return "role=%s ver=%d prof=%d irq=%d fast=%d echo=%d freq=%d int_edges=%d %s" % (
            self.role, BENCH_VERSION, PROF.level,
            1 if f & F_IRQ else 0, 1 if f & F_FAST else 0, 1 if f & F_ECHO else 0,
            _cpu_freq(), self.cm.rx_irq_edges(), bb_version.describe())

    # CAN side (called from ModuleManager.can_msg_echo_on_serial)

    def on_can(self, msg):
        """Return True if the frame is bench traffic (consumed)."""
        cid = msg.id
        if (cid >> 4) & 0x0F != BENCH_ID:
            return False
        if (cid >> 2) & 0x03 != MessageType.REQUEST_MODULE:
            return True
        data = msg.data
        if not data or (data[0] != self.module.id and data[0] != BROADCAST_ID):
            return True
        if cid & 0x03 == BenchCommand.CTRL:
            self._on_ctrl(data)
        # PING (phase 2) and INJECT (phase 3) land here later
        return True

    def _on_ctrl(self, data):
        op = data[1] if len(data) > 1 else 0
        args = data[2:]
        if op == OP_HELLO:
            b = bb_version.build16()   # 8-byte CAN payload: 2 bytes of the build id
            self.ack(OP_HELLO, S_OK, BENCH_VERSION, PROF.level, self.flags(), b >> 8, b & 0xFF)
        elif op == OP_MICRO:
            self._spawn(op, self.run_micro)
        elif op == OP_REPORT:
            self._spawn(op, self.report)
        elif op == OP_RESET:
            self.reset()
            self.ack(op, S_OK)
        elif op == OP_SET:
            if len(args) < 2:
                self.ack(op, S_ERR)
            else:
                self.ack(op, self.apply_set(args[0], args[1]), args[0])
        else:
            self.ack(op, S_UNKNOWN)

    def ack(self, op, status, *extra):
        payload = bytearray(3 + len(extra))
        payload[0] = K_ACK
        payload[1] = op
        payload[2] = status
        for i, value in enumerate(extra):
            payload[3 + i] = value & 0xFF
        self.module._send_frame(Priority.STATUS, MessageType.RESPONSE_MODULE,
                                BenchCommand.REPLY, payload)

    def _spawn(self, op, coro_fn):
        if self._busy:
            self.ack(op, S_BUSY)
            return
        self._busy = True
        asyncio.create_task(self._wrap(op, coro_fn))

    async def _wrap(self, op, coro_fn):
        status = S_OK
        n = 0
        try:
            n = await coro_fn()
        except Exception as exc:  # noqa: BLE001
            status = S_ERR
            self.out("#B ERR role=%s op=%d msg=%s" % (self.role, op, exc))
        finally:
            self._busy = False
        self.ack(op, status, n)

    # local actions

    def reset(self):
        PROF.reset_stats()
        for arr in (PROF.over, PROF.worst, PROF.over_total):
            for i in range(len(arr)):
                arr[i] = 0
        stats = self.cm.rx_stats
        for key in stats:
            stats[key] = 0

    def apply_set(self, key, value):
        if key == KEY_ECHO:
            self.module.echo_rx = bool(value)
            return S_OK
        if key == KEY_PROF:
            if value > 2:
                return S_ERR
            PROF.configure(level=value)
            return S_OK
        return S_UNKNOWN

    async def report(self):
        role = self.role
        out = self.out
        nb = len(PROF.hist) // N_PROBES
        lines = 0
        for p in range(N_PROBES):
            c = PROF.count[p]
            over = PROF.over_total[p]
            if not c and not over:
                continue
            hist = PROF.hist[p * nb:(p + 1) * nb]
            out("#B PROF role=%s probe=%s n=%d avg=%d max=%d over=%d hist=%s" % (
                role, PROBE_NAMES[p], c, PROF.total[p] // c if c else 0,
                PROF.peak[p], over, ",".join(str(x) for x in hist)))
            lines += 1
            await asyncio.sleep_ms(2)
        st = self.cm.rx_stats
        out("#B RX role=%s messages=%d dropped=%d overflows=%d ring=%d" % (
            role, st.get("messages", 0), st.get("dropped", 0),
            st.get("overflows", 0), self.cm.ring.n))
        out("#B MEM role=%s free=%d alloc=%d" % (role, gc.mem_free(), gc.mem_alloc()))
        out("#B REPORT_END role=%s lines=%d level=%d" % (role, lines + 2, PROF.level))
        return lines + 2

    # T1: micro-benchmarks

    def _micro_items(self):
        """(name, callable, n). Built once, outside the timed loops."""
        items = [
            ("noop", _noop, 2000),
            ("ticks_us", ticks_us, 2000),
            ("prof_end", lambda: PROF.end(0, ticks_us()), 1000),
        ]

        off = _Hook()

        def hook_off():                 # cost of an inert hook site
            h = off.h
            if h is not None:
                h(0, 0)
        items.append(("hook_off", hook_off, 2000))

        scratch = Timeline(64)
        on = _Hook()

        def _rec(t, aux):
            scratch.rec(ST_EVT, t, aux)
        on.h = _rec

        def hook_on():                  # cost of an armed hook site
            h = on.h
            if h is not None:
                h(0, 0)
        items.append(("hook_on", hook_on, 2000))

        bus = self.cm.can_bus
        if hasattr(bus, "rx_pending"):
            items.append(("spi_status", bus.rx_pending, 500))
        if hasattr(bus, "_read_register"):
            items.append(("spi_read_reg", lambda: bus._read_register(0x0E), 500))
        if hasattr(bus, "decode_raw"):
            raw = bytearray(13)
            raw[0], raw[1], raw[4], raw[5], raw[6] = 0x24, 0x60, 2, 1, 2   # id 0x123
            mv = memoryview(raw)
            items.append(("decode_raw", lambda: bus.decode_raw(mv), 500))
        items.append(("message_new", lambda: Message(0x123, b"\x01\x02"), 500))

        module = self.module
        data = bytearray(b"\x01\x02")
        cid = 0x123
        # Same expression as ModuleManager.can_msg_echo_on_serial (F1)
        items.append(("echo_format", lambda: f'In {module.status}, received from CAN_ID={cid}, data={list(data)}', 300))
        items.append(("echo_print", lambda: print(f'In {module.status}, received from CAN_ID={cid}, data={list(data)}'), 100))
        items.append(("gc_collect", gc.collect, 5))
        return items

    def _micro_line(self, name, f, n):
        try:
            us, bpc = _measure(f, n)
        except Exception as exc:  # noqa: BLE001
            return "#B MICRO role=%s name=%s n=%d err=%s" % (
                self.role, name, n, type(exc).__name__)
        return "#B MICRO role=%s name=%s n=%d us=%.2f bpc=%.1f" % (
            self.role, name, n, us, bpc)

    async def run_micro(self, extra=None):
        items = self._micro_items()
        if extra:
            items.extend(extra)
        count = 0
        for name, f, n in items:
            self.out(self._micro_line(name, f, n))
            count += 1
            await asyncio.sleep_ms(5)       # let RX/TX catch up between items
        us, worst = await _measure_yield(200)
        self.out("#B MICRO role=%s name=yield n=200 us=%.2f max=%d" % (self.role, us, worst))
        us, worst = await _measure_sleep_late(100)
        self.out("#B MICRO role=%s name=sleep1_late n=100 us=%.2f max=%d" % (self.role, us, worst))
        count += 2
        PROF.reset_stats()                  # prof_end samples polluted the stats
        self.out("#B MICRO_END role=%s count=%d" % (self.role, count))
        return count


# ─── frontend: MAIN only ─────────────────────────────────────

class BenchFrontend:
    """Same interface as the other frontends (on_event, tasks).

    '!B' lines from the PC are consumed through SerialManager.line_filter, so
    V2 / CLI never see them. Replies go on the UART as '#B ...'; bulk results
    go to the result sink (REPL by default).
    """
    ACK_TIMEOUT_MS = 500
    REPORT_TIMEOUT_MS = 10000
    MICRO_TIMEOUT_MS = 90000

    def __init__(self, main, serial_manager):
        self.main = main
        self.serial = serial_manager
        self.agent = main.bench
        self.timeline = Timeline(CONFIG.trace_len)
        self.known = None           # node ids that answered the last HELLO
        self._busy = False
        self._armed = False
        self._wait_op = None
        self._acks = []
        if CONFIG.results == "uart":
            self.agent.out = serial_manager.send_message
        serial_manager.line_filter = self._filter

    def tasks(self):
        return ()

    def on_event(self, event):
        if event.name != EVENT_NAME:
            return
        data = event.fields.get("data", b"")
        if len(data) >= 3 and data[0] == K_ACK and data[1] == self._wait_op:
            self._acks.append((event.module_id, data))

    def reply(self, text):
        self.serial.send_message("#B " + text)

    # control-line routing

    def _filter(self, line):
        if not line.startswith("!B"):
            return False
        if self._busy:
            self.reply("ERR BUSY")
            return True
        self._busy = True
        asyncio.create_task(self._run(line[2:].split()))
        return True

    async def _run(self, tokens):
        cmd = tokens[0].upper() if tokens else "?"
        try:
            handler = getattr(self, "_c_" + cmd.lower(), None)
            if handler is None:
                raise ValueError("unknown command")
            await handler(tokens[1:])
        except Exception as exc:  # noqa: BLE001
            self.reply("ERR %s %s" % (cmd, exc))
        finally:
            self._busy = False

    # helpers

    @staticmethod
    def _target(args, index=0, default="ALL"):
        token = (args[index] if len(args) > index else default).upper()
        if token in ("ALL", "BROADCAST"):
            return BROADCAST_ID
        mid = ModuleMap.get_id(token)
        if mid is None or mid == BENCH_ID:
            raise ValueError("unknown target %s" % token)
        return mid

    @staticmethod
    def _names(mids):
        return ",".join(ModuleMap.get_name(m) or str(m) for m in mids)

    @staticmethod
    def _ack_summary(acks):
        parts = []
        for mid, d in acks:
            status = d[2]
            parts.append("%s:%s" % (ModuleMap.get_name(mid) or mid,
                                    STATUS_NAMES[status] if status < 4 else status))
        return ",".join(parts) or "-"

    async def _ctrl(self, op, args, target, timeout_ms, expect):
        self._acks = []
        self._wait_op = op
        self.main.can_manager.send_normal(data=ctrl_payload(target, op, args),
                                          can_id=CTRL_CAN_ID)
        t0 = ticks_ms()
        while ticks_diff(ticks_ms(), t0) < timeout_ms:
            if expect is not None and len(self._acks) >= expect:
                break
            await asyncio.sleep_ms(5)
        self._wait_op = None
        return self._acks

    async def _discover(self, timeout_ms):
        acks = await self._ctrl(OP_HELLO, (), BROADCAST_ID, timeout_ms, None)
        self.known = [mid for mid, _ in acks]
        return acks

    async def _expect_for(self, target):
        if target != BROADCAST_ID:
            return 1
        if self.known is None:
            await self._discover(self.ACK_TIMEOUT_MS)
        return len(self.known)

    # commands

    async def _c_info(self, args):
        self.reply("OK INFO %s results=%s trace_len=%d" % (
            self.agent.describe(), CONFIG.results, self.timeline.n))

    async def _c_nodes(self, args):
        timeout = int(args[0]) if args else self.ACK_TIMEOUT_MS
        acks = await self._discover(timeout)
        self.reply("NODE mod=MAIN " + self.agent.describe().split(" ", 1)[1])
        for mid, d in acks:
            ver = d[3] if len(d) > 3 else 0
            prof = d[4] if len(d) > 4 else 0
            f = d[5] if len(d) > 5 else 0
            build = "%02x%02x" % (d[6], d[7]) if len(d) > 7 else "unknown"
            self.reply("NODE mod=%s ver=%d prof=%d irq=%d fast=%d echo=%d build=%s" % (
                ModuleMap.get_name(mid) or mid, ver, prof,
                1 if f & F_IRQ else 0, 1 if f & F_FAST else 0, 1 if f & F_ECHO else 0, build))
        self.reply("OK NODES n=%d mods=%s" % (len(self.known), self._names(self.known)))

    async def _c_micro(self, args):
        target = self._target(args)
        acks = []
        if target != MAIN_ID:
            # nodes first, MAIN idle: MAIN drains their ACKs and doesn't disturb them
            acks = await self._ctrl(OP_MICRO, (), target, self.MICRO_TIMEOUT_MS,
                                    await self._expect_for(target))
        n_main = 0
        if target in (BROADCAST_ID, MAIN_ID):
            n_main = await self.agent.run_micro(self._main_items())
        self.reply("OK MICRO main=%d nodes=%s" % (n_main, self._ack_summary(acks)))

    async def _c_report(self, args):
        target = self._target(args)
        acks = []
        if target != MAIN_ID:
            acks = await self._ctrl(OP_REPORT, (), target, self.REPORT_TIMEOUT_MS,
                                    await self._expect_for(target))
        if target in (BROADCAST_ID, MAIN_ID):
            await self.agent.report()
        self.reply("OK REPORT nodes=%s" % self._ack_summary(acks))

    async def _c_reset(self, args):
        target = self._target(args)
        acks = []
        if target != MAIN_ID:
            acks = await self._ctrl(OP_RESET, (), target, self.ACK_TIMEOUT_MS,
                                    await self._expect_for(target))
        if target in (BROADCAST_ID, MAIN_ID):
            self.agent.reset()
        self.reply("OK RESET nodes=%s" % self._ack_summary(acks))

    async def _c_set(self, args):
        if len(args) < 2:
            raise ValueError("usage: SET ECHO|PROF <value> [target]")
        key = KEY_IDS.get(args[0].upper())
        if key is None:
            raise ValueError("unknown key %s" % args[0])
        value = int(args[1])
        target = self._target(args, 2)
        acks = []
        if target != MAIN_ID:
            acks = await self._ctrl(OP_SET, (key, value), target, self.ACK_TIMEOUT_MS,
                                    await self._expect_for(target))
        main_status = "-"
        if target in (BROADCAST_ID, MAIN_ID):
            main_status = STATUS_NAMES[self.agent.apply_set(key, value)]
        self.reply("OK SET %s=%d main=%s nodes=%s" % (
            args[0].upper(), value, main_status, self._ack_summary(acks)))

    async def _c_arm(self, args):
        self._detach()
        self.timeline.clear()
        self.reply("OK ARM n=%d" % self.timeline.n)
        while self.serial.tx_queue:         # keep our own reply out of the trace
            await asyncio.sleep_ms(2)
        self._attach()

    async def _c_disarm(self, args):
        self._detach()
        tl = self.timeline
        self.reply("OK DISARM n=%d wrapped=%d" % (tl.size, tl.wrapped))

    async def _c_trace(self, args):
        self._detach()
        tl = self.timeline
        n = tl.size
        start = (tl.idx - n) % tl.n
        out = self.agent.out
        for k in range(n):
            i = (start + k) % tl.n
            out("#B TRACE i=%d st=%s t=%d aux=%d" % (k, STAGE_NAMES[tl.st[i]], tl.t[i], tl.aux[i]))
            if k & 7 == 7:
                await asyncio.sleep_ms(1)
        out("#B TRACE_END n=%d wrapped=%d" % (n, tl.wrapped))
        self.reply("OK TRACE n=%d" % n)

    # timeline hooks

    def _attach(self):
        tl = self.timeline

        def stage(st):
            def hook(t, aux):
                tl.rec(st, t, aux)
            return hook

        def can_rx(t_arrival, aux):
            tl.rec(ST_CAN_RX, t_arrival, aux)
            tl.rec(ST_CAN_DISP, ticks_us(), aux)

        s, m = self.serial, self.main
        s.hook_rx = stage(ST_SER_RX)
        s.hook_txq = stage(ST_SER_TXQ)
        s.hook_tx = stage(ST_SER_TX)
        m.bench_hook_intent = stage(ST_INTENT)
        m.bench_hook_rx = can_rx
        m.bench_hook_evt = stage(ST_EVT)
        m.can_manager.hook_tx = stage(ST_CAN_TX)
        self._armed = True

    def _detach(self):
        s, m = self.serial, self.main
        s.hook_rx = s.hook_txq = s.hook_tx = None
        m.bench_hook_intent = m.bench_hook_rx = m.bench_hook_evt = None
        m.can_manager.hook_tx = None
        self._armed = False

    # MAIN-only micro-benchmarks (application layer)

    def _main_items(self):
        items = []
        event = None
        try:
            import bb_events
            from can_protocol import IRBarrierCommand
            cid = build_identifier(Priority.EVENT, ModuleMap.get_id("IR_BARRIER"),
                                   MessageType.RESPONSE_MODULE,
                                   IRBarrierCommand.BARRIER_EVENT)
            data = bytearray((0, 1))
            items.append(("events_decode", lambda: bb_events.decode(cid, data), 300))
            event = bb_events.decode(cid, data)
        except Exception as exc:  # noqa: BLE001
            print("[bench] decode items skipped:", exc)
        if event is not None:
            try:
                from bb_frontends import render
                items.append(("render", lambda: render(event), 300))
            except Exception as exc:  # noqa: BLE001
                print("[bench] render skipped:", exc)
            try:
                from bb_v2_map import pin_updates_for_event
                items.append(("v2_map", lambda: pin_updates_for_event(event), 300))
            except Exception as exc:  # noqa: BLE001
                print("[bench] v2_map skipped:", exc)
        try:
            from cli_protocol import parse_command
            items.append(("cli_parse", lambda: parse_command("STATUS FEEDER"), 300))
        except Exception as exc:  # noqa: BLE001
            print("[bench] cli_parse skipped:", exc)
        try:
            import bb_intents
            items.append(("intent_status", lambda: bb_intents.status("FEEDER"), 300))
        except Exception as exc:  # noqa: BLE001
            print("[bench] intent skipped:", exc)
        for fe in self.main.frontends:
            comm = getattr(fe, "comm", None)
            if comm is not None:
                items.append(("v2_build_state",
                              lambda: comm._build_framed("state:05", with_seq_nb=True,
                                                         data_type="x"), 300))
                break
        try:
            from beatbox_protocol.crc import crc8
            payload = b"state:x0005"
            items.append(("crc8_11B", lambda: crc8(payload), 300))
        except Exception as exc:  # noqa: BLE001
            print("[bench] crc8 skipped:", exc)
        return items