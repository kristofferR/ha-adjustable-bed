"""Lunio Smart+ 1.0.4 P1 wire vectors, corrected service selection and moving reports."""

import asyncio
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.luniosmart import LunioSmart, build
from scripts.wire_contract import Timeline

_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_MIXED = "luniosmart:S1_S2"
_RELEASE = "6e01006edd"
_ANGLE = "deviceVersionOneMotorAngleEvent"
_ROUTES = {
    "luniosmart": (_W1_TX, _W1_RX),
    "luniosmart:S1": (_N1_TX, _N1_RX),
    _MIXED: (_N1_TX, _W1_RX),
    "luniosmart:S3": (
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    "luniosmart:S4": (
        "0000ffe2-0000-1000-8000-00805f9b34fb",
        "0000ffe1-0000-1000-8000-00805f9b34fb",
    ),
    "luniosmart:S5": (
        "0000fff2-0000-1000-8000-00805f9b34fb",
        "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    "luniosmart:S6": (
        "00000002-3c17-d293-8e48-14fe2e4da212",
        "00000003-3c17-d293-8e48-14fe2e4da212",
    ),
}


def test_only_matching_writable_characteristics_and_first_notify_are_selected() -> None:
    _, layout = wire_inputs.case("luniosmart")
    route = Route("luniosmart", None, "probe", layout, {})
    layout["properties"][_W1_TX] = ["write-without-response"]
    assert build(route) is None
    layout["properties"][_W1_TX] = ["write", "notify"]
    assert build(replace(route, layout={**layout, "services": {"other": [_W1_TX]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, LunioSmart)
    assert recipe.bed.rx == _W1_TX
    layout["properties"][_W1_TX] = ["write"]
    layout["properties"][_W1_RX] = ["indicate"]
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, LunioSmart)
    assert recipe.bed.rx is None


@pytest.mark.parametrize("rx", [_W1_RX, _W1_RX.upper()])
async def test_duplicate_notify_stays_on_first_service_for_later_samples(rx: str) -> None:
    scenario, layout = wire_inputs.case(_MIXED)
    nordic, fee9 = layout["services"]
    layout["services"] = {fee9: [rx], nordic: [_N1_TX, rx]}
    layout["service_scoped"] = True
    del layout["properties"][_W1_RX]  # Inherit the default notify role.
    case = await wire_snapshot.capture_scenario(scenario, layout, family="luniosmart")
    assert case["receiver"] == "model"
    assert set(case["gatt_services"].values()) == {fee9}
    assert [event[3:5] for event in case["device"][:2]] == [
        [_W1_RX, "6e20"],
        [_W1_RX, "0903010200019e6e200a01030302632f33"],
    ]
    assert case["published"][-1][-1][_ANGLE] == {"position": 2, "angle": 46}


def test_reconnected_leg_sample_keeps_the_last_delivered_position() -> None:
    bed, notify = LunioSmart(_N1_TX, _N1_RX, b"\x00"), Mock()

    def connect(at: int) -> None:
        bed.respond("subscribe", _N1_RX, b"", at, notify)
        bed.respond("write", _N1_TX, b"\x00", at, notify)
        bed.respond("write", _N1_TX, bytes.fromhex("6e200d080301380b110c223861"), at, notify)
        bed.respond("before", "-", b"", at, notify)

    connect(0)
    for at in (0, 500):
        bed.respond("write", _N1_TX, bytes.fromhex("6e01002796"), at, notify)
    bed.respond("disconnect", "-", b"", 550, notify)
    connect(600)
    notify.assert_called_with(_N1_RX, bytes.fromhex("0903010200019e6e200a01030302632e32"))


def test_query_calendar_and_release_are_required_in_order() -> None:
    bed, notify = LunioSmart(_N1_TX, _N1_RX, b"\x00"), Mock()

    def send(packet: str) -> None:
        bed.respond("write", _N1_TX, bytes.fromhex(packet), 0, notify)

    with pytest.raises(ValueError, match="Unexpected"):
        send("00")
    bed.respond("subscribe", _N1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup query"):
        send("6e02010071")
    send("00")
    with pytest.raises(ValueError, match="calendar"):
        send("6e01002493")
    send("6e200d080301380b110c223861")  # V-clock-2
    assert bed.clock == datetime(2026, 11, 17, 12, 34, 56)
    notify.assert_called_once_with(_N1_RX, b"\x6e\x20")
    with pytest.raises(ValueError, match="key frame"):
        send("6e01012494")  # Valid sum, no side selector in this app.
    with pytest.raises(ValueError, match="Unknown"):
        send("6e01002897")
    for key in ("6e01002493", "6e01002b9a"):
        send(key)
        with pytest.raises(ValueError, match="checksum"):
            send("6e01006edc")
        with pytest.raises(ValueError, match="not released"):
            send("6e01002594")
        with pytest.raises(ValueError, match="not released"):
            bed.respond("before", "-", b"", 100, notify)
        send(_RELEASE)
        bed.respond("before", "-", b"", 200, notify)
    assert (
        bed.intended(
            "fault:link_loss",
            "ConnectionError",
            "Lunio Smart+ physical session changed",
            declared=True,
        )
        is None
    )


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    data = wire_store.load(family="luniosmart")
    case = data["scenarios"][sid]
    delta = case["info"]["second"]["commands"] if instant else {}
    return dict(wire_contract.ordered(case["commands"], delta)), wire_contract.timeline(
        case, data["chars"], instant, write_ms=7
    )


def _samples(stream: Timeline, command: str) -> list[tuple[int, str, int]]:
    samples = []
    for n, (at, trigger, kind, _, frame, _) in enumerate(stream.device, 1):
        if not isinstance(trigger, int):
            continue
        op = stream.operations[trigger - 1]
        if op.command != command:
            continue
        assert op.payload.hex() != _RELEASE and kind == "notify" and at == op.at_ms + 7
        [value] = [
            value
            for t, index, channel, key, value in stream.published
            if (t, index, channel, key) == (at, n, "diagnostic", "observations")
        ]
        assert value[_ANGLE]["position"] == 1
        samples.append((op.at_ms, frame, value[_ANGLE]["angle"]))
    return samples


@pytest.mark.parametrize("sid", _ROUTES)
@pytest.mark.parametrize("instant", [0, 1])
def test_calendar_controls_and_moving_angles_on_each_route(sid: str, instant: int) -> None:
    rows, stream = _capture(sid, instant)
    tx, rx = _ROUTES[sid]
    query = "00" if sid == "luniosmart:S1" else "6e02010071"
    clock = ("6e200d080301380102030405ee", "6e200d08030138071002133843")[instant]
    assert all(
        op.characteristic == rx
        if op.kind == "notify"
        else op.characteristic == tx and op.kind is (sid == _MIXED)
        for op in stream.operations
    )
    assert all(event[3] == rx for event in stream.device if event[2] == "notify")

    def writes(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload.hex())
            for op in stream.operations
            if op.command == name
        ]

    assert writes("connect") == [(0, ""), (100, query), (207, clock)]
    assert stream.device[:2] == [
        [0, 1, "notify", rx, "6e20", 0],
        [214, "before:head_up", "notify", rx, "0903010200019e6e200a01030302632f33", 0],
    ]
    assert stream.published[:2] == [
        [0, 1, "diagnostic", "observations", {}],
        [
            214,
            2,
            "diagnostic",
            "observations",
            {"deviceWhiteLedStatusEvent": True, _ANGLE: {"position": 2, "angle": 47}},
        ],
    ]
    for name, key in (
        ("head_up", "6e01002493"),
        ("head_down", "6e01002594"),
        ("feet_up", "6e01002695"),
        ("feet_down", "6e01002796"),
    ):
        assert writes(name) == [(i * 107, key) for i in range(10)] + [(1170, _RELEASE)]
    assert _samples(stream, "head_up") == [
        (214, "6e200a01030201ff43e1", 67),
        (749, "6e200a01030201ff44e2", 68),
    ]
    for name, key in (
        ("preset_flat", "6e010031a0"),
        ("preset_zero_g", "6e010045b4"),
        ("preset_anti_snore", "6e010046b5"),
        ("memory_recall_1", "6e01002e9d"),
        ("memory_program_1", "6e01002b9a"),
    ):
        assert writes(name) == [(100, key), (207, _RELEASE)]
    for name, end, count, releases, angles in (
        ("lease:expire", 2000, 19, [2100], [67, 66, 65, 64]),
        ("lease:stop", 1375, 13, [1475, 1582], [64, 63, 62]),
    ):
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        assert writes(name) == [(107 * i, "6e01002594") for i in range(count)] + [
            (t, _RELEASE) for t in releases
        ]
        assert [(t - row["at_ms"], angle) for t, _, angle in _samples(stream, name)] == [
            (535 * i, a) for i, a in enumerate(angles)
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_disconnect_during_motion_requires_new_subscription_query_and_calendar(
    instant: int,
) -> None:
    rows, stream = _capture(_MIXED, instant)
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "ConnectionError"
    assert [
        (op.at_ms - fault["at_ms"], op.payload.hex())
        for op in stream.operations
        if op.command == "fault:link_loss"
    ] == [(107 * i, "6e01002493") for i in range(7)]
    assert [sample[2] for sample in _samples(stream, "fault:link_loss")] == [62, 63]
    assert stream.device[-5] == [
        fault["at_ms"] + 650,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    reconnect = "reconnect:fault:link_loss"
    assert rows[reconnect]["at_ms"] == fault["at_ms"] + 849
    assert rows[reconnect]["handles"] == [[258, _N1_TX], [260, _W1_RX]]
    assert [op.payload.hex() for op in stream.operations if op.command == reconnect] == [
        "",
        "6e02010071",
        ("6e200d0803013801020304240d", "6e200d08030138071002141b27")[instant],
    ]
    assert stream.published[-4][-1] == {}
    assert [
        op.payload.hex() for op in stream.operations if op.command == "recovered:foot_down"
    ] == ["6e01002796"] * 10 + [_RELEASE]
    assert stream.device[-1][-1] == 1
    assert stream.published[-1][-1][_ANGLE] == {"position": 2, "angle": 46}


def test_replay_detects_stale_motor_angle() -> None:
    data = wire_store.load(family="luniosmart")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(data, ["luniosmart"], require_full=True)) == {}
        events = data["scenarios"]["luniosmart"]["info"]["device"]
        events[3][4] = events[2][4]
        failures = runner.run(wire_snapshot.replay(data, ["luniosmart"], require_full=True))
    assert "published" in failures["luniosmart"]
