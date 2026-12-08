"""The Stareep 1.0.6 (com.dreames.yuexsleep) app choice.

1.0.6 ships the same FI and MI modules as 1.1.0, so both choices offer the same
controls. Only the MI startup timing and the saved app state stay separate.
"""

from __future__ import annotations

from typing import Final

from ..const import STAREEP_APP_PROFILE_106 as VERSION_106

GLOBAL: Final = "global"
APP_CHOICES: Final = {
    GLOBAL: "Stareep app",
    VERSION_106: "Stareep app (older)",
}
MI_QUERY_DELAY_MS: Final = 1000
