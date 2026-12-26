"""Generated command tables for Keeson apps with qualified links."""

from datetime import datetime, time

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_SERVICE_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.profiles import (
    gardaflex,
    hugel,
    keeson_qualified,
    luffabenzpro3,
    okin_coway,
    sherwood,
    smartrest,
    soflier,
    tempur_china,
)
from scripts.codec_docs._common import _block, _hex, _table


def _render(
    moves: dict[str, int], actions: list[tuple[str, int]], local_time: datetime,
) -> str:
    directions = [(key.replace("_", " ").capitalize(), word) for key, word in moves.items()]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`"),
             ("Receiver", f"`{KEESON_BASE_NOTIFY_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word)))
             for label, word in [*directions, ("Release", codec.RELEASE), *actions]],
        ),
        _table(
            ("Clock and timing", "Value"),
            [
                (f"Clock at {local_time.isoformat(sep=' ')} local time", _hex(codec.clock(local_time))),
                ("Direction refresh", f"{keeson_qualified.REFRESH_MS} ms"),
                ("Home Assistant tap", f"{keeson_qualified.TAP_MS} ms"),
                ("Wait after startup clock write", f"{keeson_qualified.CLOCK_SETTLE_S:g} s"),
            ],
        ),
    )


def render_soflier() -> str:
    return _render(
        soflier.MOVES,
        [(label, word) for word, label in soflier.PRESETS.values()],
        datetime(2026, 12, 2, 6, 7, 8),
    )


def render_gardaflex() -> str:
    return _render(
        gardaflex.MOVES,
        [(label, word) for word, label in gardaflex.PRESETS.values()]
        + [("All massage on", gardaflex.ALL_MASSAGE_ON)],
        datetime(2026, 12, 2, 13, 14, 15),
    )


def render_tempur_china() -> str:
    app = tempur_china
    controls = [
        *((key.replace("_", " ").capitalize(), word) for key, word in app.MOVES.items()),
        *((label, word) for word, label in app.PRESETS.values()),
        ("Memory 1", app.MEMORY),
        *((label, word) for word, label in app.MASSAGE_BUTTONS.values()),
        ("Under-bed light", app.LIGHT),
    ]
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            [("Write", f"`{KEESON_BASE_SERVICE_UUID}`", f"`{KEESON_BASE_WRITE_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word))) for label, word in controls]
            + [("Directional release", "", _hex(app.release_frame()))],
        ),
        _table(
            ("Clock and timing", "Value"),
            [
                ("Clock at 2026-12-02 07:10:25 local time", _hex(codec.clock(datetime(2026, 12, 2, 7, 10, 25)))),
                ("Startup clock delay", f"{app.CLOCK_STARTUP_DELAY_S * 1000:g} ms"),
                ("Flat repeat delay after anti-snore", f"{app.FLAT_REPEAT_DELAY_S} s"),
                ("Direction refresh interval", f"{keeson_qualified.REFRESH_MS} ms"),
                ("Home Assistant tap", f"{keeson_qualified.TAP_MS} ms"),
                ("Hold ceiling", f"{app.EXECUTION.hold_ceiling_ms} ms"),
            ],
        ),
    )


def render_okin_coway() -> str:
    app = okin_coway
    now = datetime(2026, 12, 15, 23, 58, 59)
    actions = [
        *((key.replace("head_", "head_tilt_").replace("_", " ").capitalize(), word)
          for key, word in app.MOVES.items()),
        ("Movement STOP", codec.RELEASE),
        *((label, word) for word, label in app.PRESETS.values()),
        *((f"Memory {slot}", word) for slot, word in app.PROFILE.memory.items()),
    ]
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            [
                ("Write", f"`{codec.JALON_WRITE_SERVICE}`", f"`{codec.JALON_WRITE}`"),
                ("Optional alarm feedback", f"`{codec.JALON_NOTIFY_SERVICE}`", f"`{codec.JALON_NOTIFY}`"),
            ],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(app.remote(word))) for label, word in actions],
        ),
        _table(
            ("Timing and alarm controls", "Value"),
            [
                ("Hold refresh", f"{app.REFRESH_MS} ms"),
                ("Confirmed save", f"{app.SAVE_MS} ms"),
                ("Movement STOP attempts", str(len(app.PROFILE.release.steps))),
                ("Delay after setting clock", f"{app.ALARM_DELAY_MS} ms"),
                ("Alarm write attempts", str(app.ALARM_WRITES)),
                ("Set clock to 2026-12-15 23:58:59", _hex(codec.clock(now))),
                ("Request alarm", _hex(app.QUERY)),
                ("End alarm report", _hex(app.END_REPORT)),
                ("Disable alarm", _hex(app.DISABLE)),
            ],
        ),
        _table(
            ("Wake action", "Mode", "06:30 Monday, Wednesday and Friday"),
            [
                (f"`{wake}`", str(code), _hex(app.alarm_frame(6, 30, ("mon", "wed", "fri"), wake, now)))
                for wake, code in app.WAKE.items()
            ],
        ),
    )


def render_luffabenzpro3() -> str:
    app = luffabenzpro3
    memories = dict(enumerate("ABCD", start=1))
    actions = [
        *((key.replace("_", " ").capitalize(), word) for key, word in app.MOVES.items()),
        ("Manual movement stop", codec.RELEASE),
        ("Position stop", app.POSITION_STOP),
        ("Flat", app.FLAT),
        *((f"Memory {memories[slot]}", word) for slot, word in app.MEMORY.items()),
        ("Save flat", app.SAVE_FLAT),
        *((f"Save memory {memories[slot]}", word) for slot, word in app.SAVE_MEMORY.items()),
        *((f"Massage intensity {level}", word) for level, word in app.MASSAGE_LEVEL.items()),
        *((key.replace("_", " ").capitalize(), word) for key, word in app.MASSAGE_TYPE.items()),
        *((f"Light {'on' if on else 'off'}", word) for on, word in app.LIGHT.items()),
        *((f"Regular sleep {'on' if on else 'off'}", word) for on, word in app.REGULAR_SLEEP.items()),
        *((f"Sleep duration, {minutes} minutes", word) for minutes, word in app.SLEEP_DURATION.items()),
        ("Yoga", app.YOGA),
    ]
    now = datetime(2026, 12, 1, 13, 42, 59)
    alarm = AlarmRequest(enabled=True, hour=6, minute=30, weekdays=tuple(range(7)), reference_time=now)
    off = AlarmRequest(enabled=False, reference_time=now)
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            [("Write", f"`{codec.JALON_WRITE_SERVICE}`", f"`{codec.JALON_WRITE}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word, order="big"))) for label, word in actions],
        ),
        _table(
            ("Timing and alarm examples", "Value"),
            [
                ("Direction refresh", f"{keeson_qualified.REFRESH_MS} ms"),
                ("Home Assistant tap", f"{keeson_qualified.TAP_MS} ms"),
                ("Manual movement STOP attempts", str(app.RELEASE_ATTEMPTS)),
                ("Position save attempts", str(app.SAVE_ATTEMPTS)),
                ("Alarm write attempts", str(app.ALARM_ATTEMPTS)),
                ("Daily alarm at 06:30, Tuesday clock at 13:42:59", _hex(app.alarm_frame(alarm, app.alarm_mask(alarm), now))),
                ("Clear alarm, same clock", _hex(app.alarm_frame(off, app.alarm_mask(off), now))),
            ],
        ),
    )


def render_smartrest() -> str:
    actions = [
        *((key.replace("_", " ").capitalize(), word) for key, word in smartrest.MOVES.items()),
        ("Release / STOP", codec.RELEASE),
        *((label, word) for word, label in smartrest.PRESETS.values()),
        *((f"Memory {slot}", word) for slot, word in smartrest.MEMORY.items()),
        *((f"Save Memory {slot}", word) for slot, word in smartrest.SAVE_MEMORY.items()),
        ("Save Zero gravity", smartrest.SAVE_ZERO_G),
    ]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Word", "Frame"),
            [(label, f"`0x{word:08X}`", _hex(codec.frame(word, order="big")))
             for label, word in actions],
        ),
        _table(
            ("Smart sleep", "Frame"),
            [
                ("Return at 13:14, sent at 12:34:56", _hex(codec.ea_clock(
                    datetime(2026, 12, 6, 12, 34, 56), time(13, 14), smartrest.SMART_SLEEP_OPTIONS,
                ))),
                (f"Then, {smartrest.SMART_SLEEP_RECALL_S * 1000:.0f} ms later", _hex(
                    codec.frame(smartrest.PRESETS["zero_g"][0], order="big"),
                )),
            ],
        ),
        _table(
            ("Timing", "Value"),
            [
                ("Home Assistant movement start deadline", f"{keeson_qualified.TAP_MS} ms"),
                ("Home Assistant maximum hold", f"{smartrest.EXECUTION.hold_ceiling_ms} ms"),
            ],
        ),
    )


def render_hugel() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            [
                ("Write with response", f"`{codec.JALON_WRITE_SERVICE}`", f"`{codec.JALON_WRITE}`"),
                ("Notify or indicate", f"`{codec.JALON_NOTIFY_SERVICE}`", f"`{codec.JALON_NOTIFY}`"),
            ],
        ),
        _table(
            ("Control", "Frame"),
            [
                ("Connection confirmation", _hex(hugel.CONFIRMATION)),
                *((action.name.replace("_", " ").capitalize(), _hex(hugel.encode(action)))
                  for action in hugel.Action),
            ],
        ),
        _table(
            ("Timing", "Value"),
            [
                ("Connection confirmation", f"{hugel.CONFIRMATION_COUNT} at {hugel.CONFIRMATION_INTERVAL_S:g} s intervals"),
                ("First held frame and refresh interval", f"{hugel.REFRESH_MS} ms"),
                ("Release after hold ends", f"{hugel.RELEASE_MS} ms"),
                ("Home Assistant button press", f"{hugel.PRESS_MS} ms"),
                ("Maximum movement hold", f"{hugel.MAX_HOLD_MS:,} ms"),
                ("Memory save hold", f"{hugel.MEMORY_SAVE_MS:,} ms"),
            ],
        ),
    )


def render_sherwood() -> str:
    actions = [
        *((key.replace("_", " ").capitalize(), "Held", word)
          for key, word in sherwood.MOVES.items()),
        ("Reset (confirmed press)", "Held", sherwood.RESET),
        ("Release", "After a hold", codec.RELEASE),
        *((label, "One shot", word) for word, label in sherwood.PRESETS.values()),
        *((label, "One shot", word) for word, label in sherwood.MASSAGE.values()),
        (sherwood.LIGHT_LABEL, "One shot", sherwood.LIGHT),
    ]
    return _block(
        _table(
            ("Role", "Characteristic"),
            [("Writer", f"`{KEESON_BASE_WRITE_CHAR_UUID}`"),
             ("Timer notification", f"`{KEESON_BASE_NOTIFY_CHAR_UUID}`")],
        ),
        _table(
            ("Control", "Gesture", "Word", "Frame"),
            [(label, gesture, f"`0x{word:08X}`", _hex(codec.frame(word)))
             for label, gesture, word in actions],
        ),
        _table(
            ("Timing", "Value"),
            [("Hold refresh", f"{keeson_qualified.REFRESH_MS} ms"),
             ("Home Assistant tap", f"{keeson_qualified.TAP_MS} ms")],
        ),
        _table(
            ("Timer report (zero-based offsets)", "Value"),
            [("Length", f"{sherwood.TIMER_LENGTH} bytes"),
             ("Required clear flag", f"Byte {sherwood.TIMER_FLAGS_OFFSET}, `0x{sherwood.TIMER_BLOCKED_FLAG:02X}`"),
             ("Timer byte", str(sherwood.TIMER_VALUE_OFFSET))],
        ),
        _table(
            ("Timer byte", "Reported minutes"),
            [(f"`0x{value:02X}`", str(minutes)) for value, minutes in sherwood.TIMER_MINUTES.items()],
        ),
    )


BLOCKS = [
    ("docs/beds/keeson.md", "keeson-soflier", render_soflier),
    ("docs/beds/keeson.md", "keeson-gardaflex", render_gardaflex),
    ("docs/beds/keeson.md", "keeson-tempur-china", render_tempur_china),
    ("docs/beds/keeson.md", "keeson-hugel", render_hugel),
    ("docs/beds/keeson.md", "keeson-okin-coway", render_okin_coway),
    ("docs/beds/keeson.md", "keeson-luffabenzpro3", render_luffabenzpro3),
    ("docs/beds/keeson.md", "keeson-smartrest", render_smartrest),
    ("docs/beds/keeson.md", "keeson-sherwood", render_sherwood),
]
