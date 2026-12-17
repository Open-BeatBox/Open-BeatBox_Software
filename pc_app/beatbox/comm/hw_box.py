"""Aggregate hardware abstraction for one BeatBox device.

:class:`BeatBoxMainHwModule` is the single point of contact between
experiment logic and the physical device. Managers express outcomes
(*show this pattern*, *give a pellet*) and the aggregate turns them into
wire payloads.

Everything version-specific about the wire format is confined to this class
and :mod:`beatbox.comm.backend`. Migrating from the pin-bitmask protocol
(v2) to the module-command protocol (v3) means changing which backend
:meth:`BeatBoxMainHwModule._build_modules` hands to each module — no
manager, panel, or module body changes.

One instance lives as long as its device connection, across stage
transitions, so sensor state and output state are never reset by a change
of experiment manager.
"""

from contextlib import contextmanager

from qtpy.QtCore import QObject, QTimer, Signal

from beatbox_protocol.module_ids import ModuleID, ScreenAction, RewardAction, LightAction
from beatbox.comm.pin_config import load_pin_config
from beatbox.comm.serial_com import SetPayloadOutputBus
from beatbox.comm.backend import PinBackend, ModuleCommandBackend
from beatbox.comm.hw_module import ScreenModule, RewardModule, LightModule, SensorModule

_BATCH_STARTS = ('current', 'off', 'default')


class BeatBoxMainHwModule(QObject):
    """Every hardware module of a single BeatBox device.

    Parameters
    ----------
    communicator : BeatBoxCommunicator
        Transport used to reach the device.
    actuator_cfg : PinConfig, optional
        Output pin configuration. Loaded from the default file if omitted.
        Under v3 it is still used for module defaults and the manual panel.
    sensor_cfg : PinConfig, optional
        Input pin configuration (bit order of the ``state`` word).
    reward_pulse_ms : int
        Default pellet dispenser pulse length.
    merge_ms : int
        v2 only: window during which successive output words are merged
        into a single message. Set to 0 to send every change immediately.
    protocol_version : int
        ``2`` for pin-bitmask payloads (``set``), ``3`` for module
        commands (``mod``).

    Signals
    -------
    outputsChanged(list)
        ``[hi, lo]`` — the new actuator word, for GUI LED painting (v2).
    sensorsChanged(list)
        Sensor bits, LSB first — for GUI LED painting.
    sensorWordDecoded(list, dict)
        ``(bits, {pin: level})`` once per incoming word, before pinChanged.
    pinChanged(str, object)
        ``(pin_name, Edge)`` — forwarded from the sensor module.
    """

    outputsChanged    = Signal(list)
    sensorsChanged    = Signal(list)
    sensorWordDecoded = Signal(list, dict)
    pinChanged        = Signal(str, object)

    def __init__(self, communicator, actuator_cfg=None, sensor_cfg=None,
                 reward_pulse_ms=150, merge_ms=5, protocol_version=2,
                 parent=None):
        super().__init__(parent)
        self._comm = communicator
        self.protocol_version = protocol_version
        self.actuator_cfg = actuator_cfg or load_pin_config('actuators')
        self.sensor_cfg   = sensor_cfg   or load_pin_config('sensors')

        self._out_word = self.actuator_cfg.default_word()
        self._batch_depth = 0
        self._batch_cmds = []      # v3: module commands held until the batch ends

        # v2 output path: module → PinBackend → set_outputs → bus → communicator ('set')
        # v3 output path: module → ModuleCommandBackend → send_module_command → communicator ('mod')
        self._bus = SetPayloadOutputBus(merge_ms=merge_ms, parent=self)
        self._bus.sendMessage.connect(self._comm.send_set_payload)

        # Input path: communicator → sensor module → managers / GUI
        self._comm.stateValueReceived.connect(self.on_state_word)

        self._build_modules(reward_pulse_ms)
        self.apply_defaults()

    # ─── Module construction ──────────────────────────────────

    def _build_modules(self, reward_pulse_ms):
        """Instantiate every module with a backend for the active protocol.

        This is the v2 / v3 switch point. Each module receives a backend
        chosen by :meth:`_backend_for`; nothing else in the codebase needs
        to know which protocol is in use.
        """
        left_pins, right_pins = ScreenModule.pin_names_for('left'), ScreenModule.pin_names_for('right')

        self.left_screen = ScreenModule(self, self._backend_for(ModuleID.LEFT_SCREEN, ScreenAction, left_pins), 'left')
        self.right_screen = ScreenModule(self, self._backend_for(ModuleID.RIGHT_SCREEN, ScreenAction, right_pins), 'right')

        self.reward = RewardModule(self, self._backend_for(ModuleID.REWARD, RewardAction, ['reward']),
                                   pulse_ms=reward_pulse_ms)

        self.light = LightModule(self, self._backend_for(ModuleID.LIGHT, LightAction, ['light']),
                                 module_id=ModuleID.LIGHT)

        self.red_light = LightModule(self, self._backend_for(ModuleID.RED_LIGHT, LightAction, ['red_light']),
                                     module_id=ModuleID.RED_LIGHT)

        # Which config pins describe each module. v2 drives them; under both
        # protocols they give the module's default state and map the manual panel.
        self._module_pins = [(self.left_screen, left_pins), (self.right_screen, right_pins),
                             (self.reward, ['reward']), 
                             (self.light, ['light']), (self.red_light, ['red_light'])]

        # Input-only, no backend — the device pushes state to us.
        self.sensors = SensorModule(self, self.sensor_cfg.pin_names, default_states=self.sensor_cfg._default_states)
        self.sensors.pinChanged.connect(self.pinChanged)
        self.sensors.stateChanged.connect(self.sensorsChanged)
        self.sensors.wordDecoded.connect(self.sensorWordDecoded)

    def _backend_for(self, module_id, actions, pin_names):
        """Return the transport strategy matching the active protocol."""
        if self.protocol_version >= 3:
            return ModuleCommandBackend(self, module_id, actions)
        return PinBackend(self, pin_names)

    # ─── Convenience accessors ────────────────────────────────

    @property
    def screens(self) -> tuple:
        """Both screen modules, left first."""
        return self.left_screen, self.right_screen

    @property
    def lights(self) -> tuple:
        """Every light module."""
        return self.light, self.red_light

    @property
    def reward_pulse_ms(self) -> int:
        """Pellet dispenser pulse length in milliseconds."""
        return self.reward.pulse_ms

    @reward_pulse_ms.setter
    def reward_pulse_ms(self, value):
        self.reward.pulse_ms = value

    # ─── Batched updates ──────────────────────────────────────

    @contextmanager
    def batch(self, start='current', flush=True):
        """Apply several module intents as one device update.

        Parameters
        ----------
        start : {'current', 'off', 'default'}
            State the changes are applied on top of: the present outputs,
            everything off, or the configured defaults.
        flush : bool
            v2: send the resulting word immediately instead of merging it.

        Examples
        --------
        >>> with hw.batch(start='off'):        # one 'set' message under v2
        ...     hw.left_screen.show(ScreenPattern.GRID)
        ...     hw.right_screen.show(ScreenPattern.H_LINES)

        Under v2 the body only edits the actuator word and a single message
        is sent on exit. Under v3 the body's commands are held; on exit the
        modules the body did *not* touch are brought to the ``start`` state,
        then the held commands go out in order. Nothing is sent twice and a
        screen about to show a pattern is never blanked first.
        Nested batches join the outermost one.
        """
        if start not in _BATCH_STARTS:
            raise ValueError(f'start must be one of {_BATCH_STARTS}, got {start!r}')
        outermost = self._batch_depth == 0
        if outermost and self.protocol_version < 3:
            if start == 'off':
                self._out_word = 0
            elif start == 'default':
                self._out_word = self.actuator_cfg.default_word()
        self._batch_depth += 1
        try:
            yield self
        finally:
            self._batch_depth -= 1
            if outermost:
                if self.protocol_version < 3:
                    self._send_word(self._out_word, flush)
                else:
                    self._end_v3_batch(start)

    def _end_v3_batch(self, start):
        held, self._batch_cmds = self._batch_cmds, []
        if start != 'current':
            touched = {mid for mid, _, _ in held}
            for module, pins in self._module_pins:
                if module.module_id not in touched:
                    levels = [0] * len(pins) if start == 'off' else self._default_levels(pins)
                    self._apply_pin_levels(module, pins, levels)
        for mid, action, params in held:
            self.send_module_command(mid, action, params)

    # ─── Output path ──────────────────────────────────────────

    @property
    def out_word(self) -> int:
        """Current 16-bit actuator word (v2 bookkeeping)."""
        return self._out_word

    def set_outputs(self, on=(), off=(), flatten=False, default=False,
                    flush=False):
        """Raise the pins in *on* and lower those in *off* (v2).

        Called by :class:`~beatbox.comm.backend.PinBackend`. Managers use
        module methods, :meth:`batch` and the whole-device helpers instead.

        Parameters
        ----------
        on : iterable of str
            Pin names to set high.
        off : iterable of str
            Pin names to set low.
        flatten : bool
            Start from an all-low word instead of the current one.
        default : bool
            Start from the config-defined default word. Ignored if *flatten*.
        flush : bool
            Send immediately rather than merging with pending changes.
        """
        if flatten:
            word = 0
        elif default:
            word = self.actuator_cfg.default_word()
        else:
            word = self._out_word

        to_bit = self.actuator_cfg.bit_idx
        for name in on:
            word |= (1 << to_bit(name))
        for name in off:
            word &= ~(1 << to_bit(name))

        self._out_word = word
        self._send_word(word, flush)

    def send_module_command(self, module_id, action, params=(), flush=False):
        """Send a v3 ``(module_id, action, *params)`` command as a ``mod`` message.

        Called by :class:`~beatbox.comm.backend.ModuleCommandBackend`.
        Module commands are never merged: *flush* is accepted for API
        symmetry with v2 and ignored.
        """
        if self._batch_depth:
            self._batch_cmds.append((module_id, action, tuple(params)))
            return
        # Imported here so protocol v2 keeps working with beatbox-protocol
        # versions that predate the 'mod' command (app and protocol upgrade separately).
        from beatbox_protocol.commands import Command, module_command_payload
        self._comm.send_message(Command.MODULE, module_command_payload(module_id, action, params))

    def _send_word(self, word: int, flush: bool):
        """Turn an actuator word into a v2 payload and queue it (deferred inside a batch)."""
        if self._batch_depth:
            return
        payload = self.actuator_cfg.mask_from_word(word)
        self.outputsChanged.emit(payload)
        self._bus.post(payload, flush)

    # ─── Whole-device helpers ─────────────────────────────────

    def apply_defaults(self, flush=True):
        """Drive every output back to its configured default level."""
        if self.protocol_version < 3:
            self.set_outputs(default=True, flush=flush)
        else:
            for module, pins in self._module_pins:
                self._apply_pin_levels(module, pins, self._default_levels(pins))

    def all_off(self, flush=True):
        """Drive every output low (screens black, lights and reward off)."""
        if self.protocol_version >= 3:
            for module, pins in self._module_pins:
                self._apply_pin_levels(module, pins, [0] * len(pins))
            return
        self.set_outputs(flatten=True, flush=flush)

    def clear_screens(self, flush=False):
        """Blank both displays, leaving other outputs untouched."""
        with self.batch(flush=flush):
            self.left_screen.clear()
            self.right_screen.clear()

    # ─── Manual control (hardware panel) ──────────────────────

    def apply_manual(self, checked_pins, rgb=None):
        """Apply a full output snapshot from the manual panel.

        Parameters
        ----------
        checked_pins : list of bool
            One entry per actuator, in ``actuator_cfg.pin_names`` order.
        rgb : list of int, optional
            Neopixel colour, appended to the v2 payload.

        The reward line, if checked, is lowered again after
        :attr:`reward_pulse_ms`; other outputs stay as set.
        """
        levels = dict(zip(self.actuator_cfg.pin_names, (int(bool(c)) for c in checked_pins)))
        if self.protocol_version >= 3:
            # FIXME(v3): neopixel colour has no module yet; rgb is ignored.
            for module, pins in self._module_pins:
                if module is self.reward:
                    if levels.get('reward'):
                        self.reward.pulse()
                    continue
                self._apply_pin_levels(module, pins, [levels.get(p, 0) for p in pins])
            return
        word = sum(1 << self.actuator_cfg.bit_idx(name) for name, on in levels.items() if on)
        payload = self.actuator_cfg.mask_from_word(word)
        if rgb is not None:
            payload.extend(rgb)
        self._out_word = word
        self.outputsChanged.emit(payload[:2])
        self._bus.post(payload, False)
        if levels.get('reward'):
            QTimer.singleShot(self.reward_pulse_ms, self.reward.off)

    def _default_levels(self, pins):
        return [int(bool(self.actuator_cfg._default_states.get(p, False))) for p in pins]

    def _apply_pin_levels(self, module, pins, levels):
        """Express v2 pin levels as the equivalent module intent."""
        if isinstance(module, ScreenModule):
            module.show(sum(bit << i for i, bit in enumerate(levels)))
        elif any(levels):
            module.on()
        else:
            module.off()

    # ─── Input path ───────────────────────────────────────────

    def on_state_word(self, state_word: int):
        """Handle an incoming sensor state word from the device."""
        self.sensors.update_from_word(state_word)

    def sensor_state(self, pin_name: str) -> bool:
        """Current level of one sensor pin."""
        return self.sensors.is_high(pin_name)

    # ─── Introspection ────────────────────────────────────────

    def info(self) -> str:
        """Human-readable summary of the modules and their pins."""
        lines = [f'{self.__class__.__name__} (protocol v{self.protocol_version}):']
        for name in ('left_screen', 'right_screen', 'reward', 'light', 'red_light', 'sensors'):
            module = getattr(self, name)
            lines.append(f'  {name:<14} {module!r}  pins={module.pin_names}')
        return '\n'.join(lines)

    def __repr__(self):
        return (f'{self.__class__.__name__}('
                f'protocol_version={self.protocol_version})')
