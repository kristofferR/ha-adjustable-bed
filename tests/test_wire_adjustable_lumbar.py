"""Independent action vectors from adjustablelumbar 1.2.2 (002) and adjustbed 1.2.1."""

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
TABLES = {
    "adjustable_bed": "36_33_04a",
    "adjustable_bed:adjustable_bed_okin": "36_33_04a",
    "adjustable_bed:adjustable_bed_star": "25_42_02",
    "adjustable_bed:adjustable_bed_star_5a": "35_22_01",
    "adjustable_lumbar": "25_42_02",
    "adjustable_lumbar:adjustable_lumbar_okin": "36_33_04a",
    "adjustable_lumbar:adjustable_lumbar_star": "25_42_02",
    AUTO_STAR: "35_22_01",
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
    assert [(op.kind, op.characteristic) for op in operations if op.command == "connect"] == [
        ("read", MFR),
        ("notify", rx),
    ]
    manufacturer = "53544152" if sid == AUTO_STAR else ""
    assert device[0] == [0, 1, "value", MFR, manufacturer]
    assert published[:2] == [
        [1214, 1, "diagnostic", f"{app}_table", table],
        [1214, 1, "diagnostic", f"{app}_manufacturer", bytes.fromhex(manufacturer).hex(" ")],
    ]
    # Both reports rule out a reachable massage parser.
    assert all(row[2] != "notify" for row in device)
    assert all(row[2] == "diagnostic" for row in published)
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    writes: dict[str, Frames] = defaultdict(list)
    for op in operations:
        if op.command in {"connect", "reconnect:fault:link_loss"}:
            continue
        assert op.kind is okin and op.characteristic == tx
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))

    _check_app_controls(app, short, writes)
    _check_lease_endings(sid, short, commands, writes)
    if sid != AUTO_STAR:
        assert len(device) == 1 and len(published) == 2
        assert "no_lease" not in case["info"]
        return

    # The finite P2 probe ran before reconnect, even though the new P1 supports renewal.
    assert case["info"]["no_lease"] == "Controller declares no renewable hold"
    assert len(device) == 3
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert writes["fault:link_loss"] == [(0, "5a0103103007a5"), (100, "5a0103103007a5")]
    assert device[1] == [
        fault["at_ms"] + 155,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    read, subscribe = operations[device[2][1] - 1 : device[2][1] + 1]
    assert read.command == subscribe.command == "reconnect:fault:link_loss"
    assert (read.kind, read.characteristic, subscribe.kind, subscribe.characteristic) == (
        "read",
        MFR,
        "notify",
        rx,
    )
    assert device[2][2:] == ["value", MFR, "5354415200"]
    assert commands[read.command]["handles"][0] == [258, tx]
    assert writes["after_reconnect:lumbar_up"] == [
        *((ms, "08020000001000000000") for ms in range(0, 1000, 100)),
        (907, "08020000000000000000"),
        (1207, "08020000000000000000"),
    ]
    assert [row[1:] for row in published[2:]] == [
        [3, "diagnostic", "adjustable_lumbar_table", "25_42_02"],
        [3, "diagnostic", "adjustable_lumbar_manufacturer", "53 54 41 52 00"],
    ]


def _check_app_controls(app: str, short: bool, writes: dict[str, Frames]) -> None:
    stop = "5a010310300fa5" if short else "08020000000000000000"
    voice_stop = "5a010310301fa5" if short else stop
    button = f"button:{app}_"
    # The star table's interrupt follows each STOP. The others have none.
    stopped = (
        [(0, stop), (7, voice_stop), (300, stop), (307, voice_stop)]
        if short
        else [(0, stop), (300, stop)]
    )
    assert writes["stop_all"] == stopped
    assert writes[button + "check_massage"] == [(0, "5ab000a5" if short else "0204")]
    on = "5a0103103052a5" if short else "08020000010000000000"
    off = "5a010310306fa5" if short else "08020200000000000000"
    assert writes[button + "massage_on"] == [(0, voice_stop), (7, on), (107, on)]
    assert writes["massage_off"] == [(0, off), (7, stop), (307, stop)]
    for action, pair in HELD.items():
        if short and app == "adjustable_bed" and action.startswith("lumbar_"):
            assert writes["hold_" + action] == writes[action] == writes[button + "voice_" + action]
            continue
        if action in VOICE_P2:
            assert writes[action] == [
                *((ms, pair[short]) for ms in range(0, 1000, 100)),
                (907, stop),
                (1207, stop),
            ]
        assert writes["hold_" + action] == [
            *((ms, pair[short]) for ms in range(0, 1000, 100)),
            (1000, stop),
            (1300, stop),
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
    for end, expiry in (("expire", 2000), ("stop", 1375)):
        name = "lease:" + end
        call = commands[name]["call"]
        if sid == AUTO_STAR:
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
        released = [(release, stop), (release + 300, stop)]
        if end == "stop":
            # The pressed Stop after it. On the star table the interrupt follows each STOP.
            for ms in (release + 307, release + 607):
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
    snapshot["scenarios"][AUTO_STAR]["info"]["device"][2][4] = "53544152"
    failures = await wire_snapshot.replay(snapshot, [AUTO_STAR], require_full=True)
    assert "command after_reconnect:lumbar_up write" in failures[AUTO_STAR]
