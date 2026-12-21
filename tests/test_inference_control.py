from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

from services.inference_control import INFERENCE_LOCK


def test_shared_inference_controller_is_single_slot_by_default():
    assert INFERENCE_LOCK._value == 1
