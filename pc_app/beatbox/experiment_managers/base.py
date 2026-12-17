"""
This module contains the base classes for managing experiments in BeatBox.

It provides the `BaseExperimentManager` class, which serves as an abstract base class for all experiment experiment_managers,
All experiment experiment_managers should inherit from this class and implement the required methods.
They are typically called  BeatBoxExperimentManagerS<n> where <n> is the stage number of the experiment.
and the `BeatBoxExperimentManagerS1` and `BeatBoxExperimentManagerS2` classes, which implement the basic functionality

These classes handle everything related to the experiment management, such as starting trials,
retrieving pellets, and managing the experiment configuration.
The GUI interacts with these classes using signals and slots to start trials,
retrieve pellets, and update the experiment state.
Managers never talk to the wire: they express intents on the device's
:class:`~beatbox.comm.hw_box.BeatBoxMainHwModule` (``self.hw``), which handles communication.
"""

# TODO: improvement:
#   - Avoid timers colliding
from __future__ import annotations

import warnings
import logging
import re
import stat
from abc import ABCMeta
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, final, Optional

from configobj import ConfigObj, flatten_errors
from configobj.validate import Validator

from qtpy import QtCore, QtWidgets

from beatbox.comm.edges import Edge
from beatbox.comm.hw_box import BeatBoxMainHwModule
from beatbox.config.validators import list_w_choice
from beatbox.experiment_managers.logging import EventCSVLogger, TrialCSVLogger
from beatbox.experiment_managers.types import ANY_PIN, SubjectInfo, Phase


PACKAGE_CONFIG = Path(__file__).parent.parent / 'config' / 'experiment.cfg'


class SConfig:
    """One stage's settings, read from an ``experiment.cfg``.

    Until an experiment folder is chosen the package default is read and never
    written: changes stay in memory. :meth:`use_experiment_folder` then
    switches to ``<experiment>/experiment.cfg`` (created from the package
    default if missing), which is where changes are saved.
    """
    s_level: str = 'S0'

    def __init__(self, folder: str | Path | None = None):
        # Experiment folder, holding experiment.cfg; None = package default (read-only).
        self.folder = Path(folder) if folder else None
        self.attributes: List[str] = self._collect_attributes()
        self._config: Optional[ConfigObj] = None
        self.validator = Validator(functions={'list_w_choice': list_w_choice})

    def _collect_attributes(self) -> List[str]:
        all_annotations = {}
        subclass_annotations = {}

        for cls in reversed(self.__class__.__mro__):
            annotations = getattr(cls, '__annotations__', {})
            all_annotations.update(annotations)
            if cls is self.__class__:
                subclass_annotations = annotations

        return list(subclass_annotations.keys())

    def load(self):
        self._config = ConfigObj(str(self.cfg_path), encoding='utf-8',
                                 configspec=str(self._spec_path), unrepr=True)

        self._validate()

        for attr in self.attributes:
            # Set specific stage attributes
            if self.s_level in self._config and attr in self._config[self.s_level]:
                setattr(self, attr, self._config[self.s_level][attr])

            # if not redefined in the spec, look for global value
            elif attr in self._config:
                setattr(self, attr, self._config[attr])

    def _validate(self):
        results = self._config.validate(self.validator, preserve_errors=True, copy=True)
        if results is not True:
            # flatten_errors: (sections, key, False = missing without default | the error)
            problems = []
            for sections, key, error in flatten_errors(self._config, results):
                where = f"[{']['.join(sections)}] " if sections else ''
                problems.append(f'{where}{key}: ' + ('missing' if error is False else str(error)))
            raise ValueError(f'Config validation failed in {self.cfg_path}: ' + '; '.join(problems))

    @property
    def cfg_path(self) -> Path:
        if self.folder is None:
            return PACKAGE_CONFIG
        return self.folder / 'experiment.cfg'

    def use_experiment_folder(self, experiment_folder: str | Path):
        """Read (and from now on save) the experiment's config, creating it if needed."""
        self.folder = Path(experiment_folder).expanduser().resolve()
        if not self.cfg_path.exists():
            self.cfg_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PACKAGE_CONFIG, self.cfg_path)
        self.load()

    @property
    def _spec_path(self) -> Path:
        # return Path('~/.beatbox').expanduser() / 'config_specs' / f'{self.s_level}.config.spec'
        return Path(__file__).parent.parent / 'config' / 'config_specs' / f'{self.s_level}.config.spec'

    def write(self):
        """Save to the experiment's config. Never writes the package default."""
        if self.folder is None:
            logging.getLogger(__name__).debug(
                'No experiment folder yet: config change kept in memory, not saved.')
            return
        self._config.write()

    def set(self, attribute, value):
        # Set attribute and update config object
        if self._config is not None:
            if self.s_level in self._config and attribute in self._config[self.s_level]:
                self._config[self.s_level][attribute] = value
            elif attribute in self._config:
                self._config[attribute] = value
        setattr(self, attribute, value)

    def as_string(self) -> str:
        """The values this stage actually uses, and the file they come from.

        Written to the session's event CSV at start, so every session records
        its parameters, including those taken from the file's global section
        (S1 has no section of its own).
        """
        if self._config is None:
            return "[SConfig] Config not loaded."
        lines = [f"[{self.s_level}] from {self.cfg_path}"
                 + ("" if self.folder else " (package default, no experiment folder)")]
        for attr in self.attributes:
            lines.append(f"{attr} = {getattr(self, attr, '<not set>')!r}")
        return "\n".join(lines)


# DecisionFn2 = Callable[[], Any]   # returns a key for the dict


# Grab the actual Qt metaclass that PyQt uses
QtMeta = type(QtCore.QObject)


class QABCMeta(QtMeta, ABCMeta):
    """Metaclass that satisfies both Qt (QObject) and ABC requirements."""
    pass


class BaseExperimentManager(QtCore.QObject, metaclass=QABCMeta):
    """
    Abstract base class for all experiment experiment_managers.

    This class defines the basic structure and functionality for managing experiments.
    It notably handles:
    - The state machine for the experiment phases
    - The communication with the BeatBox hardware (payload handling)
    - logging and signal handling
    """
    stage_number = None  # to be set in subclasses
    trialDataUpdated = QtCore.Signal(dict)
    performanceUpdated = QtCore.Signal(object)

    # shared signals
    pelletRetrieved = QtCore.Signal()  # GUI may connect
    trialStarted = QtCore.Signal(int)
    nextTrialRequested = QtCore.Signal()

    stageEnded = QtCore.Signal(str)  # stage name
    phaseChanged = QtCore.Signal(str)  # Emitted with the new phase name
    stageChanged = QtCore.Signal(str)  # Emitted with the new stage name
    pelletDeliveryAlert = QtCore.Signal(int)  # Emitted with the number of tries for pellet delivery

    def __init__(self, experiment_folder: str | Path, hw: BeatBoxMainHwModule,
                 main_window: QtWidgets.QMainWindow = None,
                 auto_start: bool = False, subject_info: SubjectInfo = None) -> None:
        """
        Parameters
        ----------
        experiment_folder : str or Path
            Holds ``experiment.cfg`` and one folder per session (created at
            each start). May be empty until the user picks one.
        hw : BeatBoxMainHwModule
            The device. It outlives the manager (one per connection, shared
            across stage transitions); call :meth:`detach` before dropping a
            manager.
        """
        QtCore.QObject.__init__(self)
        self.hw = hw
        self.hw.sensorWordDecoded.connect(self._on_sensor_word)
        self.hw.pinChanged.connect(self._on_pin_changed)

        self.main_window = main_window
        self.experiment_folder = experiment_folder
        self.session_folder = None  # created by start_experiment()
        self.subject_info = subject_info
        self.trial_no = 0
        self.waiting_for_pellet_delivery = False
        self.pellet_delivered = False
        self.n_pellets_retrieved = 0  # also the current trial number
        self.waiting_for_pellet_retrieval = False  # whether the manager is waiting for a pellet to be retrieved
        self.pellet_delivery_loop_count = 0

        # the config Dictionary read from the config file
        self.config = SConfig()  # will be set in set_experiment_folder()

        self.logger = None
        self.csv_logger = None
        self.light_logger = None

        if experiment_folder:
            self.set_experiment_folder(experiment_folder)

        # Phase management
        self._current_phase = None
        self._timer = QtCore.QTimer(self, singleShot=True)
        self._timer.timeout.connect(self._on_timeout)

        if auto_start:
            self.__post_init_phases()  # Start the state machine (manages the event sequence)

    def detach(self):
        """Stop listening to the device. Call before replacing this manager."""
        if self._timer.isActive():
            self._timer.stop()
        for sig, slot in ((self.hw.sensorWordDecoded, self._on_sensor_word),
                          (self.hw.pinChanged, self._on_pin_changed)):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._close_session_files()

    def handshake_completed(self):
        # Set outputs to a known state after handshake
        self.hw.apply_defaults(flush=True)

    def start_experiment(self, session_folder: str | Path | None = None):
        """Start in a new session folder, or in *session_folder* (next stage of a chain)."""
        self._open_session(session_folder)
        self.log_subject_info()
        self.start_state_machine()

    def _open_session(self, session_folder=None):
        """Session folder with a read-only copy of the config, and the CSV files in it."""
        if not self.experiment_folder:
            return  # no folder chosen (tests): nothing written
        if session_folder is None:
            session_folder = self._new_session_folder()
            copy = session_folder / 'experiment.cfg'
            shutil.copyfile(self.config.cfg_path, copy)
            copy.chmod(stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH)
        self.session_folder = Path(session_folder)
        self._setup_file_logging(with_light_logger=self.config.s_level != 'S1')

    def _new_session_folder(self) -> Path:
        """<experiment>/<date>_<time>_<animal>_<box>, suffixed if it already exists."""
        info = self.subject_info
        parts = [datetime.now().strftime('%Y-%m-%d_%H-%M-%S')]
        if info is not None:
            parts += [re.sub(r'[^A-Za-z0-9-]+', '-', str(p)).strip('-')
                      for p in (info.subject_id, info.box) if str(p).strip()]
        base = Path(self.experiment_folder) / '_'.join(parts)
        folder, n = base, 2
        while folder.exists():
            folder, n = base.with_name(f'{base.name}_{n}'), n + 1
        folder.mkdir(parents=True)
        return folder

    def end_experiment(self):
        if self._timer.isActive():
            self._timer.stop()  # No need to reset counter as timer.start(timeout_ms) will do it
        self._phase_iti()  # reset to a known state
        self.log(logging.INFO, 'Experiment ended.')
        self._close_session_files()

    def _close_session_files(self):
        for name in ('csv_logger', 'light_logger'):
            if getattr(self, name, None) is not None:
                getattr(self, name).close()
                setattr(self, name, None)

    def _setup_logging(self):
        self.logger = logging.getLogger(f'ExperimentManagerS{self.stage_number}')
        self.logger.setLevel(logging.INFO)
        self.propagate = True

    def _setup_file_logging(self, with_light_logger: bool = True):
        self.csv_logger = EventCSVLogger(
            experiment_folder=self.session_folder,
            stage_number=self.stage_number,
            sensor_pin_names=self.hw.sensor_cfg.pin_names,
            subject_info=self.subject_info
        )
        if with_light_logger:
            self.light_logger = TrialCSVLogger(
                experiment_folder=self.session_folder,
                stage_number=self.stage_number,
                subject_info=self.subject_info
            )

    def log(self, level, message):
        """ Basic method to log a message with the given level.
        This method can be overridden in subclasses to implement custom logging behavior.
        """
        if self.logger:
            self.logger.log(level, message)

    def log_subject_info(self):
        if self.subject_info is not None:
            self.log(logging.INFO, f"Subject Info: ID={self.subject_info.subject_id}, "
                                   f"Weight={self.subject_info.weight}g, "
                                   f"Box={self.subject_info.box}, "
                                   f"Sex={self.subject_info.sex}, "
                                   f"Light Cycle={self.subject_info.light_cycle}")

    # ##################################  STATE MACHINE  ##################################

    def __post_init_phases(self):
        if hasattr(self, "_phase_table"):
            self.start_state_machine()
        else:
            warnings.warn(f"{self.__class__.__name__} does not have a _phase_table defined. "
                          "Please define it in the subclass to start the state machine.")

    def start_state_machine(self):
        # IMPROVEMENT: differentiate starting the state machine and experiment initialization
        if not self._phase_table:
            raise ValueError("Phase table is not defined.")
        for phase, spec in self._phase_table.items():
            if spec.timeout_ms is None and spec.decide is None:
                raise ValueError(f"Phase {phase} of {self.__class__.__name__} has neither timeout nor decide function. "
                                 f"This would create a deadlock and is therefore prohibited.")
        self.log(logging.INFO, f"Starting state machine for {self.__class__.__name__} with {self._phase_table_initial}")
        self.stageChanged.emit(str(self.config.s_level))  # Emit the stage change signal
        self._goto(self._phase_table_initial)
        self.phaseChanged.emit(str(phase))

    @final
    def _goto(self, phase: Phase, *, extra_ms: int = 0):
        """Low-level phase switch (DO NOT override)."""
        self.log(logging.INFO, f'Starting phase "{phase}"')
        self._current_phase = phase
        spec = self._phase_table[phase]

        # start / stop timer
        if spec.timeout_ms is not None:
            self._timer.start(spec.timeout_ms + extra_ms)
        else:
            self._timer.stop()

        # NOTE: this needs to come after timer start to be able to cancel it in the entry action if needed
        if spec.on_enter is not None:  # Entry action
            # spec.on_enter(self)
            spec.on_enter()

        self.phaseChanged.emit(str(phase))  # Emit the phase change signal

    def _on_timeout(self):
        """Handle phase timeout."""
        self._advance(timed_out=True)

    def _advance(self, timed_out=False):
        """Evaluate routing rules and move to next phase if needed."""
        spec = self._phase_table[self._current_phase]

        if spec.decide and not timed_out:
            key = spec.decide(self)
            # FIXME: crashes if next_phase_default is None
            # This can happen if decide returns a key not in routes and no default is set
            target = spec.routes.get(key, spec.next_phase_default)
        else:
            target = spec.next_phase_default

        # if target and target != self._current_phase:
        self._goto(target)

    # ##################################  PAYLOAD HANDLING  ##################################

    def _emit_trial_data(self):
        """Emit current trial state as a dict for the stage panel.

        Subclasses must override to include stage-specific keys.
        Panels render whatever keys match their ``_trial_field_map``
        and silently ignore the rest.
        """
        raise NotImplementedError(
            f'{self.__class__.__name__} must implement _emit_trial_data')

    def request_manual_action_by_pins_and_rgb(self, checked_pins: list[bool], rgb_values: tuple[int, int, int]):
        """
        GUI asks to set every output at once (manual panel).
        The manager may veto this in future (e.g. during a trial); for now it
        forwards to the device, which also lowers the reward line after a pulse.
        """
        self.hw.apply_manual(checked_pins, rgb_values)

    # ##################################  DEVICE INTENTS  ##################################

    def _deliver_reward(self):
        """Pulse the dispenser, then switch every output off (legacy end-of-reward behaviour)."""
        self.hw.reward.pulse(flatten_after=True)

    # ##################################  INPUT HANDLERS  ##################################

    def _on_sensor_word(self, sensor_bits: list, changed_pins: dict):
        """One row per incoming state word, before any pin is dispatched."""
        self.log(logging.DEBUG, f'Changed pins: {changed_pins}', state_bits=sensor_bits)

    def _on_pin_changed(self, pin_name: str, edge: Edge):
        """
        Route one sensor edge through the current phase.
        The device (``self.hw``) tracks levels and computes the edge; the manager
        only decides whether this phase cares. Subclasses override
        ``_dispatch_changed_pin`` to handle specific pins.
        """
        if self._current_phase is None:  # Before program start
            return

        relevant_pins = self._phase_table[self._current_phase].relevant_pins
        if relevant_pins is None:  # If no relevant pins are defined, ignore all pin changes
            return
        elif relevant_pins is ANY_PIN:
            self._dispatch_changed_pin(pin_name, Edge.BOTH)
            self._advance()
        elif pin_name in relevant_pins:  # a monitored pin
            expected_edge = relevant_pins[pin_name]
            if expected_edge in (edge, Edge.BOTH):  # BOTH = direction doesn't matter
                self._dispatch_changed_pin(pin_name, edge)
                self._advance()

    def set_experiment_folder(self, experiment_folder):
        """
        Set the experiment folder for logging and load the configuration.
        This method should be overridden in subclasses to handle specific configurations.
        """

        self.experiment_folder = experiment_folder
        Path(experiment_folder).mkdir(parents=True, exist_ok=True)
        self._load_config()

    def _load_config(self):
        """Load ``self.config`` from the experiment's config, or the package default.

        With an experiment folder, the config is ``<folder>/experiment.cfg``
        (created from the package default the first time). Without one, the
        package default is read but never written.
        """
        if self.config.s_level == SConfig.s_level:
            return  # called from BaseExperimentManager.__init__: the stage config does not exist yet
        if self.experiment_folder:
            self.config.use_experiment_folder(self.experiment_folder)
        else:
            self.config.load()
        self._on_config_loaded()

    def _on_config_loaded(self):
        """Hook: rebuild state derived from the config (e.g. history sizes)."""

    # ############################ TEMPLATE METHODS ############################
    def _dispatch_changed_pin(self, pin_name: str, edge: Edge):
        """
        Dispatch a changed pin event along with the edge, i.e. the direction of the change.
        This method should be overridden in subclasses to handle specific pin changes.
        """
        raise NotImplementedError("Subclasses must implement this method.")

    def handle_pellet_retrieved(self):
        """
        Handle the pellet retrieval event.
        This method should be overridden in subclasses to handle specific pellet retrieval logic.
        """
        raise NotImplementedError("Subclasses must implement this method.")

    def handle_n_trials_changed(self, value):
        ...

    def handle_inter_trial_interval_changed(self, value):
        ...
