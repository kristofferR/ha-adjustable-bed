"""Richmat MotionFlex 1.0.2 vectors, selector gates and recorded exchanges."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from zoneinfo import ZoneInfo

import pytest
from bleak import BleakClient

from custom_components.adjustable_bed.beds.motionflex.controller import select_link
from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.motionflex import build
from scripts.wire_snapshot import FakeServices

_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_W4_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_W4_RX = "0000fff1-0000-1000-8000-00805f9b34fb"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_ALT_RX = "6e400004-b5a3-f393-e0a9-e50e24dcca9e"
_LEGACY = {"sn300", "sn500", "hc800"}


def _snapshot() -> dict:
    return wire_store.load(wire_store.SNAPSHOT_DIR / "motionflex.json")


def test_source_vectors_and_virtual_travel() -> None:
    data = wire_inputs.load_inputs("motionflex")
    route = Route(
        "motionflex",
        "series_3",
        "renamed",
        data.layouts["motionflex:w1"],
        {},
        {"report_motion": True},
    )
    recipe = build(route)
    assert recipe is not None
    receiver = recipe.bed
    replies: list[str] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _W1_RX
        replies.append(frame.hex())

    def write(at: int, payload: str, uuid: str = _W1_TX) -> None:
        assert receiver.respond("write", uuid, bytes.fromhex(payload), at, notify) == b""

    with pytest.raises(ValueError, match="unexpected MotionFlex GATT"):
        write(0, "6e02010071")
    receiver.respond("subscribe", _W1_RX, b"", 0, notify)
    write(0, "6e02010071")
    write(100, "6e200c08020112345678fbb4")  # E27 sync-fixed-clock, negative UTC offset.
    with pytest.raises(ValueError, match="calendar required"):
        write(200, "6e200c08020112345678fbb4")
    write(200, "6e200d080301380b1b0a141e41")
    write(300, "6e08010178")
    write(600, "6e0a000179")
    write(900, "6e15010185")
    assert replies == ["6e09010078", "6e0e00037f", "6e16010186", "6e90b000ae"]

    write(1000, "6e01002493")
    # Both the checksum and side matter. Wrong-role TX must fail before decoding.
    with pytest.raises(ValueError, match="checksum"):
        write(1050, "6e01002494")
    with pytest.raises(ValueError, match="simple command"):
        write(1100, "6e01012494")
    with pytest.raises(ValueError, match="unexpected MotionFlex GATT"):
        write(1150, "6e01002493", _W1_RX)
    with pytest.raises(ValueError, match="without STOP"):
        write(1200, "6e01002594")
    write(2000, "6e01006edd")
    # E29 rx-motor with only the synthetic angle changed from 45 to 55.
    assert replies[-1] == "6e200e01020200012c023700646b"
    receiver.respond("before", "-", b"", 2400, notify)
    write(2500, "6e01006edd")
    assert len(replies) == 5

    write(2600, "6e200501000094")
    assert replies[-1] == "6e200d0501020300071e81014d"  # Dec 5 Q2 list sample.
    write(2800, "dc200d0501010100061e45f973")  # Dec 5b Q1 corrected add literal.
    write(3000, "6e200501000094")
    assert replies[-1] == "6e200d0501020300071e81014d6e200d0501020100061ef94506"
    write(3200, "dc2008050201010d")
    write(3400, "6e200501000094")
    assert replies[-1] == "6e200d0501020300071e81014d"


def test_wwr_only_is_not_a_writer() -> None:
    layout = wire_inputs.load_inputs("motionflex").layouts["motionflex:w1"]
    layout["properties"][_W1_TX] = ["write-without-response"]
    recipe = build(Route("motionflex", "series_2", "renamed", layout, {}))
    assert recipe is not None
    with pytest.raises(ValueError, match="supported write and notification endpoint"):
        client = cast(BleakClient, SimpleNamespace(services=FakeServices(layout)))
        select_link(client, 1)
    with pytest.raises(ValueError, match="unexpected MotionFlex GATT"):
        recipe.bed.respond("subscribe", _W1_RX, b"", 0, lambda *_: None)


async def test_series_two_replay_detects_repeated_alarm_reply_in_place_of_light() -> None:
    sid = "motionflex:series_2:w1"
    data = _snapshot()
    replies = data["scenarios"][sid]["info"]["device"]
    replies[1][4] = replies[0][4]
    # Neither menu controls this product, so the old writes still match.
    assert "published" in (await wire_snapshot.replay(data, [sid]))[sid]


def _simple(opcode: int, nordic: bool) -> str:
    return f"{opcode:02x}" if nordic else f"6e0100{opcode:02x}{(0x6F + opcode) % 256:02x}"


def _expect_clock(payloads: list[str], now: datetime) -> None:
    offset = now.utcoffset()
    assert offset is not None
    epoch = bytes.fromhex("6e200c080201") + int(now.timestamp()).to_bytes(4, "big")
    epoch += bytes((int(offset / timedelta(hours=1)) & 255,))
    local = bytes.fromhex("6e200d080301") + bytes(
        (now.year - 1970, now.month, now.day, now.hour, now.minute, now.second)
    )
    assert payloads == [(body + bytes((sum(body) % 256,))).hex() for body in (epoch, local)]


@pytest.mark.parametrize("instant", (0, 1))
def test_captured_routes(instant: int) -> None:
    snapshot = _snapshot()
    settings = snapshot["capture"]["instants"][instant]
    frozen = (
        datetime.fromisoformat(settings["utc"])
        .replace(tzinfo=UTC)
        .astimezone(ZoneInfo(settings["zone"]))
    )
    selectors: dict[str, set[str]] = defaultdict(set)
    for case in snapshot["scenarios"].values():
        info = case["info"]
        rows = case["commands"] | (info["second"]["commands"] if instant else {})
        wire = wire_contract.timeline(case, snapshot["chars"], instant)
        setup = info["setup"]
        variant = setup["protocol_variant"]
        legacy = variant in _LEGACY
        rgb = legacy or variant == "series_3"
        malformed = rows.get("alarm:missing_capability") is not None
        services = setup["gatt"]["services"]
        nordic = services[-1][0].startswith("6e400001")
        selectors[variant].add(setup["layout_id"])
        assert info["receiver"] == "model"
        assert not info.get("gaps") and not info.get("connect_error")
        assert not wire_contract.missing_time_controls(case)
        assert not any(row[2] == "position" for row in wire.published)

        subscriptions = [op.characteristic for op in wire.operations if op.kind == "notify"]
        reconnect = "reconnect:fault:link_loss"
        assert len(subscriptions) == (2 if reconnect in rows else 1)
        tx = next(op.characteristic for op in wire.operations if type(op.kind) is bool)
        response = tx == _W4_TX and len(services) > 1
        if len(services) > 1:
            assert (tx, subscriptions, nordic) in [
                (_N1_TX, [_ALT_RX], False),
                (_W4_TX, [_W4_RX], True),
            ]
        assert all(
            event[3] == subscriptions[event[5]] for event in wire.device if event[2] == "notify"
        )

        writes: dict[str, list[str]] = defaultdict(list)
        offsets: dict[str, list[int]] = defaultdict(list)
        for op in wire.operations:
            if op.kind == "notify":
                assert op.command in {"connect", reconnect}
                continue
            assert op.characteristic == tx and op.kind is response
            writes[op.command].append(op.payload.hex())
            offsets[op.command].append(op.at_ms - rows[op.command]["at_ms"])

        startup = (
            ["00", "01", "01", "01"]
            if nordic
            else [
                "6e02010071",
                "6e08010178",
                "6e0a000179",
                "6e15010185",
            ]
        )
        if legacy:
            startup.pop()  # The retained AW HA profiles omit the third app menu probe.
        if rgb:
            _expect_clock(writes["connect"][1:3], frozen)
            _expect_clock(
                writes["sync_clock"], frozen + timedelta(milliseconds=rows["sync_clock"]["at_ms"])
            )
            assert offsets["sync_clock"][1] - offsets["sync_clock"][0] == 100
            assert writes["connect"][:1] + writes["connect"][3:] == startup
        else:
            assert writes["connect"] == startup
            assert not info["time_controls"]
        if malformed:
            assert [event[4] for event in wire.device] == ["6e09010079", "6e0e00037f00"]
            assert [row[4] for row in wire.published if row[3] == "observed"] == [{}, {}]
            for name in (
                "lights_off",
                "light_color",
                "rgb:source_vector",
                "alarm:missing_capability",
            ):
                assert rows[name]["intended"] and not writes[name]
            assert info["time_controls"] == ["clock"]
        else:
            cap_clock, cap_light = [event[4] for event in wire.device[:2]]
            assert (cap_clock, cap_light) == ("6e09010078", "6e0e00037f")
            assert [row[4] for row in wire.published if row[3] == "observed"][:2] == [
                {"alarm_capability": True},
                {"alarm_capability": True, "light_capability": True},
            ]
            if rgb:
                assert rows["lights_on"]["status"] == "unsupported" and not writes["lights_on"]
                assert rows["lights_on"]["intended"] and "expect" not in rows["lights_on"]["call"]
                assert any(
                    row[0] == rows["lights_on"]["at_ms"]
                    and row[3] == "observed"
                    and row[4]["light_capability"] is True
                    for row in wire.published
                )
                assert writes["lights_off"] == [_simple(0x75, nordic)]
                assert writes["rgb:source_vector"] == ["6e0cff128b6e0d345605"]
                assert writes["light_timer_Always On"] == ["6e0bffff77"]
                assert writes["light_timer_15 min"] == ["6e0b038400"]
            else:
                assert not writes["lights_off"] and not writes["sync_clock"]

        stop, head_up = _simple(0x6E, nordic), _simple(0x24, nordic)
        for name, expected in (("lease:expire", 2000), ("lease:stop", 1375)):
            count = rows[name]["before_release"]
            assert (
                rows[name]["ended_ms"] == expected and rows[name]["call"]["renew_after_ms"] == 800
            )
            assert writes[name][:count] == [head_up] * count and count >= 13
            # The lease harness sends its explicit STOP callback after hold cleanup.
            assert writes[name][count:] == [stop] * (1 if name == "lease:expire" else 2)
            assert offsets[name][count] >= expected
            assert all(
                b - a == 100
                for a, b in zip(offsets[name][: count - 1], offsets[name][1:count], strict=True)
            )
            if variant == "series_3":
                assert offsets[name][0] == 100  # First tick rather than immediate write.
        assert bool(writes["hold_head_feet_up"]) == (variant in {"series_1", "series_2", "sn300"})
        assert bool(writes["hold_lumbar_up"]) == (variant in {"series_3", "sn500", "hc800"})
        assert bool(writes["hold_pillow_up"]) == (variant in {"series_3", "sn500"})
        assert writes["preset_flat"] == [_simple(0x31, nordic), stop]
        assert writes["preset_zero_g"] == [_simple(0x45, nordic)]
        assert writes["button:motionflex_save_zero_g"] == [_simple(0x66, nordic)]
        if variant == "series_2":
            assert writes["lights_toggle"] == [_simple(0x3C, nordic), stop]
            assert writes["memory_recall_2"] == [_simple(0x2F, nordic)]
            assert writes["memory_program_2"] == [_simple(0x2C, nordic)]
        if variant == "sn500":
            assert all(
                rows[name]["intended"] and not writes[name]
                for name in ("memory_program_1", "memory_recall_1")
            )
        else:
            assert writes["memory_recall_1"] == [_simple(0x2E, nordic)]
            assert writes["memory_program_1"] == [_simple(0x2B, nordic)]
        for name, opcode in (
            ("massage_off", 0x5E),
            ("massage_mode_step", 0x48),
            ("massage_timer_10", 0x5F),
            ("massage_timer_20", 0x63),
            ("massage_timer_30", 0x61),
        ):
            assert writes[name] == (
                [] if variant == "series_1" else [_simple(opcode, nordic), stop]
            )

        if legacy:
            assert writes["countdown:enable"] == [
                "6e05fa006d" if instant else "6e05ce0041",
                "6e060045b9",
            ]
            assert writes["countdown:cancel"] == ["6e05000073", "6e06000074"]
            assert [event[4] for event in wire.device[-2:]] == ["6e07010177", "6e07010278"]
            alarms = [
                row[4]
                for row in wire.published
                if row[3] == "motionflex_alarm" and row[4] is not None
            ]
            enabled = {"enabled": True, "hour": 6, "minute": 30, "wake_action": "zero_g"}
            disabled = {"enabled": False, "hour": 6, "minute": 30, "wake_action": "none"}
            # The cancel notification publishes the previous alarm until both writes complete.
            assert alarms == [enabled, enabled, disabled]
        elif rgb and not malformed:
            assert [evt[4] for evt in wire.device[2:4]] == ["6e16010186", "6e90b000ae"]
            assert [
                row[3:]
                for row in wire.published
                if row[1] == 4 and row[3].startswith("motionflex_music_")
            ] == [
                ["motionflex_music_bluetooth", False],
                ["motionflex_music_source", "Bluetooth"],
            ]
            query = "6e200501000094"
            assert writes["repeat_alarm:add"] == [query, "dc200d0501010100061e45f973", query]
            assert writes["repeat_alarm:edit"] == [query, "dc200d0501010300072d46018e", query]
            assert writes["repeat_alarm:delete"] == [query, "dc2008050201030f", query]
            assert (
                writes["repeat_alarm:deleted"] == [query]
                and rows["repeat_alarm:deleted"]["intended"]
            )
            add, edit, delete = [row[4] for row in wire.published if row[3] == "repeat_alarms"]
            assert {
                (r["id"], r["hour"], r["minute"], r["preset_code"], r["enabled"]) for r in add
            } == {
                (1, 6, 30, 0x45, True),
                (3, 7, 30, 1, True),
            }
            assert (
                edit[0]["id"],
                edit[0]["minute"],
                edit[0]["weekdays"],
                edit[0]["preset_code"],
            ) == (3, 45, [], 0x46)
            assert delete == [add[1]]
            if reconnect in rows:
                angles = [
                    event[4][20:22]
                    for event in wire.device
                    if event[4].startswith("6e200e010202")
                    and event[0] >= rows["lease:expire"]["at_ms"]
                ]
                assert angles == ["13", "20"]  # Raw 19 then 32, from the two leased moves.
                fault = rows["fault:link_loss"]
                assert fault["intended"] and fault["elapsed_ms"] == 200
                assert writes["fault:link_loss"] == [head_up]
                assert [event for event in wire.device if event[2] == "disconnect"] == [
                    [
                        fault["at_ms"] + 150,
                        "before:fault:link_loss",
                        "disconnect",
                        "-",
                        "",
                        "link_loss",
                    ],
                ]
                assert rows[reconnect]["handles"] == [[258, _W1_TX], [259, _W1_RX]]
                assert writes[reconnect][:1] + writes[reconnect][3:] == startup
                _expect_clock(
                    writes[reconnect][1:3],
                    frozen + timedelta(milliseconds=rows[reconnect]["at_ms"]),
                )
                assert [event[4] for event in wire.device[-4:]] == [
                    "6e09010078",
                    "6e0e00037f",
                    "6e16010186",
                    "6e90b000ae",
                ]
                assert writes["after_reconnect:lights_off"] == [_simple(0x75, nordic)]
    assert set(selectors) == _LEGACY | {"series_1", "series_2", "series_3"}
    assert all(
        {f"motionflex:{layout}" for layout in ("n1", "w1", "w2", "w3", "w4", "w5")} <= routes
        for routes in selectors.values()
    )
