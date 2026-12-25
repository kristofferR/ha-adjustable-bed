"""Dreams by Hollywood 1.0.0: 15 remote panels chosen by the Bluetooth name.

The panels, motors, presets and gestures are the shared ``hhc_layout`` table. The
app builds some Flat and Zero G buttons as constants, so they are missing among
the strings of the pages that draw them. Characters 8 and 9 of the name (from 0)
choose the panel, 10 the light page, 11 the music page and its wrapped frames
(``M``) or the alarm (``E``), and 13 the synchronization settings (``X``) or panel
A's other lumbar command (``H``).
"""

from typing import ClassVar

from ..const import BED_TYPE_HOLLYWOOD_DREAMS
from .hhc_layout import HhcLetterLayout


class HollywoodDreamsProfile(HhcLetterLayout):
    key: ClassVar[str] = BED_TYPE_HOLLYWOOD_DREAMS

    @property
    def timer(self) -> bool:
        """The light page, with its timer, is left out only for ``B``."""
        return self.char(10) != "B"

    @property
    def rgb(self) -> bool:
        """The light page's color wheel and brightness slider."""
        return self.char(10) == "D"

    @property
    def brightness(self) -> bool:
        return self.rgb

    @property
    def music(self) -> bool:
        return self.wrapped
