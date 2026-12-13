"""Easy Rest 1.1.1 literals from E09/E13/E14, RECHECK and Dec 5 Q1/Q2."""

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.easy_rest import build
from scripts.wire_contract import Operation, read_json, timeline
from scripts.wire_inputs import case

_PATH = Path(__file__).parent / "fixtures/wire_snapshot/easy_rest.json"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_WIRES = {
    "easy_rest": ("05020000000100", "05020000000000"),
    "easy_rest:cb254202:default": ("05020000000100", "05020000000000"),
    "easy_rest:cb254202:star": ("5a0103103000a5", "5a010310300fa5"),
    "easy_rest:cb25_star": ("05020000000100", "05020000000000"),
    "easy_rest:cb37": ("aa000001010401000000", "aa0000010200"),
    "easy_rest:elevate": ("5a0103103040a5", "5a010310300fa5"),
    "easy_rest:f23_star": ("5a0103103000a5", "5a010310300fa5"),
    "easy_rest:j47": ("05020000000100", "05020000000000"),
    "easy_rest:kneading": ("5a0103103000a5", "5a010310300fa5"),
}
_ALARMS = {
    "easy_rest": ("0705ff050623000100", "0705ff050623000000", "00c0"),
    "easy_rest:cb254202:star": ("0705ff0506230001a5", "0705ff0506230000a5", "5ac000a5"),
    "easy_rest:cb254202:default": ("0705ff0506230001a5", "0705ff0506230000a5", "00c0"),
    "easy_rest:cb25_star": ("0705ff0506230001a5", "0705ff0506230000a5", "00c0"),
    "easy_rest:cb37": ("aa000003020800ff050106230000", "aa00000302080000090000000000", "2a000003810100"),
}


@pytest.mark.parametrize("instant", (0, 1))
def test_wire_routes_transport_and_lease_endings(instant: int) -> None:
    fixture = read_json(_PATH)
    assert fixture["scenarios"].keys() == _WIRES.keys()
    for name, (key, stop) in _WIRES.items():
        scenario = fixture["scenarios"][name]
        info = scenario["info"]
        assert info["receiver"] == "model" and not info.get("gaps")
        stream = timeline(scenario, fixture["chars"], instant)
        writes: dict[str, list[Operation]] = defaultdict(list)
        for op in stream.operations:
            if type(op.kind) is bool:
                assert op.kind is False and op.characteristic == _TX
                writes[op.command].append(op)
            elif op.kind in {"notify", "unnotify"}:
                assert op.characteristic == _RX
        latched = name == "easy_rest:cb37"
        for ending, duration in (("expire", 2000), ("stop", 1375)):
            command = f"lease:{ending}"
            row = scenario["commands"][command]
            assert row["call"]["mode"] == ("latched" if latched else "stream")
            assert row["call"]["renew_after_ms"] == 750
            assert row["call"]["duration_ms"] == 1250 < row["ended_ms"] == duration
            frames = writes[command]
            count = 1 if latched else duration // 100
            assert row["before_release"] == count
            assert [op.payload.hex() for op in frames] == [key] * count + [stop] * (1 + (ending == "stop"))
            assert [op.at_ms - frames[0].at_ms for op in frames[:count]] == list(range(0, 100 * count, 100))
            assert frames[count].at_ms - row["at_ms"] >= duration
            assert frames[count].at_ms - row["at_ms"] < duration + 100
        # RECHECK E10: a release before the first free tick can send only STOP.
        assert [op.payload.hex() for op in writes["release:before_tick"]] == [stop]

        probe = scenario["commands"]["lights_toggle"]
        if name == "easy_rest":
            assert not probe.get("intended")
            # The first on request follows a confirmed toggle to on.
            assert not writes["lights_on"]
            for action in ("lights_toggle", "lights_off", "light:on_after_off"):
                assert [op.payload.hex() for op in writes[action]] == [
                    "05020002000000", "00b0", "05020000000000",
                ]
            power = [value for _, _, _, field, value in stream.published if field == "under_bed_lights_on"]
            assert power[:4] == [None, True, None, False]
            assert power[-1] is True
        else:
            assert probe["status"] == "error" and probe.get("intended") and not writes["lights_toggle"]
        if name.startswith(("easy_rest:cb25", "easy_rest:f23", "easy_rest:j47", "easy_rest:kneading")):
            progress = [value for _, _, kind, field, value in stream.published
                        if (kind, field) == ("diagnostic", "motor_progress")]
            first, second = progress
            assert 0 < first[0] < second[0] <= 100
            assert first[1:] == second[1:] and first[2] == 0


@pytest.mark.parametrize("instant", (0, 1))
def test_clock_fields_scheduled_alarm_and_retained_readback(instant: int) -> None:
    fixture = read_json(_PATH)
    reference = fixture["capture"]["instants"][instant]
    start = datetime.fromisoformat(reference["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(reference["zone"]))
    for name, scenario in fixture["scenarios"].items():
        if name == "easy_rest:elevate":
            continue
        stream = timeline(scenario, fixture["chars"], instant)
        writes: dict[str, list[Operation]] = defaultdict(list)
        for op in stream.operations:
            if op.kind is False:
                writes[op.command].append(op)
        if name in _ALARMS:
            assert scenario["info"]["time_controls"] == ["clock", "alarm"]
            clock, = writes["sync_clock"]
            local = start + timedelta(milliseconds=scenario["commands"]["sync_clock"]["at_ms"])
        else:
            # F23, J47 and Kneading only enqueue a Star clock at startup.
            assert "sync_clock" not in writes and "alarm:enable" not in writes
            clock = writes["connect"][-1]
            local = start
        day = (0x01, 0x07)[instant], (0x02, 0x10)[instant], (0x05, 0x04)[instant]
        wall = bytes((*day, local.hour, local.minute, local.second))
        if name == "easy_rest":
            expected = b"\x07\x04\x1a" + wall
        elif name == "easy_rest:cb25_star":
            expected = b"\x07\x4a" + wall
        elif name == "easy_rest:cb37":
            expected = b"\xaa\0\0\x03\x01\x08\x1a" + wall + (b"\x00", b"\x05")[instant]
        else:
            expected = b"\x5a\x14\x07\x4a" + wall + b"\xa5"
        assert clock.payload == expected, name

        if name not in _ALARMS:
            continue
        enabled, disabled, query = _ALARMS[name]
        on = writes["alarm:enable"]
        off = writes["alarm:disable"]
        copies = 1 if name == "easy_rest" else 3
        if name != "easy_rest:cb37":
            assert on[0].payload[:2] == clock.payload[:2]
            on = on[1:]
        assert [op.payload.hex() for op in on] == [enabled] + [query] * copies
        assert [op.payload.hex() for op in off] == [disabled] + [query] * copies
        for command, expected_enabled, time in (
            ("alarm:enable", True, "06:35"),
            ("alarm:disable", False, "00:00" if name == "easy_rest:cb37" else "06:35"),
        ):
            rows = [ordinal for ordinal, (_, trigger, kind, uuid, payload, *_) in enumerate(stream.device, 1)
                    if isinstance(trigger, int) and stream.operations[trigger - 1].command == command
                    and kind == "notify" and uuid == _RX and (payload.startswith("a50c") or payload[6:10] == "0381")]
            assert len(rows) == copies
            assert {field: value for _, ordinal, _, field, value in stream.published if ordinal in rows} == {
                "easy_rest_alarm_time": time, "easy_rest_alarm_enabled": expected_enabled,
            }


def test_altered_manufacturer_selects_default_cb25_and_requires_stop() -> None:
    scenario, layout = case("easy_rest:cb254202:star")
    route = Route(scenario.bed_type, None, "renamed", layout, scenario.entry_data, {
        "manufacturer": "STAR Inc.", "revision": "150",
    })
    recipe = build(route)
    assert recipe is not None
    assert build(replace(route, bed_type="richmat")) is None
    reports: list[tuple[str, bytes]] = []

    def notify(uuid: str, payload: bytes) -> None:
        reports.append((uuid, payload))

    receive = recipe.bed.respond
    receive("subscribe", _RX, b"", 0, notify)
    assert receive("read", _MAKER, b"", 0, notify) == b"STAR Inc."
    with pytest.raises(ValueError, match="No Easy Rest cb254202 command"):
        receive("write", _TX, bytes.fromhex("5a0103103000a5"), 100, notify)
    head_up = bytes.fromhex("05020000000100")
    receive("write", _TX, head_up, 200, notify)
    with pytest.raises(ValueError, match="expected cadence"):
        receive("write", _TX, head_up, 299, notify)
    receive("write", _TX, head_up, 400, notify)
    assert reports == [
        (_RX, bytes.fromhex("a50d00001900280000000f")),
        (_RX, bytes.fromhex("a50d00001e00280000000f")),
    ]
    with pytest.raises(ValueError, match="without STOP"):
        receive("before", "-", b"", 450, notify)
    receive("write", _TX, bytes.fromhex("05020000000000"), 500, notify)
    receive("before", "-", b"", 600, notify)
    # Q1 revision 150 forces the Star clock despite default motor framing.
    with pytest.raises(ValueError, match="Invalid Easy Rest clock weekday"):
        receive("write", _TX, bytes.fromhex("5a14074a010206030405a5"), 600, notify)
    assert receive("write", _TX, bytes.fromhex("5a14074a010205030405a5"), 600, notify) == b""
