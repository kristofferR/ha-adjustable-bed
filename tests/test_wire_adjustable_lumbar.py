"""Independent action vectors from adjustablelumbar 1.2.1 (43) and adjustbed 1.2.1."""

from __future__ import annotations

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.adjustable_lumbar import build

INFO = "0000180a-0000-1000-8000-00805f9b34fb"
MFR = "00002a29-0000-1000-8000-00805f9b34fb"
STAR = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
OKIN = (
    "62741523-52f9-8864-b1ab-3b3a8d65950b",
    "62741525-52f9-8864-b1ab-3b3a8d65950b",
    "62741625-52f9-8864-b1ab-3b3a8d65950b",
)
AUTO_STAR = "adjustable_lumbar:star_manufacturer"
MODERN_SHORT = "adjustable_lumbar:three_motor_5a"
MODERN_LONG = "adjustable_lumbar:three_motor_long"
TABLES = {
    "adjustable_bed": "36_33_04a",
    "adjustable_bed:adjustable_bed_okin": "36_33_04a",
    "adjustable_bed:adjustable_bed_star": "25_42_02",
    "adjustable_bed:adjustable_bed_star_5a": "35_22_01",
    "adjustable_lumbar": "25_42_02",
    "adjustable_lumbar:adjustable_lumbar_okin": "36_33_04a",
    "adjustable_lumbar:adjustable_lumbar_star": "25_42_02",
    AUTO_STAR: "35_22_01",
    MODERN_SHORT: "35_22_01",
    MODERN_LONG: "25_42_02",
}
# P1/P3 and P2. The P2 lumbar touch pair is exclusive to adjustablelumbar.
HELD = {
    "head_up": ("08020000000100000000", "5a0103103000a5"),
    "head_down": ("08020000000200000000", "5a0103103001a5"),
    "feet_up": ("08020000000400000000", "5a0103103002a5"),
    "feet_down": ("08020000000800000000", "5a0103103003a5"),
    "lumbar_up": ("08020000001000000000", "5a0103103006a5"),
    "lumbar_down": ("08020000002000000000", "5a0103103007a5"),
    "flat": ("08020800000000000000", "5a0103103010a5"),
    "anti_snore": ("08020000800000000000", "5a0103103016a5"),
    "lounge": ("08020000200000000000", "5a0103103012a5"),
    "incline": ("08020000400000000000", "5a0103103011a5"),
    "zero_g": ("08020000100000000000", "5a0103103013a5"),
    "save_anti_snore": ("08020800800000000000", "5a0103103093a5"),
    "save_lounge": ("08020800200000000000", "5a0103103091a5"),
    "save_incline": ("08020800400000000000", "5a0103103092a5"),
    "save_zero_g": ("08020800100000000000", "5a0103103090a5"),
    "light": ("08020002000000000000", "5a0103103071a5"),
    "wave_1": ("08020000000000080000", "5a0103103052a5"),
    "wave_2": ("08020000000000100000", "5a0103103053a5"),
    "wave_3": ("08020000000000200000", "5a0103103054a5"),
    "massage_up": ("080200000c0000000000", "5a0103104060a5"),
    "massage_down": ("08020180000000000000", "5a0103104061a5"),
}
VOICE_P2 = {
    "head_up": "5a0103104000a5",
    "head_down": "5a0103104001a5",
    "feet_up": "5a0103104002a5",
    "feet_down": "5a0103104003a5",
    "lumbar_up": "5a0103104006a5",
    "lumbar_down": "5a0103104007a5",
}
type Frames = list[tuple[int, str]]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid,table", TABLES.items())
def test_table_and_commands(sid: str, table: str, instant: int) -> None:
    snapshot = wire_store.load(family="adjustable_lumbar")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    assert not case["info"]["time_controls"]
    operations, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    app = sid.split(":")[0]
    short = table == "35_22_01"
    okin = table == "36_33_04a"
    service, tx, rx = OKIN if okin else STAR
    gatt = case["info"]["setup"]["gatt"]
    assert dict(gatt["services"]) == {service: [tx, rx], INFO: [MFR]}
    assert gatt["properties"][tx] == ["write" if okin else "write-without-response"]
    startup = [op for op in operations if op.command == "connect"]
    assert [(op.kind, op.characteristic) for op in startup[:2]] == [
        ("read", MFR),
        ("notify", rx),
    ]
    manufacturer = "53544152" if app == "adjustable_lumbar" and short else ""
    assert device[0] == [0, 1, "value", MFR, manufacturer]
    if app == "adjustable_lumbar":
        expected = (
            [(100, "5a0b00a5"), (107, "5a0103103089a5"), (400, "5ab000a5"), (414, "5ab000a5")]
            if short
            else [(100, "00" if okin else "000b"), (400, "0204")]
        )
        assert [(op.at_ms, op.payload.hex()) for op in startup[2:]] == expected
        assert all(op.kind is okin and op.characteristic == tx for op in startup[2:])
    else:
        assert len(startup) == 2
    diagnostics = [row for row in published if row[2] == "diagnostic"]
    assert [row[2:] for row in diagnostics[:2]] == [
        ["diagnostic", f"{app}_table", table],
        ["diagnostic", f"{app}_manufacturer", bytes.fromhex(manufacturer).hex(" ")],
    ]
    reports = [row for row in device if row[2] == "notify"]
    if app == "adjustable_lumbar" and short:
        assert reports[0][2:5] == ["notify", rx, "a50b00000258a3420000000000000010"]
        assert [(row[3], row[4]) for row in published[:6]] == [
            ("massage_active", True),
            ("massage_pattern", 3),
            ("massage_timer", 10),
            ("massage_all_intensity", 4),
            ("massage_head_intensity", 2),
            ("massage_foot_intensity", 4),
        ]
    else:
        assert not reports
        assert published == diagnostics
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    writes: dict[str, Frames] = defaultdict(list)
    for op in operations:
        if op.command in {"connect", "reconnect:fault:link_loss"}:
            continue
        assert op.kind is okin and op.characteristic == tx
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    _check_app_controls(sid, app, short, writes)
    _check_lease_endings(sid, short, commands, writes)
    if sid != AUTO_STAR:
        assert ("no_lease" in case["info"]) is (sid == MODERN_SHORT)
        return

    # The finite P2 probe ran before reconnect, even though the new P1 supports renewal.
    assert case["info"]["no_lease"] == "Controller declares no renewable hold"
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert writes["fault:link_loss"] == [(0, "5a0103103007a5"), (100, "5a0103103007a5")]
    assert next(row for row in device if row[2] == "disconnect") == [
        fault["at_ms"] + 155,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    final_manufacturer = device[-1]
    read, subscribe = operations[final_manufacturer[1] - 1 : final_manufacturer[1] + 1]
    assert read.command == subscribe.command == "reconnect:fault:link_loss"
    assert (read.kind, read.characteristic, subscribe.kind, subscribe.characteristic) == (
        "read",
        MFR,
        "notify",
        rx,
    )
    assert final_manufacturer[2:] == ["value", MFR, "5354415200"]
    assert commands[read.command]["handles"][0] == [258, tx]
    assert writes["after_reconnect:lumbar_up"] == [
        *((ms, "08020000001000000000") for ms in range(0, 1000, 100)),
        (907, "08020000000000000000"),
        (1007, "08020000000000000000"),
    ]
    assert [row[2:] for row in diagnostics[2:]] == [
        ["diagnostic", "adjustable_lumbar_table", "25_42_02"],
        ["diagnostic", "adjustable_lumbar_manufacturer", "53 54 41 52 00"],
    ]


def _check_app_controls(sid: str, app: str, short: bool, writes: dict[str, Frames]) -> None:
    interval = 100 if app == "adjustable_lumbar" else 300
    stop = "5a010310300fa5" if short else "08020000000000000000"
    voice_stop = "5a010310301fa5" if short else stop
    button = f"button:{app}_"
    # The star table's interrupt follows each STOP. The others have none.
    stopped = (
        [(0, stop), (7, voice_stop), (interval, stop), (interval + 7, voice_stop)]
        if short
        else [(0, stop), (interval, stop)]
    )
    assert writes["stop_all"] == stopped
    assert writes[button + "check_massage"] == [(0, "5ab000a5" if short else "0204")]
    on = "5a0103103052a5" if short else "08020000010000000000"
    off = "5a010310306fa5" if short else "08020200000000000000"
    if sid in {MODERN_LONG, MODERN_SHORT}:
        status = "5ab000a5" if short else "0204"
        assert writes[button + "massage_on"] == [
            (0, on),
            (100, on),
            (107, stop),
            (207, stop),
            (214, status),
        ]
        assert writes["massage_off"] == (
            [(0, off), (100, off), (107, stop), (207, stop), (214, status)]
            if short
            else [(0, voice_stop), (7, off), (107, off)]
        )
        assert writes["memory_recall_1"][0] == (
            0,
            "5a010310301aa5" if short else "08020001000000000000",
        )
        assert writes["memory_recall_2"][0] == (
            0,
            "5a010310301ba5" if short else "08020004000000000000",
        )
        for action, key in (("head_massage_up", "60"), ("foot_massage_up", "62")):
            assert writes[button + action] == [
                (0, f"5a01031030{key}a5" if short else "080200"),
                (7, stop),
                (107, stop),
                (114, status),
            ]
        if short:
            for index, key in ((1, "94"), (2, "95")):
                assert writes[f"button:program_memory_{index}"] == [
                    (0, f"5a01031030{key}a5"),
                    (7, stop),
                    (107, stop),
                ]
            for action, key in (
                ("head_massage_down", "61"),
                ("foot_massage_down", "63"),
                ("next_massage_mode", "58"),
            ):
                assert writes[button + action] == [
                    (0, f"5a01031030{key}a5"),
                    (7, stop),
                    (107, stop),
                    (114, status),
                ]
            assert writes[button + "next_massage_timer"] == [
                (0, "5ae00407020000a5"),
                (7, stop),
                (107, stop),
                (114, status),
            ]
            for index, minutes in enumerate((10, 20, 30), 1):
                assert writes[f"timer:{minutes}"] == [(0, f"5ae004070{index}0000a5")]
            for action, frame in (
                ("lights_on", "5a0103103073a5"),
                ("lights_off", "5a0103103074a5"),
                (button + "light_up", "5a0103103080a5"),
                (button + "light_down", "5a0103103081a5"),
                (button + "reset_memories", "5a0103104037a5"),
            ):
                assert writes[action] == [(0, voice_stop), (7, frame), (107, frame)]
    else:
        assert writes[button + "massage_on"] == [(0, voice_stop), (7, on), (107, on)]
        assert writes["massage_off"] == [(0, off), (7, stop), (interval + 7, stop)]
    if app == "adjustable_lumbar":
        voice_buttons = {
            key.removeprefix(button) for key in writes if key.startswith(button + "voice_")
        }
        if short:
            assert voice_buttons == {f"voice_{action}" for action in VOICE_P2}
            assert writes["stop_all"][-1][1] == voice_stop
        elif sid == MODERN_LONG:
            assert voice_buttons == {"voice_head_massage_down", "voice_foot_massage_down"}
            for action in voice_buttons:
                assert writes[button + action] == [(0, stop), (7, "080200"), (107, "080200")]
        else:
            assert not voice_buttons
    if app == "adjustable_lumbar" and short:
        for action, voice in VOICE_P2.items():
            assert writes[button + "voice_" + action] == [
                (0, voice_stop),
                (7, voice),
                (1014, stop),
                (1021, voice_stop),
                (1114, stop),
                (1121, voice_stop),
            ]
    for action, pair in HELD.items():
        if short and app == "adjustable_bed" and action.startswith("lumbar_"):
            assert writes["hold_" + action] == writes[action] == writes[button + "voice_" + action]
            continue
        if action in VOICE_P2:
            assert writes[action] == [
                *((ms, pair[short]) for ms in range(0, 1000, 100)),
                (907, stop),
                (907 + interval, stop),
            ]
        assert writes["hold_" + action] == [
            *((ms, pair[short]) for ms in range(0, 1000, 100)),
            (1000, stop),
            (1000 + interval, stop),
        ]

    if app == "adjustable_bed":
        # A spoken preset came before it, so without an interrupt Head up ends that.
        assert writes[button + "voice_stop"] == (
            stopped if short else [(0, HELD["head_up"][0]), (107, stop), (407, stop)]
        )
        for action, voice in VOICE_P2.items():
            start = [(7, voice)] if short else [(ms, HELD[action][0]) for ms in range(7, 1008, 100)]
            assert writes[button + "voice_" + action] == [
                (0, voice_stop),
                *start,
                (1014, voice_stop),
                (1021, stop),
                (1321, stop),
            ]
        for action in (
            "flat",
            "zero_g",
            "lounge",
            "anti_snore",
            "incline",
            "light",
            "wave_1",
            "wave_2",
            "wave_3",
        ):
            frame = HELD[action][short]
            assert writes[button + "voice_" + action] == [(0, voice_stop), (7, frame), (107, frame)]
        assert writes[button + "voice_massage_on"] == writes[button + "massage_on"]
        assert writes[button + "voice_massage_stop"] == [(0, voice_stop), (7, off), (107, off)]


def _check_lease_endings(
    sid: str, short: bool, commands: wire_store.Snapshot, writes: dict[str, Frames]
) -> None:
    stop = "5a010310300fa5" if short else "08020000000000000000"
    interval = 100 if sid.startswith("adjustable_lumbar") else 300
    for end, expiry in (("expire", 2000), ("stop", 1375)):
        name = "lease:" + end
        call = commands[name]["call"]
        if sid in {AUTO_STAR, MODERN_SHORT}:
            assert call["mode"] == "finite_probe" and "renew_after_ms" not in call
            expiry = 450 if end == "expire" else 250
            active = [(ms, "5a0103103006a5") for ms in range(0, expiry, 100)]
            release = expiry
        else:
            assert (call["duration_ms"], call["renew_after_ms"]) == (1200, 800)
            if short:
                assert call["mode"] == "latched"
                active = [(0, "5a010310301fa5"), (7, "5a0103104006a5"), (expiry, "5a010310301fa5")]
                release = expiry + 7
            else:
                assert call["mode"] == "stream"
                active = [(ms, "08020000001000000000") for ms in range(0, expiry + 1, 100)]
                release = 2007 if end == "expire" else expiry
        assert commands[name]["ended_ms"] == expiry
        released = [(release, stop), (release + interval, stop)]
        if end == "stop":
            # The pressed Stop after it. On the star table the interrupt follows each STOP.
            for ms in (release + interval + 7, release + 2 * interval + 7):
                released.append((ms, stop))
                if short:
                    released.append((ms + 7, "5a010310301fa5"))
        assert writes[name] == [*active, *released]


@pytest.mark.parametrize("app", ["adjustable_bed", "adjustable_lumbar"])
def test_missing_manufacturer_is_only_allowed_on_star(app: str) -> None:
    _, okin = wire_inputs.case("adjustable_bed")
    _, star = wire_inputs.case("adjustable_lumbar")
    okin["services"][INFO] = []
    star["services"][INFO] = []
    assert build(Route(app, None, "same-label", okin, {"ble_device_name": "Okin"})) is None
    route = Route(app, None, "same-label", star, {"ble_device_name": "Star"})
    recipe = build(route)
    assert recipe is not None
    notify = Mock()
    recipe.bed.respond("subscribe", STAR[2], b"", 0, notify)
    recipe.bed.respond("write", STAR[1], bytes.fromhex("0204"), 7, notify)
    with pytest.raises(ValueError, match="unexpected"):
        recipe.bed.respond("write", STAR[1], bytes.fromhex("5ab000a5"), 14, notify)
    del star["services"][INFO]
    assert build(route) is None


def test_short_table_requires_setup_and_distinguishes_the_lumbar_keys() -> None:
    sid = "adjustable_bed:adjustable_bed_star_5a"
    scenario, layout = wire_inputs.case(sid)
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, sid, layout, {}))
    assert recipe is not None
    bed, notify = recipe.bed, Mock()
    _, tx, rx = STAR

    def write(frame: str) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="manufacturer"):
        bed.respond("subscribe", rx, b"", 0, notify)
    bed.respond("read", MFR, b"", 0, notify)
    with pytest.raises(ValueError, match="operation"):
        write("5ab000a5")
    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="unexpected"):
        write("5a0103103006a5")
    with pytest.raises(ValueError, match="pre-STOP"):
        write("5a0103104006a5")
    write("5a010310301fa5")
    write("5a0103104006a5")
    with pytest.raises(ValueError, match="before STOP"):
        write("5a0103103001a5")
    write("5a010310301fa5")
    write("5ab000a5")
    notify.assert_not_called()


async def test_replay_detects_a_changed_star_selection() -> None:
    snapshot = wire_store.load(family="adjustable_lumbar")
    assert await wire_snapshot.replay(snapshot, [AUTO_STAR], require_full=True) == {}
    # Replay the first manufacturer's exact STAR instead of STAR plus NUL on the new link.
    snapshot["scenarios"][AUTO_STAR]["info"]["device"][-1][4] = "53544152"
    failures = await wire_snapshot.replay(snapshot, [AUTO_STAR], require_full=True)
    assert "command reconnect:fault:link_loss write" in failures[AUTO_STAR]
