"""Generated Okin UUID remote-code table (DO NOT EDIT BY HAND).

Source of truth: the DewertOkin FurniMove handset backend
(``GET /mobile-data/button/{remote_id}``), supplemented by the bundled
``handsetlist.csv`` capability flags for remote codes the backend no longer
serves. Regenerate with ``tools/okin_remotes/gen_module.py`` (see the README
there for the full pipeline).
Input SHA-256: tools/okin_remotes/master.json 70e23817bb7791c7027aa12e102003190ecfb44d2796d6d1b6f6fca9e3b41154

Codes in the pinned FurniMove production catalog (``beds/furnimove/profiles.py``)
are labelled here but have no data row: ``controller.py`` derives their
keycodes from that catalog, the single source for those handsets.

Each entry is keyword arguments for ``OkinUuidRemoteConfig`` (see
``controller.py``). Keycodes are the 32-bit Okin command values; the standard
controller wraps them as ``[0x04, 0x02, <4-byte big-endian>]``. ``memory_save``
may be a ``(keycode, count, delay_ms)`` hold tuple when the backend specifies
hold timing for that handset. UBL/light commands are always single keycodes:
FurniMove repeats them only for as long as the user keeps touching the button
and does not consult the backend UBL duration/frequency metadata.

Entries with ``"dot": True`` are "DOT PROTOCOL" handsets (RF1058/RF34/RF6707).
Their boxes expose Nordic UART instead of the Okin 62741523 service and take
CB24-style 7-byte frames ``[0x05, 0x02, <4-byte big-endian>, 0x00]`` — they are
driven by ``OkinDotController`` and listed in ``const.OKIN_DOT_VARIANTS``, not
in the Okimat dropdown. Their motor keycodes are renumbered per handset
(whichever channels exist start at 0x1/0x2) but keep their section meaning —
the table maps them to the standard section fields (RF1058 = head+feet,
RF6707 = head+back).

``source`` comment legend:
  backend         -> authoritative keycodes from the live handset backend
  csv-inherit:<n> -> pruned code; keycodes inherited from live sibling <n>
                     with the identical capability signature
  csv-reconstruct -> pruned code with no live sibling; keycodes rebuilt from
                     the universal/modal Okin keycode maps (Flat may be
                     approximate)
"""

from __future__ import annotations

# Default remote when variant is auto/unknown (most common basic RF-TOPLINE).
DEFAULT_OKIN_UUID_REMOTE = "82417"

# Default DOT remote (plain RF34 layout; flat/light keycodes are identical
# across all DOT codes, only motor sections and memory/massage extras differ).
DEFAULT_OKIN_DOT_REMOTE = "97450"

# code -> OkinUuidRemoteConfig kwargs (FurniMove catalog codes excluded)
OKIN_UUID_REMOTE_DATA: dict[str, dict] = {
    "62211": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "62612": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x3000, "memory_4": 0x4000, "toggle_lights": 0x20000},  # csv-inherit:85057
    "63293": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "63338": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "63365": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "65418": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "65433": {"name": "RF", "flat": 0x10000000, "back_up": 0x4, "back_down": 0x8, "legs_up": 0x10, "legs_down": 0x20, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x3000, "memory_4": 0x4000, "toggle_lights": 0x20000},  # csv-inherit:89441
    "65567": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000, "massage": {"all": 0x200000, "foot_down": 0x1000000, "foot_toggle": 0x100000, "foot_up": 0x400000, "head_down": 0x800000, "head_toggle": 0x80000, "head_up": 0x800, "mode1": 0x20000000, "mode2": 0x40000000, "mode3": 0x80000000, "stop": 0x400}},  # csv-reconstruct
    "68036": {"name": "RF-SYSTEM/SW/6/1476/2400MHZ", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "71852": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "71853": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "73591": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "73593": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "74130": {"name": "REMOTE", "flat": 0x100000aa, "head_up": 0x10, "head_down": 0x20},  # csv-inherit:81620
    "74131": {"name": "SET", "flat": 0x100000aa, "head_up": 0x10, "head_down": 0x20},  # csv-inherit:81620
    "75225": {"name": "RF-SYSTEM/SW/ST/6/1476/2400MHZ", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "75267": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "75268": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "76208": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000, "massage": {"all": 0x200000, "foot_down": 0x1000000, "foot_toggle": 0x100000, "foot_up": 0x400000, "head_down": 0x800000, "head_toggle": 0x80000, "head_up": 0x800, "mode1": 0x20000000, "mode2": 0x40000000, "mode3": 0x80000000, "stop": 0x400}},  # csv-reconstruct
    "76688": {"name": "RFS-ELLIPSE/SW-SW-06-1844/-/-/-/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "76691": {"name": "RFS-ELLIPSE/SW-SW-09-1845/-/-/M/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "toggle_lights": 0x20000},  # csv-inherit:80601
    "77008": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "77010": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "77011": {"name": "RF", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "77560": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "77561": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "77839": {"name": "RF-TOUCH/BRW/BK/16/1867/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "77991": {"name": "RF-TOUCH/BRW/BK/16/1867/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "77994": {"name": "RF-TOUCH/BRW/BK/20/1868/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-inherit:90678
    "77995": {"name": "RF-TOUCH/BRW/BK/18/1869/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "77996": {"name": "RF-TOUCH/BK/BRW/18/1870/03", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78031": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78033": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78080": {"name": "RF-TOUCH/BRW/BK/16/1889/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78081": {"name": "RF-TOUCH/BRW/BK/16/1889/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78102": {"name": "RF-TOUCH/BRW/BK/18/1892/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78103": {"name": "RF-TOUCH/BRW/BK/20/1890/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-inherit:90678
    "78105": {"name": "RF-TOUCH/BRW/BK/16/1893/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78109": {"name": "RF-TOUCH/BRW/BK/18/1891/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78110": {"name": "RF-TOUCH/BRW/BK/18/1894/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "78111": {"name": "RF-TOUCH/BRW/BK/20/1895/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-inherit:90678
    "78237": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78238": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78281": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78283": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78375": {"name": "RFS-ELLIPSE/WS-SW-06-1844/-/-/-/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78378": {"name": "RFS-ELLIPSE/WA-SW-06-1844/-/-/-/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78379": {"name": "RFS-ELLIPSE/WS-SW-09-1845/-/-/M/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "toggle_lights": 0x20000},  # csv-inherit:80601
    "78381": {"name": "RFS-ELLIPSE/WA-SW-09-1845/-/-/M/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "toggle_lights": 0x20000},  # csv-inherit:80601
    "78386": {"name": "RFS-ELLIPSE/WA-SW-06-1902/-/-/-/02", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "78737": {"name": "RF-TOUCH/BRW/BK/21/1899/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000},  # csv-reconstruct
    "78773": {"name": "RF-TOUCH/BRW/BK/19/1896", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "toggle_lights": 0x20000},  # csv-inherit:82295
    "78785": {"name": "RF-TOUCH/BRW/BK/19/1897", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "toggle_lights": 0x20000},  # csv-inherit:82295
    "78791": {"name": "RF-TOUCH/BRW/BK/19/1898/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "toggle_lights": 0x20000},  # csv-inherit:82295
    "78847": {"name": "RF-TOUCH/BRW/BK/14/1923", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "toggle_lights": 0x20000},  # csv-inherit:82292
    "78854": {"name": "RF-TOUCH/BRW/BK/14/1924/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "toggle_lights": 0x20000},  # csv-inherit:82292
    "78860": {"name": "RF-TOUCH/BRW/BK/14/1925/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "toggle_lights": 0x20000},  # csv-inherit:82292
    "80027": {"name": "RF-TOUCH/BK/BK/14/1923", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "toggle_lights": 0x20000},  # csv-inherit:82292
    "80035": {"name": "RF-TOUCH/BK/BK/19/1896", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "toggle_lights": 0x20000},  # csv-inherit:82295
    "80036": {"name": "RF-TOUCH/BK/BK/17/1965", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "toggle_lights": 0x20000},  # csv-reconstruct
    "80354": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "80355": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "80358": {"name": "REMOTE", "flat": 0x100000aa, "head_up": 0x10, "head_down": 0x20},  # csv-inherit:81620
    "80360": {"name": "SET", "flat": 0x100000aa, "head_up": 0x10, "head_down": 0x20},  # csv-inherit:81620
    "80593": {"name": "RF-TOUCH/BRW/BK/8/1952/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "80595": {"name": "RF-TOUCH/BRW/BK/8/1954/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "80597": {"name": "RF-TOUCH/BRW/BK/8/1953/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "80714": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "80716": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "80903": {"name": "RF-TOUCH/BK/BK/14/2009", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "toggle_lights": 0x20000},  # csv-inherit:82292
    "81183": {"name": "RF-TOUCH/BRW/BK/8/1952/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "81185": {"name": "RF-TOUCH/BRW/BK/16/1867/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81186": {"name": "RF-TOUCH/BRW/BK/8/1954/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "81187": {"name": "RF-TOUCH/BRW/BK/18/1870/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81191": {"name": "RF-TOUCH/BRW/BK/20/1868/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-inherit:90678
    "81192": {"name": "RF-TOUCH/BRW/BK/18/1894/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81193": {"name": "RF-TOUCH/BRW/BK/18/1869/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81194": {"name": "RF-TOUCH/BRW/BK/8/1953/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "toggle_lights": 0x20000},  # csv-inherit:80599
    "81196": {"name": "RF-TOUCH/BRW/BK/16/1889/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81197": {"name": "RF-TOUCH/BRW/BK/20/1890/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-inherit:90678
    "81202": {"name": "RF-TOUCH/BRW/BK/18/1892/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81204": {"name": "RF-TOUCH/BRW/BK/18/1891/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": 0x10000, "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-reconstruct
    "81205": {"name": "RF-TOUCH/BRW/BK/20/1895/L", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x4000, "memory_4": 0x8000, "toggle_lights": 0x20000},  # csv-inherit:90678
    "81611": {"name": "REMOTE", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "81613": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "83603": {"name": "SET", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8},  # csv-inherit:80599
    "84173": {"name": "RF-TOUCH/BRW/BK/23/2126", "flat": 0x100000aa, "back_up": 0x1, "back_down": 0x2, "legs_up": 0x4, "legs_down": 0x8, "head_up": 0x10, "head_down": 0x20, "feet_up": 0x40, "feet_down": 0x80, "sync": 0x100, "child_lock": 0x8000000, "memory_save": (0x10000, 10, 200), "memory_1": 0x1000, "memory_2": 0x2000, "memory_3": 0x3000, "toggle_lights": 0x20000, "massage": {"all": 0x200000, "foot_down": 0x1000000, "foot_toggle": 0x100000, "foot_up": 0x400000, "head_down": 0x800000, "head_toggle": 0x80000, "head_up": 0x800, "mode1": 0x20000000, "mode2": 0x40000000, "mode3": 0x80000000, "stop": 0x400, "wave": 0x4000000}},  # csv-inherit:83219
}
