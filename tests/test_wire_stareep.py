"""FI and MI use different release timing, feedback formats and clock fields."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot as wire
from scripts import wire_store
from scripts.wire_beds.stareep import _fi, _mi_frame, _mi_items


def test_frozen_fi_and_mi_examples() -> None:
    assert _fi(bytes.fromhex("0500000000")).hex() == "ffffffff0500000000d700"
    assert _fi(bytes.fromhex("0100021301071e000000030001")).hex() == "ffffffff0100021301071e0000000300013c04"
    # MI30 maximum 80, previous minimum 25. MI70 left target 30 Celsius.
    for content, literal in (
        ("a9ffffff5019ffffff", "aa10157626860d2d7c55776e9337945d22d8d643b3"),
        ("e100012c", "aa1015cb43823026f05ec526451cf193b38ad28525"),
        ("5301020304", "aa101533f5ab1873c877b45a5037855e99632ebdbe"),
    ):
        item = bytes.fromhex(content)
        frame = bytes.fromhex(literal)
        assert _mi_frame(item) == frame
        assert _mi_items(frame) == [item]
        with pytest.raises(ValueError, match="CRC"):
            _mi_items(frame[:-1] + bytes([frame[-1] ^ 1]))


def test_stateful_operations_and_fragmented_status(monkeypatch) -> None:
    data = wire_store.load(family="stareep")
    cases = data["scenarios"] = {sid: s for sid, s in data["scenarios"].items() if s["info"]["bed_type"] == "stareep"}
    assert len(cases) == 9
    for sid, case in cases.items():
        info = case["info"]
        commands = case["commands"]
        if sid == "stareep:mi70":
            assert info["no_lease"] and "lease:expire" not in commands
            assert commands["climate:stareep_left_temperature=off"]["call"]["power"] is False
            assert commands["climate:stareep_right_temperature=40"]["call"]["temperature"] == 40
            assert info["device"][0][4].startswith("aa10")
            assert info["device"][0][:2] == info["device"][1][:2]
            assert info["published"][0][1] == 2
            continue
        fi = info["setup"]["protocol_variant"].startswith("fi")
        if fi:
            assert set(info["second"]["commands"]) == {"sync_clock"}
            assert info["entropy"][0][:2] == ["index", 108]
        for end, duration in (("stop", 1375), ("expire", 2000)):
            release = commands[f"lease:{end}"]
            assert release["ended_ms"] == duration
            assert release["writes"][1][0] == duration + (200 if fi else 0)
    for sid in ("stareep:fi21", "stareep:v106:fi21", "stareep:v106:fi12"):
        probe = cases[sid]["commands"]["probe:active_back"]
        first, second, third = probe["step_starts"]
        assert first == [0, 0]
        assert 0 < second[1] < third[1] < len(probe["writes"])
    forbidden = Mock(side_effect=AssertionError("capture path used"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    assert asyncio.run(wire.replay(data, require_full=True)) == {}
    sid = "stareep:mi70"
    cases[sid]["info"]["device"][1][4] = "00"
    assert sid in asyncio.run(wire.replay(data, [sid], require_full=True))
    forbidden.assert_not_called()
