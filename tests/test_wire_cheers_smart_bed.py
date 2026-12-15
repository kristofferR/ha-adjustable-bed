"""CHEERS storage bed gestures from the P1 command tables."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.cheers_smart_bed import StorageBed, build

_APP = "cheers_smart_bed"
_OLD = f"{_APP}:storage_101"
_ACK = f"{_OLD}:write"
_FIVE = f"{_APP}:five_star"
_FIVE_ACK = f"{_FIVE}:write"
_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_TX = "0000fff3-0000-1000-8000-00805f9b34fb"
_INIT = "41542b415554483d313233343536"
_UP, _UP_RELEASE = "41542b494f323d30", "41542b494f323d31"
_DOWN, _DOWN_RELEASE = "41542b494f333d30", "41542b494f333d31"
_UNCONFIRMED = "Home Assistant could not confirm that the bed received Stop on the original Bluetooth connection."


def test_only_the_matched_output_can_release_a_press() -> None:
    bed = StorageBed(initialize=True, drop=True)
    notify = Mock()

    def send(frame: str) -> None:
        assert bed.respond("write", _TX, bytes.fromhex(frame), 1000, notify) == b""

    with pytest.raises(ValueError, match="initialization"):
        send(_UP)
    send(_INIT)
    for wrong in (_INIT, _UP + "00", _UP_RELEASE, "30"):
        with pytest.raises(ValueError, match="press"):
            send(wrong)
    send(_UP)
    for wrong in (_DOWN_RELEASE, _UP, _DOWN, _INIT):
        with pytest.raises(ValueError, match="matching directional release"):
            send(wrong)
    with pytest.raises(ValueError, match="Missing directional release"):
        bed.respond("before", "-", b"", 1200, notify)
    send(_UP_RELEASE)
    send(_DOWN)
    assert not bed.intended(
        "after_reconnect:blocked", "HomeAssistantError", _UNCONFIRMED, declared=True
    )
    bed.respond("disconnect", "-", b"", 1700, notify)
    with pytest.raises(ValueError, match="initialization"):
        send(_DOWN_RELEASE)
    send(_INIT)
    with pytest.raises(ValueError, match="stale release"):
        send(_DOWN_RELEASE)
    assert bed.intended(
        "after_reconnect:blocked", "HomeAssistantError", _UNCONFIRMED, declared=True
    )
    assert not bed.intended(
        "after_reconnect:blocked", "HomeAssistantError", "changed", declared=True
    )
    assert not bed.intended("hold_lift_up", "HomeAssistantError", _UNCONFIRMED, declared=True)
    notify.assert_not_called()


def test_exact_service_and_writer_properties() -> None:
    scenario, layout = wire_inputs.case(_APP)
    route = Route(_APP, None, "arbitrary", layout, scenario.entry_data)
    assert build(route)
    assert build(replace(route, entry_data={}))
    assert build(replace(route, entry_data={"product_type": "bed_movement"}))
    assert build(replace(route, variant="sofa")) is None
    assert build(replace(route, entry_data={"product_type": "sofa"})) is None
    assert build(replace(route, layout={"services": {_TX: [_TX]}})) is None
    assert build(replace(route, layout={"services": {_SERVICE: [_TX, _TX]}})) is None
    for props, available in (
        ({}, True),
        ({"*": []}, False),
        ({"*": ["write"], _TX: []}, False),
        ({"*": [], _TX: ["write"]}, True),
    ):
        candidate = replace(route, layout={**layout, "properties": props})
        assert (build(candidate) is not None) is available
    bed = StorageBed(initialize=False, drop=False)
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("write", _TX, _TX, bytes.fromhex(_UP), 0, Mock())
    with pytest.raises(ValueError, match="operation"):
        bed.respond("subscribe", _TX, b"", 0, Mock())
    with pytest.raises(ValueError, match="press"):
        bed.respond("write", _TX, bytes.fromhex(_INIT), 0, Mock())
    detail = "Contract Test Bed does not support independent bed sections."
    assert bed.intended("legs_down", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("legs_down", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("legs_down", "ServiceValidationError", "", declared=False)
    assert not bed.intended("hold_lift_down", "ServiceValidationError", detail, declared=False)


async def test_read_only_writer_refuses_setup_before_either_edge() -> None:
    scenario, layout = wire_inputs.case(_APP)
    layout["properties"][_TX] = ["read"]
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    connect = case["commands"]["connect"]
    assert connect["error"] == "BedNotConnectedError"
    assert (
        connect["detail"]
        == "The selected receiver does not expose the Smart Bed control characteristic."
    )
    assert all(not row.get("writes") for row in case["commands"].values())
    assert not case["device"] and not case["second"]["commands"]


async def test_capture_rejects_a_missing_output_release(monkeypatch: pytest.MonkeyPatch) -> None:
    class DropRelease(wire_snapshot.ModelClient):
        def respond(self, trigger: int | str, action: str, uuid: str, data: bytes = b"") -> bytes:
            if action == "write" and data == bytes.fromhex(_UP_RELEASE):
                return b""
            return super().respond(trigger, action, uuid, data)

    monkeypatch.setattr(wire_snapshot, "ModelClient", DropRelease)
    scenario, layout = wire_inputs.case(_APP)
    with pytest.raises(ValueError, match="Missing directional release before next command"):
        await wire_snapshot.capture_scenario(scenario, layout, family=_APP)


@pytest.mark.parametrize("sid", [_APP, _OLD, _ACK, _FIVE, _FIVE_ACK])
@pytest.mark.parametrize("instant", [0, 1])
def test_storage_gestures_and_latched_lease(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info["time_controls"]
    for pass_info in (info, info["second"]):
        assert not pass_info.get("gaps") and not pass_info.get("interrupted_writes")
    variant = sid.split(":")[1] if sid != _APP else None
    response = sid in (_ACK, _FIVE_ACK)
    assert info["setup"]["protocol_variant"] == variant
    assert info["setup"]["entry_data"]["product_type"] == "storage_platform"
    assert info["setup"]["gatt"] == {
        "services": [[_SERVICE, [_TX]]],
        "properties": {_TX: ["write" if response else "write-without-response"]},
    }
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert run.published == []
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in run.operations:
        assert op.characteristic == _TX and op.kind is response
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    delay = 0 if variant == "storage_101" else 100
    startup = 1200 if variant == "five_star" else 1000
    expected = {
        "cover:lift_open": [(delay, _UP), (delay + 357, _UP_RELEASE)],
        "cover:lift_close": [(0, _DOWN), (357, _DOWN_RELEASE)],
        "hold_lift_up": [(delay, _UP), (delay + 1107, _UP_RELEASE)],
        "hold_lift_down": [(0, _DOWN), (1107, _DOWN_RELEASE)],
        "stop:lift_open": [(delay, _UP), (400 if delay else 357, _UP_RELEASE)],
        "stop:lift_close": [(0, _DOWN), (357, _DOWN_RELEASE)],
    }
    if sid in (_APP, _FIVE_ACK):
        assert rows["stop:before_press"]["status"] == "no_writes"
        assert rows["stop:before_press"]["call"]["stop_after_ms"] == 50
    if variant is not None:
        expected["connect"] = [(startup, _INIT)]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        key = f"lease:{end}"
        row = rows[key]
        assert (row["before_release"], row["ended_ms"]) == (1, deadline)
        assert row["call"]["mode"] == "latched" and row["call"]["ceiling_ms"] == 10000
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        expected[key] = [(delay, _UP), (deadline + 100, _UP_RELEASE)]

    refused = {
        f"{axis}_{direction}"
        for axis in ("head", "back", "legs", "feet")
        for direction in ("up", "down")
    } | {"preset_flat", "memory_program_1", "memory_recall_1"}
    for key in refused:
        assert rows[key]["error"] == "ServiceValidationError" and "expect" not in rows[key]["call"]
    if sid in (_OLD, _FIVE):
        fault = rows["fault:link_loss"]
        assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 607
        assert fault["call"]["args"] == ["lift_down", 500]
        assert run.device == [
            [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        expected["fault:link_loss"] = [(0, _DOWN)]
        expected["reconnect:fault:link_loss"] = [(startup, _INIT)]
        reconnect = rows["reconnect:fault:link_loss"]
        assert reconnect["handles"] == [[258, _TX]]
        blocked = rows["after_reconnect:blocked"]
        assert reconnect["at_ms"] == fault["at_ms"] + 607
        assert blocked["at_ms"] == reconnect["at_ms"] + startup + 7
        assert blocked["call"]["method"] == "hold_control"
        assert blocked["call"]["args"] == ["lift_up", 500] and blocked["writes"] == []
        assert (blocked["error"], blocked["detail"]) == ("HomeAssistantError", _UNCONFIRMED)
        refused.update(("fault:link_loss", "after_reconnect:blocked"))
    else:
        assert not run.device
    assert {k for k, row in rows.items() if row["status"] == "error"} == refused
    assert {k for k, row in rows.items() if row.get("intended")} == refused
    assert writes == expected


async def test_replay_keeps_the_old_release_off_the_new_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients: list[wire_snapshot.ReplayClient] = []

    class RecordLoss(wire_snapshot.ReplayClient):
        def lose_link(self, trigger: int | str) -> None:
            clients.append(self)
            super().lose_link(trigger)

    monkeypatch.setattr(wire_snapshot, "ReplayClient", RecordLoss)
    snapshot = wire_store.load(family=_APP)
    assert await wire_snapshot.replay(snapshot, only=[_OLD], require_full=True) == {}
    assert len(clients) == 2
    for client in clients:
        assert client.is_connected and client.rebound and client.failed_hold_release is not None
        operations = client._recorder.operations
        with pytest.raises(ConnectionError) as exc:
            await client.failed_hold_release()
        assert str(exc.value) == _UNCONFIRMED
        assert client._recorder.operations == operations
    # A fresh 1.0.1 session can move without clearing either failed link's record.
    assert await wire_snapshot.replay(snapshot, only=[_ACK], require_full=True) == {}
    assert all(client.failed_hold_release is not None for client in clients)
    # The ordinary app has no device reports. Substitute the other pin's valid release.
    snapshot["scenarios"][_APP]["commands"]["lease:expire"]["writes"][-1][3] = _DOWN_RELEASE
    failure = await wire_snapshot.replay(snapshot, only=[_APP], require_full=True)
    assert "command lease:expire write 1" in failure[_APP]
