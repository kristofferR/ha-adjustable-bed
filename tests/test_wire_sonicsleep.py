"""SonicSleep IQRM wire examples, including the R179-A001 alarm caller repair."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.sonicsleep import SonicSleep, build
from scripts.wire_contract import Timeline

_W1 = "sonicsleep"
_WRITE = "sonicsleep:W1:write"
_RAW = "sonicsleep:Nordic"
_TX = "d44bc439-abfd-45a2-b575-925416129600"
_RX = "d44bc439-abfd-45a2-b575-925416129601"
_ENDPOINTS = {
    _W1: (_TX, _RX),
    _WRITE: (_TX, _RX),
    _RAW: ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    "sonicsleep:W2": (
        "d44bc439-abfd-45a2-b575-925416129622",
        "d44bc439-abfd-45a2-b575-925416129611",
    ),
    "sonicsleep:W3": (
        "0000ffe2-0000-1000-8000-00805f9b34fb",
        "0000ffe1-0000-1000-8000-00805f9b34fb",
    ),
    "sonicsleep:W4": (
        "0000fff2-0000-1000-8000-00805f9b34fb",
        "0000fff1-0000-1000-8000-00805f9b34fb",
    ),
    "sonicsleep:W5": (
        "00000002-3c17-d293-8e48-14fe2e4da212",
        "00000003-3c17-d293-8e48-14fe2e4da212",
    ),
}
_LINK = "6e0820060300009f"
_LIST = "6e0820050100009c"
_BOOT = (
    ("6e0c20080201695735a5003f", "6e0d20080301380102030405ee"),
    ("6e0c200802016a57eef00549", "6e0d2008030138071002133843"),
)
_SYNC = (
    ("6e0c20080201695735be0058", "6e0d2008030138010203041e07"),
    ("6e0c200802016a57ef090563", "6e0d2008030138071002141521"),
)
_RESYNC = (
    ("6e0c20080201695735c80062", "6e0d2008030138010203042811"),
    ("6e0c200802016a57ef13056d", "6e0d2008030138071002141f2b"),
)


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="sonicsleep")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == ["clock", "alarm"]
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


def _ticks(*packets: str) -> list[tuple[int, str]]:
    return [(100 + 107 * i, p) for i, p in enumerate(packets)]


def _state(stream: Timeline, name: str, tick: int, payload: str, *, link: int = 0) -> dict:
    ordinal, op = [
        (i, o) for i, o in enumerate(stream.operations, 1) if o.command == name and o.payload
    ][tick - 1]
    rx = [o.characteristic for o in stream.operations if o.kind == "notify"][link]
    event = [op.at_ms + 7, ordinal, "notify", rx, payload, link]
    index = stream.device.index(event) + 1
    published = {}
    for at, ref, kind, key, value in stream.published:
        if at == event[0] and ref == index and kind == "state":
            published.setdefault(key, value)
    return published


def test_iqrm_only_accepts_write_and_chooses_the_first_notify_property() -> None:
    case, layout = wire_inputs.case(_W1)
    route = Route(case.bed_type, None, "a different label", layout, case.entry_data)
    assert build(replace(route, entry_data={"product_type": "none"})) is None
    assert build(replace(route, bed_type="other")) is None
    props = layout["properties"]
    props[_TX] = ["write-without-response"]
    assert build(route) is None
    props[_TX] = ["write"]
    props[_RX] = ["indicate"]
    assert build(route) is None
    props[_TX].append("notify")
    props[_RX] = ["notify"]
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, SonicSleep)
    assert recipe.bed.notifier == _TX


def test_startup_clock_pairs_and_cached_alarm_domains() -> None:
    case, layout = wire_inputs.case(_W1)
    recipe = build(Route(case.bed_type, None, "other-id", layout, case.entry_data))
    assert recipe and isinstance(recipe.bed, SonicSleep)
    bed, notify = recipe.bed, Mock()
    at = 0

    def write(frame: str) -> None:
        nonlocal at
        at += 107
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="GATT"):
        write("6e02010071")
    bed.respond("subscribe", _RX, b"", at, notify)
    with pytest.raises(ValueError, match="startup"):
        write("6e08010178")
    for frame in ("6e02010071", "6e08010178", _LINK):
        write(frame)
    with pytest.raises(ValueError, match="epoch before calendar"):
        write(_BOOT[0][1])
    write(_BOOT[1][0])
    with pytest.raises(ValueError, match="clock pair"):
        bed.respond("before", "-", b"", at, notify)
    with pytest.raises(ValueError, match="calendar after epoch"):
        write(_LIST)
    with pytest.raises(ValueError, match="timezone"):
        write(_BOOT[0][1])
    write(_BOOT[1][1])
    for wrong in ("24", "6e01012494", "6e01002494", "6e01006edd"):
        with pytest.raises(ValueError, match="function"):
            write(wrong)
    with pytest.raises(ValueError, match="extended"):
        write("6e0820050100009d")
    with pytest.raises(ValueError, match="new alarm ID"):
        write("6e0d200501010200061e458390")
    with pytest.raises(ValueError, match="altered cached fields"):
        write("6e0d200501010988fafba75625")
    write("6e01002493")
    with pytest.raises(ValueError, match="direction"):
        write("6e01002594")
    bed.respond("before", "-", b"", at, notify)
    write("6e01002594")
    bed.respond("disconnect", "-", b"", at + 43, notify)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "SonicSleep physical session changed", declared=True
    )


@pytest.mark.parametrize("sid", _ENDPOINTS)
@pytest.mark.parametrize("instant", [0, 1])
def test_six_routes_share_extended_startup_and_report_during_motion(sid: str, instant: int) -> None:
    rows, stream = _capture(sid, instant)
    tx, rx = _ENDPOINTS[sid]
    subscriptions = []
    for op in stream.operations:
        if op.payload:
            assert op.kind is (sid == _WRITE) and op.characteristic == tx
        else:
            assert op.characteristic == rx
            subscriptions.append((op.command, op.kind))
    expected = [("connect", "notify")]
    if sid == _W1:
        expected.append(("reconnect:fault:link_loss", "notify"))
    assert subscriptions == [*expected, ("session:unsubscribe", "unnotify")]
    assert stream.operations[0].at_ms == 0
    raw = sid == _RAW
    start = ("00", "01") if raw else ("6e02010071", "6e08010178")
    assert _writes(rows, stream, "connect") == _ticks(*start, _LINK, *_BOOT[instant])
    assert _state(stream, "connect", 2, "6e09010078")["sonicsleep_observations"] == {
        "clock_capability": True
    }
    assert (
        _state(stream, "connect", 3, "6e200d06030200524d2d4100b3")["sonicsleep_link_name"]
        == "RM-A\x00"
    )
    assert _writes(rows, stream, "sync_clock") == _ticks(*_SYNC[instant])
    head = "24" if raw else "6e01002493"
    assert _writes(rows, stream, "head_up") == _ticks(*([head] * 10))
    for tick, payload, angle in (
        (1, "6e90354477", 68),
        (5, "6e9035487b", 72),
        (10, "6e90354d80", 77),
    ):
        assert _state(stream, "head_up", tick, payload)["sonicsleep_observations"]["motor"] == {
            "angle": angle,
            "no": 1,
            "status": 1,
        }
    assert _writes(rows, stream, "hold_both_up") == _ticks(*(["29" if raw else "6e01002998"] * 10))
    for payload, axis, angle in (("6e90353265", 1, 50), ("6e90311b4a", 0, 27)):
        assert _state(stream, "hold_both_up", 5, payload)["sonicsleep_observations"]["motor"] == {
            "angle": angle,
            "no": axis,
            "status": 1,
        }
    # Deadline-limited final refreshes in the original binary64 clock capture.
    for name, code in (
        ("legs_up", "26" if raw else "6e01002695"),
        ("cover:both_close", "2a" if raw else "6e01002a99"),
    ):
        assert _writes(rows, stream, name) == [*_ticks(*([code] * 10)), (1100, code)]
    for name, count, ended in (("lease:expire", 18, 2000), ("lease:stop", 12, 1375)):
        row = rows[name]
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream",
            1200,
            800,
        )
        assert _writes(rows, stream, name) == _ticks(*([head] * count))
        assert (row["ended_ms"], row["before_release"]) == (ended, count)
    assert (
        _state(stream, "lease:expire", 15, "6e9035396c")["sonicsleep_observations"]["motor"][
            "angle"
        ]
        == 57
    )
    assert (
        _state(stream, "lease:stop", 10, "6e90354679")["sonicsleep_observations"]["motor"]["angle"]
        == 70
    )
    assert _writes(rows, stream, "stop:back_open") == _ticks(head, head)
    for name in ("stop_all", "head_stop", "feet_stop", "cover:back_stop", "cover:both_stop"):
        assert not _writes(rows, stream, name)
    assert not any(o.payload.hex() in ("6e", "6e01006edd") for o in stream.operations)


@pytest.mark.parametrize("sid", [_RAW, _W1])
@pytest.mark.parametrize("instant", [0, 1])
def test_one_shot_presets_and_confirmed_saves(sid: str, instant: int) -> None:
    rows, stream = _capture(sid, instant)
    for key, recall, save in (
        ("zero_gravity", "6e010045b4", "6e010066d5"),
        ("lounge", "6e010059c8", "6e010065d4"),
        ("tv", "6e010058c7", "6e010064d3"),
        ("anti_snore", "6e010046b5", "6e010069d8"),
        ("1", "6e01002e9d", "6e01002b9a"),
        ("2", "6e01002f9e", "6e01002c9b"),
    ):
        name = "button:sonicsleep_" + key
        load, store = (
            (f"memory_recall_{key}", f"memory_program_{key}")
            if key.isdigit()
            else (name, name + "_save")
        )
        assert _writes(rows, stream, load) == _ticks(recall[6:8] if sid == _RAW else recall)
        assert _writes(rows, stream, store) == _ticks(save[6:8] if sid == _RAW else save)
    assert (
        rows["memory_recall_1"]["step"]
        < rows["memory_program_2"]["step"]
        < rows["memory_recall_2"]["step"]
    )
    # Slot 2 was saved while slot 1's recalled pair was active.
    for name in ("memory_recall_1", "memory_recall_2"):
        for payload, axis, angle in (("6e90352e61", 1, 46), ("6e90311746", 0, 23)):
            assert _state(stream, name, 1, payload)["sonicsleep_observations"]["motor"] == {
                "no": axis,
                "angle": angle,
                "status": 1,
            }


@pytest.mark.parametrize(
    "sid", [_W1, _RAW, "sonicsleep:W2", "sonicsleep:W3", "sonicsleep:W4", "sonicsleep:W5"]
)
@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_toggles_keep_received_fields_and_edits_clear_them(sid: str, instant: int) -> None:
    rows, stream = _capture(sid, instant)
    assert _writes(rows, stream, "alarm:list") == _ticks(_LIST)
    cached = _state(stream, "alarm:list", 1, "6e200d0501020307061e458399")["sonicsleep_alarms"]
    assert cached == [
        {"id": 3, "opaque": 7, "hour": 6, "minute": 30, "mode": 69, "repeat": 131},
        {"id": 9, "opaque": 136, "hour": 250, "minute": 251, "mode": 167, "repeat": 85},
    ]
    assert _writes(rows, stream, "alarm:toggle_off") == _ticks("6e0d200501010307061e458297")
    assert (
        _state(stream, "alarm:toggle_off", 1, "6e07010177")["sonicsleep_observations"][
            "alarm_add_success"
        ]
        is True
    )
    assert _writes(rows, stream, "alarm:toggle_on") == _ticks(_LIST, "6e0d200501010307061e458398")
    refreshed = _state(stream, "alarm:toggle_on", 1, "6e200d0501020307061e458298")
    assert refreshed["sonicsleep_observations"]["alarm"]["repeat"] == 130
    assert _writes(rows, stream, "alarm:new") == [(100, _LIST), (407, "6e0d2005010101000625458396")]
    new = _state(stream, "alarm:readback", 1, "6e200d05010201000625458397")["sonicsleep_alarms"][0]
    assert new == {"id": 1, "opaque": 0, "hour": 6, "minute": 37, "mode": 69, "repeat": 131}
    assert _writes(rows, stream, "alarm:toggle_raw") == _ticks("6e0d200501010988fafba75423")
    assert _writes(rows, stream, "alarm:edit") == _ticks(_LIST, "6e0d200501010900061e458296")
    before = _state(stream, "alarm:edit", 1, "6e200d0501020988fafba75424")[
        "sonicsleep_observations"
    ]["alarm"]
    assert before == {
        "event": "list",
        "id": 9,
        "reserved": 136,
        "hour": 250,
        "minute": 251,
        "mode": 167,
        "repeat": 84,
    }
    assert _writes(rows, stream, "alarm:delete") == _ticks(_LIST, "6e082005020109a7")
    edited = _state(stream, "alarm:delete", 1, "6e200d0501020900061e458297")
    assert edited["sonicsleep_observations"]["alarm"] == {
        "event": "list",
        "id": 9,
        "reserved": 0,
        "hour": 6,
        "minute": 30,
        "mode": 69,
        "repeat": 130,
    }
    assert (
        _state(stream, "alarm:delete", 2, "6e07010278")["sonicsleep_observations"][
            "alarm_cancel_success"
        ]
        is True
    )
    assert _writes(rows, stream, "alarm:after_delete") == _ticks(_LIST)
    assert _state(stream, "alarm:after_delete", 1, "6e200d05010201000625458397")[
        "sonicsleep_alarms"
    ] == [new, cached[0]]


@pytest.mark.parametrize("instant", [0, 1])
def test_form_allocates_first_free_slot_then_explicitly_enables_the_edit(instant: int) -> None:
    rows, stream = _capture(_WRITE, instant)
    assert _writes(rows, stream, "alarm:new") == [(100, _LIST), (407, "6e0d200501010300061e458290")]
    before = _state(stream, "alarm:new", 1, "6e200d0501020700071e450115")
    assert [item["id"] for item in before["sonicsleep_alarms"]] == [7, 2, 1, 9]
    assert _writes(rows, stream, "alarm:edit") == _ticks("6e0d200501010300061e458391")
    assert _writes(rows, stream, "alarm:delete") == _ticks("6e082005020107a5")
    after = _state(stream, "alarm:after_delete", 1, "6e200d0501020300061e458392")
    assert [item["id"] for item in after["sonicsleep_alarms"]] == [3, 2, 1, 9]
    assert after["sonicsleep_alarms"][0] == {
        "id": 3,
        "opaque": 0,
        "hour": 6,
        "minute": 30,
        "mode": 69,
        "repeat": 131,
    }


@pytest.mark.parametrize(("sid", "key"), [(_W1, "alarm:new"), (_WRITE, "alarm:edit")])
def test_only_an_explicit_enabled_sonic_form_satisfies_the_time_control(sid: str, key: str) -> None:
    example = wire_store.load(family="sonicsleep")["scenarios"][sid]
    assert not wire_contract.missing_time_controls(example)
    for change in (
        {"operation": "list"},
        {"operation": "toggle"},
        {"operation": "delete"},
        {"enabled": False},
        {"enabled": 1},
        {"hour": None},
        {"minute": None},
    ):
        case = deepcopy(example)
        data = case["commands"][key]["call"]["data"]
        for field, value in change.items():
            if value is None:
                del data[field]
            else:
                data[field] = value
        assert wire_contract.missing_time_controls(case) == {"alarm"}


@pytest.mark.parametrize("instant", [0, 1])
def test_lost_refresh_reconnects_and_reads_back_persistent_records(instant: int) -> None:
    rows, stream = _capture(_W1, instant)
    fault = rows["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "SonicSleep physical session changed",
        207,
    )
    assert _writes(rows, stream, "fault:link_loss") == _ticks("6e01002493")
    assert [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in stream.device
    name = "reconnect:fault:link_loss"
    assert rows[name]["handles"] == [[258, _TX], [259, _RX]]
    assert _writes(rows, stream, name) == _ticks(
        "6e02010071", "6e08010178", _LINK, *_RESYNC[instant]
    )
    assert _writes(rows, stream, "after_reconnect:list") == _ticks(_LIST)
    assert (
        _state(stream, "after_reconnect:list", 1, "6e200d05010201000625458397", link=1)[
            "sonicsleep_alarms"
        ]
        == _state(stream, "alarm:after_delete", 1, "6e200d05010201000625458397")[
            "sonicsleep_alarms"
        ]
    )
    assert _writes(rows, stream, "after_reconnect:back") == _ticks(*(["6e01002594"] * 10))
    assert (
        _state(stream, "after_reconnect:back", 5, "6e90354477", link=1)["sonicsleep_observations"][
            "motor"
        ]["angle"]
        == 68
    )
    assert stream.published[-1][3:] == ["sonicsleep_link_name", None]


def test_changed_opaque_byte_changes_the_replayed_toggle() -> None:
    snapshot = wire_store.load(family="sonicsleep")
    with asyncio.Runner(debug=False) as runner:
        assert not runner.run(wire_snapshot.replay(snapshot, [_W1], require_full=True))
        events = snapshot["scenarios"][_W1]["info"]["device"]
        next(d for d in events if d[4] == "6e200d0501020307061e458399")[4] = (
            "6e200d0501020300061e458392"
        )
        problem = runner.run(wire_snapshot.replay(snapshot, [_W1], require_full=True))[_W1]
    assert "alarm:toggle_off write 0" in problem
    assert "6e0d200501010300061e458290" in problem and "6e0d200501010307061e458297" in problem
