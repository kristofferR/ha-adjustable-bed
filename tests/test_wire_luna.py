"""Independent A133 1.0.12 wire and state checks for the seven Luna routes."""

from __future__ import annotations

import json
from itertools import pairwise
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.luna import Luna, build

_BT = "-0000-1000-8000-00805f9b34fb"
_FFF1 = "0000fff1" + _BT
_FFE1 = "0000ffe1" + _BT
_SINO = "00010203-0405-0607-0809-0a0b0c0d080a"
_OKIN_TX = "5a020002-c591-e131-0eb8-a30e24fe1275"
_MEIMENG_TX = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="luna")


def _control(service: int, prop: int, value: int | str) -> bytes:
    atom = json.dumps(value)
    return (
        f'{{"method":"control","clientToken":"","params":[{{"siid":{service},"piid":{prop},"value":{atom}}}]}}\r\n'
    ).encode()


def _writes(
    timeline: wire_contract.Timeline, command: str, tx: str, mode: bool = True
) -> list[bytes]:
    writes = [
        op for op in timeline.operations if op.command == command and isinstance(op.kind, bool)
    ]
    assert all((op.characteristic, op.kind) == (tx, mode) for op in writes)
    return [op.payload for op in writes]


@pytest.mark.parametrize(
    ("suffix", "tx", "press", "release", "frames", "releases"),
    [
        (
            ":aidi",
            _FFE1,
            bytes.fromhex("ffffffff0500000004d6c3"),
            bytes.fromhex("ffffffff0500000000d700"),
            (1, 1),
            (1, 2),
        ),
        (":sino_frame", _SINO, _control(11, 1, 2), _control(11, 1, 0), (1, 1), (1, 1)),
        (
            "",
            _OKIN_TX,
            bytes.fromhex("55710000010403688383"),
            bytes.fromhex("558c0000010403838383"),
            (4, 3),
            (1, 2),
        ),
        (":jinyatu", _FFF1, bytes.fromhex("eebffa000a000002b10d0a"), b"", (5, 4), (0, 0)),
        (":xiaomeng", _FFF1, b"setkey=4000,01\r\n", b"setkey=4000,00\r\n", (5, 4), (1, 1)),
    ],
)
def test_both_lease_endings(
    snapshot: wire_store.Snapshot,
    suffix: str,
    tx: str,
    press: bytes,
    release: bytes,
    frames: tuple[int, int],
    releases: tuple[int, int],
) -> None:
    case = snapshot["scenarios"]["yuanfang_luna" + suffix]
    mismatch = suffix in {"", ":jinyatu", ":xiaomeng"}
    for instant in (0, 1):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        commands = {**case["commands"], **(case["info"]["second"]["commands"] if instant else {})}
        for index, (end, end_ms) in enumerate((("expire", 2000), ("stop", 1375))):
            label = f"lease:{end}"
            if mismatch:
                rejected = commands[label]
                assert rejected["call"]["move"]["duration_ms"] == 30000
                assert rejected["error"] == "ServiceValidationError"
                assert rejected["detail"] == "Choose a hold duration from 1 to 10000 milliseconds."
                assert not rejected.get("intended")
                assert _writes(timeline, label, tx, tx != _OKIN_TX) == []
                label = f"motion_within_10s_limit:{end}"
                assert commands[label]["call"]["move"]["duration_ms"] == 10000
            row = commands[label]
            assert (row["ended_ms"], row["before_release"], row["call"]["renew_after_ms"]) == (
                end_ms,
                frames[index],
                750,
            )
            # The lease helper calls global STOP after cleanup on AiDi/Okin.
            assert (
                _writes(timeline, label, tx, tx != _OKIN_TX)
                == [press] * frames[index] + [release] * releases[index]
            )
            writes = [
                op
                for op in timeline.operations
                if op.command == label and isinstance(op.kind, bool)
            ]
            before = [op.at_ms - row["at_ms"] for op in writes[: frames[index]]]
            assert before[-1] < end_ms
            assert all(op.at_ms - row["at_ms"] >= end_ms for op in writes[frames[index] :])
            if mismatch:
                nominal = 500 if tx == _OKIN_TX else 400
                assert all(b - a in (nominal, nominal + 7) for a, b in pairwise(before))


@pytest.mark.parametrize("route", ["okin", "jinyatu", "xiaomeng"])
async def test_advertised_lease_failure_also_occurs_in_service_preflight(
    hass,
    route: str,
    snapshot: wire_store.Snapshot,
) -> None:
    """A shorter callback probe cannot demonstrate service admission."""
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.profiles.luna import Route as LunaRoute
    from tests.test_luna import _attach

    sid = "yuanfang_luna" if route == "okin" else f"yuanfang_luna:{route}"
    rejection = snapshot["scenarios"][sid]["commands"]["lease:expire"]
    coordinator, controller, client, *_ = await _attach(hass, LunaRoute(route))
    try:
        client.write_gatt_char.reset_mock()
        assert controller.execution.hold_ceiling_ms == rejection["call"]["move"]["duration_ms"]
        with pytest.raises(ServiceValidationError) as caught:
            await services._timed_move_plan(
                coordinator,
                coordinator,
                [],
                "back",
                "down",
                services.MAX_HOLD_LEASE_MS,
                hold_lease=True,
            )
        assert str(caught.value) == rejection["detail"]
        client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


def test_dispatch_bound_replies_and_memory(snapshot: wire_store.Snapshot) -> None:
    cases = snapshot["scenarios"]
    for instant in (0, 1):
        aidi = wire_contract.timeline(cases["yuanfang_luna:aidi"], snapshot["chars"], instant)
        assert _writes(aidi, "memory_program_1", _FFE1) == [
            bytes.fromhex("ffffffff0500000000d700"),
            bytes.fromhex("ffffffff050000a00a2f07"),
        ]
        assert _writes(aidi, "position:after_lease", _FFE1) == [
            bytes.fromhex("ffffffff01001714a0000000000000000000c804")
        ]
        back_angles = [
            v for _, _, kind, key, v in aidi.published if kind == "position" and key == "back"
        ]
        assert back_angles == [60.0, 34.0, 30.0, 6.0]

        okin = wire_contract.timeline(cases["yuanfang_luna"], snapshot["chars"], instant)
        assert _writes(okin, "connect", _OKIN_TX, False) == [
            bytes.fromhex("55890000810800030000e224b8c8"),
            bytes.fromhex("550000008200"),
            bytes.fromhex("550000008300"),
        ]
        assert _writes(okin, "memory_program_2", _OKIN_TX, False) == [
            bytes.fromhex("55060000040106")
        ]
        assert [
            v
            for _, _, kind, key, v in okin.published
            if (kind, key) == ("diagnostic", "motor_count")
        ] == [3]

        jinyatu = wire_contract.timeline(cases["yuanfang_luna:jinyatu"], snapshot["chars"], instant)
        assert _writes(jinyatu, "number:luna_lullaby_minutes=60", _FFF1) == [
            bytes.fromhex("eebffa00713c0003540d0a"),
        ]
        assert [
            v
            for _, _, kind, key, v in jinyatu.published
            if (kind, key) == ("diagnostic", "reply_e0")
        ] == [
            "010203",
        ]

        sino = wire_contract.timeline(cases["yuanfang_luna:sino_frame"], snapshot["chars"], instant)
        assert _writes(sino, "position:ack", _SINO) == [_control(10, 1, 42)]
        replies = [json.loads(bytes.fromhex(row[4])) for row in sino.device if row[2] == "notify"]
        assert any(
            reply["params"] == [{"siid": 10, "piid": 1, "value": 42, "code": 0}]
            for reply in replies
        )
        assert all(row[2] != "position" for row in sino.published)


def test_clock_and_sino_alarms_at_both_instants(snapshot: wire_store.Snapshot) -> None:
    cases = snapshot["scenarios"]
    for instant, epoch in enumerate((1767323045, 1784147696)):
        for product, service, prop, offset in (
            ("sino_frame", 8, 3, 16),
            ("sino_mattress", 9, 2, 5),
        ):
            timeline = wire_contract.timeline(
                cases[f"yuanfang_luna:{product}"], snapshot["chars"], instant
            )
            assert _writes(timeline, "sync_clock", _SINO) == [
                _control(service, 4, 80),
                _control(service, prop, epoch + offset),
            ]

        mattress = wire_contract.timeline(
            cases["yuanfang_luna:sino_mattress"], snapshot["chars"], instant
        )
        # A133-P6-04: right slot 1, weekdays Fri/Mon, 07:30, second wake mode.
        assert _writes(mattress, "alarm:weekly", _SINO) == [_control(8, 6, "02a2071e02")]
        # Once uses the next local weekday, Friday UTC or Thursday in Kathmandu.
        assert _writes(mattress, "alarm:once", _SINO) == [
            _control(8, 6, ("0220071e02", "0210071e02")[instant])
        ]
        assert _writes(mattress, "alarm:disable_readback", _SINO) == [_control(8, 6, "00a2071e02")]
        assert (7, 1, 34) in {
            (prop["siid"], prop["piid"], prop["value"])
            for row in mattress.device
            if row[2] == "notify"
            for prop in json.loads(bytes.fromhex(row[4]))["params"]
        }
        assert _writes(mattress, "number:luna_right_mattress_heat_target=60", _SINO) == [
            _control(7, 4, 60)
        ]
        assert _writes(mattress, "select:luna_right_mode=foot_traction", _SINO) == [
            _control(6, 4, 3),
            _control(6, 6, 5),
        ]

        case = cases["yuanfang_luna:meimeng"]
        meimeng = wire_contract.timeline(case, snapshot["chars"], instant)
        assert _writes(meimeng, "connect", _MEIMENG_TX)[0] == bytes.fromhex(
            "aa1015e1b551eff003d053786aacdf8a43f2c8be3b"
        )
        (clock,) = _writes(meimeng, "sync_clock", _MEIMENG_TX)
        aes = Cipher(algorithms.AES(b"mmzn_blue_202309"), modes.ECB()).decryptor()
        assert (
            aes.update(clock[3:-2]) + aes.finalize()
            == b"\x07\x06\x12" + epoch.to_bytes(4, "big") + b"\x09" * 9
        )
        assert _writes(meimeng, "select:luna_left_mode=smart", _MEIMENG_TX) == [
            bytes.fromhex("aa10154f75b270aec1fb2bb95a0d932d91239c32e9"),
        ]
        assert [
            (key, value) for _, _, kind, key, value in meimeng.published[:4] if kind == "state"
        ] == [
            ("luna_left_presence", True),
            ("luna_right_presence", False),
            ("luna_left_mode", "manual"),
            ("luna_right_mode", "manual"),
        ]
        rejection = case["commands"]["alarm:weekly"]
        assert (
            rejection["status"] == "unsupported"
            and "complete three-slot bank" in rejection["intended"]
        )
        assert _writes(meimeng, "alarm:weekly", _MEIMENG_TX) == []


async def test_stale_ack_on_last_target_exposes_the_silent_wait(snapshot: wire_store.Snapshot) -> None:
    """A wrong target leaves the same writes and publications but adds a 15 s wait."""
    from scripts import wire_snapshot

    sid = "yuanfang_luna:sino_frame"
    info = snapshot["scenarios"][sid]["info"]
    assert await wire_snapshot.replay(snapshot, [sid]) == {}
    last = info["device"][-1]
    reply = json.loads(bytes.fromhex(last[4]))
    target = reply["params"][0]
    assert (target["siid"], target["piid"], target["value"]) == (10, 1, 42)
    target["value"] = 34
    last[4] = (json.dumps(reply, separators=(",", ":")) + "\r\n").encode().hex()
    end = info["plan_end_ms"]
    assert await wire_snapshot.replay(snapshot, [sid]) == {
        sid: f"plan_end_ms: {end + 15000} != {end}"
    }


def test_receiver_rejects_changed_writes_and_cross_product_transport() -> None:
    notify = Mock()
    jinyatu = Luna("jinyatu")
    jinyatu.respond("subscribe", _FFF1, b"", 0, notify)
    # Audited follow-up Jinyatu duration 60, then the same input with its checksum altered.
    duration = bytes.fromhex("eebffa00713c0003540d0a")
    jinyatu.respond("write", _FFF1, duration, 120, notify)
    assert jinyatu.durations[113] == 60
    with pytest.raises(ValueError, match="Jinyatu envelope"):
        jinyatu.respond("write", _FFF1, duration[:-4] + b"\x00" + duration[-3:], 240, notify)
    assert jinyatu.durations[113] == 60
    notify.assert_not_called()
    with pytest.raises(ValueError, match="unexpected Luna write"):
        jinyatu.respond("write", _FFE1, duration, 360, notify)

    service = "0000fff0" + _BT
    route = Route(
        "yuanfang_luna", "jinyatu", "arbitrary label", {"services": {service: [_FFF1]}}, {}
    )
    recipe = build(route)
    assert recipe is not None and recipe.timed_lease
    assert build(Route("yuanfang_luna", "okin", route.sid, route.layout, {})) is None

    xiaomeng = Luna("xiaomeng")
    xiaomeng.respond("subscribe", _FFF1, b"", 0, notify)
    xiaomeng.respond("write", _FFF1, b"setkey=0400,01\r\n", 120, notify)
    with pytest.raises(ValueError, match="release does not match"):
        xiaomeng.respond("write", _FFF1, b"setkey=1000,00\r\n", 250, notify)
    xiaomeng.respond("write", _FFF1, b"setkey=0400,00\r\n", 300, notify)
    assert xiaomeng.active is None

    cold = Luna("sino_mattress", heating=False)
    cold.respond("subscribe", _SINO, b"", 0, notify)
    with pytest.raises(ValueError, match="unavailable on this product"):
        cold.respond("write", _SINO, _control(7, 4, 35), 200, notify)
    hot = Luna("sino_mattress", heating=True)
    hot.respond("subscribe", _SINO, b"", 0, notify)
    hot.respond("write", _SINO, _control(7, 4, 35), 200, notify)
    assert hot.properties[7, 4] == 35 and (7, 3) not in hot.properties
