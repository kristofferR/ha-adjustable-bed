"""A152 Basic and A153 Platinum BLE exchanges, including their different title gates."""

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.aminach import build
from tests.test_wire_moteck_tba5 import (
    LOSS,
    LOST_DETAIL,
    RECONNECT,
    RECOVERY,
    REQUEST,
    RX,
    STOPS,
    TX,
    Writes,
    leases,
    uart_session,
)


def _vectors(filename: str) -> dict[str, str]:
    path = Path(__file__).parent / "fixtures/aminach" / filename
    return {
        row["id"]: bytes.fromhex(row["expected_bytes"]).hex()
        for row in json.loads(path.read_bytes())
    }


_BASIC = _vectors("basic-vectors.json")
_PLATINUM = _vectors("vectors.json")
_RELEASE = _PLATINUM["CV16"]
_MOTORS = ("back_up", "back_down", "legs_up", "legs_down", "head_up", "head_down")
_EXTRA = ("sleep", "light", "memo")


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "motors"),
    [
        ("aminach", 2),
        ("aminach:motors:1", 1),
        ("aminach:motors:2", 2),
        ("aminach:motors:3", 3),
        ("aminach_basic", 3),
        ("aminach_basic:motors:1", 1),
        ("aminach_basic:motors:2", 2),
    ],
)
def test_motor_count_auxiliary_keys_and_exact_release_order(
    sid: str, motors: int, instant: int
) -> None:
    basic = sid.startswith("aminach_basic")
    adapter = sid != "aminach:motors:2"
    info, commands, trace, writes = uart_session(
        "aminach", sid, instant, response=False, loss_ms=205, elapsed_ms=205 if basic else 340
    )
    assert info["setup"]["entry_data"].get("motor_count", 2) == motors
    assert ("scanner" in commands["connect"]["call"]) is adapter
    assert commands[RECOVERY]["at_ms"] == commands[RECONNECT]["at_ms"] + 10
    assert info["plan_end_ms"] == commands[RECOVERY]["at_ms"] + (500 if basic else 507)
    address = _BASIC["address_1"] if basic else _PLATINUM["MV1"]
    expected: Writes = {name: [] if basic else [(0, _RELEASE)] for name in STOPS}
    expected["connect"] = expected[RECONNECT] = [(0, address)] if adapter else []
    selected = _MOTORS[: 2 * motors]
    keys = selected if basic else (*_EXTRA, *selected)
    absent = set(_MOTORS) - set(selected)
    if motors == 1:
        absent.update(("feet_up", "feet_down"))
    assert {name for name, row in commands.items() if row.get("intended")} == (
        absent if basic else absent | {LOSS}
    )
    for name in absent:
        row = commands[name]
        action = name.replace("feet_", "legs_")
        assert (row["status"], row["error"]) == ("error", "ServiceValidationError")
        assert (
            row["detail"]
            == f'Contract Test Bed cannot hold "{action}". Choose one of: {", ".join(keys)}.'
        )
        expected[name] = []

    def gesture(frame: str, duration: int, interval: int = 170) -> list[tuple[int, str]]:
        stream = [(t, frame) for t in range(0, duration, interval)]
        if not basic:
            stream.append((duration, _RELEASE))
        return stream

    for n, key in enumerate(selected, 4):
        frame = _BASIC[key.replace("legs_", "foot_")] if basic else _PLATINUM[f"CV{n:02}"]
        axis, direction = key.split("_")
        action = axis + ("_open" if direction == "up" else "_close")
        expected[key] = expected[f"cover:{action}"] = gesture(frame, 1700)
        expected[f"cover:{axis}_stop"] = expected[f"{axis}_stop"]
        expected[f"hold_{key}"] = gesture(frame, 1000)
        expected[f"stop:{action}"] = gesture(frame, 300)
        if not basic:
            expected[f"stop:{action}"].append((307, _RELEASE))
        if axis == "legs":
            expected[f"feet_{direction}"] = expected[key]
    if not basic:
        expected["button:aminach_release"] = [(0, _RELEASE)]
        for n, key in enumerate(_EXTRA, 1):
            frame = _PLATINUM[f"CV{n:02}"]
            interval, duration = (90, 160) if key == "memo" else (170, 170)
            expected[f"button:{key}"] = gesture(frame, duration, interval)
            expected[f"hold_{key}"] = gesture(frame, 1000, interval)
    back = expected["back_up"][0][1]
    expected.update(leases(commands, "back_up", back, 170, None if basic else _RELEASE))
    fault = commands[LOSS]
    assert fault["call"]["args"] == ["back_down", 1000]
    if basic:
        assert fault["status"] == "ok"
    else:
        assert (fault["status"], fault["error"], fault["detail"]) == (
            "error",
            "BedNotConnectedError",
            LOST_DETAIL,
        )
    expected[LOSS] = expected["back_down"][:2]
    expected[RECOVERY] = gesture(back, 500)
    assert writes == expected
    _check_titles(
        commands, trace, "head_up" if motors == 3 else "back_up", basic=basic, adapter=adapter
    )


def _check_titles(
    commands: dict, trace: wire_contract.Timeline, first: str, *, basic: bool, adapter: bool
) -> None:
    zero = _BASIC["status_0"] if basic else "b2020000"
    one = _BASIC["status_1_with_trailer"] if basic else "b20201ff"
    keys = ("recognized", "initiator_address_available", "title_indicator")
    if basic:
        keys += ("address_request_received",)
    expected = []

    def sample(
        t: int, event: int, recognized: bool, title: int | None, *, lost: bool = False
    ) -> None:
        values = (
            (recognized, adapter and not lost, title, not lost)
            if basic
            else (recognized, adapter and not lost, title)
        )
        for key, value in zip(keys, values, strict=True):
            expected.append([t, event, "diagnostic", key, value])

    for link, (start, move) in enumerate((("connect", first), (RECONNECT, RECOVERY))):
        events = [(n, row) for n, row in enumerate(trace.device, 1) if row[5] == link]
        assert [row[4] for _, row in events] == (
            [REQUEST, zero, one, zero] if adapter else [REQUEST]
        )
        if link:
            sample(commands[start]["at_ms"], events[0][0] - 1, False, None, lost=True)
        for i, (n, (t, trigger, kind, uuid, _, _)) in enumerate(events):
            op = trace.operations[trigger - 1]
            assert (kind, uuid, op.command) == ("notify", TX, start if i < 2 else move)
            assert t == op.at_ms + (7 if i else 0)
            if i >= 2:
                assert t == commands[move]["at_ms"] + (7 if i == 2 else 177)
            # Basic recognizes on dispatch. Platinum ignores the in-flight title.
            recognized = i >= (1 if basic else 2)
            sample(t, n, recognized, int(i == 2) if recognized else None)
    assert wire_contract.same_json(trace.published, expected)


@pytest.mark.parametrize("sid", ["aminach", "aminach_basic"])
def test_omitted_motor_active_key_and_release_gates(sid: str) -> None:
    recipe = build(Route(sid, None, "custom", wire_inputs.case(sid)[1], {"motor_count": 1}))
    assert recipe
    bed, notify = recipe.bed, Mock()
    basic = sid == "aminach_basic"
    up = _BASIC["back_up"] if basic else _PLATINUM["CV04"]
    unavailable = _BASIC["foot_up"] if basic else _PLATINUM["CV06"]
    bed.respond("subscribe", TX, b"", 0, notify)
    with pytest.raises(ValueError, match="layout"):
        bed.respond("write", RX, bytes.fromhex(unavailable), 7, notify)
    bed.respond("write", RX, bytes.fromhex(up), 14, notify)
    if basic:
        with pytest.raises(ValueError, match="invalid"):
            bed.respond("write", RX, bytes.fromhex(_RELEASE), 21, notify)
    else:
        with pytest.raises(ValueError, match="missing key release"):
            bed.respond("before", "-", b"", 21, notify)
        bed.respond("write", RX, bytes.fromhex(_RELEASE), 28, notify)
    bed.respond("before", "-", b"", 35, notify)
    actions = "back_up, back_down" if basic else "sleep, light, memo, back_up, back_down"
    detail = f'Contract Test Bed cannot hold "legs_up". Choose one of: {actions}.'
    assert bed.intended("feet_up", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("feet_up", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("head_up", "ServiceValidationError", detail, declared=False)
    assert not bed.intended(LOSS, "BedNotConnectedError", LOST_DETAIL, declared=True)


async def test_basic_without_a_local_address_can_still_send_movement() -> None:
    scenario, layout = wire_inputs.case("aminach_basic")
    no_address = replace(scenario, scanner=None, receiver_options={"no_adapter": True})
    capture = await wire_snapshot.capture_scenario(no_address, layout, family="aminach")
    assert not capture.get("gaps")
    assert [row[4] for row in capture["device"] if row[2] == "notify"] == [REQUEST, REQUEST]
    assert all(row[-1] is False for row in capture["published"] if row[3] == "recognized")
    assert capture["commands"]["back_up"]["writes"] == [[0, RX, False, _BASIC["back_up"], 10, 170]]


async def test_capture_rejects_missing_platinum_release(monkeypatch: pytest.MonkeyPatch) -> None:
    original = wire_snapshot.ModelClient.respond

    def swallow_release(
        client: wire_snapshot.ModelClient,
        trigger: int | str,
        action: str,
        uuid: str,
        data: bytes = b"",
    ) -> bytes:
        if action == "write" and data == bytes.fromhex(_RELEASE):
            return b""
        return original(client, trigger, action, uuid, data)

    monkeypatch.setattr(wire_snapshot.ModelClient, "respond", swallow_release)
    with pytest.raises(ValueError, match="missing key release"):
        await wire_snapshot.capture_scenario(
            *wire_inputs.case("aminach:motors:1"), family="aminach"
        )


@pytest.mark.parametrize("sid", ["aminach", "aminach_basic"])
async def test_replay_catches_a_stale_title_even_with_the_same_motion(sid: str) -> None:
    snapshot = wire_store.load(family="aminach")
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    events = snapshot["scenarios"][sid]["info"]["device"]
    events[3][4] = events[2][4]
    assert (
        "title_indicator" in (await wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
    )
