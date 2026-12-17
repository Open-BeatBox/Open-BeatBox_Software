# Migrating the Beatbox to the HARP protocol

> **Design study, not implemented.** Written during the V0.0.beta work to
> inform the timestamp decision on the [ROADMAP](../../ROADMAP.md). It
> describes the code as it was then; where it disagrees with the code, the
> code is right.

**Status:** proposal / discussion document
**Audience:** firmware, software and experimenters working on the Beatbox
**Scope:** what HARP is, where the Beatbox stands today, and how to get from one to the other

---

## 0. In one page

The Beatbox already works, and its internal architecture is good. What it lacks is
everything that makes data *comparable with the rest of the institute*: a standard
wire format, device-side timestamps, a machine-readable description of what the box
can do, and off-the-shelf tools to read the data back.

HARP is exactly that standard, and it is already used across systems neuroscience
(Champalimaud, Allen Institute, Sainsbury Wellcome Centre, NeuroGEARS).

The good news is that the Beatbox does not need to be rewritten. Its firmware is
already split into a transport-agnostic core (*intents* and *events*) and
protocol-specific front-ends. **HARP can be added as one more front-end**, run next to
the current one, and the old protocol retired only once the new one is trusted.

The decisions that actually need to be taken are listed in [§3.1](#31-three-decisions-to-take-first).

---

# Part 1 — What HARP is

## 1.1 The problem HARP solves

Every behavioural rig ends up with the same three problems:

1. **Every box speaks its own language.** Each device has a bespoke serial protocol, so
   each one needs bespoke host code, and nothing is reusable.
2. **Nobody knows what time it is.** An event is timestamped when the *PC* notices it,
   not when it *happened*. USB latency, GUI event loops and operating-system scheduling
   all add noise that can never be removed afterwards.
3. **The device is not self-describing.** What registers exist? What do the payload bytes
   mean? The answer lives in someone's head, or in a Word document.

HARP was created at the Champalimaud Foundation to fix all three at once. It is:

- a **binary message format** (compact, trivial to parse),
- a **register model** (everything a device does is reading or writing a numbered slot),
- a **common device contract** (identity, versions, operating modes, heartbeat),
- a **shared timebase** (every message carries a hardware timestamp, optionally
  disciplined by a dedicated clock wire),
- and a **tooling ecosystem** built on top of all of that.

## 1.2 The one big idea: everything is a register

A HARP device is modelled as a list of numbered slots called **registers**. Each register
has an address, a data type, and a meaning.

| | |
|---|---|
| Turn the house light on | *write* `1` to register `LightState` |
| Ask whether the beam is broken | *read* register `BeamState` |
| The animal poked | the device *spontaneously sends* register `PokeState` |

That is the whole model. There are no bespoke commands, no opcodes, no per-device
grammar to learn. If you know a device's register list, you know everything it can do.

Addresses are split in two:

- **`0`–`31`: common registers** — identical on every HARP device in the world.
- **`32` and above: application registers** — specific to your device, you define them.

## 1.3 Three kinds of message

Only three message types exist on the wire:

| Message | Direction | Meaning |
|---|---|---|
| **Command** (`Read` = 1, `Write` = 2) | Controller → Device | read or write a register |
| **Reply** | Device → Controller | the answer to a command, *timestamped* |
| **Event** (= 3) | Device → Controller | something happened, unprompted, *timestamped* |

"Controller" is the PC. "Device" is the microcontroller. An **Event** always carries the
content of the register it refers to — so an event is never an opaque notification, it is
always "register X now holds value Y, at time T".

Errors are not a separate message type: bit 3 of the message type is an error flag, so an
error is simply a reply with that flag set.

```xml
<!-- drawio: Extras ▸ Edit Diagram ▸ paste -->
<mxGraphModel dx="900" dy="600" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="850" pageHeight="500" math="0" shadow="0">
  <root>
    <mxCell id="0" />
    <mxCell id="1" parent="0" />
    <mxCell id="t" value="HARP: three message types, one register model" style="text;html=1;align=center;fontSize=16;fontStyle=1" vertex="1" parent="1">
      <mxGeometry x="200" y="20" width="440" height="30" as="geometry" />
    </mxCell>
    <mxCell id="ctrl" value="Controller&#10;(PC)" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;fontSize=13;" vertex="1" parent="1">
      <mxGeometry x="60" y="180" width="150" height="90" as="geometry" />
    </mxCell>
    <mxCell id="dev" value="Device&#10;(microcontroller)" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;fontSize=13;verticalAlign=top;spacingTop=8;" vertex="1" parent="1">
      <mxGeometry x="540" y="120" width="230" height="230" as="geometry" />
    </mxCell>
    <mxCell id="rc" value="Common registers 0-31&#10;WhoAmI, versions, timestamp,&#10;operation control" style="rounded=0;whiteSpace=wrap;html=1;fillColor=#ffe6cc;strokeColor=#d79b00;fontSize=10;" vertex="1" parent="1">
      <mxGeometry x="560" y="180" width="190" height="60" as="geometry" />
    </mxCell>
    <mxCell id="ra" value="Application registers 32+&#10;your device's actual function" style="rounded=0;whiteSpace=wrap;html=1;fillColor=#ffe6cc;strokeColor=#d79b00;fontSize=10;" vertex="1" parent="1">
      <mxGeometry x="560" y="255" width="190" height="60" as="geometry" />
    </mxCell>
    <mxCell id="e1" value="Command: Read / Write register" style="edgeStyle=orthogonalEdgeStyle;html=1;rounded=0;fontSize=11;strokeColor=#6c8ebf;exitX=1;exitY=0.2;entryX=0;entryY=0.2;" edge="1" parent="1" source="ctrl" target="dev">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="e2" value="Reply (timestamped)" style="edgeStyle=orthogonalEdgeStyle;html=1;rounded=0;fontSize=11;strokeColor=#82b366;exitX=0;exitY=0.5;entryX=1;entryY=0.5;" edge="1" parent="1" source="dev" target="ctrl">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="e3" value="Event (unprompted, timestamped)" style="edgeStyle=orthogonalEdgeStyle;html=1;rounded=0;dashed=1;fontSize=11;strokeColor=#b85450;exitX=0;exitY=0.85;entryX=1;entryY=0.85;" edge="1" parent="1" source="dev" target="ctrl">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="clk" value="Harp Sync Clock&#10;(optional 3.5 mm jack)" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#f8cecc;strokeColor=#b85450;fontSize=11;dashed=1;" vertex="1" parent="1">
      <mxGeometry x="590" y="400" width="140" height="50" as="geometry" />
    </mxCell>
    <mxCell id="e4" value="disciplines the clock" style="edgeStyle=orthogonalEdgeStyle;html=1;rounded=0;fontSize=10;dashed=1;strokeColor=#b85450;" edge="1" parent="1" source="clk" target="dev">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
  </root>
</mxGraphModel>
```

## 1.4 The message on the wire

You rarely hand-write these — libraries do it — but it helps to see how small it is.

| Field | Size | Purpose |
|---|---|---|
| `MessageType` | 1 byte | Read / Write / Event (+ error flag) |
| `Length` | 1 byte | bytes remaining |
| `Address` | 1 byte | which register |
| `Port` | 1 byte | **which sub-device**, if this device is a hub (`0xFF` = itself) |
| `PayloadType` | 1 byte | U8/S16/Float/…, and *"is a timestamp attached?"* |
| `Seconds` | 4 bytes | optional, whole seconds |
| `Microseconds` | 2 bytes | optional, in units of 32 µs |
| `Payload` | n bytes | the value(s) |
| `Checksum` | 1 byte | sum of all preceding bytes |

Little-endian throughout. The checksum is a plain byte sum — cheap enough for any
microcontroller.

Two details matter a lot for the Beatbox:

- **The `Port` field.** HARP explicitly anticipates a device that is a *hub* for other
  devices. `Port` says which one a message came from or is going to. This is the natural
  home for the Beatbox's CAN module IDs ([§3.2](#32-decision-a--one-device-or-many)).
- **The payload can be an array.** A register can hold three bytes (white, red, IR duty),
  so Beatbox's multi-byte payloads map cleanly.

## 1.5 Time: the reason neuroscience cares

Every reply and every event carries the device's own hardware timestamp. The event is
stamped *at the device, when it happened*, not when the PC got round to reading the
serial port. Jitter introduced by USB, by the OS, or by a Python GUI stops mattering.

Resolution is 32 µs; the seconds field is a `U32`.

For multi-device rigs, HARP adds the **Harp Synchronization Clock**: a 100 kbit/s serial
line over an ordinary 3.5 mm audio cable, carrying a 6-byte packet (`0xAA 0xAF` + a
32-bit second count) once per second, with the final byte deliberately landing 672 µs
before the second rolls over. Every device on the chain therefore shares one timeline,
and recordings from a camera controller, an ephys box and a behavioural box can be
overlaid without post-hoc alignment.

This is optional. A device that generates its own clock is still a valid HARP device.

## 1.6 The common contract every device honours

Registers `0`–`31` are the same everywhere. The important ones:

| Register | What it gives you |
|---|---|
| `R_WHO_AM_I` (0) | a globally unique `U16` device-type ID — the host knows what it is talking to the moment it connects |
| `R_HW_VERSION`, `R_FW_VERSION` (1–7) | provenance for every recorded dataset |
| `R_TIMESTAMP_SECOND` / `_MICRO` (8–9) | read or set the device clock |
| `R_OPERATION_CTRL` (10) | **Standby / Active** mode, heartbeat, mute replies, LED behaviour, dump-all-registers |
| `R_RESET_DEV` (11) | reboot to defaults, or save settings to non-volatile memory |
| `R_DEVICE_NAME`, `R_SERIAL_NUMBER` (12–13) | which physical box this is |
| `R_CLOCK_CONFIG` (14) | generate / repeat / lock the sync clock |

Two behaviours are worth calling out because the Beatbox has nothing equivalent today:

- **Standby vs Active.** In Standby a device answers questions but sends *no* events. The
  host puts it in Active mode when the experiment starts. A device that loses its host
  connection must drop back to Standby by itself — a disconnected box goes quiet instead
  of spraying events into a dead link.
- **Heartbeat (`ALIVE_EN`).** The device emits its timestamp once a second. The host can
  tell "alive" from "hung", and it is also a free continuous clock-drift measurement.

## 1.7 `device.yml`: the device *is* its description

A HARP device ships a YAML file declaring its identity and its register map:

```yaml
device: Beatbox
whoAmI: 1234           # reserved centrally, see §1.8
firmwareVersion: "0.1"
hardwareTargets: "1.0"
registers:
  BeamState:
    address: 32
    type: U8
    access: Event
    description: State of the nosepoke IR beam.
  LightDuty:
    address: 40
    type: U8
    length: 3
    access: Write
    description: PWM duty for white, red and IR channels.
```

This file is not documentation *about* the firmware — it is the **contract**, and the
official code generators turn it into firmware scaffolding, a C#/Bonsai interface and a
Python client. Change the YAML, regenerate, and host and device cannot drift apart. It is
the same idea the Beatbox already uses when `libs/can_protocol.py` is imported by both the
board and `tools/bb_cli.py`, but formalised and tool-supported.

## 1.8 What you get for free by joining

| Tool | What it is |
|---|---|
| `harp-tech/generators` (+ a browser version) | generate firmware, Bonsai and Python interfaces from `device.yml` |
| `harp-tech/python` (`pip install harp`) | `harp-protocol`, `harp-serial`, `harp-device`, `harp-data` — host-side client and a pandas reader for recorded data |
| `harp-tech/toolkit` | command-line inspection, configuration and firmware update of any HARP device |
| `Bonsai.Harp` | first-class nodes in Bonsai, the reactive workflow tool most of the field uses |
| `harp-tech/core.pico` | **a HARP core for the RP2040 / RP2350** (C++, Pico SDK) — parsing, dispatch, timestamped replies and sync-clock discipline, already done |
| `harp-tech/whoami` | the registry where you reserve your device ID by pull request |
| `harp-tech/device.behavior` | a general-purpose behavioural device — pokes, LEDs, valves. **Read its `device.yml` before designing ours**, it is the closest existing precedent |

`core.pico` is the single most relevant item: the Beatbox already runs on RP2040s.

---

# Part 2 — Where the Beatbox is today

## 2.1 The shape of the system

```
┌────────────┐   serial    ┌─────────────┐    CAN bus    ┌──────────────────┐
│  host app  │ ◄─────────► │ MAIN module │ ◄───────────► │ peripheral       │
│  (pc_app)  │   UART0     │  (RP2040)   │   11-bit ID   │ modules (RP2040) │
└────────────┘  921600 bd  └─────────────┘               └──────────────────┘
                                                      FEEDER, NOSEPOKE, SCREEN_L/R,
                                                      LIGHTING, IR_BARRIER
```

- The host talks to **exactly one** module, `MAIN`. Everything else is reached over CAN,
  and `MAIN` is the only translator between the two worlds.
- Peripheral modules are **autonomous**: they own their sensors, their debouncing, their
  timing and their retry logic, and they report state changes without being polled. The
  feeder, for example, runs its own 20-attempt retry loop and reports how many attempts a
  pellet took.
- Every board runs the same `main.py`; its personality comes from a `board_id.json` file
  on its own filesystem.

## 2.2 The internal CAN protocol

An 11-bit CAN identifier is packed as:

| Bits | Field | Width |
|---|---|---|
| 10..8 | `PRIO` — arbitration priority class | 3 |
| 7..4 | `MODULE` — target (request) or source (response) | 4 |
| 3..2 | `TYPE` — common/module × request/response | 2 |
| 1..0 | `CMD` — command index | 2 |

Putting priority in the top bits is a genuinely good decision: CAN arbitration then
follows *urgency* (`error > control > event > status`) rather than module identity.

A common namespace gives every module `SCAN`, `GET_STATUS`, `ERROR` and `RESET`, plus a
four-state status model (`INIT`, `IDLE`, `ACTIVE`, `ERROR`). `SCAN` is a broadcast
discovery sweep with replies staggered by module ID.

**The pinch point:** `CMD` is only 2 bits, so each module gets **four** module-specific
requests and four responses. The feeder already uses all four
(`GET_REWARD_STATUS`, `REQUEST_REWARD`, `REWARD_ON`, `REWARD_OFF`). The protocol
document itself flags this and proposes sub-opcodes or 29-bit IDs as escape hatches.

## 2.3 The host link, and the legacy it carries

`MAIN` currently offers two host protocols, selected at deploy time:

- **V2 emulation (default).** The previous Beatbox generation used an ATmega whose
  protocol was *hardware-shaped*: the PC drove TTL output pins and read input pins back
  as a bitfield. `MAIN` emulates that, so the existing `pc_app` runs unchanged. Frames are
  ASCII lines: `<command>:<fmt><seq><payload><crc>\n`, with a CRC-8 and a handshake.
- **CLI mode.** Plain-text commands for bring-up and validation.

Neither carries a timestamp.

## 2.4 The part that is already right

The firmware is built around a deliberate narrow waist:

```
  many producers            narrow, pure            many consumers
 ┌──────────────┐                                 ┌──────────────┐
 │ cli_protocol │──┐                           ┌──│ CliFrontend  │
 │ bb_v2_map    │──┼── Intent ──► CAN ──► Event ──┤ V2Frontend   │
 │ (future)     │──┘   bb_intents     bb_events   │ (future)     │
 └──────────────┘                                 └──────────────┘
```

- An **Intent** says *what to emit on the bus*; a single decoder turns incoming frames
  into **Events**, fanned out to every front-end.
- Everything below `main_module.py` is free of `machine` and `canio`, so the parsers,
  decoders and mapping tables are importable and testable on CPython.
- The host application has the same discipline: `beatbox/comm/backend.py` already defines
  an `HwBackend` interface with two implementations (`PinBackend` for v2,
  `ModuleCommandBackend` for v3), and `hw_box.py` documents itself as *"the v2/v3 switch
  point"*.

**Both sides were already designed for a protocol swap.** That is what makes this
migration tractable, and it is the single most important fact in this document.

## 2.5 What is missing, measured against HARP

| | Beatbox today | HARP |
|---|---|---|
| **Timestamps** | none on the wire; `MAIN` stamps internally for benchmarking, and the PC logs with `time.time()` | every reply and event carries a 32 µs device timestamp |
| **Multi-rig sync** | impossible | sync clock over a 3.5 mm cable |
| **Identity** | `board_id.json`, local convention | `R_WHO_AM_I`, globally unique |
| **Self-description** | a Markdown table and a Python module | `device.yml`, machine-readable, generates code |
| **Host tooling** | bespoke PyQt app only | Bonsai, Python, CLI toolkit, data readers |
| **Command space** | 4 commands per module | 224 application registers |
| **Modes** | `INIT/IDLE/ACTIVE/ERROR` status, reported only | Standby/Active enforced, auto-standby on disconnect |
| **Liveness** | handshake, no heartbeat | optional 1 Hz heartbeat |
| **Versioning** | implicit | hardware / firmware / core versions in registers |

The project's own roadmap also lists open reliability issues — intermittent handshake
failures, **CAN frames lost under burst traffic**, MicroPython latency under load, and no
CAN error reporting. These are not caused by the protocol, but they will limit whatever
protocol runs on top; see [§3.6](#36-risks-and-honest-caveats).

---

# Part 3 — Migrating the Beatbox to HARP

## 3.1 Three decisions to take first

Everything else follows from these. Each is discussed below with a recommendation.

| | Decision | Recommendation |
|---|---|---|
| **A** | One HARP device, or one per module? | **One device, `MAIN` as hub** |
| **B** | What happens to `pc_app`? | **Keep it, add a HARP client layer** (then re-evaluate) |
| **C** | MicroPython HARP, or C++ with `core.pico`? | **MicroPython first; reassess after measuring** |

## 3.2 Decision A — one device, or many?

### Option A1 — The Beatbox is **one** HARP device, `MAIN` is the hub

The PC sees a single device with a single `WhoAmI`. Peripherals stay on the private CAN
bus. `MAIN` translates HARP ⇄ CAN, exactly as it translates V2 ⇄ CAN today. Each
peripheral is addressed through the HARP **`Port`** field (or, alternatively, by giving
each module its own block of register addresses).

| | |
|---|---|
| ✅ | Matches the existing architecture one-for-one — `MODULE` → `Port` |
| ✅ | One USB cable, one `WhoAmI`, one `device.yml`, one thing to configure |
| ✅ | Uses a HARP feature designed for precisely this case |
| ✅ | The CAN bus, its priorities and the autonomous modules all survive untouched |
| ✅ | Peripheral firmware barely changes — only `MAIN` learns HARP |
| ⚠️ | Timestamp quality depends entirely on `MAIN` (CAN hop + MicroPython scheduling) |
| ⚠️ | `MAIN` is a single point of failure and a throughput bottleneck |
| ⚠️ | `Port` is the least-used corner of HARP; tool support is thinner than for plain devices |

### Option A2 — Every module is its **own** HARP device

Each peripheral gets a `WhoAmI`, its own `device.yml`, and speaks HARP directly to the PC.
The CAN bus is dropped or demoted to local use.

| | |
|---|---|
| ✅ | Each module timestamps its *own* events — the best achievable accuracy |
| ✅ | Perfectly idiomatic HARP; full tool support, nothing exotic |
| ✅ | Modules become individually reusable by other rigs |
| ✅ | No central bottleneck |
| ❌ | Six to eight USB cables (or a USB hub) per box, plus a sync-clock splitter |
| ❌ | Six to eight `WhoAmI` reservations, `device.yml` files, firmware images |
| ❌ | The CAN bus, and the design investment in it, is thrown away |
| ❌ | Cross-module logic (reward ↔ poke) moves from CAN to the host, adding host-side latency |
| ❌ | Much larger, riskier change |

### Recommendation: **A1**

A1 is the only option that preserves the Beatbox's defining characteristic — autonomous
peripherals coordinating over a prioritised CAN bus — while gaining the HARP interface.
A2 is the "textbook" answer but it dissolves the box into a pile of devices and discards
the CAN work.

The one real cost of A1 is timestamp quality, and that is measurable rather than
hypothetical: the existing bench framework (`doc/bench_design.md`) was built to quantify exactly the
*event → `MAIN` stamp* jitter that A1 depends on. **Run the bench first and decide against
a number.** If jitter proves unacceptable for a specific experiment, A2 remains available
for that one module without undoing anything.

> A middle path exists and should be kept in mind: A1 everywhere, except that
> timing-critical modules eventually get their own `core.pico` HARP firmware *and* a sync
> clock input, so they stamp their own events while still reporting through `MAIN`.

```xml
<!-- drawio: Extras ▸ Edit Diagram ▸ paste -->
<mxGraphModel dx="900" dy="700" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="900" pageHeight="700" math="0" shadow="0">
  <root>
    <mxCell id="0" />
    <mxCell id="1" parent="0" />
    <mxCell id="th" value="Today" style="text;html=1;align=center;fontSize=15;fontStyle=1" vertex="1" parent="1">
      <mxGeometry x="40" y="20" width="360" height="30" as="geometry" />
    </mxCell>
    <mxCell id="tt" value="Target — Option A1 (MAIN as HARP hub)" style="text;html=1;align=center;fontSize=15;fontStyle=1" vertex="1" parent="1">
      <mxGeometry x="470" y="20" width="400" height="30" as="geometry" />
    </mxCell>
    <mxCell id="pc1" value="pc_app (PyQt)&#10;experiment logic, CSV" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;fontSize=11;" vertex="1" parent="1">
      <mxGeometry x="90" y="70" width="180" height="60" as="geometry" />
    </mxCell>
    <mxCell id="m1" value="MAIN (RP2040, MicroPython)&#10;V2 emulation / CLI front-end&#10;Intent ⇄ CAN ⇄ Event" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;fontSize=11;" vertex="1" parent="1">
      <mxGeometry x="70" y="210" width="220" height="80" as="geometry" />
    </mxCell>
    <mxCell id="p1" value="FEEDER · NOSEPOKE · SCREEN L/R&#10;LIGHTING · IR_BARRIER" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#ffe6cc;strokeColor=#d79b00;fontSize=11;" vertex="1" parent="1">
      <mxGeometry x="70" y="380" width="220" height="70" as="geometry" />
    </mxCell>
    <mxCell id="ea" value="V2 pin words, CRC-8&#10;NO TIMESTAMP" style="edgeStyle=orthogonalEdgeStyle;html=1;fontSize=10;strokeColor=#b85450;" edge="1" parent="1" source="pc1" target="m1">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="eb" value="CAN 11-bit&#10;PRIO|MODULE|TYPE|CMD" style="edgeStyle=orthogonalEdgeStyle;html=1;fontSize=10;" edge="1" parent="1" source="m1" target="p1">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="pc2" value="pc_app + HARP client&#10;(harp-serial / harp-device)&#10;— and/or Bonsai, toolkit" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;fontSize=11;" vertex="1" parent="1">
      <mxGeometry x="560" y="70" width="220" height="70" as="geometry" />
    </mxCell>
    <mxCell id="m2" value="MAIN = HARP device&#10;WhoAmI · registers 0-31 + 32+&#10;timebase · HarpFrontend&#10;Port ↔ CAN module ID" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#d5e8d4;strokeColor=#82b366;fontSize=11;" vertex="1" parent="1">
      <mxGeometry x="550" y="210" width="240" height="95" as="geometry" />
    </mxCell>
    <mxCell id="p2" value="FEEDER · NOSEPOKE · SCREEN L/R&#10;LIGHTING · IR_BARRIER&#10;(unchanged, still autonomous)" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#ffe6cc;strokeColor=#d79b00;fontSize=11;" vertex="1" parent="1">
      <mxGeometry x="550" y="380" width="240" height="70" as="geometry" />
    </mxCell>
    <mxCell id="ec" value="HARP binary, timestamped" style="edgeStyle=orthogonalEdgeStyle;html=1;fontSize=10;strokeColor=#82b366;" edge="1" parent="1" source="pc2" target="m2">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="ed" value="CAN 11-bit (unchanged)" style="edgeStyle=orthogonalEdgeStyle;html=1;fontSize=10;" edge="1" parent="1" source="m2" target="p2">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
    <mxCell id="sc" value="Harp Sync Clock&#10;(optional, later)" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#f8cecc;strokeColor=#b85450;fontSize=10;dashed=1;" vertex="1" parent="1">
      <mxGeometry x="600" y="510" width="140" height="50" as="geometry" />
    </mxCell>
    <mxCell id="ee" style="edgeStyle=orthogonalEdgeStyle;html=1;dashed=1;strokeColor=#b85450;" edge="1" parent="1" source="sc" target="m2">
      <mxGeometry relative="1" as="geometry" />
    </mxCell>
  </root>
</mxGraphModel>
```

## 3.3 Decision B — what happens to the host application?

`pc_app` currently owns three separate things: the **transport**, the **experiment logic**
(stages S1–S4), and the **GUI + CSV logging**. Only the transport is affected by HARP.

### Option B1 — Keep `pc_app`, add a HARP client layer

Add a `HarpBackend` alongside `PinBackend` and `ModuleCommandBackend`, built on the
official `harp-serial` / `harp-device` Python packages. Nothing above `HwBackend` changes.

| ✅ | ❌ |
|---|---|
| Smallest change; the extension point already exists and is documented | Data stays in bespoke CSVs unless the loggers are also changed |
| Experiment logic, GUI, stage configs and validation all survive | No Bonsai interoperability |
| Users see no change in their daily workflow | The institute still maintains a bespoke application |
| Timestamps become available immediately — just record the device ones | |

### Option B2 — Move to the HARP/Bonsai ecosystem, retire `pc_app`

Experiments become Bonsai workflows; recording and visualisation are standard.

| ✅ | ❌ |
|---|---|
| Zero bespoke host code to maintain | The entire S1–S4 experiment logic must be re-expressed in Bonsai |
| Standard data format, readable by `harp-data` / `harp-python` | A real retraining cost for experimenters |
| Full tooling: toolkit, regulator, VS Code extension | The GUI, configs and validation are lost or rebuilt |
| Trivial to combine with cameras, ephys, other HARP devices | Highest risk, longest path, blocks all other progress |

### Option B3 — Keep `pc_app`, but make the data standard-readable

B1 plus: `pc_app` also writes the raw HARP stream to a binary dump, so any recording can
be re-read with `harp-data` / `harp-python` and shared with people who have never heard
of the Beatbox.

| ✅ | ❌ |
|---|---|
| Everything B1 gives, plus interoperable data | Two recording paths to keep consistent |
| Raw stream is a perfect audit trail — reprocess without re-running animals | Slightly more disk, slightly more code |
| Leaves the door open to B2 later, at no extra cost | Still no live Bonsai integration |

### Recommendation: **B1 now, B3 as soon as the link is stable, B2 only if the lab wants it**

The experiment logic in `pc_app` is domain knowledge, not protocol code, and rewriting it
in Bonsai buys nothing scientifically. But the *data* should be standard, and B3 costs
almost nothing: HARP messages are self-describing, so dumping the raw stream to disk is a
few lines. Writing the dump from day one means that even a B2 decision three years from
now can be applied retroactively to old recordings.

## 3.4 Decision C — MicroPython, or `core.pico`?

| | **C1 — HARP in MicroPython** | **C2 — rewrite `MAIN` on `core.pico` (C++)** |
|---|---|---|
| Effort | Small; a codec plus a register table | Large; new toolchain, build system, rewrite of `MAIN` |
| Risk | Low; incremental, reversible | High; `MAIN` is the most complex module |
| Timestamp quality | Limited by the cooperative scheduler and GC pauses | Hardware-grade |
| Sync clock | Would have to be written from scratch | **Included** |
| Tests | The existing CPython test suite keeps working | Rewritten |
| Team familiarity | High | Lower |
| Standards alignment | Our own implementation of a public spec | The reference RP2040 implementation |

### Recommendation: **C1 first**

Prove the register map, the host client and the whole chain in MicroPython, where
iteration is cheap and the existing host-side tests still apply. Then measure. If the
bench shows `MAIN`'s timestamp jitter is good enough for the experiments actually run
here, stop — C1 is the answer. If it is not, port `MAIN` to `core.pico` with a register
map that is already specified, debugged and in production. **C1 makes C2 cheaper; the
reverse is not true.**

## 3.5 The plan

Each phase ends in a state that can be shipped, and nothing before Phase 5 removes an
existing capability.

### Phase 0 — Specify (no code)

- Choose A / B / C above and record the choice.
- Write `beatbox.device.yml`: every intent and event in the current protocol becomes a
  register, modelled on `harp-tech/device.behavior`.
- Open the `WhoAmI` reservation pull request early — it involves other people, so start
  the clock.
- Decide how modules are addressed: `Port` field, or one address block per module.
  *(Suggestion: `Port` = CAN `MODULE` ID, which makes the mapping a no-op.)*
- Settle the pattern-ID namespace once and for all while writing the YAML — the firmware
  and the application disagreed about screen patterns (`bb_mpy_AUDIT.md`, FW-1; fixed in
  V0.0.rc, but the screen firmware still keeps its own copy of the table), and `device.yml` is the right place to end that class of bug permanently.

**Deliverable:** a reviewed `device.yml` and a reserved device ID.

### Phase 1 — A real timebase on `MAIN`

- Implement `R_TIMESTAMP_SECOND` / `R_TIMESTAMP_MICRO` as a monotonic 32 µs clock.
- Stamp **as early as possible** — at `CanManager.rx_t_last`, the tick at which the frame
  left the MCP2515 — and carry the stamp inside the `Event` object instead of taking it
  later in a front-end.
- Record the baseline with the existing bench suite.

**Deliverable:** every `Event` carries an accurate device timestamp, with measured
jitter. *This phase alone improves the science, whatever happens next.*

### Phase 2 — `HarpFrontend`, running alongside the old one

- Write the HARP message codec as a pure, `machine`-free module, unit-tested on CPython
  like everything else below `main_module.py`.
- Add `HarpFrontend` next to `V2Frontend` and `CliFrontend`. It consumes the same
  `Event`s and produces the same `Intent`s — **no change to the CAN core**.
- Implement the common registers: `WhoAmI`, versions, timestamps, `OperationCtrl`
  (Standby/Active + heartbeat), `ResetDev`.
- Drive it with `harp-tech/toolkit` from the command line.

**Deliverable:** a stock HARP tool can enumerate the Beatbox and read its identity.
V2 emulation still works; nothing has been taken away.

### Phase 3 — The application registers

- Map every `Intent` builder to a register write, and every `Event` to a register event.
  Sketch:

  | Address | Register | Type | Access | Replaces |
  |---|---|---|---|---|
  | 32 | `ModulePresence` | U16 | Read / Event | `SCAN` / `SCAN_REPLY` |
  | 33 | `ModuleStatus` | U8 | Read / Event | `GET_STATUS` / `STATUS` |
  | 34 | `ModuleError` | U8 ×2 | Event | common `ERROR` |
  | 40 | `NosepokeBeam` | U8 | Read / Event | `BEAM_STATUS`, `BEAM_EVENT` |
  | 41 | `BarrierState` | U8 | Read / Event | `BARRIER_STATUS`, `BARRIER_EVENT` |
  | 48 | `FeederRequest` | U8 | Write | `REQUEST_REWARD` |
  | 49 | `FeederMotor` | U8 | Write | `REWARD_ON` / `REWARD_OFF` |
  | 50 | `FeederState` | U8 ×2 | Read / Event | `REWARD_STATUS` (state, attempts) |
  | 56 | `LightDuty` | U8 ×3 | Write / Read | `SET_DUTY`, `GET_DUTY` |
  | 57 | `LightEnable` | U8 | Write | `TURN_ON_GROUP` / `TURN_OFF` |
  | 64 | `ScreenLeftPattern` | U8 | Write / Event | `DISPLAY_PATTERN` (+ ack) |
  | 65 | `ScreenRightPattern` | U8 | Write / Event | " |
  | 66 | `ScreenTouch` | U8 | Event | `TOUCH_EVENT` |

  *Illustrative only — the real map is the Phase 0 deliverable.* Note how much room there
  now is: the feeder's four-command ceiling simply disappears.
- Enforce Standby/Active: no events in Standby, auto-standby when the host disconnects.

**Deliverable:** the full Beatbox function set is reachable over HARP.

### Phase 4 — The host side

- Add `HarpBackend` implementing `HwBackend`, on top of the `harp` Python packages. The
  switch point is already there and already documented in `hw_box.py`.
- Log the **device** timestamp instead of the PC's `time.time()` — the single biggest
  data-quality win of the whole project.
- Add the raw-stream dump (Option B3).
- Run an experiment both ways and compare the logs trial by trial.

**Deliverable:** experiments run over HARP, with equivalence against V2 demonstrated.

### Phase 5 — Cut over

- Make HARP the default; keep V2 emulation behind the deploy-time flag for one season.
- Fold `cli_protocol` into the HARP path or keep it purely as a bring-up aid.
- Publish `device.yml` and generate the Python/Bonsai interfaces from it.
- Delete the V2 emulation, the pin maps and the pin-word bitfields. Several hundred lines
  of legacy, and an entire class of bug, go away.

### Phase 6 — *(optional)* Hardware clock synchronisation

Only needed if the Beatbox must share a timeline with other HARP hardware. It requires:

- a **3.5 mm jack input** on the main module board (`Switchcraft 35RASMT2BHNTRX` per the
  spec, with the reference sender/receiver circuit from the protocol repository) —
  **an ECAD change, so it must be anticipated at the next board revision even if the
  feature is deferred**;
- a UART at 100 kbit/s decoding the 6-byte `0xAA 0xAF` + `U32` second packet, with the
  last byte used as the trigger edge;
- `R_CLOCK_CONFIG` implemented (repeat / generate / lock);
- a clock source on the rig — a Harp Clock Synchronizer, Timestamp Generator, or another
  HARP device configured to generate.

> **Act on this now even if you defer the feature:** adding a jack footprint to the next
> PCB revision is nearly free; retrofitting it to a deployed fleet is not.

## 3.6 Risks and honest caveats

| Risk | Why it matters | Mitigation |
|---|---|---|
| **CAN frames lost under burst** (known roadmap item) | HARP will faithfully report a gap that was already there. It does not cause the loss, but it makes it visible and attributable. | Fix before Phase 3. It is a prerequisite, not a side quest. |
| **MicroPython latency and GC pauses** | Caps achievable timestamp jitter under A1 + C1. | Measure in Phase 1 against a real number. Escalate to `core.pico` only if the number fails. |
| **Timestamp means "`MAIN` saw it", not "it happened"** | The CAN hop and the peripheral's own scheduling sit between the two. | Quantify the offset per module with the logic analyser (bench P5); a *stable* offset can be subtracted, a *variable* one cannot. |
| **`Port` is a thinly-used corner of HARP** | Third-party tools may not handle hub devices gracefully. | Validate against `harp-tech/toolkit` in Phase 2, while backing out is still cheap. |
| **`WhoAmI` reservation needs outside parties** | Can block publication, not development. | Start the PR in Phase 0; develop against a provisional ID. |
| **Dual-protocol period** | Two host paths to keep working. | It is also the mitigation — it is what makes every phase reversible. Time-box it. |
| **Scope creep into a rewrite** | "While we're in there…" is how migrations die. | The CAN core, the peripheral modules and the experiment logic are explicitly **out of scope**. |

## 3.7 What this buys, concretely

- **Timestamps that mean something.** Reaction times stop including the PC's mood.
- **Interoperability.** Beatbox data lines up with cameras, ephys and other HARP boxes.
- **Less code to own.** Message codec, host client, data reader, CLI and GUI tools all
  come from upstream.
- **A protocol that fits.** 224 application registers instead of four commands per module.
- **Self-documenting hardware.** `device.yml` is the contract, and the host interface is
  generated from it — the screen-pattern mismatch (`bb_mpy_AUDIT.md` FW-1) becomes
  structurally impossible.
- **Legacy retired.** The V2 pin-word emulation and its hardware-shaped assumptions go.
- **Data that outlives the project.** A raw HARP dump is readable by standard tools long
  after the current team has moved on.

---

## Appendix A — Vocabulary

| Term | Meaning |
|---|---|
| **Controller** | the PC side of a HARP link |
| **Device** | the microcontroller side |
| **Register** | a numbered, typed slot; the only addressable thing in HARP |
| **Command / Reply / Event** | the three HARP message types |
| **`WhoAmI`** | globally unique device-type identifier (`U16`) |
| **`Port`** | which sub-device a message concerns, on a hub |
| **Standby / Active** | device modes; events are suppressed in Standby |
| **Harp Sync Clock** | 1 Hz serial time broadcast over a 3.5 mm audio cable |
| **`device.yml`** | machine-readable device + register description; generates code |
| **Intent / Event** (Beatbox) | the firmware's internal, transport-agnostic value types |
| **V2 / bbv2** | the previous ATmega-based Beatbox generation, currently emulated |

## Appendix B — Sources

**HARP** (`harp-protocol-v1.13.0`)

- `BinaryProtocol-8bit.md` — message format, types, checksum
- `BinaryProtocol-32bit.md` — the 32-bit-aligned variant
- `Device.md` — common registers, operation modes
- `SynchronizationClock.md` — sync clock and physical connector
- `whoami.md` / `whoami.yml` — the device ID registry
- `schema/device.json`, `schema/registers.json` — the `device.yml` schema

**HARP ecosystem** — `harp-tech/protocol`, `core.pico`, `generators`, `python`,
`toolkit`, `whoami`, `device.behavior`, `templates`

**Beatbox**

- `ARCHITECTURE.md` — architecture, intents/events, roadmap
- `micropython/README.md` — firmware layout, deployment, operating modes
- `micropython/beatbox_intermodule_protocol.MD` — the CAN protocol
- `micropython/doc/bench_design.md` — real-time measurement framework (was `bench.md`)
- `bb_mpy_AUDIT.md` — point-in-time firmware audit, not kept in the repository
- `micropython/libs/` — `can_protocol.py`, `beatbox_module.py`
- `micropython/modules/main_module/` — `bb_intents.py`, `bb_events.py`,
  `bb_frontends.py`, `main_module.py`
- `pc_app/beatbox/` — `comm/backend.py`, `comm/hw_box.py` (`communications.md`, not kept in the repository)
