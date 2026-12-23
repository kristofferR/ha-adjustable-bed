"""Super Colchones 1.0.2 action vectors and synthetic diagnostic observations."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest
from homeassistant.exceptions import HomeAssistantError

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.super_colchones import build
from tests.super_colchones_vectors import FIXTURES, WIRE

_APP = "super_colchones"
_MIXED = "super_colchones:afeg350:n1_w1"
_FRAMED = "super_colchones:afeg302:w1"
_AGAIN = "reconnect:fault:link_loss"
_OBSERVATIONS = "super_colchones_observations"
_ANGLE = "deviceVersionOneMotorAngleEvent"
_CLOCK = "deviceCharacteristicsSubscriptionClockEvent"
_LIGHT = "deviceCharacteristicsSubscriptionLightEvent"
_LED = "deviceWhiteLedStatusEvent"
_GATT = {
    row["name"].removeprefix("bleServiceUUID").lower().replace("nordic", "n1"): row
    for row in json.loads((FIXTURES / "gatt.json").read_text())
}
_COMMON = {
    "preset_flat": "MotorReset",
    "preset_anti_snore": "AntiSnoring",
    "preset_zero_g": "ZeroGravity",
    "memory_recall_1": "MemoryPosition1",
    "memory_program_1": "MemoryPosition1-long",
    "button:super_colchones_massage_head": "MassageHeadInstensityStrengthen",
    "button:super_colchones_save_anti_snore": "AntiSnoring-long",
    "button:super_colchones_save_zero_gravity": "ZeroGravity-long",
}
_AFEG350 = {
    "lights_toggle": "BedLight",
    "massage_off": "MassageModeAllOff",
    "memory_recall_2": "MemoryPosition2",
    "memory_program_2": "MemoryPosition2-long",
    "massage_timer_10": "Massage10MinuteTimer",
    "massage_timer_20": "Massage20MinuteTimer",
    "massage_timer_30": "Massage30MinuteTimer",
    "button:super_colchones_massage_foot": "MassageFootInstensityStrengthen",
    "button:super_colchones_massage_mode": "MassageModeChange",
    "button:super_colchones_sleep_assist": "CoaxingSleepMode",
    "button:super_colchones_save_sleep_assist": "CoaxingSleepMode-long",
}
_PROBES = {"lumbar_up", "lumbar_down", "lights_toggle", "massage_off"}
_DETAIL = "Choose a control supported by the selected Super Colchones product."


def _route(sid: str) -> Route:
    case, layout = wire_inputs.case(sid)
    return Route(
        _APP, case.protocol_variant, "unrelated", layout, case.entry_data, case.receiver_options
    )


def test_receiver_enforces_session_product_refresh_and_release() -> None:
    route = _route(_FRAMED)
    assert build(replace(route, variant="afeg350")) is None
    assert build(replace(route, variant="other", entry_data={})) is None
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    tx, rx = (_GATT["w1"][key].lower() for key in ("write", "notify_candidate"))

    def write(frame: str, at: int = 0) -> None:
        bed.respond("write", tx, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="GATT"):
        write("6e02010071")
    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="in order"):
        write("6e08010178")
    write("6e02010071")
    write("6e08010178")
    with pytest.raises(ValueError, match="incomplete"):
        bed.respond("before", "-", b"", 0, notify)
    write("6e0a000179")
    notify.assert_called_once_with(rx, bytes.fromhex("6e09010078"))
    for frame in ("24", "6e01002492", "6e02012495"):
        with pytest.raises(ValueError, match="P1"):
            write(frame)
    for frame in ("6e01003fae", "6e01003cab", "6e01002f9e", "6e01005fce"):
        with pytest.raises(ValueError, match="unavailable"):
            write(frame)
    write("6e01002493", 100)
    with pytest.raises(ValueError, match="refresh"):
        write("6e01002493", 199)
    with pytest.raises(ValueError, match="refresh"):
        write("6e01002594", 200)
    with pytest.raises(ValueError, match="STOP"):
        write("6e010031a0", 200)
    with pytest.raises(ValueError, match="missing"):
        bed.respond("before", "-", b"", 200, notify)
    write("6e01002493", 200)
    write("6e01006edd", 207)
    bed.respond("before", "-", b"", 208, notify)
    assert bed.intended("lumbar_up", "ServiceValidationError", _DETAIL, declared=False)
    assert not bed.intended("lumbar_up", "ServiceValidationError", _DETAIL, declared=True)
    assert not bed.intended("head_up", "ServiceValidationError", _DETAIL, declared=False)
    assert not bed.intended("lumbar_up", "ServiceValidationError", "changed", declared=False)
    assert not bed.intended("lumbar_up", "ValueError", _DETAIL, declared=False)
    other = build(_route(_MIXED))
    assert other and not other.bed.intended(
        "lumbar_up", "ServiceValidationError", _DETAIL, declared=False
    )


def test_route_loss_requires_a_delivered_head_tick() -> None:
    recipe = build(_route(_MIXED))
    assert recipe
    bed, notify = recipe.bed, Mock()
    tx = _GATT["n1"]["write"]
    rx = _GATT["w1"]["notify_candidate"].lower()
    detail = "The Super Colchones connection or product changed. Reconnect and try again."
    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", _GATT["w1"]["write"].lower(), bytes.fromhex("6e02010071"), 7, notify)
    for at, frame in ((7, "6e02010071"), (14, "6e08010178"), (21, "6e0a000179")):
        bed.respond("write", tx, bytes.fromhex(frame), at, notify)
    with pytest.raises(ValueError, match="P1"):
        bed.respond("write", tx, b"\x24", 128, notify)
    bed.respond("write", tx, bytes.fromhex("6e01002493"), 128, notify)
    assert not bed.intended("fault:link_loss", "HomeAssistantError", detail, declared=True)
    bed.respond("disconnect", "-", b"", 171, notify)
    assert bed.intended("fault:link_loss", "HomeAssistantError", detail, declared=True)
    assert not bed.intended("fault:link_loss", "HomeAssistantError", "changed", declared=True)
    assert not bed.intended("fault:link_loss", "HomeAssistantError", detail, declared=False)
    assert not bed.intended("after_reconnect:head", "HomeAssistantError", detail, declared=True)
    with pytest.raises(ValueError, match="GATT"):
        bed.respond("write", tx, bytes.fromhex("6e01006edd"), 221, notify)


async def test_write_without_response_alone_does_not_select_a_writer() -> None:
    case, layout = wire_inputs.case(_APP)
    layout["properties"][_GATT["n1"]["write"]] = ["write-without-response"]
    assert build(replace(_route(_APP), layout=layout)) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    controller = await wire_snapshot._build(case, wire_snapshot.FakeClient(recorder, layout, {}))
    with pytest.raises(HomeAssistantError) as exc:
        await controller.start_notify()
    assert str(exc.value) == (
        "Super Colchones needs a supported writable Bluetooth service and a notification characteristic."
    )
    assert not recorder.operations and not recorder.device


def _run(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("interrupted_writes")
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    return commands, wire_contract.timeline(case, data["chars"], instant, write_ms=7)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid",
    [
        _APP,
        _MIXED,
        *(f"{_APP}:{product}:{key}" for product in ("afeg302", "afeg350") for key in _GATT),
    ],
)
def test_each_selected_action_matches_its_frozen_vector_and_timing(sid: str, instant: int) -> None:
    commands, run = _run(sid, instant)
    route = "n1" if sid == _APP else sid.split(":")[-1]
    afeg350 = "afeg350" in sid
    tx = _GATT[route.split("_")[0]]["write"].lower()
    rx = _GATT[route.split("_")[-1]]["notify_candidate"].lower()
    prefix = "raw-" if route == "n1" else "framed-"
    vectors = {
        row["id"].removeprefix(prefix).removeprefix("deviceFunctionItem"): bytes.fromhex(
            row["expected_bytes"]
        ).hex()
        for row in WIRE
        if row["id"].startswith(prefix)
    }
    assert len(vectors) == 29
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in run.operations:
        if op.kind == "notify":
            assert op.command in {"connect", _AGAIN} and op.characteristic == rx
        else:
            assert op.kind is (sid == _MIXED) and op.characteristic == tx
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert writes["connect"] == [
        (0, ""),
        (0, vectors["connect exit limit"]),
        (7, vectors["query clock capability"]),
        (14, vectors["query light capability"]),
    ]
    assert run.device[0] == [14, 3, "notify", rx, "6e09010078", 0]
    assert [14, 1, "state", _OBSERVATIONS, {_CLOCK: True}] in run.published
    if afeg350:
        assert run.device[1] == [21, 4, "notify", rx, "6e0e00037f", 0]
        assert [21, 2, "state", _OBSERVATIONS, {_CLOCK: True, _LIGHT: True}] in run.published
        for minutes in (10, 20, 30):
            at = commands[f"massage_timer_{minutes}"]["at_ms"]
            assert any(
                row[0] == at + 7 and row[2:] == ["state", "massage_timer", minutes]
                for row in run.published
            )
    else:
        assert all(event[4] != "6e0e00037f" for event in run.device)
        assert not (_AFEG350.keys() - _PROBES) & commands.keys()
        for name in _PROBES:
            row = commands[name]
            assert row["error"] == "ServiceValidationError" and row["detail"] == _DETAIL
            assert row["intended"] and "expect" not in row["call"] and not writes[name]

    actions = _COMMON | (_AFEG350 if afeg350 else {})
    for name, vector in actions.items():
        assert writes[name] == [(0, vectors[vector])]
    stop = vectors["STOP"]
    assert writes["stop_all"] == [(0, stop)]
    axes = [("back", "head", "Head"), ("legs", "foot", "Foot")]
    if afeg350:
        axes.append(("lumbar", "lumbar", "Lumber"))
    for motor, control, source in axes:
        for direction, action in (("up", "open"), ("down", "close")):
            frame = vectors[source + direction.title()]
            burst = [(t, frame) for t in range(100, 1001, 100)] + [(1007, stop)]
            assert writes[f"{motor}_{direction}"] == burst
            assert writes[f"cover:{motor}_{action}"] == burst
            assert writes[f"hold_{control}_{direction}"] == burst
    # One timeline lands the final tick exactly on the deadline. It settles before STOP.
    for end, deadline, count in (("expire", 2000, 19 if afeg350 else 20), ("stop", 1375, 13)):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline and row["before_release"] == count
        assert writes[name] == [(100 * n, vectors["HeadUp"]) for n in range(1, count + 1)] + [
            (max(deadline, 100 * count + 7), stop)
        ]
    assert commands["release:early"]["status"] == "no_writes" and not writes["release:early"]


@pytest.mark.parametrize("instant", [0, 1])
def test_mixed_service_feedback_and_link_ownership(instant: int) -> None:
    commands, run = _run(_MIXED, instant)
    tx = _GATT["n1"]["write"]
    rx = _GATT["w1"]["notify_candidate"].lower()
    lost, fresh = commands["fault:link_loss"], commands[_AGAIN]
    assert lost["intended"] and lost["elapsed_ms"] == 200
    assert fresh["at_ms"] == lost["at_ms"] + 200
    assert fresh["handles"] == [[258, tx], [260, _GATT["w1"]["write"].lower()], [261, rx]]
    assert [op.payload.hex() for op in run.operations if op.command == "fault:link_loss"] == ["6e01002493"]
    assert [op.payload.hex() for op in run.operations if op.command == _AGAIN] == [
        "",
        "6e02010071",
        "6e08010178",
        "6e0a000179",
    ]
    drop = [lost["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    assert [drop[0], run.device.index(drop) + 1, "state", _OBSERVATIONS, {}] in run.published
    assert [
        drop[0],
        run.device.index(drop) + 1,
        "state",
        "massage_timer",
        "unknown",
    ] in run.published

    def observation(name: str, request: str, reply: str, link: int = 0) -> dict:
        for i, (at, trigger, kind, uuid, data, subscription) in enumerate(run.device, 1):
            if data != reply:
                continue
            op = run.operations[trigger - 1]
            if op.command == name:
                assert (at, kind, uuid, subscription) == (op.at_ms + 7, "notify", rx, link)
                assert op.payload.hex() == request
                if name.startswith("lease:") and request == "6e01002493":
                    assert op.at_ms == commands[name]["at_ms"] + 400
                assert [at, i, "state", "super_colchones_product", "AFEG350"] in run.published
                return next(
                    row[4] for row in run.published if row[:4] == [at, i, "state", _OBSERVATIONS]
                )
        pytest.fail(f"no {reply} for {name}")

    assert observation("head_up", "6e01002493", "6e90352356")[_ANGLE] == {"no": 1, "status": 1, "angle": 35}
    assert observation("head_up", "6e01006edd", "6e90342d5f")[_ANGLE] == {"no": 1, "status": 0, "angle": 45}
    assert observation("lease:expire", "6e01002493", "6e90352659")[_ANGLE] == {
        "no": 1,
        "status": 1,
        "angle": 38,
    }
    assert observation("lease:expire", "6e01006edd", "6e90343668")[_ANGLE]["angle"] == 54
    assert observation("lease:stop", "6e01002493", "6e9035396c")[_ANGLE] == {
        "no": 1,
        "status": 1,
        "angle": 57,
    }
    assert observation("lease:stop", "6e01006edd", "6e90344375")[_ANGLE]["angle"] == 67
    assert observation("lights_toggle", "6e01003cab", "6e200903010200019e")[_LED] is True
    assert observation(_AGAIN, "6e08010178", "6e09010078", 1) == {_CLOCK: True}
    assert observation(_AGAIN, "6e0a000179", "6e0e00037f", 1) == {_CLOCK: True, _LIGHT: True}
    assert observation("after_reconnect:head", "6e01002594", "6e90364478", 1)[_ANGLE]["angle"] == 68
    assert observation("after_reconnect:head", "6e01006edd", "6e90343a6c", 1)[_ANGLE]["angle"] == 58
    assert observation("after_reconnect:light", "6e01003cab", "6e200903010300009e", 1)[_LED] is False


async def test_replay_rejects_stale_light_feedback_on_the_new_link() -> None:
    data = wire_store.load(family=_APP)
    assert not await wire_snapshot.replay(data, [_MIXED], require_full=True)
    last = data["scenarios"][_MIXED]["info"]["device"][-1]
    assert last[4] == "6e200903010300009e"
    last[4] = "6e200903010200019e"
    failures = await wire_snapshot.replay(data, [_MIXED], require_full=True)
    assert "published" in failures[_MIXED]
