"""The screen draws what beatbox_protocol.ScreenPattern says each code means.

The app drives the four V2 pattern pins of a screen with a ScreenPattern code,
MAIN forwards that nibble unchanged in DISPLAY_PATTERN, and screenmodule turns
it into a drawing. These tests pin that last step to the shared definition.
"""

import asyncio
import importlib
import pathlib
import sys
import types

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "libs"))
sys.path.insert(0, str(ROOT / "libs" / "beatbox-protocol"))
sys.path.insert(0, str(ROOT / "modules"))

from beatbox_protocol.screen_patterns import PATTERN_LUT, ScreenPattern  # noqa: E402
from can_protocol import MessageType, ScreenCommand, build_identifier, Priority  # noqa: E402


class _Anything:
    """Stands in for the TFT driver: every attribute is a no-op callable."""

    def __getattr__(self, _name):
        return lambda *a, **k: None


class FakeLed:
    def __init__(self, pin_num=None):
        pass

    def on(self):
        pass

    def off(self):
        pass


class FakeCanManager:
    def __init__(self, *args, **kwargs):
        self.sent = []

    def register_rx_callback(self, callback):
        pass

    def send_normal(self, can_id=None, data=b""):
        self.sent.append(bytearray(data))

    async def can_rx_task(self):
        return None

    async def can_tx_task(self):
        return None


class FakePin:
    IN = 0
    OUT = 1
    PULL_UP = 2
    IRQ_FALLING = 4

    def __init__(self, *args, **kwargs):
        pass

    def irq(self, *args, **kwargs):
        pass

    def value(self, v=None):
        return 1


class FakeTime:
    """MicroPython ticks API on a clock the test drives."""

    def __init__(self):
        self.now = 0

    def ticks_ms(self):
        return self.now

    @staticmethod
    def ticks_add(a, b):
        return a + b

    @staticmethod
    def ticks_diff(a, b):
        return a - b


@pytest.fixture
def screen(monkeypatch):
    machine = types.ModuleType("machine")
    machine.Pin = FakePin
    machine.SPI = object
    machine.Timer = object
    ili = types.ModuleType("ILI9341")
    ili.screen = lambda *a, **k: _Anything()
    mcp = types.ModuleType("MCP2515")
    mcp.MCP2515 = object
    bb_mpy = types.ModuleType("bb_mpy_module")
    bb_mpy.Led = FakeLed
    can_manager = types.ModuleType("can_manager")
    can_manager.CanManager = FakeCanManager
    for name, mod in (("machine", machine), ("ILI9341", ili), ("MCP2515", mcp),
                      ("bb_mpy_module", bb_mpy), ("can_manager", can_manager)):
        monkeypatch.setitem(sys.modules, name, mod)

    def fake_create_task(coro, **_kwargs):
        coro.close()
        return object()

    monkeypatch.setattr(asyncio, "create_task", fake_create_task)
    for name in ("beatbox_module", "screenmodule"):
        sys.modules.pop(name, None)
    screenmodule = importlib.import_module("screenmodule")

    clock = FakeTime()
    monkeypatch.setattr(screenmodule, "time", clock)
    # Swapped before ScreenModule is built, so its pattern table records calls.
    drawn = []
    for fn in ("draw_black", "draw_white", "draw_hlines", "draw_vlines", "draw_grid",
               "draw_diagonal_lines_trbl", "draw_diagonal_lines_tlbr"):
        monkeypatch.setattr(screenmodule, fn, lambda fn=fn: drawn.append(fn))

    module = screenmodule.ScreenModule(module_name="SCREEN_LEFT")
    yield module, clock, drawn
    for name in ("beatbox_module", "screenmodule"):
        sys.modules.pop(name, None)


def _display(module, code):
    msg = types.SimpleNamespace(
        id=build_identifier(Priority.CONTROL, module.id, MessageType.REQUEST_MODULE,
                           ScreenCommand.DISPLAY_PATTERN),
        data=bytearray([code]))
    module.command_handler(msg)


EXPECTED = {
    ScreenPattern.FULL_BLACK: "draw_black",
    ScreenPattern.BLINK: "draw_white",
    ScreenPattern.H_LINES: "draw_hlines",
    ScreenPattern.V_LINES: "draw_vlines",
    ScreenPattern.GRID: "draw_grid",
    ScreenPattern.DIAG_TRBL: "draw_diagonal_lines_trbl",
    ScreenPattern.DIAG_TLBR: "draw_diagonal_lines_tlbr",
    ScreenPattern.FULL_WHITE: "draw_white",
}


def test_every_shared_pattern_code_has_a_drawing(screen):
    module, _clock, _drawn = screen
    assert set(module.patterns) == set(PATTERN_LUT.values())


def test_screen_copy_of_the_codes_matches_beatbox_protocol(screen):
    from beatbox_protocol.screen_patterns import ScreenPattern as Reference

    screenmodule = sys.modules["screenmodule"]   # imported with fakes by the fixture

    def codes(cls):
        return {name: value for name, value in vars(cls).items()
                if name.isupper() and name != 'UNDEFINED'}

    assert codes(screenmodule.ScreenPattern) == codes(Reference)


def test_screen_does_not_import_beatbox_protocol():
    # Importing that package compiles message.py on the board (MemoryError).
    source = (ROOT / "modules" / "screenmodule.py").read_text()
    assert "import beatbox_protocol" not in source
    assert "from beatbox_protocol" not in source


@pytest.mark.parametrize("code,draw", sorted(EXPECTED.items()))
def test_code_draws_its_pattern_and_reports_it(screen, code, draw):
    module, clock, drawn = screen
    _display(module, code)
    module._update_once(clock.now)
    assert drawn == [draw]
    assert module.can_manager.sent[-1] == bytearray([code])


def test_blink_alternates_white_then_black(screen):
    module, clock, drawn = screen
    _display(module, ScreenPattern.BLINK)
    for _ in range(4):
        module._update_once(clock.now)
        clock.now += module.blink_period_ms
    assert drawn == ["draw_white", "draw_black", "draw_white", "draw_black"]


def test_unknown_code_leaves_screen_unchanged(screen):
    module, clock, drawn = screen
    _display(module, 0x3)  # not a ScreenPattern code
    module._update_once(clock.now)
    assert drawn == []
    assert module.can_manager.sent == []
