"""The service has a variable six-byte suffix. HA can only index exact UUIDs."""

from ..const import BED_TYPE_AIRELOOM_ADAPT, BED_TYPE_IBEDFLEX
from ..profiles.aireloom_adapt import PREFIX
from ._hints import Advertisement, Matcher, ServiceHint, names


class MattressService(ServiceHint):
    def matchers(self) -> tuple[Matcher, ...]:
        return ()

    def matches(self, advertisement: Advertisement) -> bool:
        if advertisement.raw:
            data = advertisement.raw
            pos = 0
            while pos < len(data) and data[pos] < 128:
                # The scanner advances past the first AD before testing.
                pos += data[pos] + 1
                if data[pos : pos + 2] == b"\x11\x07" and data[pos + 8 : pos + 18] == b"ACSEDttaMi":
                    return True
            return False
        return any(
            len(uuid) == 36
            and uuid.startswith(self.uuid)
            and all(c in "0123456789abcdef" for c in uuid[-12:])
            for uuid in advertisement.service_uuids
        )


HINTS = (
    MattressService(uuid=PREFIX, bed_types=frozenset({BED_TYPE_AIRELOOM_ADAPT, BED_TYPE_IBEDFLEX})),
    # These names start discovery. Detection also requires the service.
    # The WTC-, RZT- and BCG names already do, for Auto Pilot 2.0.
    names("NGmatt", "NGM-LC", "NGM-WF", "ERA-TP", bed_types={BED_TYPE_IBEDFLEX}),
)
