# Open-BEATBox — Software

Software for the Open-BEATBox apparatus: the PC application and the firmware
of the box modules.

## Version

The code on this branch is **V0.0.rc**, a release candidate: the ICM
development repository at commit `d739cb2e27d4a34e2d4f709d5b1369927a6831e6`,
annotated tag `V0.0.rc` of 9 December 2026 ("ready for extensive testing,
before improving roadmap items").

- It is intended for the new (final) circuit boards. The maintainers of this
  repository have **not yet validated it on those boards**, and the `MAIN` pin
  map of this version does not match the final `BB_RPI_shield_V1` netlist for
  five signals (see *Known issues* in [`CHANGELOG.md`](./CHANGELOG.md)).
- The developers' own checks on their rig are in
  [`tests_and_measurements/`](./tests_and_measurements/README.md); their list
  of known issues and planned work is [`ROADMAP.md`](./ROADMAP.md).
- What changed since the previous public state (release `biorxiv-v1`):
  [`CHANGELOG.md`](./CHANGELOG.md).

The version described in the preprint is release `biorxiv-v1` (see *Citing*).

## Contents

- [`pc_app/`](./pc_app) — the host application (PC), which runs the
  experimental protocol and talks to the `MAIN` module over serial. Guide:
  [`pc_app/doc/README.md`](./pc_app/doc/README.md).
- [`micropython/`](./micropython) — the module firmware (RP2040). Installing
  or updating the boards step by step:
  [boards guide](./micropython/doc/boards.md); developer reference:
  [firmware README](./micropython/README.md).
- [`ARCHITECTURE.md`](./ARCHITECTURE.md) — how the host application, the main
  module and the peripheral modules fit together, and the serial link between
  the application and `MAIN`.
- [`ROADMAP.md`](./ROADMAP.md), [`CONTRIBUTING.md`](./CONTRIBUTING.md) — the
  developers' known issues, planned work and conventions.
- [`tests_and_measurements/`](./tests_and_measurements/README.md) — the
  developers' bench and rig validation reports (reports only, no raw data).

An early, hardware-free `tkinter` mock-up of the interface is kept for
reference on the
[`mock_gui`](https://github.com/Open-BeatBox/Open-BeatBox_Software/tree/mock_gui)
branch. It is deprecated.

## Getting the code

Four firmware libraries are Git submodules, so clone with:

```
git clone --recurse-submodules https://github.com/Open-BeatBox/Open-BeatBox_Software.git
```

In an existing clone, run `git submodule update --init --recursive` after
`git pull`.

Archive downloads (the GitHub *Download ZIP* button, release archives and the
Zenodo record) do **not** contain submodules: the four folders below arrive
empty, and the boards cannot be deployed from such a copy. Fetch them at the
pinned commits if you start from an archive:

| Folder | Source | Commit |
| --- | --- | --- |
| `micropython/libs/beatbox-protocol` | [ICM `beatbox-protocol`](https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol) | `30049d8` (version 0.2.1) |
| `micropython/libs/ILI9341-parallel-TFT-driver-for-micropython` | [HughMaingauche/ILI9341-parallel-TFT-driver-for-micropython](https://github.com/HughMaingauche/ILI9341-parallel-TFT-driver-for-micropython) | `6c82d2f` |
| `micropython/libs/microPython_MCP2515` | [zajili/microPython_MCP2515](https://github.com/zajili/microPython_MCP2515) | `cec3016` |
| `micropython/libs/microPython_PCA9955B` | [zajili/microPython_PCA9955B](https://github.com/zajili/microPython_PCA9955B) | `6ed4d29` |

`pc_app` installs the same `beatbox-protocol` commit from its `pyproject.toml`.

## Install

The application, from a clone (needs [Miniforge](https://github.com/conda-forge/miniforge)
or another `conda`, and `git`):

```
cd Open-BeatBox_Software/pc_app
conda env create -f environment.yml
conda activate beatbox
pip install -e .
beatbox --help
```

Then see the [application guide](./pc_app/doc/README.md): connect to `MAIN`,
select an **experiment folder** (its settings live in
`<experiment>/experiment.cfg`), start. Each start creates its own session
folder inside the experiment folder.

The boards, from the same clone (second environment, `bb_mpy`, which includes
`mpremote`):

```
cd Open-BeatBox_Software/micropython
conda env create -f environment.yml
conda activate bb_mpy
python tools/deploy_module.py --role ALL --clean
```

The [boards guide](./micropython/doc/boards.md) explains each step (one board
at a time on its own USB connector, MicroPython first on a new board). The
deploy tool moved: it was `micropython/deploy_module.py` in release
`biorxiv-v1` and is now `micropython/tools/deploy_module.py`, driven by
`--role`.

## Update

```
git pull
git submodule update --init --recursive
conda activate beatbox
cd pc_app
pip install --force-reinstall --no-deps "git+https://gitlab.com/icm-institute/rnd-unit-public/rnd_unit_libs/beatbox-protocol.git@30049d8e0748c2c4b97f3f256403fe0553f4f858"
pip install -e .
```

The `--force-reinstall` line brings `beatbox-protocol` to the commit this
version pins (0.2.1); the application's other dependencies did not change
since release `biorxiv-v1`.

Update the application and **all** boards together: this version changes the
handshake between the application and `MAIN`, and the screen pattern codes.
Redeploy the boards as in *Install*. On connection the application logs the
versions reported by `MAIN` and warns if the two sides do not run the same
`beatbox-protocol` major.minor version.

## Status

This is a release candidate of an ongoing development version. Interfaces,
CAN payloads and the host wire protocol are still moving; see
[`ROADMAP.md`](./ROADMAP.md).

## Licence

GNU Affero General Public License v3.0 or later (**AGPL-3.0-or-later**). See
[`LICENSE`](./LICENSE).

Third-party libraries under `micropython/libs/` keep their own licences:

| Library | Licence |
| --- | --- |
| `microPython_MCP2515` (CAN driver, zajili's fork of capella-ben's library, with project changes; submodule) | MIT |
| `microPython_PCA9955B` (LED driver, zajili's MicroPython port of noelanderson's `CircuitPython_PCA9955B`; submodule) | MIT |
| `ILI9341-parallel-TFT-driver-for-micropython` (screen driver, submodule) | GPL-3.0 |
| `beatbox-protocol` (host wire format, ICM RnD unit, submodule) | MIT |

Each submodule carries its own licence file.

## Citing

If you use this software in published work, please cite **both**:

1. the reference preprint of the platform:

   > Euvrard M, Benzina N, Domingues D, Mondragón-González SL, Huzard D, Penderia G, Travert-Jouanneau Y, Lavielle O, Lousada E, Schreiweis C, Lorenz A, Pavlov P, Ajili Z, Lebegue L, Tissier P, Burguière E. "Open-BEATBox: an open-source autonomous operant chamber for high-throughput data acquisition of complex behaviour." bioRxiv, 2026. doi: [10.64898/2026.11.07.765109](https://doi.org/10.64898/2026.11.07.765109)

2. the Zenodo record of the release you used. Each release of this repository
   is archived on Zenodo with its own DOI; the version described in the
   preprint is release `biorxiv-v1` (DOI [10.5281/zenodo.24080479](https://doi.org/10.5281/zenodo.24080479);
   all versions: [10.5281/zenodo.24080478](https://doi.org/10.5281/zenodo.24080478)). `CITATION.cff` carries the metadata (GitHub's
   *Cite this repository* button). The firmware has no record of its own: it
   is part of this repository, so cite this record for it too.

## Related repositories

- [Open-BeatBox_Hardware](https://github.com/Open-BeatBox/Open-BeatBox_Hardware) — CAD, 3D-printing and laser-cutting files, KiCad boards (CERN-OHL-S-2.0)
- [Open-BeatBox_Documentation](https://github.com/Open-BeatBox/Open-BeatBox_Documentation) — manual, assembly tutorials, Master BOM (CC-BY-4.0)
- [Open-BeatBox.github.io](https://github.com/Open-BeatBox/Open-BeatBox.github.io) — project website and manual build pipeline
- [Open-BeatBox_Firmware](https://github.com/Open-BeatBox/Open-BeatBox_Firmware) — placeholder that points to `micropython/` here

## Project links

- Project website: https://open-beatbox.github.io/
- Manual: https://open-beatbox.github.io/docs/manual/

## Issues

Please report problems with this software in this repository's
[issue tracker](https://github.com/Open-BeatBox/Open-BeatBox_Software/issues).
