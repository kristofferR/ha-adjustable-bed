"""MLILY Remote 1.0.1 product, side, session and alarm wire evidence."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.mlily_remote import Remote, build
from scripts.wire_contract import Timeline

_DOUBLE = "mlily_remote:ms600:w1:double"
_SINGLE = "mlily_remote:ms600:w1"
_NORDIC = "mlily_remote:ms600:n1"
_TX = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_ENDPOINTS = {
    "n1": ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    "w1": (_TX, _RX),
    "w2": ("d44bc439-abfd-45a2-b575-925416129622", "d44bc439-abfd-45a2-b575-925416129611"),
    "w3": ("0000ffe2-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb"),
    "w4": ("0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb"),
    "w5": ("00000002-3c17-d293-8e48-14fe2e4da212", "00000003-3c17-d293-8e48-14fe2e4da212"),
}
_SYNC = {
    "ms200": ("6e200d0803013801020304260f", "6e200d08030138071002141d29"),
    "ms300": ("6e200d08030138010203042912", "6e200d0803013807100214202c"),
    "ms300_sh": ("6e200d08030138010203042912", "6e200d0803013807100214202c"),
    "ms600": ("6e200d08030138010203043720", "6e200d08030138071002142e3a"),
    "powercool": ("6e200d0803013801020304240d", "6e200d08030138071002141b27"),
}
_CALENDAR = ("6e200d080301380102030405ee", "6e200d08030138071002133843")
_LEFT = "6e01002493"
_RIGHT = "6e01012494"
_STOP = "6e01006edd"
_RIGHT_STOP = "6e01016ede"
_MOTOR = "deviceVersionOneMotorAngleEvent"
_CLOCK = "deviceCharacteristicsSubscriptionClockEvent"
_NO_MODE = "This product has no alarm mode choices"


@pytest.fixture(scope="module")
def mlily() -> dict:
    return wire_store.load(family="mlily_remote")


def _capture(snapshot: dict, sid: str, instant: int) -> tuple[dict, Timeline]:
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == (["clock", "alarm"] if ":ms600:" in sid else ["clock"])
    delta = info["second"]["commands"] if instant else {}
    return dict(wire_contract.ordered(case["commands"], delta)), wire_contract.timeline(
        case, snapshot["chars"], instant, write_ms=7
    )


def _writes(rows: dict, stream: Timeline, name: str) -> list[tuple[int, str]]:
    return [
        (op.at_ms - rows[name]["at_ms"], op.payload.hex())
        for op in stream.operations
        if op.command == name and op.payload
    ]


def _held(key: str, stop: str = _STOP, count: int = 10) -> list[tuple[int, str]]:
    return [(i * 100, key) for i in range(1, count + 1)] + [((count + 1) * 100, stop)]


def _publication(stream: Timeline, name: str, tick: int, frame: str, *, link: int = 0) -> dict:
    ordinal, op = [
        (n, o) for n, o in enumerate(stream.operations, 1) if o.command == name and o.payload
    ][tick - 1]
    rx = [o.characteristic for o in stream.operations if o.kind == "notify"][link]
    event = [op.at_ms + 7, ordinal, "notify", rx, frame, link]
    index = stream.device.index(event) + 1
    state = {}
    for at, ref, kind, key, value in stream.published:
        if ref == index and at == event[0] and kind == "state":
            state.setdefault(key, value)
    return state


def _receiver(sid: str) -> Remote:
    case, layout = wire_inputs.case(sid)
    route = Route(
        case.bed_type, case.protocol_variant, "a different label", layout, case.entry_data
    )
    assert build(replace(route, variant="none")) is None
    assert build(replace(route, bed_type="other")) is None
    assert build(replace(route, entry_data={"product_type": "both"})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Remote)
    return recipe.bed


def test_receiver_requires_product_specific_keys_and_same_side_release_before_next_call() -> None:
    bed, notify = _receiver(_DOUBLE), Mock()
    now = 0

    def write(hex_data: str) -> None:
        nonlocal now
        now += 100
        bed.respond("write", _TX, bytes.fromhex(hex_data), now, notify)

    with pytest.raises(ValueError, match="GATT"):
        bed.respond("subscribe", _TX, b"", 0, notify)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup"):
        write("6e08010178")
    write("6e02010071")
    write("6e08010178")
    with pytest.raises(ValueError, match="record"):
        write("6e0d20080301380102030405ee")
    write(_CALENDAR[0])
    with pytest.raises(ValueError, match="checksum"):
        write("6e01012493")
    with pytest.raises(ValueError, match="side"):
        write("6e01022495")
    with pytest.raises(ValueError, match="unavailable"):
        write("6e01002998")
    write(_RIGHT)
    with pytest.raises(ValueError, match="Missing MLILY STOP"):
        bed.respond("before", "-", b"", now, notify)
    with pytest.raises(ValueError, match="other side"):
        write(_STOP)
    with pytest.raises(ValueError, match="changed"):
        write(_LEFT)
    with pytest.raises(ValueError, match="before MLILY STOP"):
        write("6e052c009f")
    write(_RIGHT_STOP)
    bed.respond("before", "-", b"", now, notify)
    with pytest.raises(ValueError, match="record"):
        write("6e06012ea3")
    write("6e052c009f")
    with pytest.raises(ValueError, match="countdown"):
        bed.respond("before", "-", b"", now, notify)
    with pytest.raises(ValueError, match="high countdown"):
        write(_LEFT)
    with pytest.raises(ValueError, match="wake"):
        write("6e060159ce")
    write("6e06012ea3")
    notify.assert_called_with(_RX, bytes.fromhex("6e07010177"))
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "MLILY Remote BLE session changed", declared=True
    )
    assert not bed.intended("alarm:set", "ValueError", _NO_MODE, declared=True)
    single = _receiver("mlily_remote")
    assert single.intended("alarm:set", "ValueError", _NO_MODE, declared=True)
    assert not single.intended("alarm:set", "ValueError", _NO_MODE, declared=False)
    assert not single.intended("alarm:set", "ValueError", "different", declared=True)
    assert not single.intended("alarm:cancel", "ValueError", _NO_MODE, declared=True)
    assert not single.intended(
        "back_up", "ValueError", "Action unavailable for this MLILY Remote product", declared=False
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "product", "transport"),
    [
        ("mlily_remote", "ms200", "w1"),
        (_DOUBLE, "ms600", "w1"),
        *((f"mlily_remote:{model}:{link}", model, link) for model in _SYNC for link in _ENDPOINTS),
    ],
)
def test_per_product_clock_controls_and_moving_angle_reports(
    mlily: dict, sid: str, product: str, transport: str, instant: int
) -> None:
    rows, stream = _capture(mlily, sid, instant)
    tx, rx = _ENDPOINTS[transport]
    subscriptions = []
    for op in stream.operations:
        if op.payload:
            assert op.kind is (sid == _DOUBLE) and op.characteristic == tx
        else:
            assert op.characteristic == rx
            subscriptions.append((op.command, op.kind))
    expected = [("connect", "notify")]
    if sid == _DOUBLE:
        expected.append(("reconnect:fault:link_loss", "notify"))
    assert subscriptions == [*expected, ("session:unsubscribe", "unnotify")]
    assert stream.operations[0].at_ms == 0
    raw = transport == "n1"
    start = ("00", "01") if raw else ("6e02010071", "6e08010178")
    assert _writes(rows, stream, "connect") == [
        (100, start[0]),
        (200, start[1]),
        (300, _CALENDAR[instant]),
    ]
    announced = _publication(stream, "connect", 2, "6e09010078")
    assert announced["mlily_remote_events"] == {_CLOCK: None}
    assert announced["mlily_remote_model"].lower().replace("-", "_") == product
    assert _writes(rows, stream, "sync_clock") == [(93, _SYNC[product][instant])]
    up, stop = ("24", "6e") if raw else (_LEFT, _STOP)
    for name in ("back_up", "cover:back_open", "hold_mlily_remote_HeadUp"):
        assert _writes(rows, stream, name) == _held(up, stop)
    for tick, literal, angle in (
        (1, "6e90352600", 38),
        (5, "6e90352a00", 42),
        (10, "6e90352f00", 47),
    ):
        state = _publication(stream, "back_up", tick, literal)
        assert state["mlily_remote_events"][_MOTOR] == {"no": 1, "status": 1, "angle": angle}
    assert _writes(rows, stream, "stop:back_open") == [*_held(up, stop, 2), (400, stop)]
    assert _writes(rows, stream, "lease:expire") == _held(up, stop, 19)
    assert _writes(rows, stream, "lease:stop") == [*_held(up, stop, 13), (1500, stop)]
    for name, count, ended in (("lease:expire", 19, 2000), ("lease:stop", 13, 1375)):
        row = rows[name]
        assert (row["before_release"], row["ended_ms"]) == (count, ended)
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream",
            1200,
            800,
        )
    if product == "ms600":
        assert _writes(rows, stream, "head_up") == _held("41" if raw else "6e010041b0", stop)
        assert _writes(rows, stream, "cover:lumbar_open") == _held(
            "3f" if raw else "6e01003fae", stop
        )
        assert (
            _publication(stream, "head_up", 5, "6e90310e00")["mlily_remote_events"][_MOTOR]["no"]
            == 0
        )
        assert (
            _publication(stream, "cover:lumbar_open", 5, "6e903d0a00")["mlily_remote_events"][
                _MOTOR
            ]["no"]
            == 3
        )
        assert _writes(rows, stream, "alarm:set") == [
            (0, ("6e052c009f", "6e055900cc")[instant]),
            (100, "6e06012ea3"),
        ]
        saved = _publication(stream, "alarm:set", 2, "6e07010177")
        assert saved["mlily_remote_alarm"] == {"hour": 8, "minute": 5, "mode": "MemoryPosition1"}
        assert "deviceAddAlarmSuccessEvent" in saved["mlily_remote_events"]
        assert _writes(rows, stream, "alarm:cancel") == [(93, "6e05000073"), (193, "6e06000074")]
        cleared = _publication(stream, "alarm:cancel", 2, "6e07010278", link=int(sid == _DOUBLE))
        assert "deviceCancelAlarmSuccessEvent" in cleared["mlily_remote_events"]
        assert cleared["mlily_remote_alarm"] == {}
    else:
        for name in ("head_up", "head_down", "alarm:set"):
            assert rows[name]["error"] == "ValueError" and rows[name]["intended"]
            assert rows[name]["detail"] == (
                _NO_MODE
                if name == "alarm:set"
                else "Action unavailable for this MLILY Remote product"
            )
            assert not _writes(rows, stream, name)


@pytest.mark.parametrize("instant", [0, 1])
def test_model_specific_moves_saves_fan_labels_and_trigger(mlily: dict, instant: int) -> None:
    base, bt = _capture(mlily, "mlily_remote", instant)
    assert _writes(base, bt, "button:mlily_remote_loungeposition") == [(93, "6e010059c8")]
    assert _writes(base, bt, "button:mlily_remote_loungeposition_save") == [(3000, "6e010065d4")]
    assert "button:mlily_remote_bedlight" not in base
    ms, mt = _capture(mlily, "mlily_remote:ms300:w3", instant)
    assert _writes(ms, mt, "hold_mlily_remote_HeadAndFootUp") == _held("6e01002998")
    for payload, axis, angle in (("6e90352c00", 1, 44), ("6e90391700", 2, 23)):
        assert _publication(mt, "hold_mlily_remote_HeadAndFootUp", 5, payload)[
            "mlily_remote_events"
        ][_MOTOR] == {"no": axis, "status": 1, "angle": angle}
    assert _writes(ms, mt, "button:mlily_remote_antisnoring") == [(93, "6e010046b5")]
    assert ms["snore:trigger"]["detail"] == "Only the MS300-SH model has this snore setting"
    assert ms["snore:trigger"]["intended"] and not _writes(ms, mt, "snore:trigger")
    for layout, frame in (("n1", "46"), ("w3", "6e010046b5")):
        sh, st = _capture(mlily, f"mlily_remote:ms300_sh:{layout}", instant)
        assert _writes(sh, st, "snore:trigger") == [(0, frame)]
        assert _writes(sh, st, "button:mlily_remote_antisnoring") == [(93, frame)]
    cool, ct = _capture(mlily, "mlily_remote:powercool:w1", instant)
    assert "hold_mlily_remote_HeadAndFootUp" not in cool
    for minutes, frame in ((10, "6e01005fce"), (20, "6e010063d2"), (30, "6e010061d0")):
        name = f"massage_timer_{minutes}"
        fan = f"button:mlily_remote_cooling_massage{minutes}minutetimer"
        assert name not in cool and fan not in ms
        assert _writes(cool, ct, fan) == _writes(ms, mt, name) == [(93, frame)]
    assert _writes(cool, ct, "button:mlily_remote_cooling_massagemodealloff") == [
        (93, "6e01005ecd")
    ]
    advanced, at = _capture(mlily, _SINGLE, instant)
    assert _writes(advanced, at, "button:mlily_remote_tvposition") == [(93, "6e010058c7")]
    assert _writes(advanced, at, "button:mlily_remote_tvposition_save") == [(3000, "6e010064d3")]
    assert _writes(advanced, at, "button:mlily_remote_massagelumbarinstensitystrengthen") == [
        (93, "6e0100e04f")
    ]
    assert _writes(advanced, at, "memory_program_3") == [(3000, "6e01002d9c")]
    assert _writes(advanced, at, "memory_recall_3") == [(93, "6e0100309f")]


@pytest.mark.parametrize("instant", [0, 1])
def test_right_motion_rebinds_after_loss_and_preserves_the_acknowledged_alarm(
    mlily: dict, instant: int
) -> None:
    rows, stream = _capture(mlily, _DOUBLE, instant)
    for sid in (_NORDIC, _SINGLE):
        single, other = _capture(mlily, sid, instant)
        denied = single["right:head"]
        assert denied["call"] == rows["right:head"]["call"]
        assert (denied["error"], denied["detail"]) == (
            "ValueError",
            "This bed has no sides. Leave out the side",
        )
        assert denied["intended"] and not _writes(single, other, "right:head")
    assert _writes(rows, stream, "right:head") == _held(_RIGHT, _RIGHT_STOP)
    assert (
        _publication(stream, "right:head", 5, "6e90352a00")["mlily_remote_events"][_MOTOR]["angle"]
        == 42
    )
    fault = rows["fault:link_loss"]
    assert fault["call"] == rows["right:head"]["call"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "MLILY Remote BLE session changed",
        200,
    )
    assert _writes(rows, stream, "fault:link_loss") == [(100, _RIGHT)]
    assert [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device
    name = "reconnect:fault:link_loss"
    assert rows[name]["at_ms"] == fault["at_ms"] + 200
    assert rows[name]["handles"] == [[258, _TX], [259, _RX]]
    assert _writes(rows, stream, name) == [
        (100, "6e02010071"),
        (200, "6e08010178"),
        (300, ("6e200d080301380102030504ee", "6e200d08030138071002143743")[instant]),
    ]
    restored = _publication(stream, name, 2, "6e09010078", link=1)
    assert restored["mlily_remote_events"] == {_CLOCK: None}
    assert restored["mlily_remote_alarm"] == {"hour": 8, "minute": 5, "mode": "MemoryPosition1"}
    assert _writes(rows, stream, "after_reconnect:right") == _held("6e01012595", _RIGHT_STOP)
    down = _publication(stream, "after_reconnect:right", 10, "6e90352600", link=1)
    assert down["mlily_remote_alarm"] == restored["mlily_remote_alarm"]
    for action, at, frame in (
        ("save", 3000, "6e01012d9d"),
        ("flat", 93, "6e010131a1"),
        ("recall", 93, "6e010130a0"),
        ("light", 93, "6e01013cac"),
        ("zone", 93, "6e0101e050"),
    ):
        assert _writes(rows, stream, f"right:{action}") == [(at, frame)]
    assert (
        _publication(stream, "right:flat", 1, "6e90350000", link=1)["mlily_remote_events"][_MOTOR][
            "angle"
        ]
        == 0
    )
    assert (
        _publication(stream, "right:recall", 1, "6e90352600", link=1)["mlily_remote_events"][_MOTOR]
        == down["mlily_remote_events"][_MOTOR]
    )
    assert _writes(rows, stream, "left:head") == _held(_LEFT)
    assert (
        _publication(stream, "left:head", 5, "6e90354600", link=1)["mlily_remote_events"][_MOTOR][
            "angle"
        ]
        == 70
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_countdown_crosses_midnight_without_a_side_or_repeat_field(
    mlily: dict, instant: int
) -> None:
    rows, stream = _capture(mlily, _DOUBLE, instant)
    # At the first instant these are +1, +1440 and +1439 minutes.
    for name, minute, mode, low, high in (
        (
            "alarm:next",
            6,
            "ZeroGravity",
            ("6e05010074", "6e052e00a1"),
            ("6e060045b9", "6e060045b9"),
        ),
        (
            "alarm:equal",
            5,
            "MemoryPosition2",
            ("6e05a00013", "6e052d00a0"),
            ("6e06052fa8", "6e06002fa3"),
        ),
        (
            "alarm:previous",
            4,
            "TVPosition",
            ("6e059f0012", "6e052c009f"),
            ("6e060558d1", "6e060058cc"),
        ),
    ):
        assert _writes(rows, stream, name) == [(93, low[instant]), (193, high[instant])]
        assert _publication(stream, name, 2, "6e07010177", link=1)["mlily_remote_alarm"] == {
            "hour": 3,
            "minute": minute,
            "mode": mode,
        }
    assert _publication(stream, "left:head", 10, "6e90354b00", link=1)["mlily_remote_alarm"] == {
        "hour": 3,
        "minute": 4,
        "mode": "TVPosition",
    }
    assert _publication(stream, "alarm:cancel", 2, "6e07010278", link=1)["mlily_remote_alarm"] == {}


@pytest.mark.parametrize("instant", [0, 1])
def test_a_disabled_or_cancel_request_does_not_cover_an_enabled_alarm(
    mlily: dict, instant: int
) -> None:
    example = mlily["scenarios"][_SINGLE]
    assert not wire_contract.missing_time_controls(example)
    for change in (
        {"operation": "alarm_cancel"},
        {"enabled": False},
        {"enabled": 1},
        {"hour": None},
        {"minute": None},
    ):
        case = deepcopy(example)
        rows = case["info"]["second"]["commands"] if instant else case["commands"]
        data = rows["alarm:set"]["call"]["data"]
        for field, value in change.items():
            if value is None:
                del data[field]
            else:
                data[field] = value
        assert wire_contract.missing_time_controls(case) == {"alarm"}


def test_replay_needs_clock_capability_add_ack_and_moving_sample() -> None:
    snapshot = wire_store.load(family="mlily_remote")
    ms300 = "mlily_remote:ms300:w1"
    replacements = {
        _SINGLE: ("6e09010078", "6e0e00037f"),
        _NORDIC: ("6e07010177", "6e07010278"),
        ms300: ("6e90352a00", "6e90352b00"),
    }
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, list(replacements), require_full=True))
        for sid, (before, after) in replacements.items():
            events = snapshot["scenarios"][sid]["info"]["device"]
            next(event for event in events if event[4] == before)[4] = after
        failures = runner.run(wire_snapshot.replay(snapshot, list(replacements), require_full=True))
    assert "alarm:set" in failures[_SINGLE] and "alarm:cancel" in failures[_SINGLE]
    assert "published" in failures[_NORDIC] and "deviceAddAlarmSuccessEvent" in failures[_NORDIC]
    assert "published" in failures[ms300] and _MOTOR in failures[ms300]
