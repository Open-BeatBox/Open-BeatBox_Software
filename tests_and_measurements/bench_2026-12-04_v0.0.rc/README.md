# Bench analysis: MAIN real-time path, V0.0.rc (2026-12-04 and 2026-12-07)

Second bench session (phase 1), on the code tagged **V0.0.rc-dev** (MAIN
build `5e4a81a4`, unchanged between the two days). The firmware tagged
V0.0.rc on `main` is meant to be the same code; check its builds before
relying on this session for it. Purpose:
measure the changes made since V0.0.beta (prints out of the CAN path, no
serial pacing, 5 ms serial poll, table CRC8, idle garbage collection) and make
V0.0.rc the baseline for later work. Method: [user guide](../../micropython/doc/bench.md),
[design](../../micropython/doc/bench_design.md). Reference:
[V0.0.beta report](../bench_2026-11-18_v0.0.beta/bench_report.md). Raw data:
[`raw/`](raw/).

**In short:** measured on 47 barrier events, MAIN takes **46 ms (median) to
222 ms (worst)** from reading a frame off the CAN controller to writing its
state line on the UART, plus the wait before the read (up to 174 ms seen).
The budget is 5 ms. The link from MAIN to the PC adds at most 1.5 ms of
variation. Handling one barrier event costs about 16 ms of CPU on MAIN, only
a few ms less than V0.0.beta, and the event loop is *more* saturated than
before. One CAN frame was lost in 54. The slow basic operations are
unchanged. Event timestamps in V0.0.rc session files are therefore late by
about 50 ms typically and up to several hundred ms, almost entirely because
of MAIN.

## 1. Conditions

| Item | V0.0.beta (2026-11-18) | V0.0.rc (2026-12-04) | Same? |
|---|---|---|---|
| Firmware | `ebc5941` (reports say `-dirty`: only `bench.md` modified) | git: `V0.0.rc-dev` | no (expected) |
| MAIN build / MicroPython | not recorded | build `5e4a81a4` / MicroPython 1.28.0 | no (expected) |
| Peripheral builds (`nodes`, 16 bits) | not recorded | IR_BARRIER `7ed4`, LIGHTING `4c28`, SCREEN_LEFT `2d34`, SCREEN_RIGHT `2d34`, FEEDER `2d22` | no (expected) |
| PC repo revision (`meta.git`) | `ebc5941-dirty` | `V0.0.rc-dev` (clean) for `micro` and `report`; `V0.0.rc-dev-1-g8762a31-dirty` for the `trace` (one later commit plus local changes on the PC side) | no: the trace was taken with a different, modified `bench_pc.py`. MAIN unchanged |
| PC Python / pyserial | not recorded | 3.15.2 / 3.5 | — |
| Rig | MAIN + FEEDER, IR_BARRIER, SCREEN_LEFT, SCREEN_RIGHT, LIGHTING on CAN, 1 Mbit/s. No NOSEPOKE | same | yes |
| PC link | FT230X on MAIN, 921600 baud, `latency_timer` 1 ms after open | same | yes |
| PC OS / kernel | Linux 6.8.0-149-generic | same | yes |
| USB during runs | MAIN only (FTDI + REPL) | same | yes |
| `echo_rx` | `true` on every board (not the production setting) | `null` → off, as in production | **no**: V0.0.beta numbers include ≈ 3.1 ms of echo per frame on MAIN |
| Profiler level / `results` | 1 / `repl` | 1 / `repl` | yes |
| MAIN mode | V2, app **not connected**: MAIN stays in handshake, sends `ready:handshake` every 0.5 s | same | yes, but the handshake line is 72 bytes in V0.0.rc (27 in V0.0.beta): it now carries `proto`, `build`, `mpy` |
| Activity between `reset` and `report` | IR barrier broken by hand, 12 frames in the main window | IR barrier broken by hand: once quickly, then once for 5 s, then 10 times quickly. 54 CAN frames received on MAIN since `reset` | **no** |
| Activity during the trace | (traces invalid) | IR barrier broken repeatedly by hand (2026-12-07): 47 barrier frames in the 4.8 s the 256-entry timeline kept, about 10 per second | — |

Other differences (cables, hub, PC, room, power supply…): none significantly
relevant noted.

**SCREEN_LEFT and SCREEN_RIGHT report the same build** (`2d34`), as expected
from the same role code. FEEDER's `2d22` differs by design (other role).

## 2. Data used and validity

| File | Command | Usable? | Why |
|---|---|---|---|
| [`20261204-170500_micro.json`](raw/20261204-170500_micro.json) | `micro` | **Yes**: basic costs (§3) and HELLO replies (4 of 5, LIGHTING missing) | The `[lat]` alerts attached to it (e.g. `ser_tx_wait` up to 1.67 s) are artefacts: `micro` blocks MAIN's event loop on purpose |
| [`20261204-180348_report.json`](raw/20261204-180348_report.json) | `report` | **Yes, main source**, with small samples | `n`/`avg`/`max` cover only the last 10 s profiler window: 4 frames (`can_rx_cb n=4`), 2 wake-ups. `over` and `RX` counters cover all 54 frames since `reset`. Its `boards` section lists 4 of 5 peripherals (SCREEN_LEFT missing) |
| [`20261207-171354_trace.json`](raw/20261207-171354_trace.json) | `trace` | **Yes, main source for per-event delays**: 47 complete barrier events, plus every line the PC received | The timeline holds 256 entries: older entries were overwritten, so it covers the last 4.8 s. Taken with a modified `bench_pc.py` (§1). An armed trace adds its own hook calls (≈ 0.6 ms each, §3) |

MAIN build `5e4a81a4` in all three files. PC `git` `V0.0.rc-dev` for the first two, a later modified revision for the trace (§1).

The trace is analysed with [`trace_analysis.py`](trace_analysis.py)
(`python trace_analysis.py raw/20261207-171354_trace.json`): it follows each
barrier event through its stages on MAIN, and aligns MAIN's clock with the
PC's on the handshake lines found in both (9 lines, clock drift 6.6 ppm,
residuals under 0.7 ms) to measure the MAIN → PC jitter.

How to read a `report` (unchanged): `n`/`avg`/`max` and histograms cover the
current 10 s window; `over` counts samples above the probe's alert threshold
since the last `reset`. Thresholds, from the alerts: `can_rx_wake` 2 ms,
`can_rx_read` 2 ms, `can_rx_cb` 3 ms, `can_tx_send` 2 ms, `can_rx_queue`
10 ms, `ser_lag` 20 ms, `ser_tx_wait` 30 ms. Histogram bins: …, 1–2 ms, 2–4 ms,
4–8 ms, ≥ 8 ms (last four).

## 3. Results against V0.0.beta

V0.0.beta values are from its report (§2, §3, §5).

**Event path on MAIN** (`report` during barrier activity)

| Hop | Probe | V0.0.beta avg / max (ms) | V0.0.rc avg / max (ms) | n (rc) | Since `reset` (rc) |
|---|---|---|---|---|---|
| INT edge → RX task running | `can_rx_wake` | 28.2 / 216.1 | 78.7 / 156.4 | 2 | 46 wake-ups > 2 ms |
| One SPI drain pass | `can_rx_read` | 2.5 / 4.0 | 3.0 / 3.9 | 2 | 52 > 2 ms |
| Frame acquired → processed (incl. callback) | `can_rx_queue` | 56.3 / 159.0 | 70.9 / 117.0 | 4 | **54 of 54** frames > 10 ms |
| Callback chain per frame | `can_rx_cb` | 19.6 / 27.1 | 4.9 / 5.1 (frames of unknown kind, see §4.1) | 4 | 54 of 54 > 3 ms |
| Line queued → written to UART | `ser_tx_wait` | 42.8 / 159.0 | 46.7 / 130.7 | 15 | 16 > 30 ms |
| One UART write | `ser_tx_write` | 1.5 / 1.7 | 1.6 / 1.7 | 15 | — |
| Serial loop lateness | `ser_lag` | 14.9 / 80.2 (20 ms period) | 19.3 / 52.7 (5 ms period), all 158 samples ≥ 8 ms | 158 | 244 > 20 ms |
| CAN TX: queued → sent / send call | `can_tx_wait` / `can_tx_send` | 7.9 / 2.5 (1 sample) | 13.9 / 2.8 (1 sample) | 1 | — |
| RX overflows since reset | `RX overflows` | 2–3 per report | **1** (54 frames, `can_rx_loss` 1 event) | — | — |
| Free memory on MAIN | `MEM free` | — | 124 352 bytes | — | — |

**Basic costs** (`micro` on MAIN, per call)

| Item | V0.0.beta | V0.0.rc | Note |
|---|---|---|---|
| `noop` (empty call) | 15.5 µs | 15.4 µs | |
| `ticks_us` | — | 4.8 µs | |
| `hook_off` | 136 µs | 136.4 µs | 9× `noop`, unexplained |
| `hook_on` | — | 581.9 µs | cost of an armed bench hook |
| `spi_status` (2-byte SPI) | 306 µs | 306.7 µs | ≈ 3 µs on the wire |
| `spi_read_reg` | — | 308.6 µs | |
| `ser_tx_write` (27 bytes) | 1.5 ms | 1.6 ms (from `report`, n = 15) | not in the V0.0.rc `micro` list |
| `prof_end` | 0.35 ms | 0.349 ms | paid by every profiler sample |
| `decode_raw` | — | 2.125 ms | |
| `message_new` | — | 0.99 ms | |
| `events_decode` | 1.70 ms | 2.203 ms | slower; the bench table had 2.125 ms, which is `decode_raw` |
| `render` | — | 2.27 ms | |
| `v2_map` | 0.85 ms | 0.98 ms | slower |
| `intent_status` | — | 1.84 ms | |
| `cli_parse` | — | 5.48 ms | CLI mode only |
| `v2_build_state` (incl. CRC8) | 5.86 ms (CRC 1.09) | 5.40 ms (CRC 0.27) | CRC now table-driven: 4× faster, but only 0.46 ms gained on the frame |
| `echo_format` / `echo_print` | — / 3.14 ms | 1.93 / 3.16 ms | off in production |
| one `gc.collect()` | 19.3 ms | 19.7 ms | |
| `asyncio.sleep(0)` round trip (`yield`) | 18.4 ms (max 47) | **24.5 ms (max 58.7)** | worse |
| `sleep_ms(1)` lateness (`sleep1_late`) | 16.4 ms | **23.3 ms (max 46.5)** | worse |
| CPU clock (`INFO freq`) | not recorded | 125 MHz | |

**Traces** (2026-12-07, 47 barrier events; `CAN_RX` is when MAIN read the
frame from the MCP2515, **after** the interrupt wait `can_rx_wake`)

| Stage interval | V0.0.beta | V0.0.rc min / p50 / p95 / max (ms), n = 47 | Mean |
|---|---|---|---|
| `CAN_RX` → `CAN_DISP` (frame waits in the ring) | invalid (bench_pc bug) | 8.6 / 9.0 / 101.3 / 124.4 | 28.3 |
| `CAN_DISP` → `SER_TXQ` (decode, map, build the state line) | invalid | 15.0 / 15.4 / 16.0 / 16.4 | 15.4 |
| `CAN_DISP` → `EVT` (whole handler) | invalid | 16.6 / 17.0 / 17.6 / 18.1 | 17.1 |
| `SER_TXQ` → `SER_TX` (line waits for the UART) | invalid | 10.9 / 15.7 / 78.0 / 84.9 | 25.6 |
| **`CAN_RX` → `SER_TX`** (MAIN's share, after the read) | estimated ≈ 125 ms avg | **35.3 / 46.3 / 171.0 / 221.5** | **69.3** |
| INT edge → `CAN_RX` (`can_rx_wake`, from the alerts during the trace) | 28.2 avg (not comparable) | not per event; see below | — |
| MAIN `SER_TX` → PC reads the line, spread around the fastest | not measured | 0 / 0.9 / 1.45 / 1.5 | — |

The 72-byte handshake lines waited 8.6 to 58.4 ms between queue and UART
(9 lines).

**Interrupt wait (`can_rx_wake`) during the trace.** The timeline starts at
`CAN_RX`, so this wait is not in the per-event numbers above. The only data
are MAIN's `[lat]` alerts: the profiler prints one, at most every second
(`alert_ms`), for a probe whose samples went over its threshold (2 ms here)
since the previous alert. In time order:

| Alert | Wake-ups over 2 ms | Worst (ms) |
|---|---|---|
| 1 | 1 | 3.7 |
| 2 | 9 | 111.5 |
| 3 | 9 | 59.9 |
| 4 | 8 | 86.8 |
| 5 | 8 | 22.9 |
| 6 | 2 | 173.8 |
| 7 | 3 | 105.0 |

This gives the worst wait per alert and how many wake-ups exceeded 2 ms, not
the typical wait. The probe is an upper bound: an edge arriving while the
task is still processing an earlier batch is counted until the batch ends.
V0.0.beta's 28.2 ms is an average over a report window, so it is not
comparable with these worst values.

**HELLO replies** (`nodes`): V0.0.beta 3 of 5. V0.0.rc: 4 of 5 in the `micro`
run (LIGHTING missing), 4 of 5 in the `report` run (SCREEN_LEFT missing),
5 of 5 in a separate run on 2026-12-07.

## 4. Findings

1. **Handling a barrier event still costs about 16 ms of CPU on MAIN.** The
   trace shows the handler taking 17.0 ms (p50, 47 events, very stable:
   16.6–18.1 ms), of which about 1 ms is the armed trace's own hooks. Building
   the state line alone takes 15.4 ms. V0.0.beta measured 19.6 ms with the
   3 ms echo print on: the gain is the echo, not more. The 4.9 ms average in
   the `report` came from 4 frames of unknown kind in its last 10 s, probably
   not barrier events (a barrier event goes through decoding, the V2 map and
   the state frame; micro costs: 2.1 + 2.2 + 1.0 + 5.4 ms). Read alone, the
   `report` would suggest a 4× faster callback; the trace shows it is not.

2. **The event loop is more saturated than in V0.0.beta.** A round trip of the
   loop (`yield`) takes 24.5 ms on average (V0.0.beta 18.4), `sleep_ms(1)`
   wakes 23.3 ms late (16.4), and the serial task, meant to run every 5 ms,
   runs 19.3 ms late on average with every one of its 158 samples ≥ 8 ms late:
   it effectively runs every ~24 ms. Hypothesis, not yet tested: the idle
   polling itself fills the loop. Even with no traffic, MAIN runs the CAN TX
   task every 2 ms, the RX safety wake every 10 ms, the serial task every 5 ms
   (was 20 ms), the idle-GC check every 100 ms, and each iteration costs
   milliseconds at the basic costs measured here (a profiler sample alone is
   0.35 ms, a 2-byte SPI read 0.3 ms). Shortening the serial poll from 20 to
   5 ms may have added load rather than removed latency. Test: rerun `micro`
   with the serial period back at 20 ms and with the CAN TX period at 10 ms.

3. **Measured per event, MAIN's share is 46 ms typically and over 200 ms at
   worst.** From the frame read to the UART write: p50 46.3 ms, p95 171 ms,
   max 222 ms (mean 69 ms). The floor (35 ms) is the handler (≈ 16 ms) plus
   the line's wait for the serial task (≥ 11 ms) plus the frame's wait in the
   ring (≥ 9 ms). The tail comes from waits, not work: frames waited up to
   124 ms in the ring and lines up to 85 ms for the UART when events arrived
   back to back (about 10 per second here). The interrupt wait before the
   read comes on top: up to 174 ms (worst value among the alerts, §3).

4. **The link from MAIN to the PC is not the problem.** Aligning the two
   clocks on the handshake lines, the time from MAIN's UART write to the PC
   reading the line varies by at most 1.5 ms (p50 0.9 ms above the fastest),
   consistent with the 1 ms FTDI latency timer. Its constant part is not
   measured, but physically it is about 1–2 ms (0.15 ms on the wire, up to
   1 ms in the FTDI, up to 1 ms of USB polling).

5. **CAN frames are still lost.** One hardware RX overflow in 54 frames, with
   one `can_rx_loss` event. HELLO replies: 4 of 5, 4 of 5, then 5 of 5. Better
   than V0.0.beta (2–3 overflows, 3 of 5) but not zero: a behavioural event
   can still disappear.

6. **Basic operations are exactly as slow as in V0.0.beta.** `noop` 15.4 µs,
   `hook_off` 136 µs, `spi_status` 307 µs, `gc.collect()` 19.7 ms, at
   125 MHz. The same numbers to within 1 % on a new build confirm a
   systematic cause: the board, the flash, the MicroPython build or its
   configuration. Some decoding steps got slower (`events_decode` +30 %,
   `v2_map` +15 %).

7. **The CRC change worked but barely matters.** CRC8 on 11 bytes: 1.09 →
   0.27 ms. Building a state frame still takes 5.4 ms, so the gain on the
   frame is 8 %.

## 5. Budget check

| Metric | Target | V0.0.rc | Met? |
|---|---|---|---|
| Event → MAIN UART line (MAIN's share), p99 | ≤ 5 ms | read → UART: p95 171 ms, max 222 ms (n = 47; p99 ≈ max), plus the interrupt wait | **no**, about 40× over |
| Jitter (p99 − p50) of the same | ≤ 1 ms | ≈ 175 ms (max − p50) | **no** |
| CAN loss (overflows) | 0 | 1 in 54 frames | **no** |
| MAIN → PC jitter | (no target) | ≤ 1.5 ms | — |

## 6. Timing uncertainty of the event timestamps

The timestamps in V0.0.rc session CSVs are taken by the PC when the app
parses MAIN's line. Each one is late by the sum of:

| Share | Typical | Worst seen | Source |
|---|---|---|---|
| Interrupt → MAIN reads the frame | not measured per event (`report`: 78.7 ms average over 2 samples) | 174 ms | `can_rx_wake` alerts during the trace |
| MAIN read → UART write | 46 ms (p50) | 222 ms (p95 171 ms) | trace, 47 events |
| UART write → PC reads the line | ≈ 1–2 ms, varying by ≤ 1.5 ms | — | trace, clocks aligned |
| PC reads → app timestamps | not measured (the trace used `bench_pc.py`, not the app) | — | — |

- **On an event time:** late by about **50 ms typically**, with a spread of
  more than 100 ms between typical and bad cases, and outliers of
  several hundred ms. Almost all of it is MAIN.
- **On a reaction time** (difference of two events): the delays of the two
  events are not correlated (they depend on what the loop was doing at each
  moment), so the constant part cancels but the spread does not: expect
  errors of **±100–200 ms**, worse when events follow each other quickly
  (waits pile up, §4.3).
- **Conditions:** Linux, latency timer 1 ms, profiler level 1, app not
  connected, one barrier as the only activity (up to 10 events per second).
  An experiment adds traffic (screens, feeder, lighting, app commands), which
  can only make the loop busier.

**Conclusion: V0.0.rc event timestamps have a resolution of the order of
100 ms, with outliers of several hundred.** Reaction times measured on
V0.0.rc should be read with that resolution, and not used for analyses that
need better.

## 7. Next

1. **Test the loop-load hypothesis (§4.2):** serial poll back to 20 ms, CAN TX
   period 10 ms, then rerun `micro` (`yield`, `sleep1_late`), a `report` and a
   trace with the same activity.
2. **Cut the work per barrier event (§4.1):** 15 ms to build one state line is
   the floor of every event. Decoding and the state frame without allocation
   or string formatting (ROADMAP 1.5).
3. **Run `micro` on a market Raspberry Pi Pico** with the same MicroPython
   build (ROADMAP 1.4): §4.6 confirms the slow basic costs are systematic.
4. **Measure PC → app** with the app connected (its own timestamp against the
   PC read), the last unmeasured share.
5. **Same activity script for every session**, written in §1, so reports can
   be compared directly.
6. **ROADMAP:** CAN loss (1.1), PC timestamps (1.2), timestamp uncertainty
   (1.3) and slow basic operations (1.4) updated with these numbers; event-loop
   load from polling tasks (1.6).
