# Bench: user guide

How to measure the real-time behaviour of the rig with the bench tools: what
to deploy, which commands to run, in which order, and where the results go.
How the bench works inside, what each principle and test means, and what is
implemented or still planned: [`bench_design.md`](bench_design.md).

What the bench can measure today (phase 1):

- **T1 `micro`**: the cost of basic operations on MAIN (an empty call, a SPI
  read, a CRC, building a V2 frame...), once per firmware build.
- **`reset` → activity → `report`**: latency statistics on MAIN under real
  traffic (CAN wake-up, callback time, serial wait, RX losses).
- **`trace`**: the stages one event goes through on MAIN, with MAIN's ticks.

It cannot yet measure end-to-end latency with a common timebase, inject
events, or measure the peripherals' internals (results of peripherals only
reach the PC if their USB REPL is open; see *Limits* below).

All commands run from `micropython/`, in the `bb_mpy` conda
environment ([boards guide, section 1](boards.md#1-install-the-board-tools-once-per-computer)
to install it).

---

## 1. The rig

The bench talks to MAIN over the same link as the app: the FT230X on the MAIN
board, wired to RP2040 UART0, 921600 baud. **The app must be closed** during a
bench run.

Results are printed by each board on its own USB REPL, read passively by
`bench_pc.py` (opening a REPL with pyserial does not stop the program, unlike
`mpremote`). `tools/bench_rig.json` lists the ports:

```json
{
  "uart": {"port": "/dev/serial/by-id/usb-FTDI_FT230X_...", "baud": 921600},
  "repl": {"MAIN": "/dev/serial/by-id/usb-MicroPython_Board_in_FS_mode_..."}
}
```

- `uart`: the FTDI link to MAIN.
- `repl`: role → USB REPL of every board connected during the run. Results are
  collected only from these. The committed file lists MAIN only, which is the
  rig used so far.

Edit the port names for your PC (`ls /dev/serial/by-id/`). Close every program
holding one of these ports (Thonny, mpremote, terminals, the app) before
running `bench_pc.py`.

## 2. Deploy in bench mode

```sh
python tools/deploy_module.py --role ALL --bench --clean
```

`--bench` copies `libs/bb_bench.py` and writes `bench.json` on each board
(from `tools/bench.json`, or `--bench-config <file>`). `--role ALL` asks you to
move the USB cable from board to board. `--clean` removes files left by older
deploys, so nothing unexpected can be imported.

`bench.json` fields:

| Field | Committed value | Meaning |
|---|---|---|
| `enabled` | `true` | bench on |
| `echo_rx` | `null` | per-frame CAN print on the REPL. `null` keeps the production setting (off), so the bench measures what runs in experiments. `true`/`false` force it |
| `profile_level` | `1` | profiler level during the bench (0 watchdog, 1 statistics, 2 trace) |
| `results` | `"repl"` | MAIN only: print results on the USB REPL (`repl`) or send them on the UART (`uart`) |
| `trace_len` | `256` | size of MAIN's timeline buffer (16–4096 entries) |
| `mark_pin`, `sync_pin` | `null` | reserved for GPIO timing (not implemented) |

Plug in MAIN only, open its REPL and soft-reset (Ctrl-D). Expect:

```
[boot] role=MAIN entry=main_module instance=0 schema=1
[boot] build=1a2b3c4d git=v0.0.rc deployed=2026-12-01T15:40:00Z mpy=1.28.0
[boot] profiling level=1 (stats) alert=1000ms stats=10000ms
[boot] bench on v1 echo_rx=None prof=1 results=repl trace=256
```

Close the REPL afterwards (or leave `bench_pc.py` read it: it is in the rig
file).

**Bench builds differ from production builds.** A bench deploy adds
`bb_bench.py`, so its build id is not the production one, even from the same
commit. Every other file is identical: compare `deploy_files.json` of the two
deploys to check.

## 3. FTDI latency timer

`bench_pc.py` asks the driver for low-latency mode when it opens the port
(`latency_timer` = 1 ms on Linux). Check it once:

```sh
cat /sys/bus/usb-serial/devices/ttyUSB0/latency_timer    # expect 1 while bench_pc.py runs
```

If it stays at 16, install `pc_app/udev/99-beatbox-ftdi.rules` (instructions
in the file). On Windows and macOS this is not handled
([ROADMAP](../../ROADMAP.md)): every PC-side delay then includes up to
16 ms of driver buffering.

## 4. Run

Every command except `calib` prints MAIN's version first (`MAIN build … (git …, MicroPython …)`)
and writes a JSON report in `bench_results/` (see §5).

**4.1 Check the control channel**

```sh
python tools/bench_pc.py info     # "#B OK INFO ..." : '!B' lines reach the bench, not V2/CLI
python tools/bench_pc.py nodes    # boards answering HELLO, with their build (16 bits)
```

`nodes` expects FEEDER, IR_BARRIER, SCREEN_LEFT, SCREEN_RIGHT and LIGHTING
(`--expect` to change). Some replies are lost today: the replies all leave at
once and overflow MAIN's CAN receive buffers. Run it two or three times before
concluding a board is missing. To look on the bus: HELLO request `0x3E9`,
FEEDER reply `0x32F`.

**4.2 Cost of basic operations (T1), once per build**

```sh
python tools/bench_pc.py micro
```

With only MAIN's REPL in the rig file, `micro` runs on MAIN only. It blocks
MAIN's event loop on purpose (any `[lat]` alert attached to its report is an
artefact) and clears the profiler statistics when it ends: run it before a
`reset`/`report` window, never inside one.

**4.3 Statistics under real activity**

```sh
python tools/bench_pc.py reset
#   ... activity: barrier breaks ...
python tools/bench_pc.py report
```

Write down the activity (what, how many, how long): two reports are only
comparable with the same activity.

Read a report with these two rules:

- `n`, `avg`, `max` and the histograms cover **only the last profiler window**:
  MAIN prints and resets its statistics every 10 s (`stats_ms` in
  `libs/profile.json`). Keep the activity inside the 10 s before `report`, or
  read the `[prof]` lines printed on MAIN's REPL during the activity.
- `over` (samples above threshold) and the `RX` counters (`messages`,
  `dropped`, `overflows`) count since the last `reset` or reboot.

**4.4 One event, stage by stage**

```sh
python tools/bench_pc.py trace --wait 5                 # break the IR barrier during the 5 s
python tools/bench_pc.py trace --send "STATUS FEEDER"   # only with CLI_MODE = True on MAIN
```

One stimulus per trace: the timeline has no request numbering. The stages are
`SER_RX`, `INTENT`, `CAN_TX`, `CAN_RX`, `CAN_DISP`, `EVT`, `SER_TXQ`, `SER_TX`
([design](bench_design.md#6-hooks)); `t` is MAIN's tick in µs.

**4.5 Runtime switches**

```sh
python tools/bench_pc.py set ECHO 1 --target MAIN   # per-frame CAN print on (measures its cost)
python tools/bench_pc.py set ECHO 0 --target MAIN   # back to the production setting
python tools/bench_pc.py set PROF 2                 # profiler level, all boards
```

**4.6 Back to production**

```sh
python tools/deploy_module.py --role ALL
```

A deploy without `--bench` removes `bench.json`. `bb_bench.py` stays on the
board but is never imported; add `--clean` to remove it.

## 5. Results

Reports land in `micropython/bench_results/<date>-<time>_<test>.json`.
That folder is a scratch area: don't commit it (it is not in `.gitignore`
yet). Each report records:

| Section | Content |
|---|---|
| `meta` | test, date, PC repo revision (`git describe --tags --dirty`), host, Python and pyserial versions |
| `boards` | MAIN: `build`, `git`, `deployed`, `mpy` (from `INFO`). Peripherals: `build16`, the first 4 hex digits of their build (from `nodes`) |
| `rig` | the rig file used |
| rest | MAIN's reply line, the parsed result lines, and `[lat]` alerts printed during the run |

A measurement session is kept in the repository, in
[`tests_and_measurements`](../../tests_and_measurements/README.md):
copy the JSON files to the session's `raw/` folder and fill its analysis.
**Check before copying** that every report of the session has the same MAIN
`build` and the same PC `git`: a report from another build belongs to another
session.

## 6. Limits to keep in mind while measuring

- **The PC timestamps the behavioural events**, not MAIN: the V2 state frame
  carries no time. The bench measures MAIN's internal delays; the delay from
  MAIN to the PC (UART, FTDI, USB, the app) is not measured yet.
- Peripheral results only reach the PC if their REPL is in the rig file.
  `nodes` still lists every peripheral: HELLO replies travel over CAN.
- `print` costs depend on whether a program reads the REPL: `micro` measures
  the bench condition (REPL read). To measure MAIN with its USB unread, use
  `"results": "uart"` and `bench_pc.py --no-repl`.
- `calib` (T0) needs a jumper between the FTDI's TX and RX, which the MAIN
  board does not allow: its results on this rig are meaningless.
- `micro` gives per-call averages from tight loops; tails come from `report`
  and `trace`.
