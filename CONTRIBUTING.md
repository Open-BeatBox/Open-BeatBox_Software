# Contributing

> **Public copy.** This file comes from the ICM development repository at tag
> `V0.0.rc` (commit `d739cb2`, `CONTRIBUTING.md`); only paths and links were adapted to this
> repository's layout. Development happens in the ICM repository; the commit and tag
> conventions below are the developers'. In this repository `pc_app/pyproject.toml` pins beatbox-protocol
> to the commit of the firmware submodule, and "README" means this repository's [README](README.md).

How to set up, test, deploy and record your work on the Beatbox software.
Installing and using the app without programming background is in the
[README](README.md); keep it in step with the app when you change behaviour
a user can see.
Architecture: [`ARCHITECTURE.md`](ARCHITECTURE.md). Open work:
[ROADMAP](ROADMAP.md).

## Rules

1. **The code is the reference.** When documentation and code disagree, the
   code is right and the documentation is fixed, in the same change as the
   code when you change behaviour.
2. **Every result names the code it was obtained on.** Bench reports, session
   CSVs and board boot lines record versions automatically (see below);
   results go to [`tests_and_measurements`](tests_and_measurements/README.md).
3. **Collect data only with committed code.** A `-dirty` revision in a
   session CSV or a bench report means uncommitted changes: the result can't
   be reproduced.
4. **Test on the host first.** Protocol layers, parsers and mappings run on
   CPython; add a test there before trying on a board.

## Setup

Developers install exactly like users, nothing more:

- the app: [README, section 1](README.md#install)
  (Miniforge, git, clone with submodules, the `beatbox` environment, serial
  port access);
- the board tools: [boards guide, section 1](micropython/doc/boards.md#1-install-the-board-tools-once-per-computer)
  (the `bb_mpy` environment).

Both environments already contain `pytest` (and `pytest-qt` for the app).
`git` must be on the PATH for the version records; without it they say
`unknown` but everything else works.

**beatbox-protocol** (the serial frame format shared by the app and MAIN)
comes from two places:
- the app installs it with pip from its GitLab repository, unpinned. To get
  the latest in an existing environment:
  `pip install --force-reinstall --no-deps git+https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol.git`;
- the firmware copies it from the submodule
  `micropython/libs/beatbox-protocol`, which points to one commit.
  To move it to the latest: `git submodule update --remote micropython/libs/beatbox-protocol`,
  then commit the new pointer.

At connect the app compares its version with MAIN's and warns on a mismatch
([ROADMAP 2.1–2.3](ROADMAP.md#2-protocol-and-versions)).

## Tests

```sh
cd micropython && python -m pytest tests -q     # firmware, CPython, no hardware
cd pc_app && python -m pytest tests -q          # app, pytest-qt, no hardware
```

Headless machines: `QT_QPA_PLATFORM=offscreen` before the app tests. The app
tests fail if a test writes the package config
(`pc_app/beatbox/config/experiment.cfg`): use a temporary experiment folder.

Constraints for code that runs on the boards
([firmware README](micropython/README.md#micropython-constraints-worth-knowing)):
no 3.10+ type syntax in shared code, compare ticks with `ticks_diff`, nothing
blocking or allocating in interrupt handlers or hot paths.

## Deploying and running

- Firmware: flash MicroPython, then deploy with
  `micropython/tools/deploy_module.py`
  ([firmware README](micropython/README.md)). Deploy every board from
  the same commit, with `--clean` before a measurement or data collection.
- App: `beatbox` ([app guide](pc_app/doc/README.md)).
- Bench: [user guide](micropython/doc/bench.md).

## What each part records

| Where | What | Source |
|---|---|---|
| Each board, at boot (USB REPL) | `[boot] build=… git=… deployed=… mpy=…` | `deploy.json` written by `deploy_module.py`, `os.uname()` |
| Each board's filesystem | `deploy.json`; `deploy_files.json` (hash per file) | `deploy_module.py` |
| Session CSV, at experiment start | `Versions:` row (app revision and beatbox-protocol; MAIN build, beatbox-protocol, MicroPython), `FTDI latency timer`, `Config used` | the app, MAIN's handshake |
| Bench report JSON | `meta.git` (PC), `boards` (MAIN build/git/deployed/mpy, peripherals' 16-bit build) | `bench_pc.py` |

The **build id** is a hash of exactly the files deployed to a board (path and
content, line endings ignored): same build = same code, whatever the git
state. A bench deploy has a different build from a production deploy of the
same commit (it adds `bb_bench.py`). Compare two boards' `deploy_files.json`
to see which files differ.

## Commits and versions

- Commit messages start with a keyword: `FEATURE`, `BUGFIX`, `UPDATE`,
  `TESTS`, `DOC`, `INTEGRATION`. Add `/TEMPORARY` for a stopgap meant to be
  replaced (and put the real fix on the ROADMAP).
- One topic per commit; the body says why, and what was checked.
- Versions are annotated tags on `main` (`git tag -a v0.0.rc -m "…"`),
  pushed explicitly (`git push origin v0.0.rc`). A version label (V0.0.rc…)
  covers the app and every board's firmware from that commit.
- Behaviour that only hardware can show gets a check in the next
  `rig_validation_<version>.md`; timing changes get a bench session.
