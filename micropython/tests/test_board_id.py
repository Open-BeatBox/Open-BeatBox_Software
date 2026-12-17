import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))

import board_id  # noqa: E402


def test_round_trip_through_json():
    original = board_id.BoardId(role="SCREEN_RIGHT", entry="screenmodule", instance=2)
    assert board_id.loads(board_id.dumps(original)) == original


def test_defaults_are_applied():
    parsed = board_id.loads('{"role": "FEEDER", "entry": "feeder"}')
    assert parsed.instance == 0
    assert parsed.schema == board_id.SCHEMA_VERSION


def test_save_and_load_file(tmp_path):
    path = tmp_path / "board_id.json"
    saved = board_id.save(str(path), role="SCREEN_LEFT", entry="screenmodule")
    assert board_id.load(str(path)) == saved
    assert "SCREEN_LEFT" in board_id.describe(str(path))


def test_missing_file_reports_cleanly(tmp_path):
    path = str(tmp_path / "absent.json")
    with pytest.raises(board_id.BoardIdError):
        board_id.load(path)
    assert "unavailable" in board_id.describe(path)


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"entry": "feeder"}',
        '{"role": "", "entry": "feeder"}',
        '{"role": "FEEDER"}',
        '{"role": "FEEDER", "entry": "feeder", "instance": -1}',
        '{"role": "FEEDER", "entry": "feeder", "instance": "0"}',
        '{"role": "FEEDER", "entry": "feeder", "instance": true}',
        '{"role": "FEEDER", "entry": "feeder", "schema": "1"}',
    ],
)
def test_malformed_identities_raise(text):
    with pytest.raises(board_id.BoardIdError):
        board_id.loads(text)


def test_future_schema_is_rejected():
    future = '{"role": "FEEDER", "entry": "feeder", "schema": %d}' % (
        board_id.SCHEMA_VERSION + 1
    )
    with pytest.raises(board_id.BoardIdError):
        board_id.loads(future)
