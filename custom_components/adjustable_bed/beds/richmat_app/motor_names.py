"""Which body part each motor moves, read from its picture.

The app names motors by picture only, and some products use one key for another
part. Both Richmat 4.2.0 and DOCK 86 1.0.3 ship the same picture table.
"""

from typing import Final

# Motor in the catalog's route -> cover name.
_NAMES: Final[dict[str, str]] = {
    "foot": "feet",
    "headAndFoot": "head_feet",
    "lumber": "lumbar",
    "lumbar2": "richmat_app_lumbar2",
    # The whole bed: raised level, or with one end higher.
    "allMotor": "bed_height",
    "tilt1": "head_end_tilt",
    "tilt2": "foot_end_tilt",
}
_LEVELLING: Final = {"lumbar2": "head_end_tilt"}
_PRODUCTS: Final[dict[str, dict[str, str]]] = {
    "C5RN": {"allMotor": "richmat_app_all_motor"},
    "CERN": {"pillow": "lumbar"},
    # The second lift's picture is unclear on these two.
    "E6RM": {"tilt2": "richmat_app_tilt2"},
    "M5RM": {"tilt2": "richmat_app_tilt2", "lumbar2": "lumbar"},
    "FSRN": {"pillow": "tilt"},
    "FTRN": {"allMotor": "richmat_app_all_motor"},
    "JCRN": {"head": "left_head", "lumbar": "right_head", "allMotor": "both_heads"},
    "JDRN": {"head": "left_head", "lumbar": "right_head", "allMotor": "both_heads"},
    "KBRN": {"tilt1": "bed_height"},
    "KDRN": {"lumbar": "lp_control_second_head"},
    "L4RN": {"head": "head_end_tilt", "foot": "foot_end_tilt", "headAndFoot": "bed_height"},
    "LRRN": {"head": "left_head", "lumbar": "right_head"},
    "U3RM": {"lumbar2": "lumbar"},
    **dict.fromkeys(("EVRN", "F2RN", "J3RN", "KXRN", "LSRN"), _LEVELLING),
}


def motor_name(product: str, motor: str) -> str:
    """The cover name of one of a product's motors."""
    return _PRODUCTS.get(product, {}).get(motor) or _NAMES.get(motor, motor)
