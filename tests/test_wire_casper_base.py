"""Casper Base 1.0.8 and S&S Base 1.0.3 app-specific wire examples."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.casper_base import Base, build
from scripts.wire_contract import Timeline

_PRO = "casper_base:casperpro:w1"
_MAX = "casper_base:caspermax"
_REJECTED = "casper_base:props_wwr"
_CORE = "silksnow:slikcore"
_ENHANCED = "silksnow:slikenhanced"
_HUSH = "silksnow:saved_hushl400"
_NXC = "silksnow:saved_nisconxc303"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_SETUP = ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")
_STOP = "6e01006edd"
_ALARM_DENIAL = "This S&S Base product has no wake positions for creating an alarm."
_OFFLINE = "The bed is not connected. Check that it is powered on and in range, then try again."


def _receiver(sid: str) -> Base:
    case, layout = wire_inputs.case(sid)
    route = Route(case.bed_type, case.protocol_variant, "another-id", layout, case.entry_data)
    assert build(replace(route, bed_type="unrelated")) is None
    assert build(replace(route, variant="unknown")) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Base)
    return recipe.bed


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="casper_base")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    wire_store.require_full(case)
    assert info["time_controls"] == (
        ["clock", "alarm"] if sid == _NXC else ["alarm"] if sid == _HUSH else []
    )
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


def _queue(*frames: str) -> list[tuple[int, str]]:
    return [(100 + i * 107, frame) for i, frame in enumerate(frames)]


def _reply(stream: Timeline, command: str, frame: str, payload: str, *, link: int = 0) -> dict:
    [(ordinal, op)] = [
        (i, op)
        for i, op in enumerate(stream.operations, 1)
        if op.command == command and op.payload.hex() == frame
    ]
    return _notification(stream, ordinal, payload, link)


def _notification(stream: Timeline, ordinal: int, payload: str, link: int = 0) -> dict:
    op = stream.operations[ordinal - 1]
    rx = _N1_RX if op.characteristic == _N1_TX else _W1_RX
    event = [op.at_ms + 7, ordinal, "notify", rx, payload, link]
    index = stream.device.index(event) + 1
    states = {}
    for at, ref, _, key, value in stream.published:
        if ref == index and at == event[0]:
            states.setdefault(key, value)
    return states


def test_pro_rejects_wrong_side_missing_release_and_max_keys() -> None:
    bed, notify = _receiver(_PRO), Mock()

    def write(frame: str, at: int) -> None:
        bed.respond("write", _W1_TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="GATT"):
        bed.respond("subscribe", _W1_TX, b"", 0, notify)
    bed.respond("subscribe", _W1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup order"):
        write(_SETUP[1], 100)
    for at, frame in _queue(*_SETUP):
        write(frame, at)
    with pytest.raises(ValueError, match="100 ms"):
        write("6e01002493", 520)
    with pytest.raises(ValueError, match="checksum"):
        write("6e01002494", 528)
    with pytest.raises(ValueError, match="Unknown"):
        write("6e01012494", 528)
    with pytest.raises(ValueError, match="unavailable"):
        write("6e010041b0", 528)
    write("6e01002493", 528)
    with pytest.raises(ValueError, match="Missing STOP"):
        bed.respond("before", "-", b"", 635, notify)
    with pytest.raises(ValueError, match="changed"):
        write("6e01002594", 635)
    write(_STOP, 635)
    notify.assert_called_once_with(_W1_RX, bytes.fromhex("6e90362400"))
    write("6e01004cbb", 742)
    with pytest.raises(ValueError, match="zone repeated"):
        write("6e01004cbb", 849)
    write(_STOP, 849)


def test_repeat_record_keeps_arbitrary_weekday_mask_and_requires_its_own_query() -> None:
    bed, notify = _receiver(_NXC), Mock()
    bed.respond("subscribe", _W1_RX, b"", 0, notify)
    for at, frame in _queue(*_SETUP, "6e200d080301380102030405ee"):
        bed.respond("write", _W1_TX, bytes.fromhex(frame), at, notify)
    notify.reset_mock()
    # The frozen repeat-add example supplies mask 82 literally. Monday enabled is 81.
    bed.respond("write", _W1_TX, bytes.fromhex("6e200d0501010100071e45828f"), 635, notify)
    notify.assert_not_called()
    bed.respond("write", _W1_TX, bytes.fromhex("6e2008050100009c"), 742, notify)
    notify.assert_called_once_with(_W1_RX, bytes.fromhex("6e200d0501020100071e458290"))


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "nordic", "response"),
    [
        ("casper_base", True, False),
        ("casper_base:props_write", True, True),
        (_PRO, False, False),
        (_MAX, False, False),
        ("silksnow", False, True),
        (_CORE, False, True),
        (_ENHANCED, True, False),
        (_HUSH, False, True),
        (_NXC, False, True),
    ],
)
def test_link_startup_finite_pulses_and_position(
    sid: str, nordic: bool, response: bool, instant: int
) -> None:
    rows, stream = _capture(sid, instant)
    tx, rx = (_N1_TX, _N1_RX) if nordic else (_W1_TX, _W1_RX)
    subscriptions = []
    for op in stream.operations:
        if op.payload:
            assert op.characteristic == tx and op.kind is response
        else:
            assert op.characteristic == rx
            subscriptions.append((op.command, op.kind))
    expected = [("connect", "notify")]
    if sid in (_HUSH, _PRO):
        expected.append(("reconnect:fault:link_loss", "notify"))
    assert subscriptions == [*expected, ("session:unsubscribe", "unnotify")]
    startup = _queue("00", "01", "01", "01") if nordic else _queue(*_SETUP)
    if sid == _NXC:
        startup.append((528, ("6e200d080301380102030405ee", "6e200d08030138071002133843")[instant]))
    assert stream.operations[0].at_ms == 0
    assert _writes(rows, stream, "connect") == startup
    up, stop = ("24", "6e") if nordic else ("6e01002493", _STOP)
    assert _writes(rows, stream, "back_up") == _queue(*([up] * 10), stop)
    assert _reply(stream, "back_up", stop, "6e90362d00")["casper_base_events"]["motor"] == {
        "angle": 45,
        "index": 1,
        "status": 2,
    }
    assert (
        _reply(stream, "back_down", stop, "6e90362300")["casper_base_events"]["motor"]["angle"]
        == 35
    )
    assert _writes(rows, stream, "lease:expire") == [*_queue(up, up, up), (521, stop)]
    assert _writes(rows, stream, "lease:stop") == [*_queue(up, up), (345, stop), (452, stop)]
    for name, count, ended in (("lease:expire", 3, 375), ("lease:stop", 2, 245)):
        assert rows[name]["call"]["mode"] == "finite_probe"
        assert (rows[name]["before_release"], rows[name]["ended_ms"]) == (count, ended)
        # Anchor both reports to the actual sending writes, including the
        # first STOP on the path where explicit STOP sends another one.
        ordinals = [i for i, op in enumerate(stream.operations, 1) if op.command == name]
        assert stream.operations[ordinals[1] - 1].at_ms + 7 < rows[name]["at_ms"] + ended
        moving, stopped = (36, 39) if name == "lease:expire" else (40, 41)
        for trigger, status, angle in ((ordinals[1], 1, moving), (ordinals[count], 2, stopped)):
            payload = f"6e903{4 + status}{angle:02x}00"
            assert _notification(stream, trigger, payload)["casper_base_events"]["motor"] == {
                "angle": angle,
                "index": 1,
                "status": status,
            }


@pytest.mark.parametrize("instant", [0, 1])
def test_pro_and_max_have_different_lumbar_light_and_massage_maps(instant: int) -> None:
    pro, pt = _capture(_PRO, instant)
    maximum, mt = _capture(_MAX, instant)
    assert (
        _writes(pro, pt, "cover:lumbar_open")
        == _writes(maximum, mt, "head_up")
        == _queue(*(["6e01003fae"] * 10), _STOP)
    )
    assert _writes(maximum, mt, "cover:lumbar_open") == _queue(*(["6e010041b0"] * 10), _STOP)
    assert _writes(pro, pt, "button:casper_massagemodealloff") == _queue("6e010047b6")
    assert _writes(maximum, mt, "button:casper_massagemodealloff") == _queue("6e01005ecd")
    assert _writes(pro, pt, "button:casper_lightboard") == _queue("6e01003cab")
    assert _writes(maximum, mt, "button:casper_lightboard") == _queue("6e010050bf")
    assert _writes(maximum, mt, "button:casper_bedlight") == [(500, "6e01003cab")]
    assert _writes(maximum, mt, "lights_on") == _queue("6e0cffff786e0dffff79")
    assert _writes(maximum, mt, "light:color") == _queue("6e0cff128b6e0d345605")
    assert _writes(maximum, mt, "lights_off") == [(500, "6e010075e4")]
    assert _writes(pro, pt, "memory_program_1") == _queue("6e01002b9a")
    assert _writes(pro, pt, "memory_recall_1") == _queue("6e01002e9d")
    assert _writes(pro, pt, "button:casper_tvposition_save") == _queue("6e010064d3")
    assert _writes(pro, pt, "button:casper_massageheadinstensitystrengthen") == [
        (500, "6e01004cbb"),
        (607, _STOP),
    ]
    assert {k for k, r in maximum.items() if r["status"] == "unsupported"} == {
        *(
            f"{axis}_{move}"
            for axis in ("lumbar", "pillow", "neck", "tilt", "hip", "bed_height")
            for move in ("up", "down", "stop")
        ),
        "preset_tv",
        "preset_zero_g",
        "preset_anti_snore",
        "massage_off",
        "massage_toggle",
        "lights_toggle",
    }


@pytest.mark.parametrize("instant", [0, 1])
def test_write_without_response_only_refuses_before_all_original_probes(instant: int) -> None:
    rows, rejected = _capture(_REJECTED, instant)
    pro, admitted = _capture(_PRO, instant)
    assert not (rejected.operations or rejected.device or rejected.published)
    assert len(rows) == 48
    assert rows.keys() == pro.keys() - {
        "lease:expire",
        "lease:stop",
        "fault:link_loss",
        "reconnect:fault:link_loss",
        "after_reconnect:back",
        "session:unsubscribe",
    }
    detail = "No supported writable Casper Base service"
    assert rows["connect"]["call"]["refusal"] == {
        "error": "ValueError",
        "detail": detail,
        "detach_client": True,
    }
    for name, row in rows.items():
        assert row["status"] == "error" and row["intended"]
        if name == "connect":
            assert (row["error"], row["detail"]) == ("ValueError", detail)
            assert "refusal" not in pro[name]["call"]
            continue
        assert row["call"] == pro[name]["call"]
        if name in ("head_up", "head_down"):
            assert (row["error"], row["detail"]) == (
                "ValueError",
                "Action unavailable for the selected product",
            )
            assert pro[name]["detail"] == row["detail"]
        else:
            assert (row["error"], row["detail"]) == ("BedNotConnectedError", _OFFLINE)
            assert _writes(pro, admitted, name)
    bed = _receiver(_REJECTED)
    assert not bed.intended("connect", "ValueError", detail + "!", declared=False)
    assert not bed.intended("connect", "TypeError", detail, declared=False)
    assert not bed.intended("head_up", "BedNotConnectedError", _OFFLINE, declared=False)
    assert not bed.intended("back_up", "BedNotConnectedError", _OFFLINE, declared=True)
    assert not _receiver(_PRO).intended("back_up", "BedNotConnectedError", _OFFLINE, declared=False)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["silksnow", _CORE, _ENHANCED])
def test_fresh_ss_products_receive_clock_status_but_can_only_cancel(sid: str, instant: int) -> None:
    rows, stream = _capture(sid, instant)
    assert any(
        "clock_available" in value
        for _, _, _, key, value in stream.published
        if key == "casper_base_events"
    )
    assert rows["alarm:set"]["call"]["args"][0]["alarm"]["enabled"] is True
    for name, why in (
        ("alarm:set", _ALARM_DENIAL),
        ("sync_clock", "This S&S Base product does not offer that control."),
    ):
        assert rows[name]["error"] == "ServiceValidationError" and rows[name]["detail"] == why
        assert rows[name]["intended"] and not _writes(rows, stream, name)
    assert _writes(rows, stream, "alarm:cancel") == _queue("6e05000073", "6e06000074")
    assert (
        _reply(stream, "alarm:cancel", "6e06000074", "6e07010278")["casper_base_events"][
            "clock_status"
        ]
        == "cancelled"
    )
    bed = _receiver(sid)
    assert not bed.intended("alarm:set", "ServiceValidationError", _ALARM_DENIAL, declared=False)
    assert not bed.intended("alarm:set", "ServiceValidationError", "other", declared=True)
    assert not bed.intended("alarm:cancel", "ServiceValidationError", _ALARM_DENIAL, declared=True)
    if sid == _CORE:
        assert _writes(rows, stream, "cover:head_feet_open") == _queue(
            *(["6e01002998"] * 10), _STOP
        )
        for name in ("light_color", "lights_on", "lights_off"):
            assert rows[name]["error"] == "ServiceValidationError" and not _writes(
                rows, stream, name
            )
        return
    assert _writes(rows, stream, "light:color") == _queue("6e0cff128b6e0d345605")
    assert _writes(rows, stream, "light_timer_300 min") == [(300, "6e0b46500f")]
    assert not _writes(rows, stream, "lights_on") and rows["lights_on"]["intended"]
    if sid == _ENHANCED:
        assert _writes(rows, stream, "cover:lumbar_open") == _queue(*(["3f"] * 10), "6e")
        assert _writes(rows, stream, "button:casper_massagemodechange") == _queue("48")
        assert _writes(rows, stream, "massage:long") == [(3100, "00")]
    else:
        assert _writes(rows, stream, "button:casper_massagemodechange") == _queue("6e010048b7")
        assert _writes(rows, stream, "massage:long") == [(3100, "6e0100006f")]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(("sid", "elapsed"), [(_PRO, 307), (_HUSH, 207)])
def test_drop_interrupts_a_refresh_and_reconnects_on_new_handles(
    sid: str, elapsed: int, instant: int
) -> None:
    rows, stream = _capture(sid, instant)
    fault = rows["fault:link_loss"]
    assert (fault["elapsed_ms"], fault["error"], fault["detail"]) == (
        elapsed,
        "BedNotConnectedError",
        _OFFLINE,
    )
    assert _writes(rows, stream, "fault:link_loss") == _queue("6e01002493")
    assert [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device
    reconnect = rows["reconnect:fault:link_loss"]
    assert reconnect["at_ms"] == fault["at_ms"] + elapsed
    assert reconnect["handles"] == [[258, _W1_TX], [259, _W1_RX]]
    assert _writes(rows, stream, "reconnect:fault:link_loss") == _queue(*_SETUP)
    assert _writes(rows, stream, "after_reconnect:back") == _queue(*(["6e01002594"] * 10), _STOP)
    assert (
        _reply(stream, "after_reconnect:back", _STOP, "6e90361f00", link=1)["casper_base_events"][
            "motor"
        ]["angle"]
        == 31
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_saved_hush_countdown_acknowledgment_restores_position_then_cancels(instant: int) -> None:
    rows, stream = _capture(_HUSH, instant)
    assert not _receiver(_HUSH).intended(
        "alarm:set", "ServiceValidationError", _ALARM_DENIAL, declared=True
    )
    for link, (name, low, high, when) in enumerate(
        (
            (
                "alarm:set",
                ("6e052c009f", "6e055800cb")[instant],
                "6e060145ba",
                (1767341040000, 1784168340000)[instant],
            ),
            (
                "alarm:restore",
                ("6e059c000f", "6e0528009b")[instant],
                ("6e060545be", "6e060045b9")[instant],
                (1767409200000, 1784150100000)[instant],
            ),
        )
    ):
        assert _writes(rows, stream, name) == _queue(low, high)
        reply = _reply(stream, name, high, "6e07010177", link=link)
        assert reply["legacy_alarm"] == {
            "clockDateTime": when,
            "type": "deviceFunctionItemZeroGravity",
        }
        assert reply["casper_base_events"]["clock_status"] == "set"
    assert _writes(rows, stream, "alarm:cancel") == _queue("6e05000073", "6e06000074")
    assert (
        _reply(stream, "alarm:cancel", "6e06000074", "6e07010278", link=1)["legacy_alarm"] is None
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_saved_nxc_clock_rgb_and_repeat_alarm_round_trip(instant: int) -> None:
    rows, stream = _capture(_NXC, instant)
    assert _writes(rows, stream, "sync_clock") == _queue(
        ("6e200d080301380102030415fe", "6e200d08030138071002140c18")[instant]
    )
    assert _writes(rows, stream, "light:color") == _queue("6e200b040101001234563b")
    assert _reply(stream, "light:color", "6e200b040101001234563b", "6e200b040102001234563c")[
        "under_bed_lights_rgb"
    ] == [18, 52, 86]
    assert _writes(rows, stream, "light_timer_300 min") == _queue("6e200a04020100012ccc")
    assert (
        _reply(stream, "light_timer_300 min", "6e200a04020100012ccc", "6e200a040202000500a5")[
            "light_timer_option"
        ]
        == "300 min"
    )
    alarm = rows["alarm:set"]["call"]["args"][0]["alarm"]
    assert alarm["enabled"] is True and alarm["weekdays"] == [0]
    assert _writes(rows, stream, "alarm:set") == _queue("6e200d0501010100071e45818e")
    assert _writes(rows, stream, "alarm:read") == _queue("6e2008050100009c")
    reply = _reply(stream, "alarm:read", "6e2008050100009c", "6e200d0501020100071e45818f")
    assert reply["casper_base_alarms"] == [
        {"hour": 7, "id": 1, "mask": 129, "minute": 30, "mode": 69, "reserved": 0}
    ]
    assert _writes(rows, stream, "alarm:delete") == _queue("6e2008050201019f")
    assert _writes(rows, stream, "alarm:empty") == _queue("6e2008050100009c")
    assert [
        v
        for at, _, _, key, v in stream.published
        if at == rows["alarm:empty"]["at_ms"] and key == "casper_base_alarms"
    ] == [[]]
    assert not any(stream.operations[d[1] - 1].command == "alarm:empty" for d in stream.device)


def test_replay_requires_actual_refusal_motor_feedback_and_original_alarm_ack() -> None:
    snapshot = wire_store.load(family="casper_base")
    cases = snapshot["scenarios"]
    selected = [_REJECTED, _PRO, _HUSH]
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, selected, require_full=True))
        setup = cases[_REJECTED]["info"]["setup"]
        setup["properties"] = setup["gatt"]["properties"]["*"] = ["write"]
        next(d for d in cases[_PRO]["info"]["device"] if d[4] == "6e90362d00")[4] = "6e90362c00"
        next(d for d in cases[_HUSH]["info"]["device"] if d[4] == "6e07010177")[4] = "6e07010278"
        failures = runner.run(wire_snapshot.replay(snapshot, selected, require_full=True))
    assert "unexpected setup outcome before detaching the BLE client" in failures[_REJECTED]
    assert "published" in failures[_PRO] and "angle" in failures[_PRO]
    assert "alarm:restore" in failures[_HUSH]
