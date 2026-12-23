"""Teralife 1.0.9 (9) and Controle Bioquântico 1.5.0 (35), one mattress with two apps.

Both send the same frames and read the same reports. Controle Bioquântico also
writes ``10 00`` before it subscribes. Teralife's own ``10 00`` never arrives on a
first connection and Teralife does not depend on it, so none is sent here.
"""

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class TeralifeProfile:
    key: str = "teralife"
    # Both apps list only this exact name.
    name: str = "Bioquantico"


TERALIFE: Final = TeralifeProfile()
