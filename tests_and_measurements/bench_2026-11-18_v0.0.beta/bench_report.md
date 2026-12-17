# Bench report: MAIN real-time path, 2026-11-18 (V0.0.beta)

First bench session (phase 1) on the real rig, on the code labelled
**V0.0.beta** (firmware `ebc5941`). This report covers where time is spent on
MAIN between a CAN frame arriving and its line leaving on the UART. It also
lists what to improve, and what still had to be measured. Raw data is in
[`raw/`](raw/). Method and probe definitions are in
[`micropython/doc/bench_design.md`](../../micropython/doc/bench_design.md).

This session is the reference that V0.0.rc is compared with. It was not run in
the same conditions as the V0.0.rc session (echo print on, no version recording);
the differences are listed in
[the V0.0.rc analysis](../bench_2026-12-04_v0.0.rc/README.md#1-conditions).
What was changed in the code after it is in §8.

## Conditions

| Item | Value |
|---|---|
| Firmware | `ebc5941` on every board (reports say `-dirty`: only `bench.md` was modified at the time) |
| Rig | MAIN + FEEDER, IR_BARRIER, SCREEN_LEFT, SCREEN_RIGHT, LIGHTING on CAN (1 Mbit/s). No NOSEPOKE |
| PC link | FT230X on the MAIN board, 921600 baud, `latency_timer` = 1 ms after open |
| USB during runs | MAIN only (FTDI + RP2040 REPL). Peripheral-side results are not collected |
| Bench config | `echo_rx` = 1 on every board in every run, profiler level 1, `results=repl` |
| MAIN mode | V2 (`CLI_MODE=False`), V2 app **not connected**: MAIN stays in handshake and sends `ready:…` every 0.5 s |
| Activity | IR barrier broken by hand (barrier event frames `0x27D`) |

**Important:** production firmware runs with the echo print **off**
(`ECHO_RX = False`). These numbers include it, so they are pessimistic by its
cost (≈ 3.1 ms per frame on MAIN, see §3).

## Data used and validity

| File | Command | Usable? |
|---|---|---|
| `162609_calib` | `calib` | **No.** T0 needs a loopback jumper, which the embedded FTDI doesn't allow. The 300 lines went to MAIN (`lost=300`) |
| `164710_report` | `report` | Yes (3 CAN frames in the window) |
| `164924_micro` | `micro` | Yes for the costs. The `[lat]` alerts attached to it are artefacts: `micro` blocks MAIN's event loop on purpose |
| `170641_report` | `report` | Yes (3 frames in the window) |
| `170714_report` | `report` | **Yes, main source:** 12 frames in the window, during barrier activity |
| `170848_trace`, `170909_trace` | `trace` | **Stage order only.** A `bench_pc.py` bug replaced MAIN's ticks with PC receive times; fixed in `e13b773`, needs a rerun |

**How to read a `report`:**
- `n`/`avg`/`max` and the histograms cover only the profiler's current
  statistics window. The periodic `[prof]` dump on the REPL resets them every
  10 s, so a report covers at most the last 10 s.
- `over` (count above threshold) and the `RX` counters run since the last
  `reset` or reboot.

## 1. Findings

1. **CAN frames are lost.** Every report shows 2–3 MCP2515 hardware RX
   overflows since the last reset or reboot (`RX overflows=3`, `can_rx_loss`
   alerts), and `nodes` saw only 3
   of 5 HELLO replies. An overflow drops a frame silently on the bus side, so
   **a barrier, nosepoke or touch event can be lost**. This is the top priority:
   it is a data-integrity problem, not just a latency one.
2. **MAIN needs about 20 ms to handle one CAN frame.** `can_rx_cb` averages
   19.6 ms (max 27.1 ms), and all 12 samples are ≥ 8 ms. The budget for the
   *whole* event path is ≤ 5 ms at p99.
3. **The event loop is saturated.**
   - An `asyncio.sleep(0)` round trip takes 18.4 ms on average (max 47 ms).
   - `sleep_ms(1)` wakes 16.4 ms late on average.
   - The RX task wakes 28 ms after the MCP2515 interrupt on average (max 216 ms).
   - The 20 ms serial loop runs 15 ms late on average.
   - Because the drain waits for the loop, the two hardware RX buffers fill and
     overflow. Finding 1 is a consequence of findings 2 and 3.
4. **Lines wait about 43 ms before reaching the UART** (`ser_tx_wait` average
   42.8 ms, max 159 ms). This is the 10 ms pacing per line plus the late loop.
5. **In V2 mode the timestamp is taken on the PC.** The V2 state frame
   (`state:x001ffd` = type `x`, seq `00`, input byte `1f`, CRC `fd`) carries
   no time, so every delay above becomes reaction-time noise.
   - Rough estimate of event → UART, adding the averages (not a measured
     distribution): wake 28 + queue and processing 56 + serial wait 43 ≈
     **125 ms on average, several hundred ms worst case**.
   - The budget is ≤ 5 ms p99 and ≤ 1 ms jitter: about 25× over.
   - The rerun traces will measure this per event.
6. **Basic operations look several times slower than they should, and this is
   not explained yet** (§5). If MAIN is slowed down globally, that factor
   applies to every number above. It is worth checking first.

## 2. Where the time goes

Barrier event path on MAIN. Report `170714`, 12 CAN frames, echo on:

```
MCP2515 INT edge ──wake 28 ms (max 216)──► RX task ──drain 2.5 ms──► ring
   ring ──wait + callback 56 ms (max 159)──► line queued ──43 ms (max 159)──► UART ──► FTDI ──► PC
                     └─ of which the callback chain: 19.6 ms (max 27)
```

| Hop | Probe | avg (ms) | max (ms) | Histogram (per sample) |
|---|---|---:|---:|---|
| INT edge → RX task running | `can_rx_wake` | 28.2 | 216.1 | 4× 1–2 ms, 1× 2–4, 2× 4–8, 2× ≥ 8 |
| One SPI drain pass | `can_rx_read` | 2.5 | 4.0 | all 2–4 ms |
| Frame acquired → processed (incl. callback) | `can_rx_queue` | 56.3 | 159.0 | all ≥ 8 ms |
| Callback chain per frame | `can_rx_cb` | 19.6 | 27.1 | all ≥ 8 ms |
| Line queued → written to UART | `ser_tx_wait` | 42.8 | 159.0 | 30 of 31 ≥ 8 ms |
| One UART write call | `ser_tx_write` | 1.5 | 1.7 | all 1–2 ms |
| Serial loop lateness (20 ms period) | `ser_lag` | 14.9 | 80.2 | 114 of 130 ≥ 8 ms |
| CAN TX: queued → sent / send call (1 sample) | `can_tx_wait` / `can_tx_send` | 7.9 / 2.5 | — | — |

The two quieter windows (`164710`, `170641`) show the same picture: callback
about 12 ms, queue about 60 ms, serial wait 33–41 ms, loop lateness about 12 ms.

**Stage order from the traces** (timings invalid, order valid). For each barrier
event the order is `CAN_RX` → `CAN_DISP` → `SER_TXQ` (13-byte state line) →
`EVT`. The state line is queued *before* the remaining outputs finish, and
`SER_TX` follows only after the pacing. Between events, the 27-byte
`ready:handshake` line is queued and sent every 0.5 s.

## 3. The 20 ms callback, step by step

Costs per call from `micro` on MAIN, for the steps a barrier frame goes through:

| Step | micro item | ms | Allocates (B) |
|---|---|---:|---:|
| Echo line formatted and printed on the REPL (F1, off in production) | `echo_print` | 3.14 | 176 |
| CAN frame → event | `events_decode` | 1.70 | 112 |
| Event → V2 input pins | `v2_map` | 0.85 | 96 |
| V2 state frame built, including CRC8 (1.09 ms alone) | `v2_build_state` | 5.86 | 256 |
| REPL mirror: render + print (F4) | `render` + (`echo_print` − `echo_format`) | 3.28 | 80+ |
| **Sum** | | **≈ 14.8** | **≈ 0.7 KB** |

The measured callback is 19.6 ms. The remaining ~5 ms is in steps not measured
on their own: `send_message`, the bench and command-handler checks, and
building the `Message`. Decoding the raw frame (`decode_raw`, 2.0 ms, 160 B)
happens before the callback and isn't counted here.

**Garbage collection:**
- One collection takes 19.3 ms, with 169–209 KB allocated and 37–77 KB free.
- At about 0.9 KB per frame, a collection is triggered every few dozen frames,
  and when it lands inside the path it adds about 19 ms to that event.

## 4. Why frames are lost

- The MCP2515 holds only two received frames. At 1 Mbit/s, that's about
  130–270 µs of back-to-back traffic.
- MAIN only empties the buffers when its RX task runs, and that task wakes
  28 ms after the interrupt on average.
- So any burst of three frames, or one frame arriving while the loop is busy
  with a previous one, can overflow. Examples: HELLO/SCAN replies, a barrier
  event during the 0.5 s handshake line, two sensors at once.
- The 2 ms processing slice (`rx_slice_us`) doesn't help, because it is only
  checked *between* frames and a single frame takes 20 ms.

## 5. Unexplained: basic costs look too high

Several costs from `micro` are inconsistent with each other and with what the
hardware can do:

- `hook_off` (one attribute load and one `is not None` check inside a
  function) takes 136 µs, against 15.5 µs for an empty function call (`noop`).
  The extra work can't explain 9× the cost.
- `spi_status` takes 306 µs for a 2-byte SPI transaction at 7.8 MHz (≈ 3 µs on
  the wire).
- `ser_tx_write` takes 1.5 ms to hand 27 bytes to a UART with a 32-byte
  hardware FIFO. The wire time is 0.29 ms, and the call shouldn't block at all.
- `prof_end` (one profiler probe) takes 0.35 ms. The profiler was designed for
  a few µs per probe.

These are hypotheses, not verified:
- The CPU clock isn't the expected 125 MHz.
- Interrupt load steals CPU time: USB with the REPL being read, the MCP2515
  INT, UART.
- Flash cache misses: MicroPython runs from external flash through a 16 KB
  cache.
- An artefact of the measurement itself.

Checks are listed in §7.

## 6. Recommendations

Ranked by impact on data integrity first, then latency.

| # | Change | Expected effect (estimate) | Effort |
|---|---|---|---|
| R1 | **Find the global slowdown** (§5) before optimising anything else | If confirmed, a factor across every hop | small (checks) |
| R2 | **Take prints out of the CAN path on MAIN**: make the V2-mode REPL mirror (F4) and `Received in handshake:` opt-in, or move them to a low-priority task; keep echo off (F1, already off in production) | −3 to −6 ms per frame | small |
| R3 | **Cheaper V2 state frame**: CRC8 by lookup table, avoid string formatting, reuse buffers | most of the 5.9 ms | small–medium |
| R4 | **Allocation-free decode → event → V2 path** (preallocated event, no `list(data)`, no f-strings) | fewer GCs in the path; −1 to −3 ms | medium |
| R5 | **Serial TX**: remove the 10 ms pacing per line (not intentional) and send as soon as queued; replace the 20 ms RX poll with a reader that wakes on data (F2, F3) | −10 to −40 ms on `ser_tx_wait` | medium |
| R6 | **Protect the RX buffers**: drain the MCP2515 from `micropython.schedule` on the INT edge (with an SPI-busy guard and an IRQ-safe ring), so acquisition doesn't wait for the loop | removes the overflows caused by a busy loop | medium, needs care |
| R7 | **Stagger simultaneous replies** (bench HELLO, like SCAN in `9447ad6`) | `nodes` sees all boards | small |
| R8 | **GC at idle points**: `gc.collect()` when the loop is idle, plus `gc.threshold()` so collections don't land mid-event | removes the 19 ms outliers | small |
| R9 | **Timestamp at arrival on MAIN.** V2 has no time field, so the PC's reception time is the stamp. Options: keep V2 and push latency and jitter down (R2–R6), or add a timestamped event channel (see [`harp_migration.md`](../../micropython/doc/harp_migration.md)) | the only way to get ~µs-level event times | design decision |

R2–R5 are what makes the ≤ 5 ms target plausible. A Python callback chain
under ~2 ms leaves room for R6 to keep up with bursts.

## 7. Next measurements

1. **Clock and baseline speed:** on MAIN's REPL (program stopped), run
   `import machine; machine.freq()`, then time the same `noop` / `hook_off`
   loops by hand. If they're fast there, the slowdown comes from the running
   system (interrupts, USB).
2. **Rerun the traces** with the fixed `bench_pc.py` (`e13b773`), barrier
   events one by one, to get per-event hop times and the true
   event → UART distribution.
3. **The production condition:** the same `reset` → activity → `report` and
   traces with `set ECHO 0`.
4. **Logic analyzer:** CAN RX on MAIN plus UART TX (GP0), to measure wire →
   wire event latency and validate the board ticks.
5. **Bench tooling** before phase 2:
   - make `report` independent of the 10 s profiler window;
   - add `machine.freq()` and the interrupt edge count to `INFO`;
   - stagger the HELLO replies (R7).

## 8. What happened next

The plan made after this session (formerly `micropython/plan.md`),
and where each item stands in V0.0.rc. "Done" means the code changed; none of
it is measured until the V0.0.rc session.

| Item | Status in V0.0.rc |
|---|---|
| R1 / §7.1: explain the slow basic costs | open. `INFO` now reports the CPU clock (`freq`) and the MCP2515 interrupt edge count; running T1 on a market Raspberry Pi Pico is on the [ROADMAP](../../ROADMAP.md) |
| R2: prints out of the CAN path | done: the V2-mode REPL mirror only runs with `DEBUG = True`; echo off in bench too (`echo_rx: null`). `Received in handshake:` is still printed, during the handshake only |
| R3: cheaper V2 state frame | partial: CRC8 is table-driven (beatbox-protocol 0.2.1); the frame is still built with string formatting |
| R4: allocation-free event path | open |
| R5: serial TX | partial: no pause between lines; RX poll 5 ms instead of 20 ms. A reader that wakes on data is still open |
| R6: protect the RX buffers | open |
| R7: stagger HELLO replies | open |
| R8: GC at idle points | done: `gc.collect()` when CAN and serial have been quiet for 50 ms, at most once per second. `gc.threshold()` not used |
| R9: timestamp on MAIN | open, a design decision ([ROADMAP](../../ROADMAP.md)) |
| §7.2: rerun the traces | to do in the V0.0.rc session |
| §7.3: production condition (echo off) | the V0.0.rc session runs in it by default |
| §7.4: logic analyzer | open |
| §7.5: bench tooling | partial: CPU clock and interrupt edges in `INFO`, versions in every report; the 10 s window and the HELLO stagger are open |

Open questions from that plan, still unanswered:

- Is MAIN's CPU clock changed anywhere, or expected to be 125 MHz?
- Which timestamp option: keep V2 and push latency and jitter under budget,
  or add a timestamped event channel?
- Does anyone need the REPL mirror in V2 mode, or is it only a debugging aid?
  (It is now behind `DEBUG`.)
