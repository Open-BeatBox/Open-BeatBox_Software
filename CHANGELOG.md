# Changelog

## V0.0.rc — release candidate (source tagged 2026-12-09)

**Source.** ICM development repository (`burguiere_beatbox`, folder
`04_code/`), commit `d739cb2e27d4a34e2d4f709d5b1369927a6831e6`, annotated tag
`V0.0.rc` (9 December 2026): "V0.0.rc, ready for extensive testing, before
improving roadmap items".

**Status.** Release candidate, intended for the new (final) circuit boards.
The maintainers of this repository have not yet validated it on those boards.
The developers' rig checks are in
[`tests_and_measurements/rig_validation_v0.0.rc.md`](tests_and_measurements/rig_validation_v0.0.rc.md).

**Previous public state.** Release `biorxiv-v1` and the commits after it on
`main`, which correspond to the development repository at commit `68f3e31`
(6 October 2026) plus edits made in this repository. 67 development commits
separate the two. Hashes below are those of the development repository.

### What changes for users

Application (`pc_app`)

- **Experiment and session folders.** *Select Folder* now takes the
  **experiment** folder. Its settings are `<experiment>/experiment.cfg`,
  created from the package default the first time; changes made in the GUI
  are saved there and no longer rewrite the package default. Each *Start*
  creates `<experiment>/<date>_<time>_<animal>_<box>/` with a read-only copy
  of `experiment.cfg` and the CSV files (`8fab802`, `2a5a068`).
- **Session files say what produced them.** Rows `Config used` (every value
  and the file it came from), `Versions:` and `FTDI latency timer` at the
  start; `Config changed from the GUI` when a value is changed mid-session
  (`8fab802`, `71473db`, `fdfcd93`).
- **Versions at the handshake.** `MAIN` reports its `beatbox-protocol`
  version, the build id of the code deployed on it and its MicroPython
  release; the application logs them and warns when the protocol major.minor
  differs from its own (`71473db`).
- **Handshake confirmed both ways.** `MAIN` repeats
  `ready:handshake(status=WAITING,…)` until it has received the application's
  `ready`, then answers `status=RECEIVED`; the application succeeds only on
  `RECEIVED`, with a 10 s deadline (`b6ca177`, `8de2a2d`). Sequence numbers
  now agree between the two sides, so sessions no longer log a
  `Seq mismatch` after every handshake or `Received ACK for unknown message`
  for every ack (`3ad76e0`). The serial reader no longer stops on a late
  handshake frame or an unparsable line (`2b2daca`), and `MAIN` rejects a
  malformed `set:` frame instead of acknowledging it (`2578f15`).
- **Lost connection is reported.** Unplugging `MAIN`, a restart of `MAIN`, or
  30 s without a reply stops the experiment, writes an `ERROR` row in the
  session CSV and shows one dialog naming the box and the port (`56dc67b`,
  `0b088ef`, `2b2daca`).
- **Hardware panel.** Each actuator indicator now shows the state of its own
  output; screen indicators were shifted by two bits (`b9cb54a`).
- **Linux: FTDI latency timer** set to 1 ms on connection, without root, and
  recorded in the session CSV. Not handled on Windows and macOS: the
  application warns and records `unknown` (`fdfcd93`).
- **Command line.** Entry point is `beatbox.gui.app:main` (`e66c627`). New
  `--protocol {2,3}`; 3 is not implemented by the `MAIN` firmware and the
  application says so (`a17ce7e`, `a6b14a9`). Removed, because they were
  ignored or crashed: `--pins-config-file`, `--n-trials`,
  `--inter-trial-interval`, `--from-config-file` (`8fab802`).
- Configuration errors name the file and the parameters (`7132cc8`).
- `--n-devices 2` or more records the same animal for every box: run one
  application per box until this is fixed (`a9a144d`,
  [ROADMAP 0.1](ROADMAP.md)).

Firmware (`micropython`)

- **Deployment is role-driven and the tool moved.**
  `micropython/deploy_module.py` is now `micropython/tools/deploy_module.py`:
  `python tools/deploy_module.py --role ALL --clean`. Every board runs the
  same `main.py` and keeps its role in `board_id.json`; left and right
  screens differ only by that role (`75ef4bf`).
- **Every board records what it runs.** `deploy.json` holds a build id (hash
  of the files copied to the board) and the git revision; boards print them
  at boot (`5efdb02`).
- **IR barrier.** A break shorter than 10 ms no longer leaves the barrier
  reported as broken (`56eb23d`). The protocol document now describes the
  payloads the code sends: `BARRIER_STATUS` = `[mask, last_line]`,
  `BARRIER_EVENT` = `[line, state]` on both edges, 10 ms debounce
  (`31475df`).
- **Screens draw the pattern code sent by the application** (`412e6a9`).
  Before this version the screens used a different numbering from the
  application's for some patterns: sessions recorded with the earlier
  firmware have wrong stimulus information for the patterns concerned
  ([ROADMAP 3.4](ROADMAP.md)).
- **CAN reception** reworked: interrupt-driven, two-stage, with loss
  counters, and an allocation-free MCP2515 driver that also fixes extended
  frames in accept-all mode (`050a292`). Modules answer a `SCAN` after a
  delay that depends on their ID, so replies no longer overflow `MAIN`'s
  buffers (`9447ad6`).
- **`MAIN`** no longer prints every CAN event on its USB REPL unless `DEBUG`
  is set, writes queued lines back to back, polls the UART every 5 ms and
  collects garbage when the links are idle (`b044caf`, `14fdf89`, `d8dd4a8`).
- **Bench mode** for timing measurements: `deploy_module.py --bench`,
  `tools/bench_pc.py`, [`micropython/doc/bench.md`](micropython/doc/bench.md)
  (`99eed79` and following).
- `beatbox-protocol` moves from `fbb6d08` to `30049d8` (0.2.1, table-driven
  CRC-8) (`1f22fdc`). The `bb_mpy` environment now installs `mpremote`
  (`10bbc66`).
- Removed: `micropython/timing_benchmarking/` (`8abc182`).

Documentation brought from the development repository: `ROADMAP.md`,
`CONTRIBUTING.md`, `micropython/doc/` (boards guide, host link, bench guide
and design, HARP study), `pc_app/doc/README.md`, and the measurement reports
in `tests_and_measurements/`. `ARCHITECTURE.md` is the development
repository's `04_code/README.md`.

### What changes in this repository

- **Libraries are submodules again.** `microPython_MCP2515` and the PCA9955B
  driver were kept here as plain folders. They are now the submodules the
  development repository uses, at its pinned commits:
  `github.com/zajili/microPython_MCP2515` at `cec3016` and
  `github.com/zajili/microPython_PCA9955B` at `6ed4d29` (the folder
  `micropython/libs/CircuitPython_PCA9955B` becomes
  `micropython/libs/microPython_PCA9955B`). Clone with
  `--recurse-submodules`.
- `pc_app/pyproject.toml` keeps this repository's pin of `beatbox-protocol`,
  moved to `30049d8`, the commit of the firmware submodule. The development
  repository leaves it unpinned.
- `.gitattributes` from the development repository (LF line endings for
  source files).
- **The `MAIN` pin-map changes made in this repository on 2 December 2026
  (pull request #10) are not in this version.** `bb_pin_map.py`,
  `beatbox_module.py` and `can_manager.py` are the development repository's
  files, unchanged, so that boards deployed from here get the same build ids
  as the developers' boards; `tests/test_main_pin_map.py`, which tested those
  changes, is removed with them. See the first known issue.
- For the same reason `libs/bb_ticks.py` is the development repository's
  file: the `perf_counter` change made here for Windows hosts is not in this
  version (third known issue).
- Not copied: the raw bench data (`07_tests_and_measurements/*/raw/`,
  `trace_analysis.py`, `micropython/bench_results/`).

### Known issues

1. **`MAIN` pin map and the final `BB_RPI_shield_V1` board.**
   `MainModulePins` in `micropython/libs/bb_pin_map.py` is unchanged since
   October 2026 and disagrees with the final shield netlist (electronics
   commit `3732b3d`, 4 December 2026: "RTC I2C_SCL pin moved to IO11. user
   button is now on IO9") for five signals:

   | Signal | `bb_pin_map.py` (V0.0.rc) | Final netlist | Used by the firmware? |
   | --- | --- | --- | --- |
   | `USER_LED` | GPIO29 | GPIO27 (D203); GPIO29 is a resistor divider | yes: switched on at start, so D203 stays off and GPIO29 is driven as an output |
   | `USER_BTN` | GPIO11 | GPIO9; GPIO11 is the RTC SCL | no (only the `GENERIC` role reads it) |
   | `RTC_I2C_SDA` | GPIO9 | GPIO10 | no |
   | `RTC_I2C_SCL` | GPIO10 | GPIO11 | no |
   | `SD_CD` | GPIO8 | GPIO12; GPIO8 is `CAN_MISO` | no ([ROADMAP 3.7](ROADMAP.md)) |

   The CAN SPI pins, chip select and interrupt, the SD card SPI pins, the CAN
   LED and the UART to the host agree with the netlist. The MCP25625 `STBY`
   (GPIO16) and `RESET` (GPIO18) lines are not driven by the firmware; the
   board holds them with 10 kΩ resistors (`STBY` to ground, `RESET` to
   3.3 V). The values of pull request #10 came from the earlier netlist and
   are also wrong for the final board for `RTC_I2C_SCL` (GPIO9) and
   `USER_BTN` (GPIO11). Not patched here: to be settled with the developers.
2. **Module boards.** Two unused names point at GPIO29, which is the same
   resistor divider on every board: `ScreenPins.LCD_CSS` (the netlist has the
   LCD `CCS` line on GPIO26) and `IRBarrierPins.IO_29`. All pins the module
   firmware uses agree with the board netlists.
3. **Host tests on Windows.** The firmware host tests are written for Linux
   and macOS: on Windows most cannot be imported (`os.uname`), and two more
   fail for host reasons (text-mode line endings; a coarse clock in
   `bb_ticks`). One application test needs pseudo-terminals. On Linux
   (Ubuntu, Python 3.12) both suites pass: 210 firmware host tests and 67
   application tests.
4. **No step-by-step user guide in the tag.** The development repository's
   beginner README (install, update, running an experiment) was removed
   before the tag while several documents still refer to it. In this
   repository those links point to the [README](README.md).
5. **Timing.** The developers measured that event timestamps in session
   files are late by about 50 ms typically and up to several hundred ms,
   almost entirely on `MAIN`; one CAN frame was lost in 54
   ([bench analysis](tests_and_measurements/bench_2026-12-04_v0.0.rc/README.md),
   [ROADMAP 1](ROADMAP.md)).
6. **What the rig validation covers.** It was run on bench-mode deployments
   of the code tagged `V0.0.rc-dev`. The `MAIN`, feeder, screen and lighting
   builds it lists are the builds this version produces with `--bench`; the
   IR barrier build it lists predates the IR barrier fix above. It does not
   name the board revision, and it does not cover Windows, several full rigs
   at once, or the nosepoke.
