# Roadmap

> **Public copy.** This file comes from the ICM development repository at tag
> `V0.0.rc` (commit `d739cb2`, `ROADMAP.md`); only paths and links were adapted to this
> repository's layout. It is the developers' list of known issues and planned work.
> The beginner README it mentions is not part of the tag (see [CHANGELOG](CHANGELOG.md), known issues);
> in this repository `pc_app` pins beatbox-protocol to one commit (item 2.3 describes the unpinned upstream install).

Known issues and planned work, as of V0.0.rc. Each item says what is wrong or
missing, why it matters, and where the evidence is. Items are grouped by
theme and ordered by priority inside each group; the first group matters most
for the data.

When an item is done, remove it here and say so in the commit message. When a
measurement or validation finds a new issue, add it here with a link to the
result in [`tests_and_measurements`](tests_and_measurements/README.md).

The next work is section 0, in this order: 0.1 (one animal per box), 0.2
(stage chains), then the critical timing items of section 1, then naming
(0.6), the installation items 0.4, and stage customization 0.3, which is
still being designed.

---

## 0. Next: a flexible, beginner-friendly app

Goals: a biologist with no programming background can install and run the app
from the [README](README.md) alone (done for the current app); each researcher
can adapt the stages to their experiment (0.3); and any sequence of stages
can be run, from one stage to N (0.2).

**0.1 One animal per box.** The startup dialog asks for the animal
information (name, weight, box, sex, light cycle) once, and the same
`SubjectInfo` is given to every box of the window (`gui/app.py`, `main`). With
`--n-devices 2` or more, every box writes the same animal and box number in
its session files and session folder names. Data from multi-box sessions is
therefore mislabelled.
Fix: animal information per box, entered in each box's panel (the
*Animal Information* group already exists, read-only) and required before
*Start Experiment*. Until then the README tells users to run one app per box.

**0.2 Stage chains.** Today the order is fixed (`_STAGE_SEQUENCE` in
`pc_app/beatbox/experiment_managers/registry.py`: S1 → S2 → S3 → S3.1 → S4),
and the startup dialog offers one stage or `All`. Agreed design:

- The chain is a list of steps in the experiment's `experiment.cfg`, for
  example `stages = S1, S2_easy, S2_hard, S4`. The startup dialog shows it and
  lets the user edit it; it is saved with the experiment, written in the
  session CSV, and the same for every box of the window.
- Each step is a named section with a `type`, so a stage type can appear
  several times with different settings, and a section only lists what
  differs from the type's defaults (this also removes the "copy all S2
  parameters" FIXME in the default `experiment.cfg`):
  ```ini
  stages = S1, S2_easy, S2_hard
  [S2_easy]
  type = S2
  learning_threshold = 0.55
  [S2_hard]
  type = S2
  learning_threshold = 0.7
  ```
- An **experiment runner**, above the experiment managers, owns the list:
  creates each step's manager, listens for the end of the stage, logs the
  transition in the CSV, starts the next step, stops cleanly after the last.
  The device widget only displays the current step. It replaces
  `transition_stage`, `_STAGE_SEQUENCE` and the `All` option.
- A chain runs in one sitting, possibly over several days, without the app
  stopping. Resuming a chain after a restart is not planned.
- Stages end as today (their own criterion). No restriction on combinations:
  any order of any stages, one to N steps. Assumptions a stage makes about
  the previous one, found while implementing, are listed here.
- Documentation to update afterwards: README sections 3–5, the app guide.

**0.3 Stage customization (to be designed).** Researchers will not run the
same experiment; they must be able to change what a stage does, not only its
parameters. Direction, not decided:

- Write down the **contract of a stage**: what it receives (configuration,
  hardware, signals), what it must emit (end of stage, trial data, CSV rows),
  what it may touch. The stages were written with implicit assumptions
  (trial counting, performance windows, call order, inherited behaviour) that
  this exercise should surface.
- **customization_tutorial**: a set of instructions for an LLM, given with the
  stage files (or the whole `pc_app` folder), so that it modifies them
  correctly and returns whole files. Relies on the contract.
- A **library of helper functions** (show patterns, wait for the tunnel,
  deliver a reward, score a touch, check a learning criterion…) so a stage
  is a short sequence of phases calling them, instead of overriding methods
  along the S1 → S2 → S3 → S3.1 → S4 inheritance chain. This likely means
  replacing inheritance with composition.

**0.4 Installation and launching.**

- Add `git` to `pc_app/environment.yml` and `micropython/environment.yml`
  (today the README installs it separately, and `pip` needs it for
  beatbox-protocol).
- A double-click launcher per OS (`.bat` on Windows, `.command` on macOS,
  `.sh` on Linux) that activates the environment and starts the app, so the
  terminal is only needed for installation and updates.
- Later, a pip package installable without cloning:
  `pip install "git+<repository URL>#subdirectory=pc_app"`. `pc_app`
  is already a package with its dependencies and the `beatbox` command, but
  it only works installed in place (`pip install -e`): a normal install
  leaves out the default `experiment.cfg` and the `config_specs/` files (no
  package data declared). The user still needs Python ≥ 3.11 or conda.

**0.5 Problems found while writing the README.**

- The config specs accept the pattern letter `d`, which has no pattern in
  `PATTERN_LUT`: the app fails when it has to display it.
- S4 has no end criterion (`_update_experiment_status`: "TODO: add condition
  for S4 and experiment end"); it runs until stopped.
- Changing `n_trials` from the GUI during S2–S4 changes the end criterion but
  not the size of the response history (set when the config is loaded): in
  S3 and later, raising it makes the stage impossible to complete.
- A misspelled parameter name in `experiment.cfg` is not reported; the default
  value is used silently.

**0.6 Naming.** The code and docs speak of "V2", "V3", `bbv2` and "Arduino",
references to earlier generations that mean nothing to a new user or
maintainer. Drop them: the previous generation becomes "the prototype", this
one the Beatbox (v1, the open-source version). Covers code names
(`bb_v2_*`, `V2WireCodec`, "V2 mode"), docs and the protocol names on both
sides.

---

## 1. Timing and data integrity

**1.1 CAN frames are lost on MAIN.** The MCP2515 holds two received frames;
MAIN only drains them when its RX task runs, which was 28 ms after the
interrupt on average in V0.0.beta. Bursts overflow silently: 2–3 overflows in
every V0.0.beta report, 3 of 5 HELLO replies seen. A lost frame can be a lost
behavioural event. Still present in V0.0.rc: 1 overflow in 54 frames, 4 of 5
HELLO replies.
Next: drain the MCP2515 from `micropython.schedule` on the INT
edge; this needs an SPI-busy guard (a soft IRQ could fire mid-transaction) and
an IRQ-safe ring (`micropython.RingIO`).
Evidence: [V0.0.beta report §1, §4](tests_and_measurements/bench_2026-11-18_v0.0.beta/bench_report.md),
[V0.0.rc analysis §4.5](tests_and_measurements/bench_2026-12-04_v0.0.rc/README.md).

**1.2 Behavioural events are timestamped by the PC.** The V2 state frame has no
time field, so every delay between the sensor and the app ends up in the
reaction times (V0.0.rc, measured on 47 events: 46 ms median, 222 ms worst
on MAIN after the frame is read, plus the interrupt wait; budget 5 ms). Decision to take: keep V2 and push the latency and jitter under budget,
or add a timestamped event channel (MAIN stamps at CAN arrival,
`CanManager.rx_t_last`). The second needs a protocol change; HARP is one
option ([design study](micropython/doc/harp_migration.md)).

**1.3 State the timing uncertainty of event timestamps.** Stated for V0.0.rc
in the [V0.0.rc analysis §6](tests_and_measurements/bench_2026-12-04_v0.0.rc/README.md):
resolution of the order of 100 ms, outliers of several hundred, almost all
on MAIN; MAIN → PC varies by ≤ 1.5 ms. Not yet measured: the interrupt wait
per event and the PC → app share (app connected). Restate it for every
version.

**1.4 Basic operations look several times slower than expected.** In
V0.0.beta an empty call took 15.5 µs but one `is not None` test 136 µs; a
2-byte SPI read 306 µs (≈ 3 µs on the wire); a 27-byte UART write 1.5 ms. If
MAIN is slowed down globally, the factor applies to everything. V0.0.rc gives
the same numbers to within 1 %, at 125 MHz (`INFO freq`): the cause is
systematic.
Next: run the same `micro` items on a **market Raspberry Pi Pico (RP2040)** with the same
MicroPython build. Same numbers: the cause is not the Beatbox PCB (look at
MicroPython, flash cache, interrupts). Pico much faster: look at the board
(clock, flash chip, interrupt load).

**1.5 Event path allocates and formats strings.** About 0.9 KB per CAN frame
in V0.0.beta; a collection costs ~19 ms. V0.0.rc collects at idle points,
which avoids most collections mid-event but not their cause. Next:
preallocated events, no `list(data)`, no f-strings, V2 state frame without
string formatting.

**1.6 The event loop is saturated by polling.** In V0.0.rc a loop round trip
takes 24.5 ms (V0.0.beta 18.4) and the 5 ms serial task runs every ~24 ms.
Hypothesis: the periodic tasks (CAN TX every 2 ms, RX safety wake every
10 ms, serial every 5 ms, idle-GC check every 100 ms) fill the loop at the
current basic costs; shortening the serial poll from 20 to 5 ms may have
made it worse. Next: rerun `micro` with longer periods to test it, then
replace polling by waking on data (`asyncio.StreamReader` on the UART, the
MCP2515 interrupt for CAN TX completion).
Evidence: [V0.0.rc analysis §4.2](tests_and_measurements/bench_2026-12-04_v0.0.rc/README.md).

**1.7 FTDI latency timer on Windows and macOS.** The app only sets it on
Linux; elsewhere incoming bytes can wait up to 16 ms in the driver, and the
session CSV says `unknown`. Workarounds, none implemented:
- set it by hand (Windows: Device Manager → port → Port Settings → Advanced →
  Latency Timer, needs admin rights; macOS: driver configuration);
- MAIN pads each line to a full 62-byte FTDI packet, which the chip sends at
  once whatever the timer (prototyped, not kept);
- use FTDI's D2XX driver, which can set the timer from the app.

**1.8 CAN TX.** With equal priority, the MCP2515 sends the highest-numbered
pending TX buffer first, so two frames can be reordered. A failed send is
logged and dropped, without retry.

## 2. Protocol and versions

**2.1 Refuse incompatible versions.** The app compares its beatbox-protocol
version with MAIN's at the handshake (major.minor must match) and only warns.
Once the versioning rules below are followed, refuse to start an experiment on
a mismatch.

**2.2 Versioning rules for beatbox-protocol.** Write down in the package what
each version part means, for example: patch = no change on the wire; minor =
wire change, both sides must be updated together; major = incompatible
redesign. The compatibility check (2.1) relies on it.

**2.3 Both sides on the latest beatbox-protocol.** The app's dependency is not
pinned: a fresh install takes the latest commit; to update an existing
install, `pip install --force-reinstall --no-deps git+https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol.git`.
The firmware gets it from a git submodule, which always points to one commit:
`git submodule update --remote micropython/libs/beatbox-protocol`
before deploying moves it to the latest (commit the new pointer). The
handshake check (2.1) is the safety net when one side lags.

**2.4 Peripheral versions are not reported in experiments.** The app only
knows MAIN's build. Peripherals print theirs at boot, and send 16 bits of it
to the bench (`nodes`), but there is no version report over CAN in
production. Add one (all modules answer, MAIN forwards to the app), and log it
in the session CSV. Related: the app cannot know which pattern a screen
actually draws.

**2.5 `--protocol 3` (module commands).** The app can send `mod` frames; MAIN
acks them and does nothing. Implement in MAIN or remove from the app.

**2.6 No input levels after a reconnect.** MAIN sends the input state once
after the boot handshake, not after a reconnect without resetting MAIN: the
app doesn't know the inputs until one changes. Send the state frame after
every `RECEIVED`.

## 3. Firmware

**3.1 One MicroPython build for every board.** The boards run different
builds: the left screen a custom `v1.28.0-preview.27.g8fb848f3aa` ("Beatbox
Module RP2040", not in the repository), the right screen the
`ADAFRUIT_FEATHER_RP2040` v1.28.0 release committed in `micropython/`.
The right screen ran out of memory at boot where the left one didn't. Choose
one build, commit it (or its build recipe), reflash every board, and record it
in the deploy notes. The boot line `mpy=` shows what each board runs.

**3.2 Precompile to `.mpy` with `mpy-cross`.** MicroPython compiles every `.py`
on the board at import, which costs RAM (the cause of the screen
`MemoryError`) and boot time. Deploying `.mpy` files avoids it. The build id
must then hash what is deployed.

**3.3 The screen firmware keeps its own copy of the pattern table.**
`screenmodule.py` defines `ScreenPattern` locally instead of importing
beatbox-protocol, to save RAM (commit marked TEMPORARY). The two tables must
be kept identical by hand until 3.2 allows the import again.

**3.4 Data recorded before the screen pattern fix.** Before V0.0.rc the
screens used a different pattern numbering from the app's, so some requested
patterns were drawn as other ones. Sessions recorded with that firmware have wrong
stimulus information for the patterns concerned; list them and mark them.

**3.5 Deploy tool checks the firmware.** `deploy_module.py` could read
`os.uname()` on the board and warn when it is not the expected build (3.1).

**3.6 Deploy-time switches are source edits.** `DEBUG` and `CLI_MODE` in
`main_module.py` are changed by editing tracked source; the UART pins are
hardcoded there too. Make them deploy options (written in a JSON file like
`bench.json`).

**3.7 Deferred SD card logging on MAIN.** Log events on MAIN's SD card when
the bus and the link are idle, as a record independent of the PC. Blocker:
on MAIN, `SD_CD` and `CAN_MISO` are both GPIO 8 (`libs/bb_pin_map.py`).

**3.8 No supervision of the peripherals.** The `RESET` command is parsed but
only prints; the heartbeat task is disabled. A dead or rebooted peripheral is
not detected. Also no CAN bus error detection reported to the host.

**3.9 Feeder comments disagree with the code.** `modules/feeder.py` says a
reward turns the disc by a twentieth of a revolution, but
`REWARD_REV_FRACTION = 1 / 25`; `MAX_REWARD_ATTEMPTS = 20` is described as one
full revolution, which is 25 steps at 1/25. Find out which is intended, then
fix the comment or the value.

**3.10 To confirm.** The IR barrier module configures one line
(`IR_BARRIER_LINES = (1,)`) while the V2 map has two tunnel lines.
`NOSEPOKE_MODULE_DRIVES_FOOD_WELL = False` leaves a deployed nosepoke module
unused; the nosepoke is not on the current rig and is untested.

## 4. Application

**4.1 Experiment config.** Nothing tells the user when the package default
changes after an experiment's `experiment.cfg` was created from it. The
section layout changes with the stage chains (0.2).

**4.2 Plots** of the session in the app.

## 5. Bench and validation

**5.1 Bench tooling.** Stagger the HELLO replies per module (as `SCAN` does);
make MAIN's `report` independent of the 10 s profiler window.

**5.2 Bench phases 2–5.** PING and clock offsets, per-hop round trips (T2–T4),
INJECT and bursts (T5–T7), periodic jitter and interference (T8–T10), GPIO
mark/sync, `compare` with regression thresholds.
[Design §8](micropython/doc/bench_design.md#8-test-catalogue).

**5.3 Logic analyzer validation** of the board ticks (CAN RX, UART TX on GP0).

**5.4 Several full rigs at once.** Validation so far uses one full rig and a
bare MAIN. Two full rigs on one PC test the app and two CAN buses under load.

**5.5 `bench_results/`** is a scratch folder that is not in `.gitignore`.

## 6. Repository

**6.1 Project templates.** The IRIS request ID in the root `README.md`,
`01_requirements/projectRequirement.md`, `02_CAD_files`, `05_BOM`,
`06_pictures` are still the RnD template.

**6.2 Old scripts.** `micropython/timing_benchmarking/` and
`can_test.py` predate the bench and are not maintained.
