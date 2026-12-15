"""Emons Motion Bed 1.0.4, write-only examples from POSITION, PRESET, FRAME and ALARM."""

from collections import defaultdict
from dataclasses import replace

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.emons import build
from scripts.wire_contract import ordered, timeline

_SERVICE = "518effe5-7e41-9710-0214-00adf8a7e5e8"
_TX = "518effe9-7e41-9710-0214-00adf8a7e5e8"
_UP = "1d5c550000002011"
_RELEASE = "1d5c550000000e23"
_CANCEL = "1d5c5500000083ae"
_OFF = "1d5c55000000cb66"


@pytest.mark.parametrize("sid", ("emons", "emons:m1", "emons:m2"))
@pytest.mark.parametrize("instant", (0, 1))
def test_model_controls_release_and_clock(sid: str, instant: int) -> None:
    fixture = wire_store.load(family="emons")
    case = fixture["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
    stream = timeline(case, fixture["chars"], instant)
    # Complete and incomplete 128-bit service lists both admit the same receiver.
    prefix = {"emons": "1107", "emons:m1": "0201061107", "emons:m2": "1106"}[sid]
    assert info["setup"]["advertisement_hex"] == prefix + "e8e5a7f8ad0014021097417ee5ff8e51"
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX]]]
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in stream.operations:
        assert op.kind is False and op.characteristic == _TX
        assert len(op.payload) == 8 and sum(op.payload) % 256 == 255
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert not writes["connect"] and not writes["reconnect:fault:link_loss"]
    assert not any(event[2] == "position" for event in stream.published)

    combined = sid == "emons:m2"
    key = "both" if combined else "head"
    assert writes[f"cover:{key}_open"] == [(0, _UP), (250, _RELEASE)]
    assert writes[f"hold_{key}_down"] == [(0, "1d5c55000000ab86"), (1000, _RELEASE)]
    assert writes["legs_up"] == [(0, "1d5c5500000054dd"), (250, _RELEASE)]
    assert writes["legs_down"] == [(0, "1d5c5500000044ed"), (250, _RELEASE)]
    assert writes["button:emons_cancel_preset"] == [(0, _CANCEL)]
    assert writes["memory_recall_1"] == [(0, "1d5c55000000230e")]
    assert writes["memory_program_1"] == [(0, "1d5c5500000042ef")]
    rejected = {"feet_up", "feet_down"}
    if combined:
        rejected.update(("head_up", "head_down"))
    if sid == "emons":
        rejected.add("massage_all_0")
    assert {
        k for k, row in rows.items() if row.get("error") == "ServiceValidationError"
    } == rejected
    for name in rejected:
        assert rows[name]["intended"] and not writes[name]

    for ending, end in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{ending}"
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("latched", 1200, 800)
        assert call["move"]["args"] == [f"{key}_up", 10000]
        assert (rows[name]["before_release"], rows[name]["ended_ms"]) == (1, end)
        assert writes[name] == [(0, _UP), (end, _RELEASE)]
    lost = rows["fault:link_loss"]
    assert (lost["error"], lost["elapsed_ms"]) == ("BedNotConnectedError", 1200)
    assert lost["intended"] and writes["fault:link_loss"] == [(0, _UP)]
    assert stream.device == [
        [lost["at_ms"] + 450, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert writes["after_reconnect:move"] == [(0, "1d5c550000002c05"), (250, _RELEASE)]

    # Friday in UTC, Thursday locally in Kathmandu. M2 omits two head taps.
    sync = (
        ("1d5ca704002b2789", "1d5ca7080020cee9")
        if combined
        else ("1d5ca704002b2888", "1d5ca7080020cfe8")
    )
    sleep = (
        ("1d5ca704002b2f81", "1d5ca7080020d6e1")
        if combined
        else ("1d5ca704002b3080", "1d5ca7080020d7e0")
    )
    assert writes["sync_clock"] == [(0, sync[instant])]
    # The app swaps the 30 and 35 minute buttons. HA sends the chosen duration.
    for option, payload in (
        ("off", "1d5cdf00000000a7"),
        ("30", "1d5cdf0000070898"),
        ("35", "1d5cdf000008346b"),
    ):
        name = f"select:emons_sleep_timer={option}"
        assert writes[name] == [(0, sleep[instant]), (7, payload)]
        assert [
            rows[name]["at_ms"] + 14,
            0,
            "state",
            "emons_sleep_timer",
            option,
        ] in stream.published
    if sid != "emons":
        assert info["time_controls"] == ["clock"]
        assert not any("massage" in k or "alarm" in k for k in rows)
        return

    assert info["time_controls"] == ["clock", "alarm"]
    clock = ("1d5ca704002b3779", "1d5ca7080020ded9")[instant]
    for name, payload in (
        ("morning", "1d5c8bc020a1b8c2"),
        ("noon", "1d5c8b8120a8c0f2"),
        ("afternoon", "1d5c8ba041003cde"),
        ("memory_a", "1d5c8b880907085b"),
        ("memory_b", "1d5c8b851187f0ee"),
        ("after_midnight", "1d5c8b822007084a"),
        ("disable", "1d5c8b1081a6685c"),
    ):
        assert writes[f"alarm:{name}"] == [(0, clock), (7, payload)]
    assert writes["button:emons_stop_alarm"] == [(0, _CANCEL), (7, _OFF)]
    assert writes["switch:emons_massage=off"] == [(0, _OFF)]
    assert writes["massage_all_1"] == [(0, "1d5c550000001a17")]
    assert writes["massage_timer_20"] == [
        (0, _OFF),
        (7, "1d5c550000003001"),
        (14, "1d5c550000001a17"),
        (21, "1d5c5500000037fa"),
        (28, "1d5c55000000c170"),
    ]
    assert writes["button:emons_massage_wave_3"] == [
        (0, "1d5c550000007cb5"),
        (7, "1d5c55000000c170"),
    ]
    on = [
        (0, "1d5c5500000091a0"),
        (7, "1d5c550000001a17"),
        (14, "1d5c550000007cb5"),
        (21, "1d5c55000000c170"),
    ]
    assert writes["switch:emons_massage=on"] == on
    # Store unequal choices to catch a swapped or reset wave/intensity on reconnect.
    assert writes["massage:choose_intensity"] == [(0, "1d5c5500000065cc")]
    assert writes["after_reconnect:massage"] == on[:3] + [(21, "1d5c5500000065cc")]
    assert writes["after_reconnect:timer"] == writes["massage_timer_20"][:3] + [
        (21, "1d5c550000007cb5"),
        (28, "1d5c5500000065cc"),
    ]
    restored = rows["after_reconnect:massage"]["at_ms"] + 28
    assert {
        k: v for t, i, kind, k, v in stream.published if (t, i, kind) == (restored, 1, "state")
    } == {
        "massage_active": True,
        "massage_timer": 10,
        "massage_all_intensity": 2,
    }


async def test_replay_rejects_a_preset_cancel_as_a_movement_release() -> None:
    fixture = wire_store.load(family="emons")
    assert await wire_snapshot.replay(fixture, ["emons:m2"], require_full=True) == {}
    release = fixture["scenarios"]["emons:m2"]["commands"]["lease:stop"]["writes"][-1]
    assert release[3] == _RELEASE
    release[3] = _CANCEL
    errors = await wire_snapshot.replay(fixture, ["emons:m2"], require_full=True)
    assert "command lease:stop write 1" in errors["emons:m2"]


def test_receiver_requires_its_own_release_and_ordered_batches() -> None:
    layout = {"services": {_SERVICE: [_TX]}, "properties": {_TX: ["write-without-response"]}}
    route = Route("emons", "m0", "label", layout, {"emons_confirmed_address": "AA:BB:CC:DD:EE:FF"})
    assert build(replace(route, entry_data={})) is None
    assert build(replace(route, layout={**layout, "properties": {_TX: ["write"]}})) is None
    assert build(replace(route, variant="m3")) is None
    recipe = build(route)
    assert recipe
    receive = recipe.bed.respond

    def notify(uuid: str, data: bytes) -> None:
        pytest.fail("Emons never notifies")

    def write(frame: str) -> None:
        receive("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="checksum"):
        write("1d5c550000002012")
    write(_UP)
    with pytest.raises(ValueError, match="Only 0e"):
        write(_CANCEL)
    with pytest.raises(ValueError, match="Missing Emons release"):
        receive("before", "-", b"", 0, notify)
    write(_RELEASE)
    with pytest.raises(ValueError, match="preceding clock"):
        write("1d5c8bc020a1b8c2")
    write("1d5ca71000a8c067")  # Noon
    receive("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="preceding clock"):
        write("1d5c8bc020a1b8c2")
    with pytest.raises(ValueError, match="half-day"):
        write("1d5ca704010000da")  # Zero seconds with PM set has a valid checksum.
    write("1d5ca708010001d5")  # One second past noon
    write("1d5c8bc020a1b8c2")
    write("1d5c5500000065cc")
    write("1d5c5500000073be")
    with pytest.raises(ValueError, match="stored choices"):
        write("1d5c550000001a17")
    write("1d5c5500000065cc")
    receive("before", "-", b"", 0, notify)

    other = build(replace(route, variant="m1"))
    assert other
    with pytest.raises(ValueError, match="m1 key"):
        other.bed.respond("write", _TX, bytes.fromhex(_OFF), 0, notify)
    message = "Contract Test Bed does not support massage intensity."
    assert recipe.bed.intended("massage_all_0", "ServiceValidationError", message, declared=True)
    assert not recipe.bed.intended(
        "massage_all_1", "ServiceValidationError", message, declared=True
    )
    assert not other.bed.intended("massage_all_0", "ServiceValidationError", message, declared=True)
