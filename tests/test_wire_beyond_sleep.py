"""Beyond Sleep 1.0.0 (8) corrected P1 selector and P2 vibration compatibility."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.beyond_sleep import Base, VibraSonic, build
from tests.beyond_sleep_vectors import ACCESSORY, BASE, STARTUP

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_SW = "00002a28-0000-1000-8000-00805f9b34fb"
_MFR = "00002a29-0000-1000-8000-00805f9b34fb"
_AB00 = "0000ab00-0000-1000-8000-00805f9b34fb"
_AB01 = "0000ab01-0000-1000-8000-00805f9b34fb"
_AB02 = "0000ab02-0000-1000-8000-00805f9b34fb"
_WAKE = bytes.fromhex(STARTUP)
_OPCODE = {key: bytes.fromhex(op) for key, op, _ in BASE}
_MASK = {key: bytes.fromhex(mask) for key, _, mask in BASE}
_MATTRESS = {key: bytes.fromhex(frame) for key, _, frame in ACCESSORY}


@pytest.mark.parametrize(
    ("reply", "opcode"),
    [
        ("star", True),
        ("StAr", True),
        ("STAR\x00", False),
        ("STAR ", False),
        ("other", False),
        ("", False),
    ],
)
def test_selector_changes_both_press_and_release(reply: str, opcode: bool) -> None:
    bed = Base(True, manufacturer=reply)
    selected, wrong = (_OPCODE, _MASK) if opcode else (_MASK, _OPCODE)
    notify = Mock()
    bed.respond("read", _SW, b"", 0, notify)
    with pytest.raises(ValueError, match="subscribe"):
        bed.respond("write", _TX, _WAKE, 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    bed.respond("write", _TX, _WAKE, 7, notify)
    with pytest.raises(ValueError, match="manufacturer"):
        bed.respond("write", _TX, selected["head_up"], 14, notify)
    assert bed.respond("read", _MFR, b"", 7, notify) == reply.encode()
    with pytest.raises(ValueError, match="Unknown"):
        bed.respond("write", _TX, wrong["head_up"], 14, notify)
    bed.respond("write", _TX, selected["head_up"], 14, notify)
    with pytest.raises(ValueError, match="Unknown"):
        bed.respond("write", _TX, wrong["stop"], 114, notify)
    with pytest.raises(ValueError, match="STOP"):
        bed.respond("write", _TX, selected["light"], 114, notify)
    with pytest.raises(ValueError, match="STOP"):
        bed.respond("before", "-", b"", 114, notify)
    bed.respond("write", _TX, selected["stop"], 114, notify)
    bed.respond("before", "-", b"", 121, notify)
    notify.assert_not_called()


async def test_denied_manufacturer_read_after_wake_cannot_select_the_mask_fallback() -> None:
    scenario, layout = wire_inputs.case("beyond_sleep")
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.virtual_time(clock):
        scenario, client = wire_snapshot.capture_client(
            replace(scenario, receiver_options={"manufacturer": None}),
            recorder,
            layout,
            family="beyond_sleep",
        )
        controller = await wire_snapshot._build(scenario, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
        assert result["error"] == "BedNotConnectedError" and "manufacturer" in result["detail"]
        with pytest.raises(ConnectionError, match="not connected"):
            await controller.move_head_up()
    assert recorder.device[-1] == [
        7,
        4,
        "read_error",
        _MFR,
        "",
        "Beyond Sleep manufacturer read denied",
    ]
    assert recorder.operations == 4 and result["writes"][2] == [0, _TX, False, _WAKE.hex(), 1, 0]


def test_gatt_roles_do_not_cross_between_the_base_and_mattress() -> None:
    for key, other, tx, rx in (
        ("beyond_sleep", "vibra_sonic", _TX, _RX),
        ("vibra_sonic", "beyond_sleep", _AB01, _AB02),
    ):
        scenario, layout = wire_inputs.case(key)
        route = Route(key, None, "independent", layout, scenario.entry_data)
        assert build(route) and not build(replace(route, bed_type=other))
        props = layout["properties"]
        props["*"] = []
        assert build(route)
        del props[tx]
        assert not build(route)
        del props["*"]
        assert build(route)
        props[tx] = ["write"]
        assert not build(route)
        props[tx] = []
        assert not build(route)
        props[tx] = ["write-without-response"]
        props[rx] = ["read"]
        assert not build(route)
        if key == "beyond_sleep":
            props[rx] = ["notify"]
            props[_MFR] = []
            assert not build(route)


def _capture(sid: str, instant: int):
    snapshot = wire_store.load(family="beyond_sleep")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["setup"]["entry_data"]["beyond_sleep_receiver"] == snapshot["capture"]["address"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    assert not info["time_controls"] and not overlay.get(
        "interrupted_writes", info.get("interrupted_writes")
    )
    frames: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    writer = _AB01 if sid == "vibra_sonic" else _TX
    for op in stream.operations:
        if op.payload:
            assert op.characteristic == writer and op.kind is False
            frames[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload))
        else:
            assert op.command in {"connect", "reconnect:fault:link_loss"}
    for name in ("lease:expire", "lease:stop"):
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
    return rows, stream, frames, info["setup"]["gatt"]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "reply"),
    [("beyond_sleep", b""), ("beyond_sleep:star", b"StAr"), ("beyond_sleep:no_manufacturer", None)],
)
def test_setup_and_base_gestures(sid: str, reply: bytes | None, instant: int) -> None:
    rows, stream, frames, gatt = _capture(sid, instant)
    has_read = reply is not None
    assert dict(gatt["services"]) == {_UART: [_TX, _RX], _DIS: [_SW, _MFR] if has_read else [_SW]}
    assert gatt["properties"][_RX] == (["notify"] if has_read else ["indicate"])
    startup = [(0, _SW, "read", b""), (0, _RX, "notify", b""), (0, _TX, False, _WAKE)]
    device = [[0, 1, "value", _SW, b"1.2.3".hex()]]
    if reply is not None:
        startup.append((7, _MFR, "read", b""))
        device.append([7, 4, "value", _MFR, reply.hex()])
    assert [(op.at_ms, *op[2:]) for op in stream.operations if op.command == "connect"] == startup
    opcode = reply == b"StAr"
    assert stream.device[: len(device)] == device
    assert stream.published[:2] == [
        [1014, len(device), "diagnostic", "software_revision", "1.2.3"],
        [1014, len(device), "diagnostic", "dialect", "opcode" if opcode else "mask"],
    ]
    if not opcode:
        assert stream.device == device and len(stream.published) == 2

    keys = _OPCODE if opcode else _MASK

    def held(key: str, end: int = 1000) -> list[tuple[int, bytes]]:
        return [*((ms, keys[key]) for ms in range(0, end, 100)), (end, keys["stop"])]

    assert frames["stop_all"] == [(0, keys["stop"])]
    for key in (
        "head_up",
        "head_down",
        "foot_up",
        "foot_down",
        "both_up",
        "both_down",
        "flat",
        "zero_g",
        "anti_snore",
        "memory_1",
        "memory_2",
        "light",
    ):
        assert frames["hold_" + key] == held(key)
    for key in ("flat", "zero_g", "anti_snore"):
        assert frames["preset_" + key] == held(key, 100)
    for slot in (1, 2):
        assert frames[f"memory_recall_{slot}"] == held(f"memory_{slot}", 100)
        assert frames[f"memory_program_{slot}"] == held(f"save_memory_{slot}", 6000)
    for chord in ("save_zero_g", "reset_memory"):
        assert frames["button:beyond_sleep_" + chord] == held(chord, 6000)
    assert frames["lights_toggle"] == held("light", 100)
    # A historical direct STOP probe issues another STOP. The leased STOP shares cleanup.
    assert frames["stop:head_open"] == held("head_up", 300) + [(307, keys["stop"])]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        assert frames[name] == held("head_up", end)
        assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (
            end,
            len(frames[name]) - 1,
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_reconnect_rereads_the_selector_and_discards_the_old_release(instant: int) -> None:
    rows, stream, frames, _ = _capture("beyond_sleep:star", instant)
    fault = rows["fault:link_loss"]
    start = fault["at_ms"]
    assert fault["intended"] and fault["elapsed_ms"] == 200
    assert fault["error"] == "BedNotConnectedError" and fault["call"]["expect"] == "supported"
    assert fault["detail"] == (
        "The bed is not connected. Check that it is powered on and in range, then try again."
    )
    assert frames["fault:link_loss"] == [(0, _OPCODE["head_up"]), (100, _OPCODE["head_up"])]
    name = "reconnect:fault:link_loss"
    assert rows[name]["handles"] == [[258, _TX], [259, _RX], [261, _SW], [262, _MFR]]
    setup = [(i, op) for i, op in enumerate(stream.operations, 1) if op.command == name]
    assert [op[2:] for _, op in setup] == [op[2:] for op in stream.operations[:4]]
    assert stream.device[2:] == [
        [start + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"],
        [start + 200, setup[0][0], "value", _SW, b"1.2.3".hex()],
        [start + 207, setup[3][0], "value", _MFR, "5354415200"],
    ]
    assert frames["after_reconnect:head_up"] == [
        *((ms, _MASK["head_up"]) for ms in range(0, 1000, 100)),
        (1000, _MASK["stop"]),
    ]
    assert stream.published[2:] == [
        [start + 200, 3, "diagnostic", "software_revision", None],
        [start + 200, 3, "diagnostic", "dialect", None],
        [start + 1214, 5, "diagnostic", "software_revision", "1.2.3"],
        [start + 1214, 5, "diagnostic", "dialect", "mask"],
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_mattress_steps_cease_without_a_release_packet(instant: int) -> None:
    rows, stream, frames, gatt = _capture("vibra_sonic", instant)
    assert gatt["services"] == [[_AB00, [_AB01, _AB02]]]
    assert stream.operations[0] == (0, "connect", _AB02, "notify", b"")
    assert not stream.device and not stream.published
    assert len({packet for writes in frames.values() for _, packet in writes}) == 6
    rejected = {name for name, row in rows.items() if row.get("intended")}
    assert rejected == {
        f"{axis}_{action}"
        for axis in ("back", "head", "feet", "legs")
        for action in ("up", "down", "stop")
    } | {"preset_flat", "memory_recall_1", "memory_program_1"}
    assert all(not frames[name] and "expect" not in rows[name]["call"] for name in rejected)
    assert rows["stop_all"]["status"] == "no_writes"
    for direction in ("up", "down"):
        step = _MATTRESS["vibration_" + direction]
        assert frames["massage_intensity_" + direction] == [(0, step)]
        assert frames["hold_vibration_" + direction] == [(1000, step)]
    assert frames["massage_toggle"] == [(0, _MATTRESS["vibration_toggle"])]
    assert frames["button:vibra_sonic_power"] == [(1500, _MATTRESS["power"])]
    assert frames["button:vibra_sonic_mode"] == [(0, _MATTRESS["mode"])]
    assert frames["hold_mode"] == [(1000, _MATTRESS["mode"])]
    assert frames["hold_mode_long"] == [(1500, _MATTRESS["mode_long"])]
    for name, end in (("lease:expire", 2000), ("lease:stop", 1625)):
        assert frames[name] == [(ms, _MATTRESS["vibration_up"]) for ms in range(1500, end, 250)]
        assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (end, len(frames[name]))


def test_mattress_rejects_base_packets_and_only_explains_known_probes() -> None:
    bed, notify = VibraSonic(), Mock()
    bed.respond("subscribe", _AB02, b"", 0, notify)
    bed.respond("write", _AB01, _MATTRESS["vibration_up"], 1507, notify)
    with pytest.raises(ValueError, match="250 ms"):
        bed.respond("write", _AB01, _MATTRESS["vibration_up"], 1607, notify)
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("write", _AB01, _MASK["stop"], 1757, notify)
    detail = "Contract Test Bed does not support base movement or memory."
    assert bed.intended("head_up", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("head_up", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("head_up", "ServiceValidationError", detail + "!", declared=False)
    assert not bed.intended("massage_toggle", "ServiceValidationError", detail, declared=False)
    notify.assert_not_called()


async def test_replay_rejects_a_stale_valid_manufacturer_read() -> None:
    snapshot = wire_store.load(family="beyond_sleep")
    sid = "beyond_sleep:star"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    device = snapshot["scenarios"][sid]["info"]["device"]
    device[-1][4] = device[1][4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "command after_reconnect:head_up write" in failures[sid]
