from __future__ import annotations


from beatbox.experiment_managers.s2 import S2Config
from beatbox.experiment_managers.s3 import BeatBoxExperimentManagerS3
from beatbox.experiment_managers.types import SubjectInfo


class BeatBoxExperimentManagerS3_1(BeatBoxExperimentManagerS3):
    """
    Stage 3.1 experiment manager.
    Inherits Stage 3 behavior and loads settings from the [S3.1] config section.
    """

    stage_number = 3.1

    def __init__(self, experiment_folder, hw, main_window=None, subject_info: SubjectInfo = None):
        super().__init__(experiment_folder, hw, main_window, subject_info=subject_info)
        # Reuse S2/S3 config schema but bind runtime values to the S3.1 section.
        self.config = S2Config()
        self.config.s_level = 'S3.1'
        self._load_config()   # also sizes left/right_responses (S2._on_config_loaded)

    def _stop_flash(self):
        self.hw.all_off(flush=False)
        self._advance_trial()
        # S3.1 has no corrective loop, but still emit trial data for the panel
        self._emit_trial_data()

