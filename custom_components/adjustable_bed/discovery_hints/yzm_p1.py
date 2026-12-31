"""YZM services suggest an app only when its receiver name agrees."""

from ..const import BED_TYPE_LDFY, YZM_BED_TYPES
from ..profiles.yzm_p1 import ECBED, OKIN, P1
from ._hints import ServiceHint

HINTS = (
    ServiceHint(uuid=P1.services[0], bed_types=frozenset(YZM_BED_TYPES)),
    *(ServiceHint(uuid=service, bed_types=frozenset({BED_TYPE_LDFY}))
      for service in (*ECBED.services, *OKIN.services)),
)
