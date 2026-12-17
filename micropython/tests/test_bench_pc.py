import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import bench_pc  # noqa: E402

PERIPHERALS = list(bench_pc.EXPECTED_NODES)


def test_all_shrinks_to_main_when_no_peripheral_repl_is_open():
    assert bench_pc.plan_collection("ALL", PERIPHERALS, {"MAIN"}) == (
        "MAIN", ["MAIN"], PERIPHERALS)


def test_all_waits_only_for_readable_boards():
    target, wait_for, unreadable = bench_pc.plan_collection(
        "ALL", ["FEEDER", "NOSEPOKE"], {"MAIN", "FEEDER"})
    assert target == "ALL"
    assert wait_for == ["MAIN", "FEEDER"]
    assert unreadable == ["NOSEPOKE"]


def test_all_with_no_node_answering_still_collects_main():
    assert bench_pc.plan_collection("ALL", [], {"MAIN"}) == ("MAIN", ["MAIN"], [])


@pytest.mark.parametrize("readable, wait_for, unreadable", [
    ({"MAIN", "FEEDER"}, ["FEEDER"], []),
    ({"MAIN"}, [], ["FEEDER"]),
])
def test_explicit_target_is_sent_but_only_awaited_if_readable(readable, wait_for, unreadable):
    assert bench_pc.plan_collection("FEEDER", PERIPHERALS, readable) == (
        "FEEDER", wait_for, unreadable)


def test_nodes_expects_every_peripheral_by_default():
    args = bench_pc.build_parser().parse_args(["nodes"])
    assert args.expect.split(",") == PERIPHERALS


def test_rig_file_is_valid_and_has_no_dead_fields():
    rig = bench_pc.load_rig(bench_pc.DEFAULT_RIG)
    assert set(rig) <= {"_comment", "uart", "repl"}
    assert rig["uart"]["port"]
    assert json.loads(bench_pc.DEFAULT_RIG.read_text()) == rig


def test_trace_line_keeps_main_tick_and_pc_time_separately():
    import queue

    bench = bench_pc.Bench.__new__(bench_pc.Bench)   # no serial ports
    bench.q, bench.verbose = queue.Queue(), False
    bench.records, bench.other, bench.alerts = [], [], []
    bench.q.put((123_456_789, "MAIN", "#B TRACE i=0 st=CAN_RX t=4567 aux=637"))

    assert bench.collect(lambda rec: True, timeout=0.5)
    rec = bench.records[0]
    assert rec["t"] == 4567              # MAIN tick from the line
    assert rec["t_pc"] == 123_456_789    # PC receive time


def test_version_fields_stay_text():
    raw = ("#B OK INFO role=MAIN ver=1 prof=1 irq=1 fast=1 echo=0 freq=125000000 int_edges=0 "
           "build=1e400000 git=v0.0-rc-3-gabc-dirty deployed=2026-12-01T10:00:00Z mpy=1.28.0")
    assert bench_pc.version_fields(raw) == {
        "build": "1e400000", "git": "v0.0-rc-3-gabc-dirty",
        "deployed": "2026-12-01T10:00:00Z", "mpy": "1.28.0"}
    assert bench_pc.version_fields("#B NODE mod=FEEDER ver=1")["build"] == "unknown"


def test_reports_carry_board_versions(tmp_path, monkeypatch):
    monkeypatch.setattr(bench_pc, "RESULTS_DIR", tmp_path / "bench_results")
    monkeypatch.setattr(bench_pc, "ROOT", tmp_path)
    monkeypatch.setattr(bench_pc, "BOARD_VERSIONS", {"MAIN": {"build": "1a2b3c4d"}})
    path = bench_pc.save_report("micro", {"x": 1})
    report = json.loads(path.read_text())
    assert report["boards"] == {"MAIN": {"build": "1a2b3c4d"}}
    assert "git" in report["meta"]
