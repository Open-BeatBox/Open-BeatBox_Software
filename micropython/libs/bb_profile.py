"""Low-overhead latency probes for the CAN and serial layers.

Levels (chosen at boot from profile.json, default 0):
  0 watchdog : threshold check only. Always on.
  1 stats    : + count / avg / max / log2 histogram per probe, dumped periodically.
  2 trace    : + ring buffer of the last samples, dumped when an alert fires.

Hot paths only touch preallocated arrays. Formatting and printing happen in
report_task(), so a slow USB REPL cannot stretch the latency it reports.

    t0 = ticks_us(); ...; PROF.end(CAN_RX_CB, t0)       # duration
    PROF.end(CAN_RX_LAG, t_sleep, period_us)              # lateness only
    PROF.bump(CAN_RX_LOSS, n)                             # event counter
"""

import asyncio
import json
from array import array

from bb_ticks import ticks_diff, ticks_us

try:
    from micropython import const
except ImportError:  # CPython tests
    def const(value):
        return value

PROFILE_PATH = "profile.json"

# Probe ids (array indices). Keep these, NAMES and DEFAULT_THRESHOLDS_US in sync.
CAN_RX_READ = const(0)
CAN_RX_CB = const(1)
CAN_RX_LAG = const(2)
CAN_TX_SEND = const(3)
CAN_TX_WAIT = const(4)
SER_RX_CB = const(5)
SER_TX_WRITE = const(6)
SER_TX_WAIT = const(7)
SER_LAG = const(8)
CAN_RX_WAKE = const(9)
CAN_RX_QUEUE = const(10)
CAN_RX_LOSS = const(11)
N_PROBES = const(12)

NAMES = (
    "can_rx_read", "can_rx_cb", "can_rx_lag", "can_tx_send", "can_tx_wait",
    "ser_rx_cb", "ser_tx_write", "ser_tx_wait", "ser_lag",
    "can_rx_wake", "can_rx_queue", "can_rx_loss",
)

DEFAULT_THRESHOLDS_US = (
    2_000,   # can_rx_read
    5_000,   # can_rx_cb
    10_000,  # can_rx_lag
    2_000,   # can_tx_send
    20_000,  # can_tx_wait
    5_000,   # ser_rx_cb
    5_000,   # ser_tx_write
    50_000,  # ser_tx_wait
    20_000,  # ser_lag
    2_000,   # can_rx_wake
    10_000,  # can_rx_queue
    0,       # can_rx_loss (event counter: any loss alerts)
)

# Fail at import with a clear message, never with an IndexError in a hot path.
if (len(NAMES) != N_PROBES or len(DEFAULT_THRESHOLDS_US) != N_PROBES
        or CAN_RX_LOSS != N_PROBES - 1):
    raise ImportError("bb_profile: probe tables out of sync (N_PROBES=%d names=%d thresh=%d)"
                      % (N_PROBES, len(NAMES), len(DEFAULT_THRESHOLDS_US)))

LEVEL_NAMES = ("watchdog", "stats", "trace")
_NBUCKETS = const(8)   # <128us <256 <512 <1ms <2ms <4ms <8ms >=8ms
_TRACE_LEN = const(64)
_EMPTY = const(0xFF)
_TICK_MASK = const(0x3FFFFFFF)


def _zeros(n):
    return array("i", [0] * n)


class Profiler:
    def __init__(self):
        self.thresh = array("i", DEFAULT_THRESHOLDS_US)
        # level 0: per-window alert state + sticky totals
        self.over = _zeros(N_PROBES)
        self.worst = _zeros(N_PROBES)
        self.over_total = _zeros(N_PROBES)
        self.pending = False
        # level 1
        self.count = _zeros(N_PROBES)
        self.total = _zeros(N_PROBES)
        self.peak = _zeros(N_PROBES)
        self.hist = _zeros(N_PROBES * _NBUCKETS)
        # level 2 (allocated only if enabled)
        self.tr_probe = None
        self.tr_dt = None
        self.tr_t = None
        self.tr_idx = 0

        self.alert_ms = 1000
        self.stats_ms = 10000
        self.on_alert = None    # callable(name, count, worst_us, thresh_us)
        self.level = 0
        self.end = self._end_watch

    # ─── hot path ────────────────────────────────────────────

    def _end_watch(self, probe, t0, offset=0):
        dt = ticks_diff(ticks_us(), t0) - offset
        if dt > self.thresh[probe]:
            self._hit(probe, dt)
        return dt

    def _end_stats(self, probe, t0, offset=0):
        dt = ticks_diff(ticks_us(), t0) - offset
        if dt < 0:
            dt = 0
        self.count[probe] += 1
        self.total[probe] += dt
        if dt > self.peak[probe]:
            self.peak[probe] = dt
        b = 0
        v = dt >> 7
        while v and b < _NBUCKETS - 1:
            v >>= 1
            b += 1
        self.hist[probe * _NBUCKETS + b] += 1
        if dt > self.thresh[probe]:
            self._hit(probe, dt)
        return dt

    def _end_trace(self, probe, t0, offset=0):
        dt = self._end_stats(probe, t0, offset)
        i = self.tr_idx
        self.tr_probe[i] = probe
        self.tr_dt[i] = dt
        self.tr_t[i] = t0 & _TICK_MASK
        self.tr_idx = (i + 1) % _TRACE_LEN
        return dt

    def _hit(self, probe, dt):
        self.over[probe] += 1
        self.over_total[probe] += 1
        if dt > self.worst[probe]:
            self.worst[probe] = dt
        self.pending = True

    def bump(self, probe, n=1):
        """Count events (e.g. lost frames) as alerts, at every level."""
        self.over[probe] += n
        self.over_total[probe] += n
        self.pending = True

    # ─── configuration ───────────────────────────────────────

    def configure(self, level=0, thresholds_us=None, alert_ms=None, stats_ms=None):
        level = max(0, min(2, int(level)))
        if thresholds_us:
            for name, value in thresholds_us.items():
                if name in NAMES:
                    self.thresh[NAMES.index(name)] = int(value)
                else:
                    print("[prof] unknown probe %r ignored" % (name,))
        if alert_ms:
            self.alert_ms = max(100, int(alert_ms))
        if stats_ms:
            self.stats_ms = max(self.alert_ms, int(stats_ms))
        if level >= 2 and self.tr_probe is None:
            self.tr_probe = bytearray([_EMPTY] * _TRACE_LEN)
            self.tr_dt = _zeros(_TRACE_LEN)
            self.tr_t = _zeros(_TRACE_LEN)
        self.reset_stats()
        self.level = level
        self.end = (self._end_watch, self._end_stats, self._end_trace)[level]
        return self

    def reset_stats(self):
        for arr in (self.count, self.total, self.peak, self.hist):
            for i in range(len(arr)):
                arr[i] = 0

    def describe(self):
        return "profiling level=%d (%s) alert=%dms stats=%dms" % (
            self.level, LEVEL_NAMES[self.level], self.alert_ms, self.stats_ms)

    # ─── reporting (low priority, may allocate/print) ────────

    async def report_task(self):
        since_stats = 0
        while True:
            await asyncio.sleep(self.alert_ms / 1000)
            try:
                if self.pending:
                    self.pending = False
                    self._flush_alerts()
                    if self.level >= 2:
                        await self.dump_trace()
                if self.level >= 1:
                    since_stats += self.alert_ms
                    if since_stats >= self.stats_ms:
                        since_stats = 0
                        await self.dump_stats()
            except Exception as exc:  # noqa: BLE001 - reporting must never kill the app
                print("[prof] report error:", exc)

    def _flush_alerts(self):
        for p in range(N_PROBES):
            n = self.over[p]
            if not n:
                continue
            worst = self.worst[p]
            self.over[p] = 0
            self.worst[p] = 0
            if self.thresh[p] == 0 and worst == 0:
                print("[lat] %s: %d events" % (NAMES[p], n))
            else:
                print("[lat] %s: %d over %dus, worst %dus"
                      % (NAMES[p], n, self.thresh[p], worst))
            if self.on_alert is not None:
                try:
                    self.on_alert(NAMES[p], n, worst, self.thresh[p])
                except Exception as exc:
                    print("[prof] on_alert error:", exc)

    async def dump_stats(self):
        # snapshot first, then reset, then print slowly
        count = array("i", self.count)
        total = array("i", self.total)
        peak = array("i", self.peak)
        hist = array("i", self.hist)
        self.reset_stats()
        print("[prof] probe            n    avg    max  overT | <128 <256 <512 <1m <2m <4m <8m >=8m")
        for p in range(N_PROBES):
            n = count[p]
            if not n:
                continue
            h = hist[p * _NBUCKETS:(p + 1) * _NBUCKETS]
            print("[prof] %-12s %6d %6d %6d %6d | %s" % (
                NAMES[p], n, total[p] // n, peak[p], self.over_total[p],
                " ".join(str(x) for x in h)))
            await asyncio.sleep(0)

    async def dump_trace(self):
        if self.tr_probe is None:
            return
        probes = bytes(self.tr_probe)
        dts = array("i", self.tr_dt)
        ts = array("i", self.tr_t)
        i = self.tr_idx
        print("[prof] trace, oldest first: t0_us probe dt_us")
        for _ in range(_TRACE_LEN):
            p = probes[i]
            if p != _EMPTY:
                print("[prof] %10d %-12s %6d" % (ts[i], NAMES[p], dts[i]))
                await asyncio.sleep(0)
            i = (i + 1) % _TRACE_LEN


PROF = Profiler()


def load_config(path=PROFILE_PATH):
    """Configure PROF from profile.json. Never raises: boot must not depend on it."""
    cfg = {}
    try:
        with open(path) as handle:
            cfg = json.loads(handle.read())
    except OSError:
        pass                                    # no file -> level 0
    except ValueError as exc:
        print("[prof] %s ignored: %s" % (path, exc))
    if not isinstance(cfg, dict):
        cfg = {}
    try:
        PROF.configure(
            level=cfg.get("level", 0),
            thresholds_us=cfg.get("thresholds_us"),
            alert_ms=cfg.get("alert_ms"),
            stats_ms=cfg.get("stats_ms"),
        )
    except Exception as exc:  # noqa: BLE001
        print("[prof] bad config, using defaults:", exc)
        PROF.configure()
    return PROF