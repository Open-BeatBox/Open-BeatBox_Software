# Beatbox firmware (MicroPython)

Firmware for the RP2040-based Beatbox modules. For the overall architecture —
how the host application, the main module and the peripheral modules fit
together, and what *intents* and *events* are — see the
[parent README](../ARCHITECTURE.md).

---

## ⚠️ Disclaimer

Ongoing development version; known issues and planned work are in the
[ROADMAP](../ROADMAP.md). The host test suite (`tests/`) is maintained;
`timing_benchmarking/` and `can_test.py` are older manual scripts that are
not.

**Installing or updating the boards without programming background:**
[boards guide](doc/boards.md). This README is the developer reference.

Further documentation in [`doc/`](doc/):
[bench user guide](doc/bench.md), [bench design](doc/bench_design.md),
[HARP design study](doc/harp_migration.md).

---

## Layout

```
main.py      generic boot dispatcher, identical on every board

doc/         host link, bench guide and design, design studies

tools/       deploy_module.py   role-driven provisioning over mpremote
             bb_cli.py          the PC-side validation client (CLI mode)
             bench_pc.py        the PC-side bench runner
             bench.json         bench.json template; bench_rig.json: ports of the bench rig

libs/        shared infrastructure
             board_id        board_id.json identity read at boot
             bb_version      deploy.json (build id, git revision) read at boot
             can_protocol    identifier packing, per-module command tables
             can_manager     MCP2515 driver wrapper: RX ring, TX queues, loss counters
             can_rx_ring     the RX ring
             beatbox_module  ModuleManager base class, status codes
             serial_manager  bytes <-> lines on a UART
             cli_protocol    text command grammar (shared with tools/bb_cli.py)
             bb_pin_map      per-board pin assignments
             bb_ticks        tick helpers, CPython and MicroPython
             bb_profile      latency probes (profile.json)
             bb_bench        bench agent and frontend (deployed with --bench only)
             beatbox-protocol, microPython_MCP2515, microPython_PCA9955B,
             ILI9341-parallel-TFT-driver-for-micropython   git submodules

modules/     module roles and the main module's protocol layers
             feeder, ir_barrier, lighting, nosepoke, screenmodule, blinky
             main_module/
                          bb_intents      Intent + one builder per logical action
                          bb_events       Event + the CAN decoder
                          bb_v2_comm      V2WireCodec — legacy host wire protocol
                          bb_v2_emulator  V2 pin-state model
                          bb_v2_map       V2 pin ↔ intent/event mapping tables
                          bb_frontends    CliFrontend, V2Frontend
                          main_module     host-facing module: wiring and CAN fan-out

tests/       host-side test suite, runs on CPython
```

The payloads each peripheral role implements are specified in
[`beatbox_intermodule_protocol.MD`](beatbox_intermodule_protocol.MD), which is
the reference for anything module-specific.
The `libs/can_protocol.py` is the implementation of the identifier layout and the per-module command tables.

---

## Flashing a board

A new module appears as a USB **RPI-RP2** drive, running the UF2 bootloader.
Drag the MicroPython `.uf2` onto it; the board reboots as a USB serial device.

Firmware committed here: `ADAFRUIT_FEATHER_RP2040-20260406-v1.28.0.uf2`. The
Beatbox custom modules use the Adafruit Feather RP2040 as their base, so that
build is compatible. A different base board or pinout needs a custom build or a
new `bb_pin_map` entry.

**The boards of the current rig do not all run this build**: at least one runs
a custom `v1.28.0-preview` build ("Beatbox Module RP2040") that is not in the
repository. Check each board's boot line (`mpy=`) or `os.uname()`, and see
[ROADMAP 3.1](../ROADMAP.md#3-firmware).

If the board does not enter bootloader mode:

- press reset twice quickly while holding boot, or
- from the REPL: `machine.bootloader()`, or
- from the host: `mpremote bootloader`

---

## Deploying code

Activate the `bb_mpy` conda environment first ([boards guide, section 1](doc/boards.md#1-install-the-board-tools-once-per-computer) to install it).

A board's personality lives on the board itself, in `board_id.json`. Every board
runs the same generic `main.py`, which reads that file at boot and imports the
module named by its `entry` field. Deployment is therefore role-driven:

```bash
python tools/deploy_module.py --list-roles                       # roles and entry modules
python tools/deploy_module.py --role SCREEN_RIGHT --dry-run      # show what would be copied
python tools/deploy_module.py --role SCREEN_RIGHT --port auto    # provision / update
python tools/deploy_module.py --show-id --port auto              # read back the identity
```

Role names are case-insensitive (`--role screen_right` works); the canonical
uppercase spelling is what gets stored in `board_id.json`.

The first deploy writes `board_id.json`; later deploys for the same role refresh
the code and leave the identity alone. Repurposing a board requires `--force-id`:

```bash
python tools/deploy_module.py --role SCREEN_LEFT --port auto --force-id
```

Without `--force-id`, deploying a role that disagrees with the stored identity is
refused, so a provisioned board cannot silently change function. The check runs
before anything is written, including before `--clean`.

### Starting from a clean filesystem

`--clean` erases the board filesystem before copying, so no file left over from a
previous role can shadow an import:

```bash
python tools/deploy_module.py --role SCREEN_RIGHT --port auto --clean
```

`boot.py` is preserved; everything else, including `board_id.json`, is removed and
the identity is then rewritten from `--role`. Combine with `--dry-run` to review
the wipe script before running it.

### `board_id.json`

```json
{"role": "SCREEN_RIGHT", "entry": "screenmodule", "instance": 0, "schema": 1}
```

- `role` — a `can_protocol.ModuleMap` name; determines the module's CAN ID.
- `entry` — the module file imported at boot. Several roles may share one file.
- `instance` — reserved for roles appearing more than once on a rig (default `0`).
- `schema` — identity format version.

**Left and right screens** share `screenmodule.py` and differ only by their
identity: `SCREEN_LEFT` (CAN ID `0x4`) and `SCREEN_RIGHT` (`0x5`). Provision each
board once with the matching role; no source edits are needed.

`main.py` never hard-fails: a missing, malformed or unusable identity prints a
diagnostic and drops to the REPL, so a mis-provisioned board stays recoverable
over USB
([boot sequence](https://docs.micropython.org/en/latest/reference/reset_boot.html#boot-sequence)).

### What a board runs

Every deploy also writes `deploy.json` on the board:

```json
{"schema": 1, "role": "MAIN", "build": "1a2b3c4d", "git": "v0.0.rc-dirty",
 "deployed": "2026-12-01T15:40:00Z", "bench": false}
```

- `build` — a short hash of exactly the files copied to this board (destination
  path and content, line endings ignored). Same build, same code, whatever the
  git state. The hash of each file is in `deploy_files.json`, to find which
  file differs between two builds.
- `git` — `git describe --always --dirty --tags` of the repository deployed
  from; `-dirty` means uncommitted changes.

At boot `main.py` prints it with the MicroPython release:
`[boot] build=1a2b3c4d git=v0.0.rc deployed=… mpy=1.28.0`. MAIN also sends
build, MicroPython and beatbox-protocol versions to the app in its handshake
([host link](../ARCHITECTURE.md#the-host-link-v2-emulation)). Both manifests are removed before
any file is copied, so an interrupted deploy shows `build=unknown`. Not
covered by the build: `board_id.json`, `bench.json`, the MicroPython firmware
itself, and files left by older deploys (use `--clean`).

`tools/deploy_module.py` occasionally fails partway through and leaves the board
unable to enter raw REPL. Reset it with the button or a power cycle and retry.

Manual file operations and the REPL go through `mpremote`:

```bash
mpremote                      # REPL
mpremote ls
mpremote cp path/on/host :path/on/device
mpremote rm :path/on/device
```

### Bench mode

`--bench` additionally copies `libs/bb_bench.py` and writes `bench.json` (from
`tools/bench.json`, or `--bench-config <file>`) on the board. At boot `main.py`
loads it and the board answers bench traffic; without the file nothing
bench-related runs. A deploy without `--bench` removes `bench.json`, so it always
yields a production board.

```bash
python tools/deploy_module.py --role ALL --bench --yes   # whole rig in bench mode
python tools/deploy_module.py --role FEEDER --port auto  # back to production
```

How to run the bench: [doc/bench.md](doc/bench.md). How it works and what is
implemented: [doc/bench_design.md](doc/bench_design.md).

---

## Host-side tests

The protocol layers import no hardware modules, so they run on CPython:

```bash
python -m pytest tests/ -q
```

This covers identifier packing, the CAN decoder, the command grammar, the V2
codec and mapping, the deploy tool, the bench tools and several peripheral
modules. Prefer adding a test here over testing on a board — it is the reason
those layers are kept free of `machine` and `canio`.

---

## Operating modes

`modules/main_module/main_module.py` has two deploy-time switches, edited in
the source before deploying MAIN:

```python
DEBUG = False      # True: CAN mirror and debug prints on MAIN's USB REPL
CLI_MODE = False   # default: legacy V2 emulation; True: text CLI on the UART
```

**V2 emulation (default).** The main module speaks the legacy BB Mega V2 wire
protocol on `UART0`: startup and handshake frames, sequence numbers, CRC, pin
words in and pin states out ([host link](../ARCHITECTURE.md#the-host-link-v2-emulation)). The existing
`pc_app` connects unchanged. With `DEBUG = True` (same file) a human-readable
mirror of all CAN traffic is printed on the USB REPL; it is off by default
because it costs several milliseconds per frame.

**CLI mode (secondary).** `UART0` carries plain-text commands instead, and the
V2 emulation is not started — the code is still there, it simply has no
transport, so no handshake frames pollute the link. For bring-up and validation
only.

Wiring in both modes: main module `UART0` (`tx=GP0`, `rx=GP1`, 921600 baud) to a
USB-serial adapter, typically `/dev/ttyUSB0`. Debug logging always stays on the
USB REPL, never on the UART.

---

## Validation CLI

`tools/bb_cli.py` drives the main module from a PC to exercise the other modules
over CAN. Deploy with `CLI_MODE = True`:

```bash
python tools/deploy_module.py --role MAIN --port auto
```

```bash
python tools/bb_cli.py                        # interactive prompt
python tools/bb_cli.py -p /dev/ttyUSB1 -b 921600
python tools/bb_cli.py -c SCAN                # one-shot, repeatable
python tools/bb_cli.py -f my_scenario.txt     # replay a script (comments, `sleep <s>`)
python tools/bb_cli.py --list-commands        # reference, no serial needed
```

Example session:

```
bb> SCAN
>> SCAN
<< OK SCAN
<< FOUND_FEEDER
<< FOUND_LIGHTING
bb> STATUS FEEDER
<< FEEDER_STATUS_IDLE
bb> DUTY 255 0 0            # white=255, red=0, ir=0
bb> LIGHT ON WHITE
bb> FEED                    # one reward, feeder owns the retries
<< FEEDER_REWARD_1          # pellet present
<< FEEDER_REWARD_0          # pellet taken
bb> REWARD ON               # direct motor control, for maintenance
bb> REWARD OFF
bb> CAN STATUS FEEDER REQ_MODULE 1 0x0A   # raw frame escape hatch
```

The board answers `OK <COMMAND>` when a frame was queued and `ERR <reason>` on a
bad command, then forwards decoded CAN replies (`FOUND_*`, `*_STATUS_*`,
`*_REWARD_*`, `LIGHTING_DUTY_*`, `NOSEPOKE_EVENT_BEAM_*`, `IR_BARRIER_*`, ...).

The command table lives in `libs/cli_protocol.py` and is imported by both the
board and the CLI, so the two sides cannot disagree on the grammar. Each command
resolves to an *intent*, the same objects the V2 frontend produces — so the CLI
and the application exercise identical code paths down to the bus.

---

## MicroPython constraints worth knowing

- **No 3.10+ typing syntax** in shared code (`str | None`, `list[int]`) and no
  `typing` import: anything the host tests import must load on both runtimes.
- **Ticks wrap.** `time.ticks_ms/us` roll over (~17.9 min for µs on RP2040).
  Always compare with `bb_ticks.ticks_diff`, never with `-`.
- **ISRs must be minimal**: set a flag, allocate nothing, never touch the bus.
  The owning task consumes the flag.
  [ISR rules](https://docs.micropython.org/en/latest/reference/isr_rules.html#isr-rules) ·
  [timer ISRs](https://github.com/orgs/micropython/discussions/10713)
- **Cooperative scheduling.** Every task shares one loop: a blocking sleep in a
  callback stalls CAN RX and the serial handler too. Defer instead of blocking.