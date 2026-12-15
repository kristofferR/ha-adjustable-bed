"""The base name and pump service are both shared with other apps."""

from ..codec.myisense import PUMP_SERVICE
from ..profiles.myisense import BASE_NAMES
from ._hints import Advertisement, NameHint, services


class BaseName(NameHint):
    def matches(self, advertisement: Advertisement) -> bool:
        for name in (advertisement.device_name, advertisement.local_name, advertisement.name):
            if isinstance(name, str) and name:
                return self.matches_name(name)
        return False


HINTS = (
    BaseName(
        patterns=BASE_NAMES, bed_types=frozenset({"myisense"}), anywhere=True, connectable=True
    ),
    *services(PUMP_SERVICE, bed_types={"myisense_pump"}),
)
