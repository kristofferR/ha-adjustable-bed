"""MUUEGM 1.0.2 current product catalogs over the Richmat codec."""

from pathlib import Path
from typing import Final

from .. import catalog_json
from .dreamsense import Action, DreamSenseProfile

SCAN_WORDS: Final = ("QRRM", "COOL", "MPE_", "209A", "BED-")


class MuuegmProfile(DreamSenseProfile):
    @property
    def key(self) -> str:
        return "muuegm_" + self.product


def _profiles() -> dict[str, MuuegmProfile]:
    profiles: dict[str, MuuegmProfile] = {}
    for key, row_node in catalog_json.load(Path(__file__).parent, "muuegm").entries().items():
        row = row_node.entries()
        controls = tuple(
            Action(
                action=fields["action"].text(),
                code=fields["code"].integer(),
                save=None if fields["save"].value is None else fields["save"].integer(),
                held=fields["held"].flag(),
                release=fields["release"].flag(),
                save_delay_ms=fields["save_delay_ms"].integer(),
            )
            for fields in (item.entries() for item in row["controls"].items())
        )
        profiles[key] = MuuegmProfile(
            product=row["product"].text(),
            remote=row["remote"].text(),
            normal=row["normal"].flag(),
            alarm={k: v.integer() for k, v in row["alarm"].entries().items()},
            clock=row["clock"].flag(),
            repeat=row["repeat"].flag(),
            light=row["light"].flag(),
            vibration=row["vibration"].flag(),
            side=row["side"].flag(),
            split=row["split"].flag(),
            controls=controls,
        )
    return profiles


PROFILES: Final = _profiles()
# ABF07 titles its all-off key as the music Bluetooth switch (music_ble_title).
PRODUCT_LABELS: Final = {"ABF07": {"MassageModeAllOff": "Bluetooth music on/off"}}
CHOICES: Final = {key: key for key in PROFILES}
PALETTE: Final = {
    "yellow": (255, 255, 0),
    "green": (0, 255, 0),
    "azure": (0, 127, 255),
    "blue": (0, 0, 255),
    "violet": (139, 0, 255),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "orange": (255, 165, 0),
}
