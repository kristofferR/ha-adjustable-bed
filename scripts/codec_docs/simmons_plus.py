"""Generated blocks of the SIMMONS+ and SIMMONS HK profiles in the Keeson guide."""

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.profiles import simmons_plus as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/keeson.md"


def _key(word: int) -> str:
    return _hex(codec.p2(word, "p2_padded"))


def commands() -> str:
    pair = {motor: " / ".join(map(_key, words)) for motor, words in app.MOTORS.items()}
    weekdays = app.alarm_record(7, 30, range(5), "head_up")
    once = app.alarm_record(22, 5, (), "zero_g")
    return _block(
        _table(
            ("Control", "Remote", "Frame"),
            (
                ("Back up / down", "Both", pair["back"]),
                ("Legs up / down", "Both", pair["legs"]),
                ("Flat", "Both", _key(app.FLAT)),
                ("Zero G", "Both", _key(app.ZERO_G)),
                ("Anti-snore", "Full", _key(app.ANTI_SNORE)),
                ("Anti-snore", "Basic", _hex(codec.SIMMONS_PLUS_SNORE)),
                ("Memory 1", "Full", _key(app.MEMORY)),
                ("TV", "Full", _key(app.TV)),
                ("Reading", "Full", _key(app.READING)),
                *((label, "Full", _key(word)) for label, word in app.PROGRAMS.values()),
                *((label, "Full", _key(word)) for label, word in app.MASSAGE.values()),
                ("Under-bed light on/off", "Full", _key(app.LIGHT)),
                ("Release / STOP", "Both", _key(codec.RELEASE)),
                ("Status query", "Full", _hex(codec.STATUS_QUERY)),
            ),
        ),
        _table(
            ("Alarm table", "Frame"),
            (
                ("Slot 1 weekdays 07:30 head up, slot 3 once 22:05 Zero G",
                 _hex(app.alarms((weekdays, None, once)))),
                ("No alarms", _hex(app.alarms(()))),
            ),
        ),
        _timing(app.REMOTES[app.FULL], "Status query"),
    )


def _timing(remote: app.Remote, poll: str) -> list[str]:
    releases = remote.motor_releases
    gap = (("Between two writes", f"At least {remote.write_gap_ms} ms"),) if remote.write_gap_ms else ()
    return _table(
        ("Timing", "Value"),
        (
            ("Refresh of a held motor", f"{remote.refresh_ms} ms"),
            ("Release after a motor", f"{releases} write{'s' if releases > 1 else ''}"),
            ("Release after any other key", f"1 write, {app.TAP_S * 1000:g} ms after the key"),
            (poll, f"Every {app.STATUS_POLL_S * 1000:g} ms while connected"),
            *gap,
        ),
    )


def hk_timing() -> str:
    return _block(_timing(app.SIMMONS_HK, f"`{codec.STATUS_QUERY.hex(' ').upper()}`"))


def status() -> str:
    def names(values: dict[int, str]) -> str:
        return ", ".join(f"{code} {name.replace('_', ' ')}" for code, name in values.items())

    lengths = ", ".join(f"{name} {total} s" for name, (total, _) in app.PROGRAM_PHASES.items())
    return _block(
        _table(
            ("Offset", "Field", "Home Assistant"),
            (
                ("0-1", "`A5 0B`", ""),
                ("3-4", "Massage time left in seconds, big-endian", "Massage timer, in minutes"),
                ("5", f"Massage mode: {names(app.MASSAGE_MODES)}, anything else off", "Massage mode"),
                ("7", "Leg massage: 0 off, 1-2 level 1, 3-4 level 2, 5 and up level 3", "Leg massage level"),
                ("11", f"Running program: {names(app.PROGRAM_CODES)}, anything else none", "Program"),
                ("12", "Under-bed light: 1 on", "Under-bed light"),
                ("16-17", f"Program time so far in seconds, big-endian ({lengths} in all)",
                 "Program time left, in minutes, and the program's phase"),
            ),
        )
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "keeson-simmons-plus", commands),
    (GUIDE, "keeson-simmons-plus-status", status),
    (GUIDE, "keeson-simmons-hk", hk_timing),
)
