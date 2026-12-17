#!/usr/bin/env python3
"""Provision a MicroPython board for a BeatBox role using mpremote.

A board's personality lives in ``board_id.json`` on its filesystem, written once
at provisioning time.  Every board receives the same generic ``main.py``, which
reads that file at boot and imports the matching entry module.

    ./tools/deploy_module.py --role SCREEN_RIGHT --port /dev/ttyACM0   # provision
    ./tools/deploy_module.py --role SCREEN_RIGHT --port /dev/ttyACM0   # update code
    ./tools/deploy_module.py --role SCREEN_LEFT --force-id             # repurpose
    ./tools/deploy_module.py --role SCREEN_RIGHT --clean               # wipe first
    ./tools/deploy_module.py --role ALL --clean                        # whole rig
    ./tools/deploy_module.py --show-id                                 # inspect
    ./tools/deploy_module.py --list-roles

With ``--role ALL`` the script walks every known role in turn and pauses before
each one so the USB cable can be moved to the right board:

    [3/8] FEEDER (feeder)
    Connect the board for 'FEEDER', then [Enter] deploy  [s] skip  [q] quit:

All other options (``--port``, ``--instance``, ``--clean``, ``--force-id``,
``--dry-run``) apply to every board of the run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

BOARD_ID_REMOTE = ":board_id.json"
SCHEMA_VERSION = 1

# Pseudo-role accepted on the command line to mean "walk every role".
ALL_ROLES = "ALL"

# Files never removed by --clean: the bootloader hook is not managed by this
# script, so wiping it could change how the board starts up.
CLEAN_KEEP: tuple[str, ...] = ("boot.py",)


@dataclass(frozen=True)
class CopySpec:
    local: Path
    remote: str
    optional: bool = False      # skipped, not an error, when the local file is missing


@dataclass(frozen=True)
class Role:
    """A board personality: which module boots, and what it needs to run."""

    entry: str
    source: Path
    extras: tuple[CopySpec, ...] = ()


# Runtime core copied to every board, whatever its role.
SHARED_SPECS: tuple[CopySpec, ...] = (
    CopySpec(ROOT / "main.py", ":main.py"),
    CopySpec(ROOT / "libs/board_id.py", ":board_id.py"),
    CopySpec(ROOT / "libs/bb_version.py", ":bb_version.py"),
    CopySpec(ROOT / "libs/beatbox-protocol/beatbox_protocol/__init__.py", ":beatbox_protocol/__init__.py"),
    CopySpec(ROOT / "libs/beatbox-protocol/beatbox_protocol/crc.py", ":beatbox_protocol/crc.py"),
    CopySpec(ROOT / "libs/beatbox-protocol/beatbox_protocol/message.py", ":beatbox_protocol/message.py"),
    CopySpec(ROOT / "libs/microPython_MCP2515/MCP2515.py", ":MCP2515.py"),
    CopySpec(ROOT / "libs/microPython_MCP2515/canio.py", ":canio.py"),
    CopySpec(ROOT / "libs/microPython_MCP2515/myTimer.py", ":myTimer.py"),
    CopySpec(ROOT / "libs/bb_mpy_module.py", ":bb_mpy_module.py"),
    CopySpec(ROOT / "libs/can_manager.py", ":can_manager.py"),
    CopySpec(ROOT / "libs/can_protocol.py", ":can_protocol.py"),
    CopySpec(ROOT / "libs/beatbox_module.py", ":beatbox_module.py"),
    CopySpec(ROOT / "libs/bb_pin_map.py", ":bb_pin_map.py"),
    CopySpec(ROOT / "libs/bb_ticks.py", ":bb_ticks.py"),
    CopySpec(ROOT / "libs/bb_profile.py", ":bb_profile.py"),
    CopySpec(ROOT / "libs/profile.json", ":profile.json", optional=True),
)

# Bench mode (doc/bench.md): extra files plus the bench.json flag file.
BENCH_SPECS: tuple[CopySpec, ...] = (
    CopySpec(ROOT / "libs/bb_bench.py", ":bb_bench.py"),
)
BENCH_JSON_REMOTE = ":bench.json"
# What the board runs (read by libs/bb_version.py at boot).
DEPLOY_JSON_REMOTE = ":deploy.json"
DEPLOY_FILES_REMOTE = ":deploy_files.json"   # per-file hashes, never read on the board
DEFAULT_BENCH_CONFIG = ROOT / "tools/bench.json"

_MAIN_MODULE_DIR = ROOT / "modules/main_module"
_SCREEN_DRIVER_DIR = ROOT / "libs/ILI9341-parallel-TFT-driver-for-micropython/ILI9341_RP2"
_PCA9955B_DIR = ROOT / "libs/microPython_PCA9955B/pca9955b"

_MAIN_MODULE = Role(
    entry="main_module",
    source=_MAIN_MODULE_DIR / "main_module.py",
    extras=(
        CopySpec(ROOT / "libs/serial_manager.py", ":serial_manager.py"),
        CopySpec(ROOT / "libs/cli_protocol.py", ":cli_protocol.py"),
        CopySpec(_MAIN_MODULE_DIR / "bb_frontends.py", ":bb_frontends.py"),
        CopySpec(_MAIN_MODULE_DIR / "bb_events.py", ":bb_events.py"),
        CopySpec(_MAIN_MODULE_DIR / "bb_intents.py", ":bb_intents.py"),
        CopySpec(_MAIN_MODULE_DIR / "bb_v2_map.py", ":bb_v2_map.py"),
        CopySpec(_MAIN_MODULE_DIR / "bb_v2_comm.py", ":bb_v2_comm.py"),
        CopySpec(_MAIN_MODULE_DIR / "bb_v2_emulator.py", ":bb_v2_emulator.py"),
    ),
)

_SCREEN = Role(
    entry="screenmodule",
    source=ROOT / "modules/screenmodule.py",
    extras=(
        CopySpec(_SCREEN_DRIVER_DIR / "ILI9341.py", ":ILI9341.py"),
        CopySpec(_SCREEN_DRIVER_DIR / "ILI9341_char.py", ":ILI9341_char.py"),
        CopySpec(_SCREEN_DRIVER_DIR / "ILI9341_touch.py", ":ILI9341_touch.py"),
    ),
)

# Role name -> what to deploy. Role names must match can_protocol.ModuleMap.
# Insertion order is the order used by the ALL target.
ROLES: dict[str, Role] = {
    "GENERIC": Role(entry="blinky", source=ROOT / "modules/blinky.py"),
    "MAIN": _MAIN_MODULE,
    "FEEDER": Role(entry="feeder", source=ROOT / "modules/feeder.py"),
    "NOSEPOKE": Role(entry="nosepoke", source=ROOT / "modules/nosepoke.py"),
    "SCREEN_LEFT": _SCREEN,
    "SCREEN_RIGHT": _SCREEN,
    "IR_BARRIER": Role(entry="ir_barrier", source=ROOT / "modules/ir_barrier.py"),
    "LIGHTING": Role(
        entry="lighting",
        source=ROOT / "modules/lighting.py",
        extras=(
            CopySpec(_PCA9955B_DIR / "__init__.py", ":pca9955b/__init__.py"),
            CopySpec(_PCA9955B_DIR / "pca9955b.py", ":pca9955b/pca9955b.py"),
            CopySpec(_PCA9955B_DIR / "pca9955b_groups.py", ":pca9955b/pca9955b_groups.py"),
        ),
    ),
}

# Roles visited by --role ALL, in deployment order.  GENERIC is a fallback
# personality rather than a rig position, so it is not part of a full sweep.
ALL_ROLES_ORDER: tuple[str, ...] = tuple(
    name for name in ROLES if name != "GENERIC"
)


def normalize_role(role_name: str) -> str:
    """Resolve a role name case-insensitively to its canonical spelling."""
    if not isinstance(role_name, str):
        raise ValueError(f"Unknown role '{role_name}'")
    canonical = role_name.strip().upper()
    if canonical not in ROLES:
        raise ValueError(f"Unknown role '{role_name}'")
    return canonical


def build_copy_plan(role_name: str, bench: bool = False) -> list[CopySpec]:
    """Ordered, de-duplicated list of files to copy for a role."""
    role = ROLES[normalize_role(role_name)]
    specs = list(SHARED_SPECS)
    if bench:
        specs.extend(BENCH_SPECS)
    specs.extend(role.extras)
    specs.append(CopySpec(role.source, f":{role.entry}.py"))

    deduped: list[CopySpec] = []
    seen_remote = set()
    for spec in specs:
        if spec.remote in seen_remote:
            continue
        if spec.optional and not spec.local.exists():
            continue
        seen_remote.add(spec.remote)
        deduped.append(spec)
    return deduped


def git_describe() -> str:
    """Repository revision, '-dirty' when the working tree has uncommitted changes."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "describe", "--always", "--dirty", "--tags"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build_deploy_manifest(role_name: str, copy_plan: list[CopySpec], bench: bool = False,
                          git: str | None = None, now: datetime | None = None) -> tuple[dict, dict]:
    """(deploy.json, deploy_files.json) for one board.

    ``build`` is a short hash over the destination path and content of every
    file copied: any change to a copied file (code, comment, whitespace), a
    rename, an added or removed file changes it; the git state does not. Line
    endings are ignored (CRLF counts as LF), so the same commit gives the same
    build on Windows and Linux, submodules included.

    Covered: copied files, config ones included (profile.json). Not covered:
    bench.json, board_id.json (written separately), the MicroPython firmware
    (reported as ``mpy``), and files left on the board by earlier deploys
    (deploy with --clean to rule those out).

    8 hex digits: two different builds share an id with odds of about 1 in
    4 billion. Peripherals report only 16 bits over CAN (1 in 65536), enough
    to see that two boards differ, not to identify a build.
    """
    files = {}
    for spec in copy_plan:
        if spec.local.exists():
            content = spec.local.read_bytes().replace(b"\r\n", b"\n")
            files[spec.remote.lstrip(":")] = hashlib.sha256(content).hexdigest()[:12]
    digest = hashlib.sha256("".join("%s:%s\n" % kv for kv in sorted(files.items())).encode())
    manifest = {
        "schema": SCHEMA_VERSION,
        "role": role_name,
        "build": digest.hexdigest()[:8],
        "git": git if git is not None else git_describe(),
        "deployed": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bench": bench,
    }
    return manifest, {"build": manifest["build"], "files": files}


def build_board_id(role_name: str, instance: int = 0) -> dict:
    canonical = normalize_role(role_name)
    return {
        "role": canonical,
        "entry": ROLES[canonical].entry,
        "instance": instance,
        "schema": SCHEMA_VERSION,
    }


def _remote_parent_dirs(remote_path: str) -> list[str]:
    if not remote_path.startswith(":"):
        raise ValueError(f"Invalid mpremote destination '{remote_path}', expected ':' prefix")

    parts = remote_path[1:].split("/")
    if len(parts) <= 1:
        return []

    parents = []
    current: list[str] = []
    for part in parts[:-1]:
        current.append(part)
        parents.append(":" + "/".join(current))
    return parents


def _run(cmd: list[str], dry_run: bool) -> None:
    print("+", " ".join(cmd))
    if dry_run:
        return

    completed = subprocess.run(cmd, capture_output=True, text=True)
    if completed.returncode != 0:
        if completed.stdout:
            print(completed.stdout.strip())
        if completed.stderr:
            print(completed.stderr.strip(), file=sys.stderr)
        raise RuntimeError(f"Command failed with exit code {completed.returncode}: {' '.join(cmd)}")


def _mkdir_remote_if_needed(port: str, remote_dir: str, dry_run: bool) -> None:
    cmd = ["mpremote", "connect", port, "fs", "mkdir", remote_dir]
    if dry_run:
        _run(cmd, dry_run=True)
        return

    completed = subprocess.run(cmd, capture_output=True, text=True)
    if completed.returncode == 0:
        return

    stderr = (completed.stderr or "").lower()
    stdout = (completed.stdout or "").lower()
    if "file exists" in stderr or "eexist" in stderr or "file exists" in stdout or "eexist" in stdout:
        return

    if completed.stdout:
        print(completed.stdout.strip())
    if completed.stderr:
        print(completed.stderr.strip(), file=sys.stderr)
    raise RuntimeError(f"Could not create remote directory {remote_dir}")


def read_board_id(port: str, dry_run: bool) -> dict | None:
    """Return the identity stored on the board, or None when absent/unreadable."""
    cmd = ["mpremote", "connect", port, "fs", "cat", BOARD_ID_REMOTE]
    print("+", " ".join(cmd))
    if dry_run:
        return None

    completed = subprocess.run(cmd, capture_output=True, text=True)
    if completed.returncode != 0:
        return None
    try:
        return json.loads(completed.stdout)
    except ValueError:
        return None


def write_board_id(port: str, payload: dict, dry_run: bool) -> None:
    """Copy a locally generated identity file to the board."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        local_path = Path(tmp_dir) / "board_id.json"
        if not dry_run:
            local_path.write_text(json.dumps(payload) + "\n")
        _run(
            ["mpremote", "connect", port, "fs", "cp", str(local_path), BOARD_ID_REMOTE],
            dry_run=dry_run,
        )

def write_remote_json(port: str, remote: str, payload: dict, dry_run: bool) -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        local_path = Path(tmp_dir) / remote.lstrip(":")
        if not dry_run:
            local_path.write_text(json.dumps(payload) + "\n")
        _run(["mpremote", "connect", port, "fs", "cp", str(local_path), remote],
             dry_run=dry_run)


def remove_remote_if_present(port: str, remote: str, dry_run: bool) -> None:
    cmd = ["mpremote", "connect", port, "fs", "rm", remote]
    print("+", " ".join(cmd))
    if not dry_run:
        subprocess.run(cmd, capture_output=True, text=True)   # absent is fine


def load_bench_config(path: Path | None) -> dict:
    target = path or DEFAULT_BENCH_CONFIG
    if not target.exists():
        if path is not None:
            raise FileNotFoundError(f"bench config not found: {path}")
        return {"enabled": True}
    payload = json.loads(target.read_text())
    if not isinstance(payload, dict):
        raise ValueError("bench config must be a JSON object")
    return payload

def build_clean_script(keep: tuple[str, ...] = CLEAN_KEEP) -> str:
    """On-board script that recursively empties the filesystem root.

    Run through ``mpremote exec`` so it works regardless of the mpremote
    version's support for recursive removal.
    """
    return (
        "import os\n"
        "KEEP={keep!r}\n"
        "def _isdir(p):\n"
        "    try:\n"
        "        return os.stat(p)[0] & 0x4000 != 0\n"
        "    except OSError:\n"
        "        return False\n"
        "def _wipe(path):\n"
        "    for name in (os.listdir(path) if path else os.listdir()):\n"
        "        full = (path + '/' + name) if path else name\n"
        "        if not path and name in KEEP:\n"
        "            continue\n"
        "        if _isdir(full):\n"
        "            _wipe(full)\n"
        "            os.rmdir(full)\n"
        "        else:\n"
        "            os.remove(full)\n"
        "        print('removed', full)\n"
        "_wipe('')\n"
    ).format(keep=list(keep))


def clean_board(port: str, dry_run: bool) -> None:
    """Delete every file on the board except :data:`CLEAN_KEEP`."""
    _run(
        ["mpremote", "connect", port, "exec", build_clean_script()],
        dry_run=dry_run,
    )


def deploy_role(
    role_name: str,
    port: str,
    instance: int = 0,
    force_id: bool = False,
    clean: bool = False,
    dry_run: bool = False,
    bench: bool = False,
    bench_config: dict | None = None,
) -> None:
    mpremote_path = shutil.which("mpremote")
    if mpremote_path is None and not dry_run:
        raise RuntimeError("mpremote executable not found in PATH")

    role_name = normalize_role(role_name)

    copy_plan = build_copy_plan(role_name, bench=bench)
    missing = [str(spec.local) for spec in copy_plan if not spec.local.exists()]
    if missing:
        raise FileNotFoundError("Some dependency files are missing:\n- " + "\n- ".join(missing))

    # Read the identity up front so a role conflict is refused before anything
    # on the board is modified — in particular before --clean wipes it.
    existing = read_board_id(port=port, dry_run=dry_run)
    if existing is not None and not force_id and existing.get("role") != role_name:
        raise RuntimeError(
            f"Board is provisioned as '{existing.get('role')}' but '{role_name}' was requested. "
            "Re-run with --force-id to repurpose it."
        )

    if clean:
        print("Cleaning board filesystem...")
        clean_board(port=port, dry_run=dry_run)
        # Everything is gone, including the identity file.
        existing = None

    # Create any needed parent directories once before copying files.
    required_dirs = []
    seen_dirs = set()
    for spec in copy_plan:
        for parent in _remote_parent_dirs(spec.remote):
            if parent not in seen_dirs:
                required_dirs.append(parent)
                seen_dirs.add(parent)

    # Forget the previous build before touching any file: if a copy fails
    # midway the board reports build=unknown, not a build it no longer runs.
    remove_remote_if_present(port, DEPLOY_JSON_REMOTE, dry_run)
    remove_remote_if_present(port, DEPLOY_FILES_REMOTE, dry_run)

    for remote_dir in required_dirs:
        _mkdir_remote_if_needed(port=port, remote_dir=remote_dir, dry_run=dry_run)

    for spec in copy_plan:
        _run(
            ["mpremote", "connect", port, "fs", "cp", str(spec.local), spec.remote],
            dry_run=dry_run,
        )

    desired = build_board_id(role_name, instance=instance)

    if existing is None or force_id:
        write_board_id(port=port, payload=desired, dry_run=dry_run)
        print(f"Identity written: {desired}")
    elif existing != desired:
        # Same role, but entry/instance/schema drifted: refresh it.
        write_board_id(port=port, payload=desired, dry_run=dry_run)
        print(f"Identity refreshed: {desired}")
    else:
        print(f"Identity unchanged: {existing}")

    manifest, file_hashes = build_deploy_manifest(role_name, copy_plan, bench=bench)
    write_remote_json(port, DEPLOY_JSON_REMOTE, manifest, dry_run)
    write_remote_json(port, DEPLOY_FILES_REMOTE, file_hashes, dry_run)
    print("Deployed build %s (git %s)" % (manifest["build"], manifest["git"]))

    if bench:
        write_remote_json(port, BENCH_JSON_REMOTE, bench_config or {"enabled": True}, dry_run)
        print("Bench mode ON (bench.json written)")
    else:
        # a normal deploy always yields a production board
        remove_remote_if_present(port, BENCH_JSON_REMOTE, dry_run)


# --------------------------------------------------------------------------
# Interactive helpers for the ALL target
# --------------------------------------------------------------------------

_KEY_EOF = ""
_ENTER_KEYS = ("\r", "\n")


def _read_key() -> str:
    """Read a single keypress, without waiting for Enter when on a terminal.

    Falls back to a line read when stdin is not a tty (pipes, CI, ...).
    Returns :data:`_KEY_EOF` when stdin is exhausted.  Ctrl-C raises
    ``KeyboardInterrupt`` as it would in cooked mode.
    """
    try:  # Windows
        import msvcrt
    except ImportError:
        pass
    else:
        char = msvcrt.getch()
        if char in (b"\x03",):
            raise KeyboardInterrupt
        return char.decode("utf-8", "ignore")

    try:  # POSIX
        import termios
        import tty
    except ImportError:
        termios = None  # type: ignore[assignment]

    if termios is not None and sys.stdin.isatty():
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            char = sys.stdin.read(1)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        if char == "\x03":
            raise KeyboardInterrupt
        if char == "\x04":  # Ctrl-D
            return _KEY_EOF
        return char

    line = sys.stdin.readline()
    if line == "":
        return _KEY_EOF
    stripped = line.strip()
    return stripped[:1] if stripped else "\n"


def _prompt_choice(prompt: str, choices: dict[str, str], default: str) -> str:
    """Ask the user a single-key question.

    ``choices`` maps a lowercase key to an action name.  Enter selects
    ``default``; Ctrl-C / EOF both mean ``"quit"``.
    """
    while True:
        print(prompt, end="", flush=True)
        try:
            key = _read_key()
        except KeyboardInterrupt:
            print("^C")
            return "quit"

        if key in _ENTER_KEYS:
            print(default)
            return default
        if key == _KEY_EOF:
            print()
            return "quit"

        action = choices.get(key.lower())
        if action is not None:
            print(action)
            return action

        print(f"?  unknown key {key!r}")


def _preflight_missing(role_names, bench=False):
    """Report, per role, the source files that are missing locally."""
    report: dict[str, list[str]] = {}
    for role_name in role_names:
        missing = [
            str(spec.local)
            for spec in build_copy_plan(role_name, bench=bench)
            if not spec.local.exists()
        ]
        if missing:
            report[role_name] = missing
    return report


def deploy_all_roles(
    port: str,
    instance: int = 0,
    force_id: bool = False,
    clean: bool = False,
    dry_run: bool = False,
    assume_yes: bool = False,
    role_names: tuple[str, ...] = ALL_ROLES_ORDER,
    bench: bool = False,
    bench_config: dict | None = None,
) -> int:
    """Walk every role, pausing before each board so the cable can be moved.

    Returns a process exit code: non-zero when at least one board failed.
    """
    total = len(role_names)
    print(f"Deploying {total} roles in order: {', '.join(role_names)}")
    print(
        f"port={port}  instance={instance}  "
        f"clean={clean}  force_id={force_id}  dry_run={dry_run}"
    )

    for role_name, missing in _preflight_missing(role_names, bench).items():
        print(
            f"Warning: '{role_name}' has missing source files and will fail:\n- "
            + "\n- ".join(missing),
            file=sys.stderr,
        )

    results: dict[str, str] = {}
    aborted = False

    for index, role_name in enumerate(role_names, start=1):
        entry = ROLES[role_name].entry
        header = f"[{index}/{total}] {role_name} ({entry})"
        print()
        print("=" * len(header))
        print(header)
        print("=" * len(header))

        if assume_yes:
            action = "deploy"
        else:
            action = _prompt_choice(
                f"Connect the board for '{role_name}', then "
                "[Enter] deploy  [s] skip  [q] quit: ",
                {"s": "skip", "d": "deploy", "y": "deploy", "q": "quit"},
                default="deploy",
            )

        if action == "quit":
            aborted = True
            break
        if action == "skip":
            print(f"Skipped {role_name}.")
            results[role_name] = "skipped"
            continue

        while True:
            try:
                deploy_role(
                    role_name=role_name,
                    port=port,
                    instance=instance,
                    force_id=force_id,
                    clean=clean,
                    dry_run=dry_run,
                    bench=bench,
                    bench_config=bench_config
                )
            except Exception as exc:
                print(f"Error: {exc}", file=sys.stderr)
                if assume_yes:
                    results[role_name] = "failed"
                    break
                retry = _prompt_choice(
                    f"'{role_name}' failed: "
                    "[Enter] retry  [s] skip  [q] quit: ",
                    {"r": "retry", "s": "skip", "q": "quit"},
                    default="retry",
                )
                if retry == "retry":
                    continue
                results[role_name] = "failed"
                if retry == "quit":
                    aborted = True
                break
            else:
                print(f"Done: deployed role '{role_name}' ({entry})")
                results[role_name] = "deployed"
                break

        if aborted:
            break

    for role_name in role_names:
        results.setdefault(role_name, "aborted" if aborted else "skipped")

    print()
    print("Summary")
    print("-------")
    width = max(len(name) for name in role_names)
    for role_name in role_names:
        print(f"{role_name.ljust(width)}  {results[role_name]}")

    failures = [name for name, status in results.items() if status == "failed"]
    if failures:
        print(f"\n{len(failures)} board(s) failed: {', '.join(failures)}", file=sys.stderr)
        return 1
    if aborted:
        print("\nRun aborted by user.")
    return 0


def _role_arg(value: str) -> str:
    """argparse type: accept any casing, hand back the canonical role name.

    The pseudo-role ``ALL`` is accepted too and handled by :func:`main`.
    """
    if isinstance(value, str) and value.strip().upper() == ALL_ROLES:
        return ALL_ROLES
    try:
        return normalize_role(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "invalid role '{}' (choose from {}, {}; case-insensitive)".format(
                value, ", ".join(sorted(ROLES)), ALL_ROLES
            )
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Provision a MicroPython board for a BeatBox role using mpremote.",
    )
    parser.add_argument(
        "--role",
        type=_role_arg,
        metavar="{" + ",".join(sorted(ROLES) + [ALL_ROLES]) + "}",
        help=(
            "Role to deploy; determines the entry module and the board identity. "
            f"Use '{ALL_ROLES}' to walk every role in turn, prompting before each "
            "board. Case-insensitive."
        ),
    )
    parser.add_argument(
        "--instance",
        type=int,
        default=0,
        help="Instance number for roles present several times on a rig (default: 0).",
    )
    parser.add_argument(
        "--port",
        default="auto",
        help="mpremote connect target (default: auto).",
    )
    parser.add_argument(
        "--force-id",
        action="store_true",
        help="Overwrite an existing board_id.json (use to repurpose a board).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help=(
            "Erase the board filesystem before copying "
            f"(keeps {', '.join(CLEAN_KEEP)}). Also clears the stored identity."
        ),
    )
    parser.add_argument(
        "--show-id",
        action="store_true",
        help="Print the identity currently stored on the board and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print commands only; do not call mpremote.",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help=f"With --role {ALL_ROLES}: do not prompt between boards (non-interactive).",
    )
    parser.add_argument(
        "--list-roles",
        action="store_true",
        help="List known roles with their entry modules and exit.",
    )
    parser.add_argument(
        "--bench", action="store_true",
        help="Bench mode: copy bb_bench.py and write bench.json. "
             "A deploy without --bench removes bench.json.",
    )
    parser.add_argument(
        "--bench-config", type=Path,
        help="bench.json template (default: tools/bench.json).",
    )
    return parser


def main() -> int:
    parser = _build_parser()
    args = parser.parse_args()

    if args.list_roles:
        for role_name in sorted(ROLES):
            print(f"{role_name}\t{ROLES[role_name].entry}")
        print(f"{ALL_ROLES}\t<every role, in order: {', '.join(ALL_ROLES_ORDER)}>")
        return 0

    if args.show_id:
        identity = read_board_id(port=args.port, dry_run=args.dry_run)
        if identity is None:
            print("No readable board_id.json on the board.", file=sys.stderr)
            return 1
        print(json.dumps(identity, indent=2, sort_keys=True))
        return 0

    if not args.role:
        parser.error("--role is required unless --list-roles or --show-id is used")

    if args.instance < 0:
        parser.error("--instance must be a non-negative integer")

    try:
        bench_config = load_bench_config(args.bench_config) if args.bench else None
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    if args.role == ALL_ROLES:
        try:
            return deploy_all_roles(
                port=args.port,
                instance=args.instance,
                force_id=args.force_id,
                clean=args.clean,
                dry_run=args.dry_run,
                assume_yes=args.yes,
                bench=args.bench,
                bench_config=bench_config,
            )
        except KeyboardInterrupt:
            print("\nInterrupted.", file=sys.stderr)
            return 130

    try:
        deploy_role(
            role_name=args.role,
            port=args.port,
            instance=args.instance,
            force_id=args.force_id,
            clean=args.clean,
            dry_run=args.dry_run,
            bench=args.bench,
            bench_config=bench_config,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Done: deployed role '{args.role}' ({ROLES[args.role].entry})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())