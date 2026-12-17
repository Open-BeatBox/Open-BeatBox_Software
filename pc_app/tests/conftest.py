"""Shared fixtures for all tests."""

import shutil
from pathlib import Path

import pytest

from beatbox.experiment_managers.types import SubjectInfo

PACKAGE_CONFIG = Path(__file__).parent.parent / 'beatbox' / 'config' / 'experiment.cfg'


@pytest.fixture(autouse=True)
def package_config_is_never_written():
    """The tracked default experiment.cfg is read-only for the app.

    Settings are saved in the experiment's own config/experiment.cfg; a test
    that rewrites the package default has found a regression. The file is
    restored so one failure does not cascade.
    """
    original = PACKAGE_CONFIG.read_bytes()
    yield
    if PACKAGE_CONFIG.read_bytes() != original:
        PACKAGE_CONFIG.write_bytes(original)
        pytest.fail(f'{PACKAGE_CONFIG} was modified by this test')


@pytest.fixture
def fake_controller_device():
    from tests.fake_controller_device import MockDevice
    device = MockDevice()
    yield device
    device.close()


@pytest.fixture
def experiment_folder(tmp_path):
    """Create a minimal experiment folder with required config files."""
    # Copy default configs into tmp_path so managers can load them
    pkg_dir = Path(__file__).parent.parent / 'beatbox'

    # Copy experiment.cfg
    config_dir = tmp_path / 'config'
    config_dir.mkdir()
    src_cfg = pkg_dir / 'config' / 'experiment.cfg'
    if src_cfg.exists():
        shutil.copy(src_cfg, config_dir / 'experiment.cfg')

    # Copy config specs
    specs_dir = config_dir / 'config_specs'
    specs_dir.mkdir()
    src_specs = pkg_dir / 'config' / 'config_specs'
    if src_specs.exists():
        for spec_file in src_specs.glob('*.config.spec'):
            shutil.copy(spec_file, specs_dir / spec_file.name)

    return tmp_path