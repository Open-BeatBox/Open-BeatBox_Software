# Bench: design reference

How the bench framework works and why, and the status of each part. To run
it, see the [user guide](bench.md). Measurement sessions and their analysis
are in [`tests_and_measurements`](../../tests_and_measurements/README.md);
the work left is in the [ROADMAP](../../ROADMAP.md).

Status legend used throughout: **done** (implemented and used on the rig),
**partial**, **planned** (designed, not implemented), **not met** (a principle
the current code or sessions do not satisfy).

The bench measures real-time behaviour of the CAN and serial layers, on the
real rig, through the production code paths, so that optimisation goes where
the time actually goes. Functional testing is out of scope.

---

## 1. What matters, and who timestamps

**Today the PC timestamps every behavioural event.** In V2 mode MAIN sends a
state frame (`state:x<seq><input byte><crc>`) when an input changes; it
carries no time. The app stamps the event when it parses the line
(`time.time()` in the session CSV). So every delay between the sensor and the
app, on MAIN, on the UART, in the FTDI, in USB and in the app, adds to the
measured reaction times, and its variability cannot be removed afterwards.

MAIN does know when a CAN frame arrived (`CanManager.rx_t_last`, the tick at
which the frame left the MCP2515), but only the bench uses it. Sending it to
the PC needs a protocol change ([ROADMAP](../../ROADMAP.md), timestamps).

Metrics, in order of importance for the data:

| Priority | Metric | Why |
|---|---|---|
| 1 | Event → PC stamp jitter | Variable latency cannot be corrected afterwards; it adds noise to every reaction time |
| 2 | Event → PC stamp latency | A constant offset can be subtracted, if it is known and stable |
| 3 | Command → actuator latency (reward, light, screen) | When the stimulus really happened relative to its command |
| 4 | Event → MAIN arrival | What a MAIN-side timestamp would achieve; the floor of the current design |

The bench measures MAIN's share of 1–2 and of 3 (`trace`, `report`). The
MAIN → PC share (UART wait, FTDI latency timer, USB, app) is not measured yet:
it needs a common timebase (PING, phase 2) or the logic analyzer (§10).

## 2. Principles and their status

| # | Principle | Why | Status |
|---|---|---|---|
| P1 | **Same paths as production.** Stimuli are real commands, events are real events; bench frames only for control and result transfer | A synthetic path measures synthetic code; the bottlenecks found so far live in the production path | **done** |
| P2 | **Observe without disturbing.** During a run, boards only write ticks into preallocated arrays; results are printed after | A USB print takes milliseconds and can block; an allocation can trigger a ~19 ms collection | **done** (except `micro`, which blocks on purpose) |
| P3 | **Inert when off.** Without `bench.json` nothing runs; hooks default to `None` (one attribute load and test per site, measured by T1 `hook_off`) | The code under test must be the code used in sessions, and the instrumentation cost known | **done**, with one caveat: a bench deploy adds `bb_bench.py`, so its build id differs from production (all other files identical) |
| P4 | **Baseline before fixes.** Measure the current code, then each fix alone against it | Otherwise improvements can't be told from noise or attributed | **not met.** V0.0.beta (2026-11-18) was measured with the echo print on; several fixes then landed together before V0.0.rc. V0.0.rc becomes the new baseline |
| P5 | **Software ticks validated by the logic analyzer** | A board can't see bytes waiting in a UART FIFO or frames waiting in the MCP2515 | **not met**: no analyzer session yet |
| P6 | **Every millisecond attributed to a hop** | An end-to-end number says there is a problem; a per-hop number says where | **partial**: MAIN's hops only |
| P7 | **Distributions, not averages**: p50/p95/p99/max, loss, reordering; jitter = p99 − p50 | Real-time failures live in the tail | **partial**: profiler gives avg, max and a log2 histogram; percentiles only from traces |
| P8 | **Reproducible reports**: revision, rig, board configuration and samples in every report | Results are only comparable when their conditions are known | **done** since V0.0.rc: PC revision, MAIN build/git/MicroPython, peripheral build (16 bits), rig, profiler level, echo, IRQ, CPU clock |

## 3. Architecture

```
PC  tools/bench_pc.py ── FTDI 921600 ──► MAIN  SerialManager.line_filter ─┬─ "!B…" ─► BenchFrontend
     │                                                                     └─ other ─► V2 / CLI (unchanged)
     │                                       MainModule ─ CanManager ══ CAN ══ peripherals (+ BenchAgent)
     └── USB: passive read of the REPLs in the rig file ◄──── "#B …" result lines printed after a run
```

- **BenchAgent** (every board, `libs/bb_bench.py`): answers bench control
  frames, runs the micro-benchmarks, prints results. **done**
- **BenchFrontend** (MAIN): handles `!B` lines, orchestrates the boards over
  CAN, records MAIN's timeline through the hooks. **done**
- **Results** are printed on each board's USB REPL; MAIN can send them on the
  UART instead (`"results": "uart"`). Peripheral results over CAN (DATA):
  **planned**.

**The rig.** The FT230X is soldered on the MAIN board, hard-wired to RP2040
UART0 (GP0 TX, GP1 RX). It is the link the app uses, so the app is closed
during a bench run. MAIN's REPL is on the RP2040's own USB. So far only MAIN
was on USB during runs; peripheral results were not collected.

## 4. CAN protocol additions

| Direction | Identifier | Payload |
|---|---|---|
| MAIN → nodes | `(prio, BENCH=0xE, REQUEST_MODULE, cmd)` | `[target, …]`, target `0xF` = all |
| node → MAIN | `(prio, own module id, RESPONSE_MODULE, REPLY=3)` | `[kind, …]` |

| Request cmd | Use | Status |
|---|---|---|
| 0 PING | `[tgt, seq, t0:4, …]`: round trip and clock offset | planned (phase 2) |
| 1 CTRL | `[tgt, op, args…]`: HELLO, MICRO, REPORT, RESET, SET | **done** |
| 2 INJECT | synthetic sensor event through the module's real emit path | planned (phase 3) |

| Reply kind | Payload | Status |
|---|---|---|
| 1 PONG | | planned |
| 2 ACK | `[2, op, status, extra…]`. HELLO extra = bench version, profiler level, flags (IRQ, fast RX, echo), build id (2 bytes): 8 bytes, the CAN maximum | **done** |
| 3 DATA | results over CAN | planned |

**Why replies use the sender's ID:** two nodes must never transmit the same
identifier at the same time. Arbitration cannot separate them, the differing
data bits cause bit errors on both, error counters rise, and a node can go
bus-off. With each node's own module field every reply is unique, so
`RESPONSE_MODULE` command 3 is **reserved on every module**.

Analyzer filters: CTRL request `0x3E9`; FEEDER reply at STATUS priority
`0x32F` (`0x300 | module<<4 | 0xC | 3`).

## 5. Bench mode on a board

`bench.json` on the board filesystem turns it on (fields: [user guide §2](bench.md#2-deploy-in-bench-mode)).
`main.py` loads `bb_bench` at boot when present; without the file nothing
bench-related runs. A deploy without `--bench` removes the file.

`echo_rx` is `null` in the committed `tools/bench.json`: the per-frame CAN
print keeps its production value (off, `ModuleManager.ECHO_RX = False`). Until
V0.0.beta it was `true`, so the bench measured a path that experiments don't
run. Its cost is measured on demand with `set ECHO 1` (and directly by T1
`echo_format` / `echo_print`).

## 6. Hooks

All **done**. Attached only while a trace is armed (`!B ARM`); they write into
a preallocated ring (`Timeline`).

| Site | Hook | Stage |
|---|---|---|
| `SerialManager._dispatch_line` | `line_filter`, `hook_rx` | `SER_RX` (t = UART read) |
| `MainModule.send_intent` | `bench_hook_intent` | `INTENT` |
| `CanManager._tx_one` | `hook_tx` | `CAN_TX` (handed to the MCP2515) |
| `MainModule._handle_can_message` | `bench_hook_rx` | `CAN_RX` (arrival, `rx_t_last`) + `CAN_DISP` (handler entered) |
| `MainModule._handle_can_message` | `bench_hook_evt` | `EVT` (frontends done) |
| `SerialManager.send_message` / `serial_handler_task` | `hook_txq`, `hook_tx` | `SER_TXQ`, `SER_TX` |
| `ModuleManager.can_msg_echo_on_serial` | `bench.on_can` | bench frame interception |
| `CanManager._process_ring` | `rx_t_last` | arrival tick read by callbacks |

## 7. Control channel

PC → MAIN on the experiment UART: `!B <CMD> [args]`. MAIN replies
`#B OK <CMD> k=v…` or `#B ERR <CMD> msg`. Result lines: `#B <KIND> role=X k=v…`.

| Command | Effect | Status |
|---|---|---|
| `INFO` | MAIN bench configuration, CPU clock, MCP2515 interrupt edges, build/git/deployed/mpy | **done** |
| `NODES [ms]` | broadcast HELLO, list nodes that answer, with their 16-bit build | **done** (replies partly lost, §12) |
| `MICRO [target]` | T1 on target boards (nodes first, then MAIN) | **done** |
| `REPORT [target]` | profiler, CAN RX and memory statistics | **done** (MAIN statistics limited to the 10 s window, §12) |
| `RESET [target]` | reset those statistics | **done** |
| `SET ECHO\|PROF <v> [target]` | runtime switch | **done** |
| `ARM` / `DISARM` / `TRACE` | MAIN timeline record / stop / dump | **done** |
| `compare` (PC) | compare two reports against thresholds | planned |

## 8. Test catalogue

| ID | Test | Isolates | Status |
|---|---|---|---|
| T0 | FTDI loopback (`calib`) | PC + adapter floor | implemented, **not usable** on this rig (needs an FTDI TX–RX jumper) |
| T1 | On-board micro-benchmarks | cost of each primitive and of the instrumentation | **done** |
| T2 | Serial round trip (CLI `PING`, V2 `set:` without change) | UART hop, serial task cadence | planned (a `trace --send` approximates it in CLI mode) |
| T3 | Bench PING MAIN ↔ node | CAN round trip, peripheral time, clock offsets | planned |
| T4a | Command round trip (`STATUS`, `BARRIER`, `GETDUTY`…) | full path, per hop | planned |
| T4b | Command → actuator (V2 `set:`, `LIGHT`, `PATTERN`, `REWARD`) | actuation latency | planned |
| T5 | Event → MAIN → PC (INJECT, then electrical) | **the key metric** | planned; manual barrier breaks with `trace` cover MAIN's share |
| T6 | Fan-in (`SCAN`, synchronised bursts) | loss, ordering, RX ring/overflow | planned (`nodes` is an uncontrolled fan-in) |
| T7 | Rate sweep | throughput knee | planned |
| T8 | Periodic jitter, repeated barrier events | jitter distribution | planned |
| T9 | Interference matrix (profiler level, IRQ/poll, echo, load, GC) | sensitivity per factor | planned (`set` covers echo and profiler by hand) |
| T10 | Broadcast fan-out skew | reception skew between peripherals | planned |
| — | T1 on a market Raspberry Pi Pico (RP2040) | whether the slow basic costs come from the Beatbox PCB or elsewhere | planned ([ROADMAP](../../ROADMAP.md)) |

### Phases

| Phase | Focus | Scope | Status |
|---|---|---|---|
| 1 | foundations | agent, frontend, hooks, timeline, `--bench`, PC runner, reports; T0, T1, traces | **done** |
| 2 | latency | PING, clock offsets, per-hop analysis, T2–T4 | planned |
| 3 | events and load | INJECT, bursts, T5–T7 | planned |
| 4 | timing | periodic generator, interference switches, GPIO mark/sync, T8–T10 | planned |
| 5 | exploitation | `compare`, regression thresholds | planned |

## 9. Budgets

Sized against mouse reaction times of 10–50 ms: the system should stay about an
order of magnitude below the shortest resolved behaviour. These are targets
set for this project, not requirements from the request form.

| Metric | Target | Alarm |
|---|---|---|
| Event → timestamp, command → actuator, p99 | ≤ 5 ms | > 10 ms |
| Jitter (p99 − p50) | ≤ 1 ms | > 2 ms |
| Loss / reordering | 0 | any |

V0.0.beta measured MAIN alone at about 25 times over budget
([analysis](../../tests_and_measurements/bench_2026-11-18_v0.0.beta/bench_report.md)).

## 10. Logic analyzer validation (planned)

- CAN: probe the transceiver's logic-level RX on any node, CAN decoder at
  1 Mbit/s.
- UART: MAIN TX and RX, 921600 8N1, on GP0/GP1 between the RP2040 and the FTDI.
- GPIO (phase 4): `mark_pin` toggled at a configurable point; `sync_pin`
  driven by MAIN and stamped by every node (common timebase, fan-out skew).
- For each test, compare analyzer hop times with board ticks. Expected
  systematic gaps: UART FIFO wait before `SER_RX` (up to the 5 ms serial
  poll), MCP2515 wait before `CAN_RX` (wake-up latency).

## 11. Design decisions

| Decision | Reason | Rejected |
|---|---|---|
| Profiler level switched by rebinding `PROF.end` | No per-sample branch; hot path only touches preallocated arrays | `if level:` in every probe |
| Alerts and statistics printed by a low-priority task, on the USB REPL only | A slow USB print must not stretch the latency it reports; the UART stays protocol-only | Printing at the probe site |
| `profile.json` and `bench.json` separate from `board_id.json` | Identity stays inert; diagnostics toggle without reprovisioning | Fields in `board_id.json` |
| Two-stage CAN RX: acquire eagerly into a ring, process lazily, count every loss | The MCP2515 has only 2 RX buffers | Processing inline; plain drain-then-process |
| Hard IRQ only timestamps and sets a flag; all SPI in one asyncio task | SPI is forbidden in hard IRQ; a soft IRQ could fire mid-transaction with CS asserted | `micropython.schedule` drain (kept as an escalation, needs an SPI-busy guard and an IRQ-safe ring) |
| Bench mode = flag file + real entry modules + inert hooks | The code under test must be the production code | Dedicated bench entry modules |
| Bench requests on module `0xE`, replies on the sender's module ID | Same-ID collisions cause bit errors and bus-off | All replies on `0xE` |
| Results printed after a run, read passively with pyserial | Zero impact during the run; `mpremote` interrupts the program | Live printing; mpremote |
| `!B` lines intercepted by `SerialManager.line_filter` | Otherwise V2 answers them with error frames and the CLI with `ERR` | A separate UART |

## 12. Hardware facts and known limits

**Pins and buses** (`libs/bb_pin_map.py`): MCP2515 on SPI1 (SCK 14, MOSI 15,
MISO 8, CS 19, INT 22), SPI at 7.8125 MHz, 16 MHz crystal. CAN at 1 Mbit/s,
11-bit identifiers (priority 3 bits, module 4, type 2, command 2). MAIN UART0
TX 0 / RX 1 at 921600 baud through the on-board FT230X.

**MCP2515**
- Only 2 RX buffers: about 130–270 µs of back-to-back traffic before a silent
  overflow. The overflow count is a lower bound (flag level).
- With equal priority, the highest-numbered pending TX buffer goes first: frames
  can be reordered (not addressed).
- No TX retry: a failed send is logged and dropped.

**Known limits of the bench today**
- **HELLO replies are partly lost**: all nodes answer at once and overflow
  MAIN's RX buffers (3 of 5 seen in V0.0.beta). Fix: stagger the replies per
  module, as `SCAN` does.
- **MAIN's `report` covers at most 10 s**: MAIN's profiler prints and resets
  its statistics every `stats_ms` (10 s).
- `can_rx_wake` is an upper bound.
- One request per trace (no sequence numbers in the timeline).
- `print` cost depends on whether the USB host reads the REPL.

**Bottlenecks suspected before V0.0.beta, and what the code does now**

| # | Where | V0.0.beta | V0.0.rc (current code) |
|---|---|---|---|
| F1 | per-frame CAN print, `ModuleManager.can_msg_echo_on_serial` | on in bench (`echo_rx: true`), off in production | off in both (`echo_rx: null`) |
| F2 | `serial_handler_task` | 20 ms RX poll + 10 ms pause after each line | 5 ms poll; lines written back to back |
| F3 | V2 `set:` → ack + done | 20 ms of pauses ahead of later lines | no pause |
| F4 | V2-mode REPL mirror inside the CAN callback | always on | only with `DEBUG = True` in `main_module.py` |
| F5 | `CanManager(debug=True)` | driver prints at setup | `debug=False` |
| — | CRC8 of every V2 frame | computed bit by bit (1.1 ms) | table-driven (beatbox-protocol 0.2.1) |
| — | garbage collection inside the event path | ~19 ms when it lands mid-event | collected when CAN and serial are idle |

None of the V0.0.rc changes has been measured yet: that is the V0.0.rc session.
