"""HardwarePanel paints each indicator from its own pin, not its position."""

from types import SimpleNamespace

from beatbox.comm.pin_config import PinConfig
from beatbox.gui.hardware_panel import HardwarePanel


def _panel(qtbot):
    hw = SimpleNamespace(actuator_cfg=PinConfig(pin_type='actuators'),
                         sensor_cfg=PinConfig(pin_type='sensors'))
    panel = HardwarePanel(hw)
    qtbot.addWidget(panel)
    return panel, hw.actuator_cfg


def test_each_actuator_led_follows_its_own_bit(qtbot):
    panel, cfg = _panel(qtbot)
    for pin_name in cfg.pin_names:
        panel.paint_actuators(cfg.mask(pin_name))
        lit = [name for name, led in panel.actuator_leds.items() if led.state]
        assert lit == [pin_name]


def test_all_off_word_clears_every_led(qtbot):
    panel, cfg = _panel(qtbot)
    panel.paint_actuators(cfg.mask(*cfg.pin_names))
    panel.paint_actuators([0, 0])
    assert not any(led.state for led in panel.actuator_leds.values())
