#!/usr/bin/env python3
"""BeatBox bench runner, PC side. See doc/bench_design.md.

Talks to MAIN over the experiment UART ('!B ...' control lines, '#B ...'
replies) and passively reads every board's USB REPL, where boards print their
'#B ...' result lines after a run.

Phase 1 commands:
    calib   T0  PC/FTDI floor (jumper TX<->RX on the FTDI, MAIN disconnected)
    info        MAIN bench configuration
    nodes       boards answering bench HELLO (checks BENCH filters and decode)
    micro   T1  on-board micro-benchmarks on every board
    report      profiler and CAN RX statistics from every board
    reset       reset profiler and CAN RX statistics
    set         runtime switch: set ECHO 0 / set PROF 1 [--target X]
    trace       MAIN timeline around one UART line or a manual stimulus

Examples:
    tools/bench_pc.py calib --port /dev/ttyUSB0
    tools/bench_pc.py nodes
    tools/bench_pc.py micro
    tools/bench_pc.py trace --send "STATUS FEEDER"   # CLI_MODE=True
    tools/bench_pc.py trace --wait 5                 # break the IR barrier meanwhile
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

try:
    import serial  # type: ignore
except ImportError:  # pragma: no cover
    sys.exit("pyserial is required: pip install pyserial")

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RIG = ROOT / "tools" / "bench_rig.json"
RESULTS_DIR = ROOT / "bench_results"
B_PREFIX = "#B "
ASYNC_ITEMS = ("yield", "sleep1_late")
# NOSEPOKE is not on this rig
EXPECTED_NODES = ("FEEDER", "IR_BARRIER", "SCREEN_LEFT", "SCREEN_RIGHT", "LIGHTING")


class BenchError(Exception):
    pass


# ─── parsing and statistics ──────────────────────────────────

def _num(value: str):
    for cast in (int, float):
        try:
            return cast(value)
        except ValueError:
            pass
    return value


def parse_bline(text: str) -> dict | None:
    if not text.startswith(B_PREFIX):
        return None
    tokens = text[len(B_PREFIX):].split()
    if not tokens:
        return None
    rec: dict = {"kind": tokens[0], "args": []}
    for tok in tokens[1:]:
        key, sep, value = tok.partition("=")
        if sep:
            rec[key] = _num(value)
        else:
            rec["args"].append(tok)
    return rec


def stats(values: list[float]) -> dict:
    v = sorted(values)
    n = len(v)
    if n == 0:
        return {"n": 0}

    def pct(q):
        return v[max(0, math.ceil(q / 100.0 * n) - 1)]

    return {"n": n, "min": v[0], "p50": pct(50), "p95": pct(95), "p99": pct(99),
            "max": v[-1], "mean": sum(v) / n}


def fmt_stats(s: dict, unit: str = "us") -> str:
    if not s.get("n"):
        return "no samples"
    return ("n=%d min=%.0f p50=%.0f p95=%.0f p99=%.0f max=%.0f mean=%.0f %s"
            % (s["n"], s["min"], s["p50"], s["p95"], s["p99"], s["max"], s["mean"], unit))


# ─── links ───────────────────────────────────────────────────

def open_serial(port: str, baud: int, timeout: float = 0.05):
    ser = serial.Serial(port, baud, timeout=timeout)
    try:
        ser.set_low_latency_mode(True)        # FTDI: latency timer -> 1 ms
    except Exception:  # noqa: BLE001 - not supported on every platform/driver
        pass
    return ser


class Link:
    """Serial port with a reader thread pushing (t_ns, name, line) to a queue."""

    def __init__(self, name: str, port: str, baud: int, sink: queue.Queue):
        self.name = name
        self.port = port
        self.ser = open_serial(port, baud)
        self.sink = sink
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        buf = b""
        while not self._stop.is_set():
            try:
                chunk = self.ser.read(self.ser.in_waiting or 1)
            except (serial.SerialException, OSError) as exc:
                if not self._stop.is_set():
                    self.sink.put((time.perf_counter_ns(), self.name, "!! read error: %s" % exc))
                return
            if not chunk:
                continue
            t = time.perf_counter_ns()
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                text = raw.decode("utf-8", "replace").strip()
                if text:
                    self.sink.put((t, self.name, text))

    def write_line(self, text: str) -> int:
        data = (text + "\r\n").encode()
        t = time.perf_counter_ns()
        self.ser.write(data)
        self.ser.flush()
        return t

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1.0)
        if self.ser.is_open:
            self.ser.close()


class Bench:
    def __init__(self, rig: dict, use_repl: bool = True, verbose: bool = False):
        self.q: queue.Queue = queue.Queue()
        self.verbose = verbose
        self.records: list[dict] = []     # parsed '#B' lines
        self.other: list[tuple] = []      # (t_ns, src, text) for everything else
        self.alerts: list[dict] = []      # '[lat]' lines from any board
        u = rig["uart"]
        self.uart = Link("UART", u["port"], u.get("baud", 921600), self.q)
        self.repls: dict[str, Link] = {}
        if use_repl:
            for role, port in rig.get("repl", {}).items():
                try:
                    self.repls[role] = Link(role, port, 115200, self.q)
                except (serial.SerialException, OSError) as exc:
                    print("warning: REPL %s (%s) not opened: %s" % (role, port, exc))

    @property
    def readable(self) -> set:
        # MAIN's results reach the PC on its REPL or, with results=uart, on the UART
        return {"MAIN", *self.repls}

    def close(self):
        for link in [self.uart, *self.repls.values()]:
            link.close()

    def collect(self, until=None, timeout: float = 1.0) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                t, src, text = self.q.get(timeout=remaining)
            except queue.Empty:
                return False
            if self.verbose:
                print("  [%s] %s" % (src, text))
            rec = parse_bline(text)
            if rec is None:
                self.other.append((t, src, text))
                if text.startswith("[lat]"):
                    self.alerts.append({"src": src, "text": text})
                continue
            # t_pc, not t: TRACE lines carry MAIN's tick in their own t= field
            rec.update(t_pc=t, src=src, raw=text)
            self.records.append(rec)
            if until is not None and until(rec):
                return True

    def command(self, line: str, timeout: float = 5.0) -> tuple[dict, list[dict]]:
        cmd = line.split()[0].upper()
        self.collect(None, 0.05)                   # drop stale lines
        start = len(self.records)
        self.uart.write_line("!B " + line)
        done: dict = {}

        def until(rec):
            if rec["src"] == "UART" and rec["kind"] in ("OK", "ERR") and rec["args"][:1] == [cmd]:
                done["rec"] = rec
                return True
            return False

        self.collect(until, timeout)
        rec = done.get("rec")
        if rec is None:
            raise BenchError("no reply to '!B %s' within %.1fs (bench deployed? MAIN running?)"
                             % (line, timeout))
        if rec["kind"] == "ERR":
            raise BenchError(rec["raw"])
        return rec, self.records[start:]

    def wait_kind(self, kind: str, roles: list[str] | None, timeout: float) -> set:
        """Wait for `kind` records from every role (or any one if roles is None).
        Returns the set of roles still missing."""
        pending = set(roles) if roles else None
        found = False
        for r in self.records:
            if r["kind"] == kind:
                found = True
                if pending is not None:
                    pending.discard(r.get("role"))
        if (pending is None and found) or (pending is not None and not pending):
            return set()

        def until(rec):
            if rec["kind"] != kind:
                return False
            if pending is None:
                return True
            pending.discard(rec.get("role"))
            return not pending

        ok = self.collect(until, timeout)
        if pending is None:
            return set() if ok else {"?"}
        return pending


# ─── reports ─────────────────────────────────────────────────

def git_rev() -> str:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "describe", "--always", "--dirty", "--tags"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


# What each board runs (bb_version on the board, written by deploy_module.py):
# MAIN from INFO at the start of every run, peripherals from NODES when it runs.
BOARD_VERSIONS: dict[str, dict] = {}
VERSION_KEYS = ("build", "git", "deployed", "mpy")


def version_fields(raw: str) -> dict:
    """Version fields of an INFO/NODE line, kept as text (a hex build such as
    '1e400000' must not be read as a number)."""
    tokens = dict(t.split("=", 1) for t in raw.split() if "=" in t)
    return {k: tokens.get(k, "unknown") for k in VERSION_KEYS}


def record_main_version(bench: "Bench") -> None:
    rec, _ = bench.command("INFO")
    BOARD_VERSIONS["MAIN"] = version_fields(rec.get("raw", ""))
    v = BOARD_VERSIONS["MAIN"]
    print("MAIN build %s (git %s, MicroPython %s)" % (v["build"], v["git"], v["mpy"]))


def save_report(test: str, payload: dict, rig: dict | None = None) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    now = datetime.now()
    report = {
        "meta": {
            "test": test, "time": now.isoformat(timespec="seconds"),
            "git": git_rev(), "host": platform.node(),
            "python": platform.python_version(), "pyserial": serial.__version__,
        },
        "boards": BOARD_VERSIONS,
        "rig": rig,
        **payload,
    }
    path = RESULTS_DIR / ("%s_%s.json" % (now.strftime("%Y%m%d-%H%M%S"), test))
    path.write_text(json.dumps(report, indent=2, default=str))
    print("report: %s" % path.relative_to(ROOT))
    return path


def load_rig(path: Path) -> dict:
    if not path.exists():
        raise BenchError("rig file %s not found (copy tools/bench_rig.json and edit ports)" % path)
    return json.loads(path.read_text())


def ftdi_latency_timer(port: str) -> int | None:
    dev = os.path.basename(os.path.realpath(port))
    p = Path("/sys/bus/usb-serial/devices/%s/latency_timer" % dev)
    try:
        return int(p.read_text().strip())
    except (OSError, ValueError):
        return None


# ─── commands ────────────────────────────────────────────────

def cmd_calib(args, rig):
    port = args.port or (rig or {}).get("uart", {}).get("port")
    baud = args.baud or (rig or {}).get("uart", {}).get("baud", 921600)
    if not port:
        raise BenchError("no port: use --port or a rig file")
    print("T0 calibration on %s @ %d. FTDI TX must be jumpered to RX, MAIN disconnected." % (port, baud))
    lt_before = ftdi_latency_timer(port)
    ser = open_serial(port, baud, timeout=0.5)
    lt_after = ftdi_latency_timer(port)
    print("latency_timer: before=%s after open=%s ms" % (lt_before, lt_after))

    body = b"_T0_" + b"x" * 24 + b"\r\n"
    rtts, lost = [], 0
    ser.reset_input_buffer()
    for i in range(args.count):
        msg = b"%04d" % i + body
        t0 = time.perf_counter_ns()
        ser.write(msg)
        buf = b""
        while len(buf) < len(msg):
            chunk = ser.read(len(msg) - len(buf))
            if not chunk:
                break
            buf += chunk
        t1 = time.perf_counter_ns()
        if buf != msg:
            lost += 1
            ser.reset_input_buffer()
            continue
        rtts.append((t1 - t0) / 1e3)
        time.sleep(0.002)
    ser.close()

    wire_us = len(body + b"0000") * 10 / baud * 1e6
    s = stats(rtts)
    print("loopback RTT: %s" % fmt_stats(s))
    print("wire time of %d bytes: %.0f us; lost=%d" % (len(body) + 4, wire_us, lost))
    if lt_after is not None and lt_after > 1:
        print("WARNING: latency_timer=%d ms. Fix: echo 1 | sudo tee "
              "/sys/bus/usb-serial/devices/%s/latency_timer (or a udev rule)"
              % (lt_after, os.path.basename(os.path.realpath(port))))
    if lost:
        print("WARNING: lost frames, check the jumper")
    save_report("calib", {"port": port, "baud": baud, "latency_timer": lt_after,
                          "wire_us": wire_us, "lost": lost, "rtt_us": s,
                          "samples_us": rtts}, rig)


def _nodes(bench: Bench) -> tuple[list[dict], list[str]]:
    rec, recs = bench.command("NODES", timeout=3.0)
    nodes = [r for r in recs if r["kind"] == "NODE"]
    for n in nodes:
        if n.get("mod") != "MAIN":   # peripherals report 16 bits of their build id
            BOARD_VERSIONS[str(n.get("mod"))] = {"build16": version_fields(n.get("raw", ""))["build"]}
    mods = rec.get("mods")
    mods = [m for m in str(mods).split(",") if m] if mods not in (None, "", 0) else []
    return nodes, mods


def plan_collection(target: str, mods: list[str], readable: set) -> tuple[str, list[str], list[str]]:
    """Return (target to send, roles to wait for, roles whose results can't reach the PC).

    Boards print micro/report results on their USB REPL only. With no peripheral
    REPL open, ALL shrinks to MAIN so peripherals don't run for nothing.
    """
    if target != "ALL":
        return target, ([target] if target in readable else []), \
            ([] if target in readable else [target])
    unreadable = [m for m in mods if m not in readable]
    if len(unreadable) == len(mods):
        return "MAIN", ["MAIN"], unreadable
    return "ALL", ["MAIN"] + [m for m in mods if m in readable], unreadable


def _announce(target: str, wait_for: list[str], unreadable: list[str]) -> None:
    print("target %s, collecting: %s" % (target, ", ".join(wait_for) or "none"))
    if unreadable:
        print("not collected (no REPL open; results print on the board's USB only): %s"
              % ", ".join(unreadable))


def cmd_info(bench, args, rig):
    rec, _ = bench.command("INFO")
    print(rec["raw"])


def cmd_nodes(bench, args, rig):
    nodes, mods = _nodes(bench)
    print("%-13s %4s %5s %4s %5s %5s %9s" % ("module", "ver", "prof", "irq", "fast", "echo", "build"))
    for n in nodes:
        print("%-13s %4s %5s %4s %5s %5s %9s" % (n.get("mod"), n.get("ver"), n.get("prof"),
                                                 n.get("irq"), n.get("fast"), n.get("echo"),
                                                 version_fields(n.get("raw", ""))["build"]))
    print("%d node(s) answered HELLO: %s" % (len(mods), ", ".join(mods) or "none"))
    expected = [r.strip().upper() for r in args.expect.split(",") if r.strip()]
    missing = [r for r in expected if r not in mods]
    if missing:
        print("missing: %s (not deployed with --bench, filter, or lost in the fan-in burst; "
              "run 'report' and check can_rx_loss)" % ", ".join(missing))


def print_micro(by_role: dict):
    for role, rows in by_role.items():
        noop = next((float(r["us"]) for r in rows if r.get("name") == "noop" and "us" in r), 0.0)
        print("\n%s   (net = us - noop %.2f)" % (role, noop))
        print("  %-16s %6s %10s %10s %8s %8s" % ("name", "n", "us", "net", "B/call", "max"))
        for r in rows:
            if "err" in r:
                print("  %-16s %6s   error: %s" % (r.get("name"), r.get("n"), r["err"]))
                continue
            us = float(r["us"])
            net = us if r["name"] in ASYNC_ITEMS else us - noop
            r["net"] = round(net, 2)
            print("  %-16s %6s %10.2f %10.2f %8s %8s" % (
                r["name"], r.get("n"), us, net,
                "%.1f" % r["bpc"] if "bpc" in r else "-", r.get("max", "-")))


def cmd_micro(bench, args, rig):
    nodes, mods = _nodes(bench)
    target, expected, unreadable = plan_collection(args.target.upper(), mods, bench.readable)
    print("T1 micro-benchmarks")
    _announce(target, expected, unreadable)
    rec, _ = bench.command("MICRO %s" % target, timeout=args.timeout)
    missing = bench.wait_kind("MICRO_END", expected, timeout=5.0) if expected else set()
    by_role: dict = {}
    for r in bench.records:
        if r["kind"] == "MICRO":
            by_role.setdefault(r.get("role"), []).append(
                {k: v for k, v in r.items() if k not in ("t_pc", "src", "raw", "kind", "args")})
    print_micro(by_role)
    if missing:
        print("\nno results from: %s (REPL not open? use results=uart for MAIN)"
              % ", ".join(sorted(missing)))
    save_report("micro", {"nodes": nodes, "reply": rec["raw"], "micro": by_role,
                          "alerts": bench.alerts}, rig)


def cmd_report(bench, args, rig):
    target = args.target.upper()
    _, mods = _nodes(bench) if target == "ALL" else (None, [])
    target, expected, unreadable = plan_collection(target, mods, bench.readable)
    _announce(target, expected, unreadable)
    rec, _ = bench.command("REPORT %s" % target, timeout=15.0)
    if expected:
        bench.wait_kind("REPORT_END", expected, timeout=5.0)
    rows = [r for r in bench.records if r["kind"] in ("PROF", "RX", "MEM")]
    for r in rows:
        print(r["raw"][len(B_PREFIX):])
    save_report("report", {"reply": rec["raw"],
                           "rows": [{k: v for k, v in r.items() if k not in ("t_pc", "src")}
                                    for r in rows],
                           "alerts": bench.alerts}, rig)


def cmd_reset(bench, args, rig):
    rec, _ = bench.command("RESET %s" % args.target.upper())
    print(rec["raw"])


def cmd_set(bench, args, rig):
    rec, _ = bench.command("SET %s %d %s" % (args.key.upper(), args.value, args.target.upper()))
    print(rec["raw"])


def cmd_trace(bench, args, rig):
    bench.command("ARM")
    t_send = None
    if args.send:
        t_send = bench.uart.write_line(args.send)
        print("sent %r, collecting %.1fs" % (args.send, args.wait))
    else:
        print("armed: apply the stimulus now (%.1fs)" % args.wait)
    bench.collect(None, args.wait)
    bench.command("DISARM")
    rec, _ = bench.command("TRACE", timeout=30.0)
    bench.wait_kind("TRACE_END", None, timeout=5.0)
    rows = [r for r in bench.records if r["kind"] == "TRACE"]
    if not rows:
        print("empty trace")
        return
    t_first = None
    print("%4s %-9s %10s %9s  %s" % ("i", "stage", "t_ms", "dt_us", "aux"))
    prev = None
    for r in rows:
        t = r["t"]                         # MAIN tick, masked to 30 bits
        if t_first is None:
            t_first = t
        dt = "" if prev is None else "%d" % ((t - prev) & 0x3FFFFFFF)
        aux = r.get("aux", 0)
        aux_s = "0x%03X" % aux if r.get("st") in ("INTENT", "CAN_TX", "CAN_RX", "CAN_DISP", "EVT") else str(aux)
        print("%4s %-9s %10.3f %9s  %s" % (r.get("i"), r.get("st"),
                                         ((t - t_first) & 0x3FFFFFFF) / 1000.0, dt, aux_s))
        prev = t
    if t_send is not None:
        replies = [(t, text) for t, src, text in bench.other if src == "UART" and t > t_send]
        if replies:
            print("PC: first UART line %.2f ms after send: %r"
                  % ((replies[0][0] - t_send) / 1e6, replies[0][1]))
    save_report("trace", {"send": args.send, "reply": rec["raw"],
                          "trace": [{k: r.get(k) for k in ("i", "st", "t", "aux", "t_pc", "raw")}
                                    for r in rows],
                          "uart_lines": [(t, text) for t, src, text in bench.other if src == "UART"],
                          "alerts": bench.alerts}, rig)

def build_parser():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rig", type=Path, default=DEFAULT_RIG)
    p.add_argument("--no-repl", action="store_true",
                   help="do not open board REPLs (MAIN results need results=uart)")
    p.add_argument("-v", "--verbose", action="store_true", help="echo every received line")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calib", help="T0 FTDI loopback calibration")
    c.add_argument("--port")
    c.add_argument("--baud", type=int)
    c.add_argument("--count", type=int, default=300)

    sub.add_parser("info")
    n = sub.add_parser("nodes")
    n.add_argument("--expect", default=",".join(EXPECTED_NODES),
                   help="comma-separated roles that must answer (default: EXPECTED_NODES, "
                        "i.e. every peripheral but NOSEPOKE; '' to skip the check)")

    m = sub.add_parser("micro", help="T1 on-board micro-benchmarks")
    m.add_argument("--target", default="ALL")
    m.add_argument("--timeout", type=float, default=120.0)

    for name in ("report", "reset"):
        s = sub.add_parser(name)
        s.add_argument("--target", default="ALL")

    s = sub.add_parser("set")
    s.add_argument("key", choices=["ECHO", "PROF", "echo", "prof"])
    s.add_argument("value", type=int)
    s.add_argument("--target", default="ALL")

    t = sub.add_parser("trace", help="MAIN timeline around a stimulus")
    t.add_argument("--send", help="raw line to send on the UART (e.g. a CLI command)")
    t.add_argument("--wait", type=float, default=0.5)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "calib":
            rig = load_rig(args.rig) if args.rig.exists() else None
            cmd_calib(args, rig)
            return 0
        rig = load_rig(args.rig)
        bench = Bench(rig, use_repl=not args.no_repl, verbose=args.verbose)
        try:
            record_main_version(bench)
            handler = globals()["cmd_" + args.cmd]
            handler(bench, args, rig)
        finally:
            bench.close()
    except BenchError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())