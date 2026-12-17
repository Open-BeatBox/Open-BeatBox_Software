# Rig validation: V0.0.rc

Checks on real hardware of the changes made between V0.0.beta and V0.0.rc.
The host test suites cover their logic; these checks cover what only the rig
shows. Timing is not validated here but in the
[V0.0.rc bench session](bench_2026-12-04_v0.0.rc/README.md).

> **To fill.** Result: ✓ as expected, ✗ not as expected (say what you saw),
> – not tested (say why). A ✗ either gets fixed before the tag or goes to the
> [ROADMAP](../ROADMAP.md) as a known issue, with a link back here.

## Conditions

| Item | Value |
|---|---|
| MAIN build / git / MicroPython (same row, or MAIN's boot line) | build=5e4a81a4m, git=V0.0.rc-dev, mpy=1.28.0 |
| Peripheral builds (boot lines) and MicroPython versions | IR_BARRIER 7ed4, LIGHTING 4c28, SCREEN_LEFT 2d34, SCREEN_RIGHT 2d34, FEEDER 2d22 |
| Every board deployed from the same commit, with `--clean`? | yes but without --clean|
| PC OS, kernel (`uname -r`) | Linux 6.8.0-149-generic|
| Rigs | one full rig (MAIN + FEEDER, IR_BARRIER, SCREEN_LEFT, SCREEN_RIGHT, LIGHTING) and one bare MAIN as a second box |

**Not covered:** several full rigs at once. Checks involving two boxes use the
full rig plus a bare MAIN board, which exercises the app's multi-box handling
and the serial links, not two CAN buses under load.

Setup for every check: deploy all boards from the same commit
(`micropython/tools/deploy_module.py --role ALL --clean`), start the app
(`beatbox`), connect, select an experiment folder.

## Results

### Versions

| # | Check | Result | Notes |
|---|---|---|---|
| V1 | Each board prints `[boot] build=… git=… deployed=… mpy=…` at boot; boards deployed from the same commit and role show the same build | OK| |
| V2 | Connecting logs `Versions: app …, beatbox_protocol …; MAIN build …, beatbox_protocol …, MicroPython …` with MAIN's real values | OK| |
| V3 | A session CSV has that `Versions:` row and the `FTDI latency timer` row | OK| |
| V4 | No protocol mismatch warning when app and MAIN are up to date | OK| |

### Hardware panel and screens

| # | Check | Result | Notes |
|---|---|---|---|
| H1 | Each output checked alone + *Send Set Command*: the indicator of **that** control lights, no other | OK| |
| H2 | Left screen, each pattern code drawn as expected: `0x0` black, `0x1` white/black every 200 ms, `0x2` horizontal lines, `0x4` vertical lines, `0x6` grid, `0x8` diagonals top-right → bottom-left, `0x9` top-left → bottom-right, `0xF` white | OK| |
| H3 | Same on the right screen | OK| |
| H4 | One S2 trial: the screens show the patterns `experiment.cfg` asks for | OK| |
| H5 | Both screens boot without `MemoryError` | OK| |

### Serial link and handshake

| # | Check | Result | Notes |
|---|---|---|---|
| S1 | Reset MAIN and press Connect within 1–2 s: handshake waits, succeeds, outputs respond | OK| |
| S2 | Close and reopen the app without resetting MAIN, Connect: succeeds in under a second| OK| |
| S3 | Connect with MAIN unpowered or a wrong port: fails after ~10 s with an error | OK| |
| S4 | Closing the app while connected returns within ~1 s, with no *connection lost* dialog | OK| |
| S5 | Toggle outputs, restart the app without rebooting MAIN, toggle again, then a full S2 session: no `Seq mismatch`, `No ack from MAIN` or `matches no frame` in the log | OK| |
| S6 | Full S2 session: count of `Dropped invalid line` in the log = 0 | OK| |
| S7 | Toggling every output gives no `MAIN reported an error` | OK| |

### Lost connection

| # | Check | Result | Notes |
|---|---|---|---|
| L1 | Unplug MAIN's USB during an experiment: within ~1 s one *Serial connection lost* dialog naming box and port; card shows *Disconnected*; no further dialogs | OK| |
| L2 | That session's CSV ends with an `ERROR` row `Serial connection lost: … Experiment stopped.` then `Experiment ended.` | OK| |
| L3 | Plug back, *Refresh*, *Connect*: works, an experiment can start again | OK| |
| L4 | Same with MAIN's power switched off | N/A| No possible on this rev |
| L5 | Press MAIN's reset while connected: one *MAIN restarted* dialog, experiment stopped and marked in the CSV | OK| |
| L6 | Two boxes (full rig + bare MAIN), unplug one: the other keeps running | N/A| No second rig|
| L7 | Hang MAIN (Ctrl-C in its REPL) and toggle an output: dialog ~30 s later | OK| |
| L8 | Full S1 and S2 sessions: no spurious *no reply from MAIN* | OK| |

### Experiment configuration

| # | Check | Result | Notes |
|---|---|---|---|
| C1 | Select a new, empty experiment folder: `<experiment>/experiment.cfg` created, equal to the package default, spinboxes show it | OK| |
| C1b | Start: a session folder `<date>_<time>_<animal>_<box>` appears in the experiment, with a read-only `experiment.cfg` copy and the CSV files. Stop, Start: a second session folder. With `All`, the next stage writes in the same session folder | OK| |
| C2 | Change n_trials and ITI in the GUI: saved in the experiment's config; the package `pc_app/beatbox/config/experiment.cfg` unchanged (`git status`) | OK| |
| C3 | Edit the experiment's config by hand, restart, select the experiment: GUI and session use the edited value | OK| |
| C4 | S1 and S2 sessions: CSV has the `Config used` row (all values + path); a spinbox change mid-session adds a `Config changed from the GUI` row | OK| |
| C5 | Broadcast *Set folder* on two boxes: both show the experiment's values, Start enabled once connected; started together, each box gets its own session folder | OK| |

### MAIN behaviour after the performance changes

| # | Check | Result | Notes |
|---|---|---|---|
| P1 | Full S2 session: touches, rewards, patterns, lights behave as before | OK| |
| P2 | MAIN's REPL open during a session: no line per CAN event (mirror only with `DEBUG`) | OK| |

### FTDI latency timer (Linux)

| # | Check | Result | Notes |
|---|---|---|---|
| F1 | No udev rule installed; `latency_timer` before connecting = ___ | N/A| |
| F2 | After Connect: log says `FTDI latency timer of /dev/ttyUSB0: 1 ms`, sysfs reads 1 | OK| |
| F3 | Session CSV row `FTDI latency timer: 1 ms` | OK| |
| F4 | Two boxes: each port at 1 ms | N/A| No multiple boxes rig|
| F5 | Windows, if used: warning logged, CSV row `unknown (…)`; Device Manager value: ___ ms | N/A| TODO|
