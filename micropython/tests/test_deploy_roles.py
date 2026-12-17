import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "libs"))

import board_id  # noqa: E402
import deploy_module  # noqa: E402


@pytest.mark.parametrize("role_name", sorted(deploy_module.ROLES))
def test_copy_plan_files_all_exist(role_name):
    missing = [
        str(spec.local)
        for spec in deploy_module.build_copy_plan(role_name)
        if not spec.local.exists()
    ]
    assert missing == []


@pytest.mark.parametrize("role_name", sorted(deploy_module.ROLES))
def test_copy_plan_has_unique_remote_paths(role_name):
    remotes = [spec.remote for spec in deploy_module.build_copy_plan(role_name)]
    assert len(remotes) == len(set(remotes))


@pytest.mark.parametrize("role_name", sorted(deploy_module.ROLES))
def test_copy_plan_includes_boot_files_and_entry(role_name):
    remotes = {spec.remote for spec in deploy_module.build_copy_plan(role_name)}
    assert ":main.py" in remotes
    assert ":board_id.py" in remotes
    assert f":{deploy_module.ROLES[role_name].entry}.py" in remotes


@pytest.mark.parametrize("role_name", sorted(deploy_module.ROLES))
def test_generated_identity_is_valid(role_name):
    parsed = board_id.from_dict(deploy_module.build_board_id(role_name, instance=1))
    assert parsed.role == role_name
    assert parsed.entry == deploy_module.ROLES[role_name].entry
    assert parsed.instance == 1


def test_roles_are_known_to_the_can_module_map():
    from can_protocol import ModuleMap

    for role_name in deploy_module.ROLES:
        assert ModuleMap.get_id(role_name) is not None


def test_screen_roles_share_one_entry_but_differ_in_identity():
    left = deploy_module.build_board_id("SCREEN_LEFT")
    right = deploy_module.build_board_id("SCREEN_RIGHT")
    assert left["entry"] == right["entry"] == "screenmodule"
    assert left["role"] != right["role"]


@pytest.mark.parametrize("role_name", sorted(deploy_module.ROLES))
def test_role_lookup_is_case_insensitive(role_name):
    for spelling in (role_name.lower(), role_name.title(), f"  {role_name.lower()} "):
        assert deploy_module.normalize_role(spelling) == role_name
        assert deploy_module.build_board_id(spelling)["role"] == role_name
        assert deploy_module.build_copy_plan(spelling) == deploy_module.build_copy_plan(
            role_name
        )


@pytest.mark.parametrize("bad", ["", "bogus", "screen", None, 3])
def test_unknown_roles_are_rejected(bad):
    with pytest.raises(ValueError):
        deploy_module.normalize_role(bad)


def test_cli_accepts_lowercase_role_and_canonicalises_it():
    args = deploy_module._build_parser().parse_args(["--role", "screen_left"])
    assert args.role == "SCREEN_LEFT"


def test_cli_rejects_unknown_role():
    with pytest.raises(SystemExit):
        deploy_module._build_parser().parse_args(["--role", "bogus"])


def test_remote_parent_dirs():
    assert deploy_module._remote_parent_dirs(":main.py") == []
    assert deploy_module._remote_parent_dirs(":pca9955b/__init__.py") == [":pca9955b"]
    assert deploy_module._remote_parent_dirs(":a/b/c.py") == [":a", ":a/b"]
    with pytest.raises(ValueError):
        deploy_module._remote_parent_dirs("main.py")


def test_copy_plan_resolves_from_repo_root():
    # The script lives in tools/ but all sources are addressed from the repo root.
    assert deploy_module.ROOT.name == "micropython"
    assert (deploy_module.ROOT / "main.py").exists()


def test_clean_script_is_valid_python_and_honours_keep_list():
    script = deploy_module.build_clean_script()
    compile(script, "<clean>", "exec")
    for kept in deploy_module.CLEAN_KEEP:
        assert repr(kept) in script


def test_clean_script_wipes_a_simulated_filesystem(tmp_path, monkeypatch):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "nested").mkdir()
    (tmp_path / "pkg" / "nested" / "deep.py").write_text("")
    (tmp_path / "main.py").write_text("")
    (tmp_path / "boot.py").write_text("keep me")

    monkeypatch.chdir(tmp_path)
    exec(compile(deploy_module.build_clean_script(), "<clean>", "exec"), {})

    assert sorted(p.name for p in tmp_path.iterdir()) == ["boot.py"]
    assert (tmp_path / "boot.py").read_text() == "keep me"


# --------------------------------------------------------------------------
# bench mode
# --------------------------------------------------------------------------

@pytest.mark.parametrize("role_name", sorted(deploy_module.ROLES))
def test_bench_copy_plan_adds_bb_bench_only_with_bench(role_name):
    plain = {spec.remote for spec in deploy_module.build_copy_plan(role_name)}
    bench = {spec.remote for spec in deploy_module.build_copy_plan(role_name, bench=True)}
    assert ":bb_bench.py" not in plain
    assert bench - plain == {":bb_bench.py"}


@pytest.mark.parametrize("bench, expected", [
    (True, "fs cp"),      # bench deploy writes the flag file
    (False, "fs rm"),     # a normal deploy always yields a production board
])
def test_dry_run_deploy_writes_or_removes_bench_json(capsys, bench, expected):
    deploy_module.deploy_role(role_name="FEEDER", port="/dev/null", dry_run=True,
                              bench=bench, bench_config={"enabled": True})
    lines = [l for l in capsys.readouterr().out.splitlines() if ":bench.json" in l]
    assert len(lines) == 1
    assert expected in lines[0]


def test_bench_config_template_is_loaded_and_explicit_missing_path_fails(tmp_path):
    assert deploy_module.load_bench_config(None)["enabled"] is True
    with pytest.raises(FileNotFoundError):
        deploy_module.load_bench_config(tmp_path / "missing.json")


def test_cli_passes_yes_and_bench_to_deploy_all(monkeypatch):
    seen = {}
    monkeypatch.setattr(deploy_module, "deploy_all_roles",
                        lambda **kwargs: seen.update(kwargs) or 0)
    monkeypatch.setattr(sys, "argv",
                        ["deploy_module.py", "--role", "ALL", "--bench", "--yes", "--dry-run"])
    assert deploy_module.main() == 0
    assert seen["assume_yes"] is True
    assert seen["bench"] is True
    assert seen["bench_config"]["enabled"] is True


# ---- deploy manifest (deploy.json, read on the board by libs/bb_version.py) ----

def _plan_in(tmp_path, contents):
    plan = []
    for name, text in contents.items():
        local = tmp_path / name
        local.write_text(text)
        plan.append(deploy_module.CopySpec(local, ":" + name))
    return plan


def test_build_id_depends_only_on_deployed_files(tmp_path):
    plan = _plan_in(tmp_path, {"a.py": "x = 1\n", "b.py": "y = 2\n"})
    first, files = deploy_module.build_deploy_manifest("MAIN", plan, git="abc")
    again, _ = deploy_module.build_deploy_manifest("MAIN", list(reversed(plan)), git="other")
    assert first["build"] == again["build"]          # order and git state don't matter
    assert len(first["build"]) == 8
    assert set(files["files"]) == {"a.py", "b.py"}
    (tmp_path / "b.py").write_text("y = 3\n")
    changed, _ = deploy_module.build_deploy_manifest("MAIN", plan, git="abc")
    assert changed["build"] != first["build"]        # any content change shows


def test_build_id_differs_between_roles_with_different_files():
    builds = {deploy_module.build_deploy_manifest(r, deploy_module.build_copy_plan(r), git="g")[0]["build"]
              for r in ("MAIN", "SCREEN_LEFT", "FEEDER")}
    assert len(builds) == 3


def test_manifest_fields():
    plan = deploy_module.build_copy_plan("MAIN", bench=True)
    manifest, _ = deploy_module.build_deploy_manifest("MAIN", plan, bench=True, git="v0.0-rc-dirty")
    assert manifest["role"] == "MAIN" and manifest["bench"] is True
    assert manifest["git"] == "v0.0-rc-dirty"
    assert manifest["deployed"].endswith("Z")


def test_copy_plan_ships_the_version_reader():
    for role in deploy_module.ROLES:
        assert ":bb_version.py" in {s.remote for s in deploy_module.build_copy_plan(role)}


def test_board_reads_the_manifest(tmp_path, monkeypatch):
    import importlib
    import json
    (tmp_path / "deploy.json").write_text(json.dumps({"build": "1a2b3c4d", "git": "abc", "deployed": "d"}))
    monkeypatch.chdir(tmp_path)
    import bb_version
    bb_version = importlib.reload(bb_version)
    assert bb_version.BUILD == "1a2b3c4d" and bb_version.build16() == 0x1A2B
    assert "build=1a2b3c4d git=abc" in bb_version.describe()
    (tmp_path / "deploy.json").unlink()
    bb_version = importlib.reload(bb_version)
    assert bb_version.BUILD == "unknown" and bb_version.build16() == 0


def test_build_id_ignores_line_endings(tmp_path):
    lf, _ = deploy_module.build_deploy_manifest("MAIN", _plan_in(tmp_path, {"a.py": "x = 1\ny = 2\n"}), git="g")
    crlf, _ = deploy_module.build_deploy_manifest("MAIN", _plan_in(tmp_path, {"a.py": "x = 1\r\ny = 2\r\n"}), git="g")
    assert lf["build"] == crlf["build"]


def test_previous_manifest_is_removed_before_any_file_is_copied(capsys):
    deploy_module.deploy_role(role_name="FEEDER", port="/dev/null", dry_run=True)
    lines = capsys.readouterr().out.splitlines()
    first_copy = next(i for i, l in enumerate(lines) if " fs cp " in l)
    removed = [i for i, l in enumerate(lines) if " fs rm :deploy.json" in l]
    written = [i for i, l in enumerate(lines) if " fs cp " in l and l.endswith(":deploy.json")]
    last_code_copy = max(i for i, l in enumerate(lines)
                         if " fs cp " in l and l.endswith(".py") and "deploy" not in l.rsplit(" ", 1)[1])
    assert removed and removed[0] < first_copy
    assert written and written[0] > last_code_copy
