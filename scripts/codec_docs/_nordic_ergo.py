"""Render Nordic-Ergo's product controls and Richmat routes."""

from datetime import UTC, datetime

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import nordic_ergo as profile
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    bare = profile.PROFILES[profile.AFEG200]

    def row(label: str, models: str, code: int, action: str = "") -> tuple[str, ...]:
        return (
            label,
            models,
            *(_hex(bare.frame(code, single=single, action=action)) for single in (True, False)),
        )

    both = "Both"
    commands = []
    seen = set()
    for model in profile.PROFILES.values():
        for action in model.controls:
            if action in seen:
                continue
            seen.add(action)
            models = [m.product for m in profile.PROFILES.values() if action in m.controls]
            label = both if len(models) == len(profile.PROFILES) else models[0]
            commands.append(row(action.label, label, action.code))
            if action.save is not None:
                commands.append(row("Save " + action.label, label, action.save))

    now = datetime(2026, 12, 2, 6, 7, 8, tzinfo=UTC)
    return _block(
        _table(
            ("Scan words", "Motion refresh"),
            ((", ".join(profile.SCAN_WORDS), f"{profile.TICK_MS} ms"),),
        ),
        _table(
            ("Route", "Service", "Write characteristic", "Nominal receive characteristic"),
            (
                (
                    key.upper(),
                    f"`{route.service_uuid}`",
                    f"`{route.write_uuid}`",
                    f"`{route.notify_uuid}`",
                )
                for key, route in ((key, codec.TRANSPORTS[key]) for key in profile.TRANSPORTS)
            ),
        ),
        _table(
            ("Control", "Models", "Nordic UART", "W1–W5"),
            (
                *commands,
                row("Stop", both, codec.STOP),
                row("Discovery initializer", both, 0, "deviceFunctionItemExitLimit"),
                *(
                    row(label, both, 1, action)
                    for label, action in zip(
                        ("Check clock capability", "Check light capability"),
                        profile.PROBES,
                        strict=True,
                    )
                ),
            ),
        ),
        _table(
            ("AFEG200 settings writes", "Frames on either route"),
            (
                (
                    "Clock sync, example at 06:07:08 UTC",
                    " then ".join(map(_hex, profile.clock_frames(now))),
                ),
                (
                    "Save alarm, example 300 minutes to Memory 1",
                    " then ".join(map(_hex, codec.countdown(300, bare.alarm["MemoryPosition1"]))),
                ),
                ("Cancel alarm", " then ".join(map(_hex, codec.countdown(0, 0)))),
            ),
        ),
    )
