"""MAIN pin map against the BB_RPI_shield_V1 netlist, and the MCP25625 STBY/RESET drive (no board)."""
import importlib
import pathlib
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]
for folder in (ROOT / "libs", ROOT / "modules" / "main_module", ROOT / "libs" / "beatbox-protocol"):
    sys.path.insert(0, str(folder))


class RecordingPin:
    IN = 0
    OUT = 1
    PULL_UP = 2
    IRQ_FALLING = 2
    calls = []

    def __init__(self, *args, **kwargs):
        RecordingPin.calls.append((args, kwargs))

    def irq(self, *args, **kwargs):
        pass


class FakeLed:
    def __init__(self, pin_num=None):
        pass

    def on(self):
        pass

    def off(self):
        pass


class CapturingCanManager:
    instances = []

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        CapturingCanManager.instances.append(self)

    def register_rx_callback(self, callback):
        pass

    def configure_filters(self, matches):
        pass

    async def can_rx_task(self):
        return None

    async def can_tx_task(self):
        return None


class FakeController:
    def __init__(self, *args, **kwargs):
        pass


def _fake_machine(monkeypatch):
    RecordingPin.calls = []
    machine = types.ModuleType("machine")
    machine.Pin = RecordingPin
    machine.SPI = machine.UART = lambda *args, **kwargs: types.SimpleNamespace(
        any=lambda: False, read=lambda: b"", write=lambda data: len(data))
    monkeypatch.setitem(sys.modules, "machine", machine)
    sys.modules.pop("bb_pin_map", None)


def _pin_map(monkeypatch):
    _fake_machine(monkeypatch)
    return importlib.import_module("bb_pin_map")


# ─── pin map ──────────────────────────────────────────────────

def test_main_pins_match_the_shield_netlist(monkeypatch):
    pins = _pin_map(monkeypatch).MainModulePins
    # electronics/BB_RPI_shield_V1/production/netlist.ipc, RP2040 U203 package pin -> GPIO
    assert (pins.RTC_I2C_SCL, pins.RTC_I2C_SDA) == (9, 10)
    assert pins.SD_CD == 12
    assert (pins.USER_LED, pins.CAN_LED) == (27, 28)
    assert (pins.CAN_STANDBY, pins.CAN_RESET) == (16, 18)
    assert (pins.CAN_CS, pins.CAN_SCK, pins.CAN_MOSI, pins.CAN_MISO, pins.CAN_INT) == (19, 14, 15, 8, 22)


def test_no_gpio_is_assigned_twice_on_main(monkeypatch):
    pins = _pin_map(monkeypatch).MainModulePins
    assigned = {name: getattr(pins, name) for name in dir(pins) if name.isupper()}
    by_gpio = {}
    for name, gpio in assigned.items():
        by_gpio.setdefault(gpio, []).append(name)
    assert {gpio: names for gpio, names in by_gpio.items() if len(names) > 1} == {}


# ─── which modules get STBY/RESET driven ─────────────────────

def _module(monkeypatch, name):
    _fake_machine(monkeypatch)
    bb_mpy_module = types.ModuleType("bb_mpy_module")
    bb_mpy_module.Led = FakeLed
    can_manager = types.ModuleType("can_manager")
    can_manager.CanManager = CapturingCanManager
    for mod_name, module in (("bb_mpy_module", bb_mpy_module), ("can_manager", can_manager)):
        monkeypatch.setitem(sys.modules, mod_name, module)
    sys.modules.pop("beatbox_module", None)
    beatbox_module = importlib.import_module("beatbox_module")

    def fake_create_task(coro):
        coro.close()
        return object()

    monkeypatch.setattr(beatbox_module.asyncio, "create_task", fake_create_task)
    CapturingCanManager.instances = []
    beatbox_module.ModuleManager(module_name=name)
    (manager,) = CapturingCanManager.instances
    return manager.kwargs


def test_main_passes_its_can_control_pins(monkeypatch):
    kwargs = _module(monkeypatch, "MAIN")
    assert (kwargs.get("standby_pin"), kwargs.get("reset_pin")) == (16, 18)


def test_other_modules_keep_the_previous_can_setup(monkeypatch):
    kwargs = _module(monkeypatch, "FEEDER")
    assert "standby_pin" not in kwargs and "reset_pin" not in kwargs


# ─── CanManager drives the lines before the bus is set up ────

def _can_manager_module(monkeypatch):
    _fake_machine(monkeypatch)
    bb_mpy_module = types.ModuleType("bb_mpy_module")
    bb_mpy_module.Led = FakeLed
    mcp = types.ModuleType("MCP2515")
    mcp.MCP2515 = FakeController
    canio = types.ModuleType("canio")
    canio.Message = lambda can_id, data: types.SimpleNamespace(id=can_id, data=bytearray(data))
    canio.BusState = types.SimpleNamespace(BUS_OFF=3)
    for name, module in (("bb_mpy_module", bb_mpy_module), ("MCP2515", mcp), ("canio", canio)):
        monkeypatch.setitem(sys.modules, name, module)
    # MicroPython time functions that CPython lacks
    monkeypatch.setattr(time, "ticks_us", lambda: time.monotonic_ns() // 1000, raising=False)
    monkeypatch.setattr(time, "ticks_diff", lambda a, b: a - b, raising=False)
    monkeypatch.setattr(time, "sleep_ms", lambda ms: None, raising=False)
    sys.modules.pop("can_manager", None)
    return importlib.import_module("can_manager")


def test_can_manager_drives_standby_low_and_reset_high(monkeypatch):
    can_manager = _can_manager_module(monkeypatch)
    RecordingPin.calls = []
    can_manager.CanManager(debug=False, standby_pin=16, reset_pin=18)
    driven = [(args[0], kwargs.get("value")) for args, kwargs in RecordingPin.calls
              if len(args) > 1 and args[1] == RecordingPin.OUT]
    assert driven == [(16, 0), (18, 1)]


def test_can_manager_without_control_pins_drives_nothing(monkeypatch):
    can_manager = _can_manager_module(monkeypatch)
    RecordingPin.calls = []
    can_manager.CanManager(debug=False)
    assert [c for c in RecordingPin.calls if len(c[0]) > 1 and c[0][1] == RecordingPin.OUT] == []
