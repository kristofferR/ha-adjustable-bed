"""SleepyQ tables from its codecs and app data."""

from datetime import UTC, datetime

from custom_components.adjustable_bed.codec import shus
from custom_components.adjustable_bed.codec import sleepyq as wire
from custom_components.adjustable_bed.profiles import sleepyq as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/sleepyq.md"
# A made-up number for the tables. The integration only sends the user's own.
_ACCOUNT = wire.account("13800000000")


def _hex(frame: bytes) -> str:
    return f"`{frame.hex(' ').upper()}`"


def _text(frame: bytes) -> str:
    records = wire.Stream().feed(frame)
    body = b"".join(bytes((len(value) + 2, kind)) + value for kind, value in records)
    return _hex(bytes((len(body) + 1,)) + body)


def profiles() -> str:
    return _block(
        _table(
            ("Bed type", "Lift controls", "Anti-snore and wake-up"),
            (
                (
                    label,
                    ", ".join(
                        {"back": "head", "right_back": "right head", "legs": "foot"}[axis]
                        for axis in app.ENCRYPTED_REPORT.get(lift, ())
                    )
                    or "None",
                    "None" if lift is app.Lift.NONE else "One setting" if lift is app.Lift.WHOLE else "Each side",
                )
                for lift, label in app.LIFTS.items()
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "Encrypted", "Plain"),
            (
                ("Service", f"`{wire.SERVICE_UUID}`", f"`{app.PLAIN_SERVICE}`"),
                ("Write", f"`{wire.WRITE_UUID}`", f"`{shus.WRITE_UUID}`"),
                ("Notify", f"`{wire.NOTIFY_UUID}`", f"`{shus.NOTIFY_UUID}`"),
                ("Used by names", "with `-`, or starting with `XL01` or `XL02`", "with `_`, starting with `DR`, or neither"),
            ),
        )
    )


def presets() -> str:
    return _block(
        _table(
            ("Preset", "Head", "Foot", "Encrypted text", "Plain frame"),
            (
                (
                    label,
                    f"{head}%",
                    f"{foot}%",
                    _text(wire.lift(head // 5, foot // 5, head // 5, foot // 5)),
                    _hex(shus.motor_vector(head // 5, foot // 5, head // 5, foot // 5)),
                )
                for head, foot, label in app.PRESETS.values()
            ),
        )
    )


def commands() -> str:
    now = datetime(2026, 12, 23, 1, 2, 3, tzinfo=UTC)
    zone = [55, 0, 0, 0, 0, 0, 0, 0]

    def automatic(code: int) -> bytes:
        return wire.automatic(
            0, code, age=30, height=175, weight=65, sex=1, levels=(50, 65, 55, 50)
        )

    none = "Not available"
    rows = [
        ("Lift target: left head 35%, right head 60%, foot 15%", wire.lift(7, 3, 12, 3), _hex(shus.motor_vector(7, 3, 12, 3))),
        ("Normal mode", wire.mode(0), _hex(shus.mode(0))),
        ("Anti-snore without privacy", wire.mode(1), _hex(shus.mode(1))),
        ("Privacy", wire.mode(2), _hex(shus.mode(2))),
        ("Privacy with anti-snore", wire.mode(3), _hex(shus.mode(3))),
        ("Child mode", wire.mode(4), _hex(shus.mode(4))),
        ("Air top-up, Monday 12:00", wire.top_up(12, 0, 1), _hex(shus.schedule(shus.ScheduleKind.INFLATION, 12, 0, 1))),
        ("Air top-up off", wire.top_up(12, 0, 0), _hex(shus.schedule(shus.ScheduleKind.INFLATION, 12, 0, 0))),
        ("Clock, with a sample phone number", wire.clock(int(now.timestamp()), _ACCOUNT), _hex(shus.clock(now, _ACCOUNT))),
        ("Left shoulder firmness 55", wire.zones(zone), none),
        ("Recall left firmness 40, 50, 60, 70", wire.zones([40, 50, 60, 70, 0, 0, 0, 0], recall=True), none),
        *((f"Left {mode.replace('_', ' ')} firmness", automatic(code), none) for mode, code in app.AUTOMATIC.items()),
        ("Left automatic firmness off", wire.automatic_off(0), none),
        ("Right automatic firmness off", wire.automatic_off(1), none),
        ("Reset left automatic firmness", wire.automatic_reset(0), none),
        ("Automatic hours, left 09:00 to 21:00", wire.automatic_hours(0, (9, 0), (21, 0)), none),
        ("Extra automatic pressure on", wire.experience(True), none),
        ("Extra automatic pressure off", wire.experience(False), none),
        ("Anti-snore: medium, threshold 8, 5 minutes, both sides", wire.snore((5, 8, 300), (5, 8, 300)), none),
        ("One left alarm, weekdays 07:30, low lift", wire.wake([(7, 30, 31, 3)], []), none),
        ("No alarms", wire.wake([], []), none),
        ("Read automatic firmness", wire.AUTOMATIC_QUERY, none),
        ("Read firmware versions", wire.VERSION_QUERY, none),
    ]
    return _block(
        _table(
            ("Action", "Encrypted text", "Plain frame"),
            ((name, _text(frame), plain) for name, frame, plain in rows),
        )
    )


def firmness() -> str:
    heights = ("100 to 149 cm", "150 to 159 cm", "160 to 169 cm", "170 cm and up")
    weights = {39: "Under 40 kg", 59: "40 to 59 kg", 69: "60 to 69 kg", 79: "70 to 79 kg", 80: "80 kg and up"}
    return _block(
        _table(
            ("Sex", "Weight", *heights),
            (
                (
                    sex.capitalize(),
                    label,
                    *(
                        "/".join(map(str, app.firmness(sex, weight, height)))
                        for height in (100, 150, 160, 170)
                    ),
                )
                for sex in app.SEXES
                for weight, label in weights.items()
            ),
        )
    )


def timing() -> str:
    rows = (
        ("Connection attempt", app.CONNECT_TIMEOUT),
        ("First part of a command until the second", app.TAIL_DELAY),
        ("Start of a command until its answer is due", app.ANSWER_SECONDS),
        ("First part of the automatic firmness query until the second", app.QUERY_TAIL_DELAY),
        ("Wait for a report a control needs", app.REPORT_WAIT),
        ("Time a lift target counts before the bed reports it", app.TARGET_SECONDS),
    )
    return _block(
        _table(("Step", "Seconds"), ((name, f"{value:g}") for name, value in rows)),
        "",
        f"An unanswered command is sent {app.ATTEMPTS} times in all.",
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "sleepyq-profiles", profiles),
    (GUIDE, "sleepyq-transport", transport),
    (GUIDE, "sleepyq-presets", presets),
    (GUIDE, "sleepyq-commands", commands),
    (GUIDE, "sleepyq-firmness", firmness),
    (GUIDE, "sleepyq-timing", timing),
)
