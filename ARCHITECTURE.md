# Beatbox — software architecture

> **Public copy.** This file comes from the ICM development repository at tag
> `V0.0.rc` (commit `d739cb2`, `04_code/README.md`); only paths and links were adapted to this
> repository's layout. "README" below means this repository's
> [README](README.md).

Beatbox is an autonomous behavioural box. A host application runs the
experimental protocol; the box executes it and reports what the animal does.
This repository holds both sides: the PC application and the module firmware.

---

## ⚠️ Disclaimer

This is an ongoing development version. Interfaces, CAN payloads and the host
wire protocol are still moving. Known issues and planned work:
[ROADMAP](ROADMAP.md). Installation: [README](README.md#install)
(app) and [boards guide](micropython/doc/boards.md) (board tools). Tests and
conventions: [CONTRIBUTING](CONTRIBUTING.md).

In the MicroPython code especially, the previous prototype version is referred
to as Beatbox V2 or bbv2.

---

## The chain

```
┌────────────┐   serial    ┌─────────────┐    CAN bus    ┌──────────────────┐
│  host app  │ ◄─────────► │ MAIN module │ ◄───────────► │ peripheral       │
│  (pc_app)  │   UART0     │  (RP2040)   │   11-bit ID   │ modules (RP2040) │
└────────────┘             └─────────────┘               └──────────────────┘
                                                          FEEDER, NOSEPOKE,
                                                          SCREEN_L/R, LIGHTING,
                                                          IR_BARRIER, ...
```

The host application talks to exactly one module, `MAIN`. Every other module is
reached over CAN, and `MAIN` is the only translator between the two worlds.

Peripheral modules are autonomous: they own their sensors, their timing and
their retry logic, and they report state changes on the bus without being
polled. `MAIN` routes, it does not run the experiment.

---

## Two host protocols, one core

| Mode | Host speaks | Purpose |
|---|---|---|
| **V2 emulation** (default) | the legacy BB Mega V2 wire protocol | run the existing application unchanged |
| **CLI** (secondary) | plain-text commands | bring-up and validation from a PC, no app needed |

The previous Beatbox generation used an ATmega as the main module, and its
protocol was tied to hardware: the app drove TTL output pins and read input pins
back as a bitfield. That protocol is emulated, not reimplemented — the
application sees the same pin words it always did, while the pins themselves are
now CAN messages.

CLI mode is a development tool, selected at deploy time. It replaces the V2
link, so it is never active during an experiment.

---

## The host link (V2 emulation)

> This describes the current link, which emulates the previous generation and
> is meant to be replaced ([ROADMAP 1.2](ROADMAP.md#1-timing-and-data-integrity)).
> Read the code for details: MAIN's side is
> `micropython/modules/main_module/bb_v2_comm.py` (`V2WireCodec`), the app's
> side `pc_app/beatbox/comm/serial_com.py` (`BeatBoxCommunicator`).

What travels between `pc_app` and MAIN in V2 mode (the default,
`CLI_MODE = False`). The frame format itself (CRC8, message types) is defined
once, in the
[beatbox-protocol](https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol)
package used by both sides. The protocol emulates the previous generation
(BB Mega V2, an ATmega): the app writes a 16-bit output word and reads an
8-bit input byte; MAIN turns those into CAN messages.

**Physical link.** MAIN's UART0 (TX GP0, RX GP1), 921600 baud 8N1, through the
FT230X soldered on the MAIN board; one text line per frame, `\n`-terminated.
MAIN's debug output stays on its own USB REPL, never on this link.

**Frames.** Two shapes:

- **raw**: `<command>:r00<payload>`, no CRC. Only MAIN's boot and handshake
  frames.
- **framed**: `<command>:<type><seq><payload><crc>`, with `type` one character
  (`s`, `x`…), `seq` and `crc` two hex digits. CRC8 (polynomial `0x07`) over
  everything before it.

Examples from one session (produced by the current codec; `build` and `mpy`
values are illustrative):

```
MAIN → starting:r00
MAIN → inited:r00
MAIN → ready:r00handshake(status=WAITING,proto=0.2.1,build=1a2b3c4d,mpy=1.28.0)
app  → ready:x05cb
MAIN → ready:r00handshake(status=RECEIVED,proto=0.2.1,build=1a2b3c4d,mpy=1.28.0)
MAIN → state:x061f80                  input byte 0x1f
app  → set:x0600039b                  output word 0x0003
MAIN → ack:s06set_from…<crc>          ack, echoing the PREVIOUS output word
MAIN → done:s06c2                     outputs applied
MAIN → error:s07Seq mismatch(set:x090003ab)be
```

**Handshake.** MAIN repeats `ready:handshake(status=WAITING,…)` every 0.5 s
until the app's `ready` arrives (the app resends it on every `WAITING`), then
answers `status=RECEIVED` once. The handshake frame also carries MAIN's
beatbox-protocol version (`proto`), the id of the code deployed on it
(`build`) and its MicroPython release (`mpy`); the app writes them in the
session CSV and warns if MAIN's protocol major.minor differs from its own.

**Inputs carry no time.** MAIN sends `state:` when an emulated input changes;
the app timestamps the event when it parses the line.

---

## Intents and events

The two host protocols must not each grow their own copy of the CAN encoding.
So `MAIN` is built around two in-process value types that form the only
interface between transport-specific code and the CAN core:

- **Intent** — *what to emit on the bus*. It already carries the encoded
  identifier and payload; it is not a wire format, it is the thing a wire format
  gets turned into. Produced by the CLI parser and by the V2 pin map, consumed
  by `MainModule.send_intent`.
- **Event** — *what happened on the bus*. Produced by a single decoder, fanned
  out to every frontend.

```
  many producers            narrow, pure            many consumers
 ┌──────────────┐                                 ┌──────────────┐
 │ cli_protocol │──┐                           ┌──│ CliFrontend  │
 │ bb_v2_map    │──┼── Intent ──► CAN ──► Event ──┤ V2Frontend   │
 │ (future)     │──┘   bb_intents     bb_events   │ (future)     │
 └──────────────┘                                 └──────────────┘
```

Adding a host protocol means adding a frontend plus a mapping table. Changing
the CAN layout means touching `bb_intents` and `bb_events`. Neither change
propagates past the waist.

An event name is only defined when something dispatches on it: it names payload
bytes (`attempts=3` rather than `data[0]`), merges several wire encodings into
one logical meaning, or describes something with no wire origin at all. Frames
that need none of that decode to a generic event and are only logged.

---

## Layers inside the main module

Each layer translates exactly one representation into the next, owns the layer
below it, and reaches upward only through injected callables.

| Layer | Translates | Notes |
|---|---|---|
| `SerialManager` | bytes ⇄ lines | generic transport, takes a UART by injection |
| `V2WireCodec` | lines ⇄ V2 pin words | framing, CRC, sequence, handshake; owns the pin-state emulator |
| `V2Frontend` / `CliFrontend` | pins or text ⇄ Intent / Event | mapping policy only |
| `MainModule` | Intent / Event ⇄ CAN | owns the frontends, the transport and the CAN manager |

Everything below `main_module.py` is free of `machine` and `canio` imports, so
the parsers, decoders, mapping tables and the V2 codec are all importable and
testable on CPython.

---

## Repository layout

```
./
├── pc_app/                    host application (PC) — see pc_app/doc/README.md
│   ├── beatbox/               the Python package (GUI, serial link, experiment managers)
│   ├── doc/
│   └── tests/
├── micropython/               module firmware — see its own README
│   ├── doc/                   host link, bench guide and design, design studies
│   ├── libs/beatbox-protocol/ git submodule: the host frame format
│   └── ...
├── tests_and_measurements/    bench and rig validation reports (no raw data)
├── ROADMAP.md, CONTRIBUTING.md, CHANGELOG.md
└── ARCHITECTURE.md            this file
```

`beatbox_protocol` is the single definition of the host frame format (CRC8,
message types). It lives in its own repository,
[beatbox-protocol](https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol).
The application installs it with pip; the firmware copies it from the git
submodule, with a flat fallback for the on-board layout. Each side may run a
different version: MAIN reports its version at the handshake and the app warns
on a mismatch ([ROADMAP 2](ROADMAP.md#2-protocol-and-versions)).

---

## Where to read next

- **Running experiments, installing, changing the settings** (no
  programming background needed): the [repository README](README.md);
  boards: [boards guide](micropython/doc/boards.md)

- **Application** — running it, session files, timestamps:
  [`pc_app/doc/README.md`](pc_app/doc/README.md)
- **Serial link app ⇄ MAIN** — [above](#the-host-link-v2-emulation), and the
  code
- **Timing measurements** — [bench user guide](micropython/doc/bench.md),
  [design](micropython/doc/bench_design.md),
  [results](tests_and_measurements/README.md)
- **CAN protocol** — identifier layout, per-module commands and payloads:
  [`micropython/beatbox_intermodule_protocol.MD`](micropython/beatbox_intermodule_protocol.MD)
- **Host command grammar** — `micropython/libs/cli_protocol.py`, shared verbatim
  by the board and `micropython/tools/bb_cli.py`
- **Firmware workflow** — flashing, deployment, running the tests:
  [`micropython/README.md`](micropython/README.md)
