# Host link: the V2 serial session between the app and MAIN

What travels on the serial link between `pc_app` and MAIN in V2 mode (the
default, `CLI_MODE = False`), and how each side reacts. MAIN's side is
`modules/main_module/bb_v2_comm.py` (`V2WireCodec`); the app's side is
`pc_app/beatbox/comm/serial_com.py` (`BeatBoxCommunicator`). The frame format
itself (CRC8, message types) is defined once, in the
[beatbox-protocol](https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol)
package used by both.

The protocol emulates the previous generation (BB Mega V2, an ATmega): the
app writes a 16-bit output word and reads an 8-bit input byte. MAIN turns
those into CAN messages ([architecture](../../ARCHITECTURE.md)).

## Physical link

MAIN's UART0 (TX GP0, RX GP1), 921600 baud 8N1, through the FT230X soldered
on the MAIN board; one text line per frame, `\n`-terminated. MAIN's debug
output stays on its own USB REPL, never on this link.

## Frames

Two shapes:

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

## Handshake

1. At boot MAIN sends `starting` and `inited` once, then
   `ready:handshake(status=WAITING,…)` every 0.5 s.
2. The app sends `ready` (framed, with a sequence number) on Connect, and again
   on every `WAITING` it sees: its first `ready` is lost if MAIN was still
   booting.
3. On the app's `ready`, MAIN takes its sequence number as the reference
   (next expected = that number + 1), answers
   `ready:handshake(status=RECEIVED,…)` once, and starts the session.
4. The app considers the handshake done only on `RECEIVED`. It gives up after
   10 s (`HANDSHAKE_TIMEOUT`), so pressing Connect while MAIN boots works.

Fields of the handshake frame (both statuses):

| Field | Value |
|---|---|
| `status` | `WAITING` until the app's `ready` arrived, then `RECEIVED` |
| `proto` | MAIN's beatbox-protocol version (`__version__`) |
| `build` | id of the code deployed on MAIN (`deploy.json`, see the [firmware README](../README.md#what-a-board-runs)); `unknown` if deployed without it |
| `mpy` | MAIN's MicroPython release (`os.uname().release`) |

The app logs these fields and writes them to the session CSV (`Versions:`
row). If MAIN's `proto` major.minor differs from the app's, or MAIN doesn't
report it, the app logs a warning and writes it to the CSV, **but still
connects**; refusing is on the [ROADMAP](../../ROADMAP.md).

Older firmware: before the confirmed handshake MAIN sent
`ready:handshake(status=)`; the app accepts it with a warning (update MAIN).
Before the version fields, versions show as `unknown`.

**Reconnecting without resetting MAIN**: the app's new `ready` arrives as a
framed command. MAIN acks it, restarts the numbering from it, and answers
`ready:handshake(status=RECEIVED,…)` as at boot.

## Session

**Sequence numbers.** Every framed command from the app carries the next
number (mod 256). MAIN checks it: on a gap it sends
`error:…Seq mismatch(<frame>)`, takes the received number as the new
reference, and **still processes the frame**. MAIN's own frames carry its
current counter; the app does not check them.

**`set:` (output word).** MAIN parses the 4-hex-digit word first; a malformed
frame gets `error:…Invalid format` or `Invalid payload` and is not acked.
Otherwise: `ack` (echoing the previous output word), then the outputs are
applied (CAN messages to the peripherals), then `done:<seq>`. `done` means
MAIN sent the CAN commands, not that the actuator moved.

**`wait:`** MAIN acks and defers every following line by 1 s, without blocking
CAN (V2 blocked).

**Inputs.** MAIN sends `state:x<seq><byte><crc>` when an emulated input
changes, and once after the boot handshake (sensors are active-low, so the
app needs the initial levels). After a reconnect without resetting MAIN, no
state frame is sent: the app doesn't know the input levels until one changes
([ROADMAP](../../ROADMAP.md)). **It carries no time: the app timestamps the
event when it parses the line.**

**Errors.** `error:s<seq><reason>(<frame>)<crc>`, reasons `Invalid format`,
`CRC mismatch`, `Seq mismatch`, `Invalid payload`. The app logs them as
`MAIN reported an error: …`.

## How the app detects a broken link

| Situation | Detection | Result |
|---|---|---|
| USB unplugged, MAIN powered off | read or write fails | *Serial connection lost* dialog, experiment stopped and marked in the CSV |
| MAIN reset while connected | `starting` / `inited` received after the handshake | same, reason *MAIN restarted* |
| MAIN hung | no reply for 30 s after a frame (`REPLY_TIMEOUT_S`) | same, reason *no reply from MAIN* |
| A frame without ack | ack bookkeeping (last 64 frames) | warning `No ack from MAIN for frame seq …` |
| Unparsable line | bad CRC or format | warning `Dropped invalid line from MAIN` (should never happen: count them) |

## Timing

- MAIN polls the UART every 5 ms and writes queued lines back to back.
- On the PC, the FTDI driver holds incoming bytes up to its latency timer
  (16 ms by default). On Linux the app sets it to 1 ms at connect and records
  the value in the session CSV; on Windows and macOS it does not
  ([ROADMAP](../../ROADMAP.md)).
- Measured delays: [bench sessions](../../tests_and_measurements/README.md).

## Module commands (`--protocol 3`)

The app can send `mod` frames (module commands) instead of output words.
MAIN does not implement them: it acks them and does nothing. The app warns
at startup. Use the default `--protocol 2`.
