"""Logical hardware modules for a BeatBox device.

Each module exposes a domain-specific API (``screen.show(pattern)``,
``reward.pulse()``) and delegates transport to a backend. Whether that
backend speaks pins (v2) or module commands (v3) is invisible here — see
:mod:`beatbox.comm.backend`.

Modules never touch the serial port. They call their backend, which calls
back into :class:`~beatbox.comm.hw_box.BeatBoxMainHwModule`, the single
place where intent becomes a wire payload.
"""

from qtpy.QtCore import QObject, QTimer, Signal

from beatbox_protocol.module_ids import ModuleID
from beatbox_protocol.screen_patterns import ScreenPattern, N_PATTERN_BITS

from beatbox.comm.backend import HwBackend
from beatbox.comm.edges import Edge


class BeatBoxHwModule:
    """Base class for one logical unit of BeatBox hardware.

    Parameters
    ----------
    hw : BeatBoxMainHwModule
        The owning aggregate. Kept only for whole-device operations that
        fall outside this module's scope.
    backend : PinBackend or ModuleCommandBackend or None
        Transport strategy. ``None`` for input-only modules.

    Attributes
    ----------
    module_id : ModuleID
        Wire identifier. Unused by ``PinBackend``, required by
        ``ModuleCommandBackend``.
    """
    module_id = None

    def __init__(self, hw=None, backend: HwBackend | None = None):
        self._hw = hw
        self._backend = backend

    @property
    def pin_names(self):
        """Pins this module occupies. Empty under the v3 backend."""
        return self._backend.pin_names if self._backend else []

    def __repr__(self):
        return f'{self.__class__.__name__}(id={self.module_id!r})'


# ─── Actuator modules ─────────────────────────────────────────────


class ScreenModule(BeatBoxHwModule):
    """One display panel, addressed by ``ScreenPattern`` codes.

    Parameters
    ----------
    hw : BeatBoxMainHwModule
    backend : PinBackend or ModuleCommandBackend
    side : str
        Either ``'left'`` or ``'right'``. Determines the module ID.
    """

    def __init__(self, hw, backend, side):
        if side not in ('left', 'right'):
            raise ValueError(f'Side must be "left" or "right", got "{side}"')
        super().__init__(hw, backend)
        self.side = side
        self.module_id = (ModuleID.LEFT_SCREEN if side == 'left'
                          else ModuleID.RIGHT_SCREEN)
        self._current_pattern = ScreenPattern.FULL_BLACK

    @staticmethod
    def pin_names_for(side):
        """Pin names a screen on *side* occupies. Used by the v2 factory."""
        return [f'{side}_pattern_bit_{i}' for i in range(N_PATTERN_BITS)]

    @property
    def current_pattern(self) -> ScreenPattern:
        """The pattern most recently requested on this screen."""
        return self._current_pattern

    def show(self, pattern: ScreenPattern, flush: bool = False):
        """Display *pattern* on this screen.

        Parameters
        ----------
        pattern : ScreenPattern
            The pattern to display.
        flush : bool
            Send immediately instead of merging with other pending changes.
        """
        self._current_pattern = pattern
        self._backend.show_pattern(pattern, flush)

    def clear(self, flush: bool = False):
        """Blank this screen."""
        self.show(ScreenPattern.FULL_BLACK, flush=flush)


class RewardModule(BeatBoxHwModule):
    """The pellet dispenser line.

    Owns its pulse duration so callers never schedule timers themselves.
    """
    module_id = ModuleID.REWARD

    def __init__(self, hw, backend, pulse_ms=150):
        super().__init__(hw, backend)
        self.pulse_ms = pulse_ms

    # FIXME: `flatten_after` is a whole-device action leaking into a
    #        single-line module. It exists only because the legacy
    #        `_stop_reward_delivery` bundled "end pulse" with "clear
    #        everything". The manager should call `hw.all_off()` itself
    #        after the pulse instead. Removing it lets RewardModule drop
    #        its `_hw` reference entirely and depend only on its backend.
    def pulse(self, duration_ms=None, flatten_after=False):
        """Deliver one pellet.

        Under v2 the host times the falling edge;
        Under v3 the firmware does, and the backend tells us which by its return value.

        Parameters
        ----------
        duration_ms : int, optional
            Pulse length. Defaults to ``self.pulse_ms``.
        flatten_after : bool
            If True, all outputs are cleared when the pulse ends (legacy
            ``_stop_reward_delivery`` behaviour). If False, only the reward
            pin is lowered and other outputs are left untouched.
        """
        duration = self.pulse_ms if duration_ms is None else duration_ms
        self._backend.pulse(duration)
        if flatten_after:
            # Whole-device clear after the pulse, whoever times the pulse itself.
            QTimer.singleShot(duration, self._end_pulse_flatten)
        elif self._backend.host_times_pulses:
            QTimer.singleShot(duration, self.off)

    def on(self, flush: bool = True):
        """Raise the reward line and leave it high."""
        self._backend.set_level(True, flush=flush)

    def off(self, flush: bool = True):
        """Lower the reward line."""
        self._backend.set_level(False, flush=flush)

    # FIXME: only exists to serve `flatten_after`. Delete together with it.
    def _end_pulse_flatten(self):
        self._hw.all_off(flush=True)


class LightModule(BeatBoxHwModule):
    """A single on/off light line (house light, error flash, …)."""

    def __init__(self, hw, backend, module_id=ModuleID.LIGHT):
        super().__init__(hw, backend)
        self.module_id = module_id

    def on(self, flush: bool = False):
        """Turn the light on."""
        self._backend.set_level(True, flush=flush)

    def off(self, flush: bool = False):
        """Turn the light off."""
        self._backend.set_level(False, flush=flush)

    def flash(self, duration_ms: int):
        """Turn on, then off again after *duration_ms*."""
        self._backend.pulse(duration_ms)
        if self._backend.host_times_pulses:
            QTimer.singleShot(duration_ms, lambda: self.off(flush=True))


# ─── Sensor module ────────────────────────────────────────────────


class SensorModule(QObject, BeatBoxHwModule):
    """Read-only group of input pins with edge detection.

    Decodes the incoming state word, tracks per-pin state, and emits
    :attr:`pinChanged` once per pin whose level actually changed.

    Input-only, so it has no backend — the device pushes state to the host
    and nothing is ever sent in the other direction. It keeps its own pin
    name list rather than reading one from a backend.

    Signals
    -------
    pinChanged(str, object)
        ``(pin_name, Edge)`` — emitted for each pin whose level changed.
    stateChanged(list)
        Full list of bits, LSB first — for GUI LED painting.
    wordDecoded(list, dict)
        ``(bits, {pin_name: new_level})`` — once per incoming word, before
        any :attr:`pinChanged`. For loggers that record one row per word.
    """
    module_id = ModuleID.SENSORS

    pinChanged   = Signal(str, object)   # pin_name, Edge
    stateChanged = Signal(list)          # list[int] of 0/1
    wordDecoded  = Signal(list, dict)    # bits, {pin_name: bool} of changed pins

    def __init__(self, hw, pin_names, default_states=None):
        QObject.__init__(self)
        BeatBoxHwModule.__init__(self, hw, backend=None)
        self._pin_names = list(pin_names)
        defaults = default_states or {}
        self._states = {name: bool(defaults.get(name, False))
                        for name in self._pin_names}
        self._last_word = 0

    @property
    def pin_names(self):
        """Sensor pin names, in bit order."""
        return list(self._pin_names)

    @property
    def states(self) -> dict:
        """Current level of every sensor pin, keyed by name."""
        return dict(self._states)

    @property
    def last_word(self) -> int:
        """The most recent raw state word received from the device."""
        return self._last_word

    @property
    def bits(self) -> list:
        """Bits of the last word, LSB first, one per sensor pin."""
        return self._bits_of(self._last_word)

    def _bits_of(self, word: int) -> list:
        value = word & 0xFF
        return [(value >> i) & 0x01 for i in range(len(self._pin_names))]

    def is_high(self, pin_name: str) -> bool:
        """Return the current level of one pin."""
        return self._states[pin_name]

    def update_from_word(self, state_word: int):
        """Decode an incoming state word and emit change signals.

        Parameters
        ----------
        state_word : int
            Raw word from the device. Only the low byte is used.
        """
        self._last_word = state_word
        bits = self._bits_of(state_word)
        changes = {name: bool(bit) for name, bit in zip(self._pin_names, bits)
                   if bool(bit) != self._states[name]}
        self.stateChanged.emit(bits)
        self.wordDecoded.emit(bits, changes)

        for pin_name, new_state in changes.items():
            self._states[pin_name] = new_state
            edge = Edge.RISING if new_state else Edge.FALLING
            self.pinChanged.emit(pin_name, edge)
