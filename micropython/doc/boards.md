# Boards guide: install and update the box's firmware

The box contains several boards, each a small computer (an RP2040 chip
running MicroPython): **MAIN** (talks to the app), **FEEDER**, **SCREEN_LEFT**,
**SCREEN_RIGHT**, **LIGHTING**, **IR_BARRIER**, and **NOSEPOKE** when present.
They talk to each other over a cable called the CAN bus. Each runs its own
program, the *firmware*, made of two layers:

- **MicroPython**, installed once per board (section 3);
- **the Beatbox code** for that board's role, copied from this repository
  (section 4). This is what changes with updates.

This guide is written for people with no programming background. It assumes
the app is installed ([README, section 1](../../README.md#install)),
from a `git clone` (a ZIP download lacks some files needed here).

## When you need this guide

- A box is built, or a board is new or replaced: sections 1–5.
- The repository was updated and the firmware changed, or the app warns
  *beatbox_protocol version mismatch* when connecting: sections 1, 4, 5.
- A board misbehaves after the outputs were tested from the app: section 5,
  then ask the maintainers.

You don't need it to run experiments on a box that works.

---

## 1. Install the board tools (once per computer)

In a terminal ([how to open one](../../README.md#install)):

```sh
cd Documents/Open-BeatBox_Software/micropython     # wherever you cloned it
conda env create -f environment.yml
```

This creates a second environment, `bb_mpy` (with `mpremote`), separate from the app's
`beatbox`. Every time you work on the boards, open a terminal and type
`conda activate bb_mpy` first, then `cd` to `micropython`.

## 2. Before you start

- **Close the Beatbox app.** Only one program can talk to a board at a time.
- **Power the box.**
- **Use the board's own USB connector**, the one on the RP2040 module of each
  board. The MAIN board also has the USB connector of the app link (FTDI):
  that one is not used here.
  <!-- TODO maintainers: add a photo of each board with its connector marked. -->
- Plug **one board at a time** into the computer. The tools talk to the first
  board they find.
- Use a data USB cable (some cables only charge).

## 3. Install MicroPython on a new board

Only for a board that never ran MicroPython, or on the maintainers' request.

1. Plug the board in. A board that never ran anything appears directly as a
   USB drive named **RPI-RP2**. Otherwise, put it in bootloader mode: hold its
   **BOOT** button, press and release **RESET**, release **BOOT** (or, if it
   already runs MicroPython, type `mpremote bootloader` in the `bb_mpy`
   terminal). The **RPI-RP2** drive appears.
2. Drag the MicroPython file onto that drive. The file is in this folder:
   `ADAFRUIT_FEATHER_RP2040-20260406-v1.28.0.uf2`.
3. The drive disappears: the board restarted with MicroPython.

**Ask the maintainers which file to use before flashing**: the boards of the
current box don't all run the same MicroPython version
([ROADMAP 3.1](../../ROADMAP.md#3-firmware)), and a board with a different
version may behave differently.

## 4. Update the boards

This copies the Beatbox code onto every board, one after the other:

```sh
conda activate bb_mpy
cd Documents/Open-BeatBox_Software/micropython
python tools/deploy_module.py --role ALL --clean
```

The tool goes through the roles in this order: MAIN, FEEDER, NOSEPOKE,
SCREEN_LEFT, SCREEN_RIGHT, IR_BARRIER, LIGHTING. For each one it asks:

```
[3/7] NOSEPOKE (nosepoke)
Connect the board for 'NOSEPOKE', then [Enter] deploy  [s] skip  [q] quit:
```

Plug in that board's USB, then press Enter. Press `s` for a board the box
doesn't have (NOSEPOKE, currently). Each board can take a minute and ends with
`Deployed build … (git …)`. At the end, a summary lists each role as
`deployed`, `skipped` or `failed`.

- **Each board remembers its role.** If you plug in the wrong board, the tool
  refuses before changing anything and offers `[Enter] retry  [s] skip
  [q] quit`: plug in the right board and press Enter.
  A **brand-new** board has no role yet and takes the one being deployed, so
  label your boards.
- `--clean` erases the board's old files first. Keep it: leftover files can
  cause strange behaviour.
- To update one board only, for example the feeder:
  `python tools/deploy_module.py --role FEEDER --clean`.

## 5. Check what a board runs

With one board plugged in:

```sh
mpremote
```

then press **Ctrl + C**, then **Ctrl + D**: the board restarts and prints
lines like:

```
[boot] role=FEEDER entry=feeder instance=0 schema=1
[boot] build=1a2b3c4d git=v0.0.rc deployed=2026-12-01T15:40:00Z mpy=1.28.0
```

- `role`: the board's role. It must match the board.
- `git`: the version of the code. All boards of a box should show the same
  one. A `-dirty` ending means it was copied from a modified folder: fine
  for testing, not for experiments.
- `build`: a fingerprint of the code on that board. Two boards with the same
  role and the same `git` show the same `build`.
- `mpy`: the MicroPython version of the board.

Exit with **Ctrl + ]** (or **Ctrl + X**).

For MAIN, connecting the app also shows these versions in its log and writes
them in every session file (`Versions:` row).

## 6. If something fails

| Symptom | What to do |
|---|---|
| `could not enter raw repl`, or an error in the middle of a board | press the board's RESET button (or unplug and replug it), then Enter to retry. This happens sometimes; it is harmless |
| `no device found` | board plugged with a data cable? Only one program using it? Try another USB port |
| The tool refuses the role | wrong board plugged in (section 4) |
| `MemoryError` in the boot lines | the board's MicroPython version: tell the maintainers ([ROADMAP 3.1](../../ROADMAP.md#3-firmware)) |
| The app warns about a version mismatch after the update | update the app too ([README, section 2](../../README.md#update)), then reconnect |

The technical reference for the boards (developer level) is the
[firmware README](../README.md).
