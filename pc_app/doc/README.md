# Beatbox application (pc_app)

The PC application that runs the experimental protocol: it connects to the
MAIN module of each box over serial, drives the outputs, reads the sensors
and writes the session files. Architecture of the whole system:
[`ARCHITECTURE.md`](../../ARCHITECTURE.md), including the serial link with MAIN
([host link](../../ARCHITECTURE.md#the-host-link-v2-emulation)).

Installation (every OS, from scratch), step-by-step use, the stages and their
settings: the [repository README](../../README.md). This page is the
developer-level summary; tests and conventions are in
[CONTRIBUTING](../../CONTRIBUTING.md).

## Running

```sh
conda activate beatbox
beatbox                      # one box
beatbox --n-devices 2        # several boxes, one card each (see below)
```

**`--n-devices` records the same animal for every box** (the animal
information is entered once for the window): until
[ROADMAP 0.1](../../ROADMAP.md#0-next-a-flexible-beginner-friendly-app) is
fixed, run one app per box.

| Option | Default | Meaning |
|---|---|---|
| `--n-devices N` | 1 | number of boxes controlled from this window (same animal for all, see above) |
| `--with-neopixels` | off | show the neopixel controls |
| `--protocol 2\|3` | 2 | 2 = output words (`set`). 3 = module commands (`mod`), **not implemented by the MAIN firmware**: it acks them and does nothing. The app warns at startup |

## A session

1. **Connect.** Pick MAIN's serial port and press *Connect*. The app waits up
   to 10 s for MAIN to answer the handshake, so it works while MAIN boots.
   On success the log shows a `Versions:` line (app, beatbox-protocol, MAIN
   build and MicroPython) and, on Linux, `FTDI latency timer of /dev/ttyUSB0: 1 ms`.
2. **Select the experiment folder.** Its configuration is
   `<experiment>/experiment.cfg`: created from the package default the first
   time, then read and saved there. Changing a value in the GUI saves it in
   that file; the package default (`beatbox/config/experiment.cfg`) is never
   written.
3. **Start the experiment.** Stages S1 → S2 → S3 → S3.1 → S4; each has its
   manager in `beatbox/experiment_managers/`.

## Session files

Each start creates `<experiment>/<date>_<time>_<subject>_<box>/` (suffixed
`_2`… if it exists); the next stages of a chain stay in it. It holds a
read-only copy of `experiment.cfg` and the CSV files,
`[FULL_]<subject>_S<stage>_<ISO date-time>.csv`:

- **`FULL_…csv`**: every logged event, one row each. Columns: `date`,
  `timestamp_s` (seconds since the file was opened), `stage`, `log_level`,
  `message`, trial counters and performance, then one `state_<sensor>` column
  per input.
- **The other `.csv`** (from S2 on): one row per trial.

Rows written at the start of every experiment, so a session file says what
produced it:

| Row (message) | Content |
|---|---|
| `Config used: …` | every parameter and its value, and the config file path |
| `FTDI latency timer: …` | `1 ms` on Linux; `unknown (…)` elsewhere |
| `Versions: …` | app git revision, app beatbox-protocol, MAIN build, MAIN beatbox-protocol, MAIN MicroPython |
| warning, if any | beatbox-protocol mismatch between app and MAIN, or MAIN not reporting its version |

Later rows include `Config changed from the GUI` when a value is changed
mid-session, and an `ERROR` row followed by `Experiment ended.` if the
connection is lost.

**Timestamps are taken by the PC** when the app parses MAIN's line, not when
the sensor changed. Every delay on MAIN, the serial link, the FTDI driver and
USB is included in them. How large and how variable that is:
[bench sessions](../../tests_and_measurements/README.md).

## When the link breaks

| Situation | Detection | Result |
|---|---|---|
| USB unplugged, MAIN powered off | read or write fails | *Serial connection lost* dialog, experiment stopped and marked in the CSV |
| MAIN reset while connected | `starting` / `inited` received after the handshake | same, reason *MAIN restarted* |
| MAIN hung | no reply for 30 s after a frame (`REPLY_TIMEOUT_S`) | same, reason *no reply from MAIN* |
| A frame without ack | ack bookkeeping (last 64 frames) | warning `No ack from MAIN for frame seq …` |
| Unparsable line | bad CRC or format | warning `Dropped invalid line from MAIN` (should never happen: count them) |

Plug back, *Refresh*, *Connect*.

## FTDI latency timer

The FTDI driver holds incoming bytes up to its latency timer, 16 ms by
default, which delays every event by up to that much.

- **Linux**: the app sets it to 1 ms on connect, without root, and reads it
  back (`beatbox/comm/ftdi_latency.py`). If it can't, install
  `udev/99-beatbox-ftdi.rules` (instructions in the file).
- **Windows / macOS**: not handled. The app warns and the CSV says `unknown`.
  On Windows it can be set by hand in Device Manager → the port → Port
  Settings → Advanced → Latency Timer. See the [ROADMAP](../../ROADMAP.md).

## Code map

```
beatbox/
├── gui/                  Qt windows: app.py (entry point), one BBDeviceWidget per box,
│                         hardware panel, stage panels, broadcast controller
├── comm/                 serial_com.py (link with MAIN), ftdi_latency.py,
│                         hw_box.py / hw_module.py / pin_config.py (output words and input bits)
├── experiment_managers/  base.py (config, logging), s1 … s4 (one per stage), logging.py (CSV)
├── config/               experiment.cfg (package default), config_specs/ (per stage)
└── version.py            app revision and beatbox-protocol version, compatibility check
tests/                    pytest + pytest-qt, runs without hardware
udev/                     optional Linux rule for the FTDI latency timer
mock_experiment/          a sample experiment config
```
