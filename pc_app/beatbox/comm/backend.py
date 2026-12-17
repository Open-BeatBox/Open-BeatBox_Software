"""Transport strategies for hardware modules.

A backend translates a module's semantic intent (*show this pattern*,
*pulse the dispenser*) into whatever the current wire protocol expects.

:class:`PinBackend`
    v2 — resolves to pin names and bitmasks in a global actuator word.
:class:`ModuleCommandBackend`
    v3 — emits ``(module_id, action, params)`` commands.

Both implement :class:`HwBackend`, so modules never branch on protocol
version. Swapping versions is a one-line change in the hardware factory.
"""

from abc import ABC, abstractmethod
from typing import Sequence

from beatbox_protocol.screen_patterns import bitmask_from_pattern


class HwBackend(ABC):
    """Contract every hardware transport strategy must satisfy.

    Implementations translate the same set of semantic verbs into whatever
    the active wire protocol expects. Modules depend on this interface only,
    never on a concrete backend.

    Attributes
    ----------
    host_times_pulses : bool
        Whether the host must schedule the end of a timed operation.
        ``True`` when the firmware has no pulse concept and the caller has
        to lower the line itself; ``False`` when the device owns the timing.
    pin_names : list of str
        Pins this backend drives. Empty for protocols that address modules
        rather than pins.
    """

    host_times_pulses: bool = True
    pin_names: list

    @abstractmethod
    def show_pattern(self, pattern: int, flush: bool = False) -> None:
        """Display a screen pattern code."""

    @abstractmethod
    def set_level(self, high: bool, flush: bool = False) -> None:
        """Drive this module's output high or low."""

    @abstractmethod
    def pulse(self, duration_ms: int) -> None:
        """Begin a timed activation.

        If :attr:`host_times_pulses` is ``True`` the caller is responsible
        for ending it after *duration_ms*.
        """


class PinBackend(HwBackend):
    """v2 transport: a module is a set of pins in the global actuator word."""

    host_times_pulses = True  # v2 firmware has no pulse concept, so the host must schedule the falling edge

    def __init__(self, hw, pin_names: Sequence[str]):
        self._hw = hw
        self.pin_names = list(pin_names)

    # ─── Semantic verbs ───────────────────────────────────────

    def show_pattern(self, pattern: int, flush: bool = False) -> None:
        """Drive this module's pins to encode *pattern*."""
        self.apply_bits(bitmask_from_pattern(pattern), flush)

    def set_level(self, high: bool, flush: bool = False) -> None:
        """Set every pin of this module high or low."""
        if high:
            self._hw.set_outputs(on=self.pin_names, flush=flush)
        else:
            self._hw.set_outputs(off=self.pin_names, flush=flush)

    def pulse(self, duration_ms: int) -> None:
        """Raise the line. The caller lowers it — see ``host_times_pulses``."""
        self.set_level(True, flush=True)

    # ─── v2-specific helper ───────────────────────────────────

    def apply_bits(self, bits: Sequence[int], flush: bool = False) -> None:
        """Set this module's pins from a list of bits, LSB first."""
        on = [n for n, b in zip(self.pin_names, bits) if b]
        off = [n for n, b in zip(self.pin_names, bits) if not b]
        self._hw.set_outputs(on=on, off=off, flush=flush)

    def __repr__(self):
        return f'{self.__class__.__name__}(pins={self.pin_names})'


class ModuleCommandBackend(HwBackend):
    """v3 transport: a module is an addressable unit with an action set.

    Parameters
    ----------
    hw : BeatBoxMainHwModule
        The owning hardware aggregate.
    module_id : int
        Wire identifier for this module, from ``ModuleID``.
    actions : type
        The action class for this module type (``ScreenAction``,
        ``RewardAction``, ``LightAction``). Lets the backend map generic
        verbs onto module-specific action codes.
    """

    host_times_pulses = False  # v3 firmware owns the pulse timing

    def __init__(self, hw, module_id: int, actions: type):
        self._hw = hw
        self.module_id = module_id
        self.actions = actions
        self.pin_names = []   # not meaningful in v3

    # ─── Semantic verbs ───────────────────────────────────────

    def show_pattern(self, pattern: int, flush: bool = False) -> None:
        self.send(self.actions.SHOW_PATTERN, [int(pattern)], flush)

    def set_level(self, high: bool, flush: bool = False) -> None:
        action = self.actions.ON if high else self.actions.OFF
        self.send(action, flush=flush)

    def pulse(self, duration_ms: int) -> None:
        """Ask the firmware to raise and lower the line itself."""
        self.send(self.actions.PULSE, [(duration_ms >> 8) & 0xFF, duration_ms & 0xFF], flush=True)

    # ─── v3-specific helper ───────────────────────────────────

    def send(self, action, params=(), flush=False):
        """Queue a ``(module_id, action, *params)`` command."""
        self._hw.send_module_command(self.module_id, action, params, flush)
