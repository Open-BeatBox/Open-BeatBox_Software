"""Generic BeatBox boot dispatcher.

This file is identical on every board.  The board's personality comes from
``board_id.json`` written once at provisioning time by ``deploy_module.py``.

Boot sequence:
    1. read and validate ``board_id.json``
    2. import the module named by its ``entry`` field
    3. call ``entry.main(role=..., instance=...)``

Any failure prints a diagnostic and returns, leaving the REPL reachable so a
mis-provisioned board can always be recovered over USB.
"""

import sys


def _fail(message):
    print("[boot] ERROR:", message)
    print("[boot] dropping to REPL; fix board_id.json or redeploy with deploy_module.py")


def _print_exception(exc):
    printer = getattr(sys, "print_exception", None)
    if printer is not None:
        printer(exc)


def run():
    try:
        import board_id as board_id_lib
    except ImportError:
        _fail("board_id.py is missing from the board filesystem")
        return

    try:
        identity = board_id_lib.load()
    except board_id_lib.BoardIdError as exc:
        _fail(str(exc))
        return

    print("[boot]", identity.describe())

    try:
        import bb_version
        print("[boot]", bb_version.describe())
    except Exception as exc:  # noqa: BLE001 - version info must never block boot
        print("[boot] version unavailable:", exc)

    try:
        import bb_profile
        print("[boot]", bb_profile.load_config().describe())
    except Exception as exc:  # noqa: BLE001 - profiling must never block boot
        print("[boot] profiler unavailable:", exc)

    try:
        import bb_bench
    except ImportError as exc:
        try:
            import os
            os.stat("bench.json")
            print("[boot] bench.json present but bb_bench unavailable:", exc)
        except OSError:
            pass  # production board: bench not deployed
    else:
        try:
            print("[boot]", bb_bench.load_config().describe())
        except Exception as exc:  # noqa: BLE001 - bench must never block boot
            print("[boot] bench config error:", exc)

    try:
        module = __import__(identity.entry)
    except ImportError as exc:
        _fail("cannot import entry module '{}': {}".format(identity.entry, exc))
        return

    entry_main = getattr(module, "main", None)
    if entry_main is None:
        _fail("module '{}' has no main() function".format(identity.entry))
        return

    try:
        entry_main(role=identity.role, instance=identity.instance)
    except KeyboardInterrupt:
        print("[boot] interrupted by user")
    except Exception as exc:  # noqa: BLE001 - last resort, must not brick the board
        _fail("{} raised {}: {}".format(identity.entry, type(exc).__name__, exc))
        _print_exception(exc)


if __name__ == "__main__":
    run()
