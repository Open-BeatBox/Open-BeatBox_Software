# Tests and measurements

> **Public copy.** This file comes from the ICM development repository at tag
> `V0.0.rc` (commit `d739cb2`, `07_tests_and_measurements/`); only paths and links were adapted to this
> repository's layout. **Reports only:** the raw JSON reports (`raw/` folders) and
> `trace_analysis.py` are not copied here, so links to `raw/` do not resolve. Results were obtained by the
> developers on their rig, not by the maintainers of this repository.

Results obtained on the real rig: bench sessions (timing) and rig validations
(behaviour). Methods live with the code
([bench user guide](../micropython/doc/bench.md),
[bench design](../micropython/doc/bench_design.md)); this folder keeps
what was measured, on which code, and what it means.

## Versions

Every result names the code it was obtained on. A version label covers the app
and the firmware of every board, deployed from the same commit.

| Label | Code | Notes |
|---|---|---|
| **V0.0.beta** | firmware `ebc5941` | first bench session; versions not yet recorded by the tools |
| **V0.0.rc** | tag `v0.0.rc` on `main` | first version whose boards, app and bench reports record what they run (build id, git revision, MicroPython) |

From V0.0.rc on, check a result's versions in its data: the `boards` and `meta`
sections of a bench report, the `Versions:` row of a session CSV, the boot
lines of a board.

## Sessions

| Folder / file | Version | Date | Content | Status |
|---|---|---|---|---|
| [`bench_2026-11-18_v0.0.beta/`](bench_2026-11-18_v0.0.beta/bench_report.md) | V0.0.beta | 2026-11-18 | bench phase 1: where MAIN spends time, CAN loss, recommendations | complete |
| [`bench_2026-12-04_v0.0.rc/`](bench_2026-12-04_v0.0.rc/README.md) | V0.0.rc (`V0.0.rc-dev`) | 2026-12-04, 2026-12-07 | bench phase 1 rerun with traces, comparison with V0.0.beta, timestamp uncertainty | complete |
| [`rig_validation_v0.0.rc.md`](rig_validation_v0.0.rc.md) | V0.0.rc | | behaviour of the V0.0.beta → V0.0.rc changes on hardware | **in progress** |

**The two bench sessions were not run in the same conditions** (the echo print
was on in V0.0.beta, the app was not connected, versions were not recorded).
Comparisons between them are indicative; the differences are listed in the
V0.0.rc analysis, §1.

## Adding a session

- Bench: a folder `bench_<YYYY-MM-DD>_<version>/` with the analysis
  (`README.md`, start from the V0.0.rc one) and the unchanged JSON reports in
  `raw/`. Every report of a session must have the same MAIN build and PC
  revision.
- Rig validation: `rig_validation_<version>.md`, one row per check, with the
  conditions (versions, rigs) at the top.
- Add a row to the tables above. A session is never edited after the fact
  except to correct a mistake, stated as such.
