"""Each experiment has its own config; the package default is never written.

The user selects the experiment folder; each start creates a session folder in it.
"""

import logging

from beatbox.comm.hw_box import BeatBoxMainHwModule
from beatbox.comm.serial_com import BeatBoxCommunicator
from beatbox.experiment_managers.base import PACKAGE_CONFIG
from beatbox.experiment_managers.s1 import BeatBoxExperimentManagerS1
from beatbox.experiment_managers.s2 import BeatBoxExperimentManagerS2


def _hw():
    com = BeatBoxCommunicator()
    com._write = lambda _b: None
    return BeatBoxMainHwModule(com, merge_ms=0)


def _write_experiment_config(cfg, section, key, value):
    """The package default with one value changed (whatever the default value is)."""
    from configobj import ConfigObj

    cfg.parent.mkdir(parents=True, exist_ok=True)
    config = ConfigObj(str(PACKAGE_CONFIG), encoding='utf-8', unrepr=True)
    (config[section] if section else config)[key] = value
    config.filename = str(cfg)
    config.write()


def _experiment(tmp_path):
    """The experiment folder the user selects, and its config."""
    return tmp_path / 'experiment', tmp_path / 'experiment' / 'experiment.cfg'


def test_gui_change_without_folder_is_not_saved_to_the_package(qtbot):
    before = PACKAGE_CONFIG.read_bytes()
    manager = BeatBoxExperimentManagerS1('', _hw())
    manager.handle_n_trials_changed(99)
    assert manager.config.n_trials == 99          # used in memory
    assert PACKAGE_CONFIG.read_bytes() == before  # not written


def test_choosing_a_folder_creates_the_experiment_config(qtbot, tmp_path):
    experiment, cfg = _experiment(tmp_path)
    before = PACKAGE_CONFIG.read_bytes()
    manager = BeatBoxExperimentManagerS1('', _hw())

    manager.set_experiment_folder(str(experiment))
    assert cfg.read_bytes() == before             # seeded from the package default
    assert manager.config.cfg_path == cfg

    manager.handle_n_trials_changed(7)
    assert 'n_trials = 7' in cfg.read_text()
    assert PACKAGE_CONFIG.read_bytes() == before


def test_an_existing_experiment_config_is_used(qtbot, tmp_path):
    experiment, cfg = _experiment(tmp_path)
    _write_experiment_config(cfg, 'S2', 'n_trials', 7)

    # created with the folder (stage transition path) ...
    manager = BeatBoxExperimentManagerS2(str(experiment), _hw())
    assert manager.config.n_trials == 7
    assert manager.left_responses.maxlen == 7     # history sized from the experiment's value

    # ... or given the folder later (Select Folder path)
    manager = BeatBoxExperimentManagerS2('', _hw())
    manager.set_experiment_folder(str(experiment))
    assert manager.config.n_trials == 7
    assert manager.right_responses.maxlen == 7


def test_session_log_records_the_values_used(qtbot, tmp_path):
    # S1 has no [S1] section: its values come from the file's global settings.
    experiment, cfg = _experiment(tmp_path)
    manager = BeatBoxExperimentManagerS1(str(experiment), _hw())
    text = manager.config.as_string()
    assert str(cfg) in text
    assert f'n_trials = {manager.config.n_trials!r}' in text
    assert f'inter_trial_interval = {manager.config.inter_trial_interval!r}' in text


def test_gui_change_is_logged_in_the_session(qtbot, tmp_path):
    experiment, _cfg = _experiment(tmp_path)
    manager = BeatBoxExperimentManagerS1(str(experiment), _hw())
    logged = []
    manager.log = lambda level, message, **_kw: logged.append((level, message))
    manager.handle_inter_trial_interval_changed(1234)
    assert logged == [(logging.INFO, 'Config changed from the GUI: inter_trial_interval = 1234')]


def test_device_widget_shows_the_experiment_values_without_rewriting(qtbot, tmp_path):
    from beatbox.gui.bb_device_widget import BBDeviceWidget

    experiment, cfg = _experiment(tmp_path)
    _write_experiment_config(cfg, None, 'n_trials', 6)   # S1 reads the global value
    before = cfg.read_bytes()

    widget = BBDeviceWidget(stage='S1', communicator=BeatBoxCommunicator())
    qtbot.addWidget(widget)
    widget.set_experiment_folder(str(experiment))

    assert widget.n_trials_spinbox.value() == 6
    assert cfg.read_bytes() == before             # showing the value did not write it
    assert widget._folder_selected


def test_invalid_experiment_config_names_file_and_parameters(tmp_path):
    import pytest
    from beatbox.experiment_managers.s2 import S2Config

    experiment, cfg = _experiment(tmp_path)
    cfg.parent.mkdir(parents=True)
    cfg.write_text("n_trials = 4\n[S2]\nlearning_threshold = 2.0\n")

    with pytest.raises(ValueError) as err:
        S2Config().use_experiment_folder(str(experiment))
    message = str(err.value)
    assert str(cfg) in message
    assert "[S2] screen_sequence: missing" in message
    assert "[S2] learning_threshold: the value \"2.0\" is too big." in message


def _started(manager):
    manager.start_state_machine = lambda: None    # no hardware sequence in these tests
    return manager


def test_each_start_creates_a_session_with_a_read_only_config_copy(qtbot, tmp_path):
    from beatbox.experiment_managers.types import SubjectInfo

    experiment, cfg = _experiment(tmp_path)
    manager = _started(BeatBoxExperimentManagerS2(str(experiment), _hw(),
                                                  subject_info=SubjectInfo('mouse 12', box='Box 1')))
    manager.start_experiment()
    first = manager.session_folder
    assert first.parent == experiment and first.name.endswith('_mouse-12_Box-1')
    copy = first / 'experiment.cfg'
    assert copy.read_bytes() == cfg.read_bytes()
    assert not copy.stat().st_mode & 0o222          # read-only
    assert {p.name.split('_')[0] for p in first.glob('*.csv')} == {'FULL', 'mouse 12'}

    manager.end_experiment()
    manager.start_experiment()                      # a new start, a new session
    assert manager.session_folder != first and manager.session_folder.exists()


def test_next_stage_of_a_chain_stays_in_the_same_session(qtbot, tmp_path):
    experiment, _cfg = _experiment(tmp_path)
    s1 = _started(BeatBoxExperimentManagerS1(str(experiment), _hw()))
    s1.start_experiment()
    s2 = _started(BeatBoxExperimentManagerS2(str(experiment), _hw()))
    s2.start_experiment(session_folder=s1.session_folder)
    assert s2.session_folder == s1.session_folder
    assert len(list(experiment.iterdir())) == 2     # experiment.cfg + one session
