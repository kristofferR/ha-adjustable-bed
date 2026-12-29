"""LINAK Bed Control movement across a dropped BLE link."""

from __future__ import annotations

import pytest

from scripts import wire_contract, wire_store

_SUFFIX = "-338a-1024-8a49-009c0215f78a"
_CONTROL = "99fa0002" + _SUFFIX
_BACK = "99fa0028" + _SUFFIX
_LOSS = "fault:link_loss"
_RECONNECT = "reconnect:fault:link_loss"
_RECOVERED = "fault:recovered"


@pytest.mark.parametrize("instant", (0, 1))
def test_back_hold_loses_its_link_and_recovers_with_fresh_feedback(instant: int) -> None:
    snapshot = wire_store.load(family="linak")
    case = snapshot["scenarios"]["linak:bed_control"]
    ordered = wire_contract.ordered(
        case["commands"], case["info"]["second"]["commands"] if instant else {}
    )
    rows = dict(ordered)
    assert rows["lease:expire"]["step"] < rows["lease:stop"]["step"] < rows[_LOSS]["step"]
    assert [name for name, _ in ordered][-3:] == [_LOSS, _RECONNECT, _RECOVERED]
    fault, reconnect, recovered = (rows[name] for name in (_LOSS, _RECONNECT, _RECOVERED))
    assert (fault["status"], fault["error"], fault["elapsed_ms"]) == (
        "error",
        "BedNotConnectedError",
        321,
    )
    assert fault["intended"]
    assert reconnect["call"]["reconnect"] == rows["connect"]["call"]["start"]
    assert [258, _CONTROL] in reconnect["handles"]
    assert [267, _BACK] in reconnect["handles"]
    assert reconnect["status"] == recovered["status"] == "ok"

    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    start = fault["at_ms"]
    lost = start + 275
    assert [lost, f"before:{_LOSS}", "disconnect", "-", "", "link_loss"] in trace.device
    assert [op for op in trace.operations if op.command == _LOSS] == [
        (start + offset, _LOSS, _CONTROL, True, b"\x0b\x00") for offset in (0, 107, 214)
    ]
    assert not [op for op in trace.operations if lost <= op.at_ms < reconnect["at_ms"]]
    assert [
        (op.kind, op.characteristic) for op in trace.operations if op.command == _RECONNECT
    ] == [
        (kind, f"99fa{char}{_SUFFIX}")
        for kind, char in (
            ("read", "0029"),
            ("notify", "0003"),
            ("read", "0003"),
            ("notify", "0011"),
            ("notify", "0051"),
            ("read", "0051"),
            ("notify", "0028"),
            ("notify", "0027"),
            ("notify", "0026"),
            ("notify", "0025"),
            ("notify", "0024"),
        )
    ]
    assert [op for op in trace.operations if op.command == _RECOVERED] == [
        (recovered["at_ms"] + offset, _RECOVERED, _CONTROL, True, bytes.fromhex(frame))
        # The new session first uses STOP as its readiness probe.
        for offset, frame in (
            (0, "ff00"),
            *((7 + 107 * n, "0a00") for n in range(10)),
            (977, "ff00"),
        )
    ]

    reports = [row for row in trace.device if row[0] >= start and row[2:4] == ["notify", _BACK]]
    original = [row for row in reports if row[0] < lost]
    assert [row[0] - start for row in original] == [7, 257]
    first, moved = (int.from_bytes(bytes.fromhex(row[4]), "little") for row in original)
    assert (first & 0xFFFF) < (moved & 0xFFFF)
    assert first >> 20 == moved >> 20 == 5
    for row in original:
        assert trace.operations[row[1] - 1].command == _LOSS

    fresh = [row for row in reports if row[0] >= lost]
    assert len(fresh) == 6
    assert {row[-1] for row in fresh}.isdisjoint(row[-1] for row in original)
    assert [trace.operations[row[1] - 1].command for row in fresh] == [
        _RECONNECT,
        *([_RECOVERED] * 5),
    ]
    assert fresh[0][0] == reconnect["at_ms"]
    resumed, *moving, stopped = (int.from_bytes(bytes.fromhex(row[4]), "little") for row in fresh)
    assert resumed >> 20 == stopped >> 20 == 0
    assert all(word >> 20 == 0xFFB for word in moving)
    assert (resumed & 0xFFFF) >= (moved & 0xFFFF) > (stopped & 0xFFFF)
    angles = [
        value
        for at, _, kind, key, value in trace.published
        if at >= recovered["at_ms"] and (kind, key) == ("position", "back")
    ]
    assert len(angles) == 6 and angles[-1] < angles[0]


@pytest.mark.parametrize("instant", (0, 1))
def test_bed_control_6_2_frozen_gestures_and_reconnect(instant: int) -> None:
    snapshot = wire_store.load(family="linak")
    cases = snapshot["scenarios"]

    def writes(name: str, command: str) -> list[str]:
        trace = wire_contract.timeline(cases["linak:bed_control_6_2" + name], snapshot["chars"], instant)
        return [op.payload.hex() for op in trace.operations if op.command == command and isinstance(op.kind, bool)]

    assert list(dict.fromkeys(writes(":la10", "preset_both_up"))) == ["3700", "2900", "ff00"]
    assert list(dict.fromkeys(writes(":la10", "preset_flat"))) == ["2000", "3400", "ff00"]
    assert list(dict.fromkeys(writes(":td3", "button:linak_home"))) == ["0000", "fe00"]
    assert list(dict.fromkeys(writes(":td3", "lease:expire"))) == ["3700", "fe00"]
    event = "006409010e00050091000500" if instant else "000bff010e00050091000500"
    assert writes("", "probe:alarm_once") == [event, "100000", "20"]
    assert writes("", "probe:alarm_daily")[-2:] == ["10a0fd", "20"]
    assert writes("", _LOSS) == ["0b00"] * 3
    assert list(dict.fromkeys(writes("", _RECOVERED))) == ["0a00", "fe00"]
    case = cases["linak:bed_control_6_2"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert [(op.kind, op.characteristic) for op in trace.operations if op.command == _RECONNECT][:2] == [
        ("read", "99fa0029" + _SUFFIX),
        ("read", "99fa002a" + _SUFFIX),
    ]
    assert any(row[2:4] == ["notify", _BACK] for row in trace.device)
