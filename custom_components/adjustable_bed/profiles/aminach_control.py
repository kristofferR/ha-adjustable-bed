"""SJRN, the product selectable in Aminach Control 1.0.1."""

from dataclasses import dataclass
from typing import Final

from ..codec.richmat import TransportKey, function
from ..execution import STREAM_HOLD, ExecutionCapabilities


@dataclass(frozen=True, slots=True)
class Action:
    """A short catalog function, in either of the app's wire formats."""

    code: int
    function_name: str = ""

    def encode(self, *, single: bool) -> bytes:
        return function(self.code, action=self.function_name, single=single)


@dataclass(frozen=True, slots=True)
class AminachControlProfile:
    product: str
    transports: tuple[TransportKey, ...]
    execution: ExecutionCapabilities = STREAM_HOLD
    tick_ms: int = 100
    receive_expiry_s: float = 0.5


SJRN: Final = AminachControlProfile("SJRN", ("n1", "w1", "w2", "w3", "w4", "w5"))
SCAN_TERMS: Final = (
    "QRRM",
    "COOL",
    "MPE_",
    "209A05",
    "208A14",
    "200U",
    "FC200",
    "200I",
    "400I",
    "800I",
    "L&P-",
    "L&P ",
    "Luffabenz",
    "BFRM",
    "F0RM",
    "FNRM",
    "IQRM",
    "URRM",
    "UTRM",
    "V0RM",
    "V9RM",
    "VJRM",
    "VSRM",
    "Y9RM",
    "ZRA2",
    "ZRI0",
    "ZR90",
    "FMRN",
    "H3RN",
    "JSRN",
    "KWRN",
    "MTRN",
    "P4RN",
    SJRN.product,
)
MOVEMENT: Final = {
    "aminach_control_head_up": Action(0x24),
    "aminach_control_head_down": Action(0x25),
}
FLAT: Final = Action(0x31)
LAMP: Final = Action(0x3C)
STOP: Final = Action(0x6E)
STARTUP: Final = (
    (0, "Exit limit", Action(0x00, "deviceFunctionItemExitLimit")),
    (50, "Check clock capability", Action(0x01, "deviceFunctionItemCheckClock")),
    (100, "Check light capability", Action(0x01, "deviceFunctionItemCheckLight")),
)
