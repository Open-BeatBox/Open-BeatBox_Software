"""Tests for the on-board bench agent identity line (bb_bench.BenchAgent).

Step 1 adds the CPU clock (`machine.freq()`) and the MCP2515 INT edge count to
the INFO / NODE identity, so the rig can confirm the clock (expected 125 MHz)
and watch for an interrupt storm. These run on CPython, where `machine` is
absent, so `_cpu_freq()` must degrade to 0 instead of raising.
"""

import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))

# bb_bench only needs canio.Message; stub it so the import stays host-only.
if "canio" not in sys.modules:
    fake_canio = types.ModuleType("canio")

    class _Message:
        def __init__(self, id, data=b"", extended=False):
            self.id = id
            self.data = bytes(data)
            self.extended = extended

    fake_canio.Message = _Message
    sys.modules["canio"] = fake_canio

import bb_bench  # noqa: E402
from bb_profile import PROF  # noqa: E402


class _FakeCanManager:
    def __init__(self, edges=0, irq=True, fast=True):
        self.int_pin = object() if irq else None
        self._fast_rx = fast
        self._edges = edges

    def rx_irq_edges(self):
        return self._edges


class _FakeModule:
    def __init__(self, edges=0, echo=True, role="MAIN"):
        self.module_name = role
        self.echo_rx = echo
        self.can_manager = _FakeCanManager(edges=edges)
        self.id = 1


def _fields(describe):
    out = {}
    for token in describe.split():
        key, sep, value = token.partition("=")
        if sep:
            out[key] = value
    return out


def test_cpu_freq_is_zero_without_machine():
    # On CPython the `machine` import fails, so the accessor must return 0.
    assert bb_bench._machine_freq is None
    assert bb_bench._cpu_freq() == 0


def test_describe_exposes_freq_and_int_edges():
    PROF.configure(level=1)
    agent = bb_bench.BenchAgent(_FakeModule(edges=7))
    fields = _fields(agent.describe())
    assert fields["freq"] == "0"            # no machine on the host
    assert fields["int_edges"] == "7"
    # The pre-existing identity fields must still be present and parseable.
    for key in ("role", "ver", "prof", "irq", "fast", "echo"):
        assert key in fields


def test_describe_reports_live_edge_count():
    agent = bb_bench.BenchAgent(_FakeModule(edges=0))
    agent.cm._edges = 123
    assert _fields(agent.describe())["int_edges"] == "123"
