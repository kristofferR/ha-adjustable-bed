"""Check the Solace receiver and the decoded two-instant capture."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route, solace

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_BACK_UP = "ffffffff05000000039701"
_BACK_DOWN = "ffffffff0500000004d6c3"
_STOP = "ffffffff0500000000d700"

# Sleep Sophie 4.0's Q1–Q5 table, including group F's repeated query.
_SLEEP_QUERY_TAILS = {
    "A": ("1600097ec2", "1f0009aec0", "2800091f0e", "310009cec9", "3a0009bf0b"),
    "B": ("1400035f05", "1c0003dec7", "2400035f0a", "2c0003dec8", "3a0009bf0b"),
    "C": ("1800039f06", "2000031ecb", "2800039f09", "3000031f0e", "3800039ecc"),
    "D": ("1800039f06", "2000031ecb", "2800039f09", "3000031f0e", "3a0009bf0b"),
    "E": ("7600097edc", "7f0009aede", "640009ded9", "6d00090edb", "3a0009bf0b"),
    "F": ("640009ded9", "6d00090edb", "640009ded9", "7f0009aede", "3a0009bf0b"),
    "G": ("640009ded9", "6d00090edb", "7600097edc", "7f0009aede", "3a0009bf0b"),
}
# Local 06:45 Mon/Thu/Sun. Variant payloads follow the independent C066/C064
# tables for Sophie and FlexiRest, and MotionFlex's E-ALARM.
_ALARM_WRITES = {
    "auto:motion_flex": "ffffffff010002130106450092010201130705",
    "flexirest:fault": "ffffffff01000213010645009201020101f504",
    "flexirest:qms2": "ffffffff010002130106450092010200130605",
    "flexirest:standard": "ffffffff01000213010645009201020101f504",
    "sophie:fallback": "ffffffff01000213010645009201020101f504",
    "sophie:named": "ffffffff01000213010645009201020101f504",
    "sophie:qms2": "ffffffff01000213010645009201020001f404",
    "sophie:side_alarm": "ffffffff01000213010645009201040101f704",
}


def test_receiver_uses_changed_light_and_saved_state_and_rejects_bad_release() -> None:
    recipe = solace.build(
        Route("solace", "sophie", "arbitrary", {}, {"ble_device_name": "QMS2-1520"})
    )
    assert recipe is not None
    replies: list[str] = []

    def notify(uuid: str, value: bytes) -> None:
        assert uuid == _FFE1
        replies.append(value.hex())

    def write(value: str) -> None:
        recipe.bed.respond("write", _FFE1, bytes.fromhex(value), 0, notify)

    # C026 queries memory 1, C009 clears it, C008 stores it again.
    write("ffffffff03002800039f09")
    with pytest.raises(ValueError, match="query register"):
        write("ffffffff03002800091f0e")  # Valid fallback query on the wrong name route.
    write("ffffffff050000af0a2af7")
    write("ffffffff03002800039f09")
    write("ffffffff050000a00a2f07")
    write("ffffffff03002800039f09")
    # C064 reads the live brightness. C052 changes its value to 2.
    write("ffffffff050005ff23c728")
    write("ffffffff050000022397b9")
    write("ffffffff050005ff23c728")
    assert replies == [
        "ffffffff0306000a",
        "ffffffff050000af0a2af7",
        "ffffffff050000a00a2f07",
        "ffffffff0306000a",
        "ffffffff05000105",
        "ffffffff05000102",
    ]

    write(_BACK_UP)
    # This D814 background-tap literal is valid on Sophie but has no
    # documented STOP effect. Replacing D700 with it must leave motion active.
    write("ffffffff0500000000d814")
    with pytest.raises(ValueError, match="ended without D700 release"):
        recipe.bed.respond("before", "-", b"", 100, notify)
    write(_STOP)
    recipe.bed.respond("before", "-", b"", 110, notify)


def test_both_instants_pin_routes_alarm_bytes_and_lease_endings() -> None:
    snapshot = wire_store.load(family="solace")
    for sid, case in snapshot["scenarios"].items():
        variant = sid.removeprefix("solace:")
        info, commands = case["info"], case["commands"]
        assert info["receiver"] == "model" and not info.get("gaps")
        for instant_id, instant in enumerate(snapshot["capture"]["instants"]):
            timeline = wire_contract.timeline(case, snapshot["chars"], instant_id)
            writes = [op for op in timeline.operations if type(op.kind) is bool]
            sleep = variant.startswith("sleep_sophie:")
            assert all(op.characteristic == _FFE1 and op.kind is not sleep for op in writes)
            assert not any(row[2] == "position" for row in timeline.published)

            if sleep:
                query_tails = _SLEEP_QUERY_TAILS[variant.split(":")[1]]
                queries = [op for op in writes if op.command == "connect"]
                assert [op.payload.hex() for op in queries] == [
                    f"ffffffff0300{tail}" for tail in query_tails
                ]
                assert [op.at_ms for op in queries] == [2000, 2207, 2414, 2621, 2828]
                assert info["time_controls"] == []
                assert commands["recall_after_clear"]["intended"]
                assert commands["recall_saved_memory_1"]["status"] == "ok"

            expire, stop = (90, 40) if sid == "solace" else (2000, 1375)
            for end, at in (("expire", expire), ("stop", stop)):
                lease = f"lease:{end}"
                moves = [op for op in writes if op.command == lease]
                press = _BACK_DOWN if commands[lease]["call"]["action"] == "down" else _BACK_UP
                expected = [(0, press), (at, _STOP)]
                if end == "stop":
                    expected.append((at + 7, _STOP))
                assert [(op.at_ms - moves[0].at_ms, op.payload.hex()) for op in moves] == expected

            clocks = [
                op for op in writes if op.payload.startswith(bytes.fromhex("ffffffff01000111"))
            ]
            assert bool(clocks) == (
                "clock" in info["time_controls"] or variant == "auto:motion_flex"
            )
            for op in clocks:
                utc = datetime.fromisoformat(instant["utc"]).replace(tzinfo=UTC)
                local = (utc + timedelta(milliseconds=op.at_ms)).astimezone(
                    ZoneInfo(instant["zone"])
                )
                calendar = bytes.fromhex(f"{local:%H%M%S}{local.isoweekday():02d}{local:%y%m%d}")
                assert op.payload[8:15] == calendar
                assert int.from_bytes(op.payload[-2:], "little") == sum(op.payload[:-2])
            if variant in _ALARM_WRITES:
                program = [op for op in writes if op.command == "program_local_alarm"]
                assert [op.payload.hex() for op in program] == [_ALARM_WRITES[variant]]
                assert any(
                    row[4][0:16] == "ffffffff01000413"
                    and row[4][18:22] == "0645"
                    and row[0] == program[0].at_ms + 7
                    for row in timeline.device
                )
                time_key = (
                    "solace_alarm_time" if variant == "auto:motion_flex" else "sophie_alarm_time"
                )
                assert any(row[3:] == [time_key, "06:45"] for row in timeline.published)


def test_conditional_controls_and_query_report_formats() -> None:
    cases = wire_store.load(family="solace")["scenarios"]
    gated = cases["solace:sophie"]["commands"]
    enabled_case = cases["solace:sophie:named"]
    enabled = enabled_case["commands"]
    for name in (
        "lights_on",
        "set_synchro_on",
        "set_synchro_off",
        "program_local_alarm",
        "memory_recall_1",
    ):
        assert gated[name]["intended"] and not gated[name]["writes"]
        assert enabled[name]["writes"]
    assert cases["solace:sophie:qms2"]["commands"]["program_qms2_alarm_massage"]["intended"]
    assert enabled["recall_after_clear"]["intended"] and not enabled["recall_after_clear"]["writes"]
    assert enabled["recall_saved_memory_1"]["writes"][0][3] == "ffffffff050000a10a2e97"
    publications = [(row[3], row[4]) for row in enabled_case["info"]["published"]]
    assert ("light_level", 5) in publications
    assert ("synchro_mode", True) in publications and ("synchro_mode", False) in publications

    for name, marker in (
        ("sophie:named", "ffffffff0306000a"),
        ("sophie:fallback", "ffffffff031200aa"),
        ("auto:home_k1", "ffffffff031200aa"),
        ("auto:home_k2_q1", "ffffffff031200aa"),
        ("auto:home_k2_q2", "ffffffff0306000a"),
    ):
        assert marker in {row[4] for row in cases[f"solace:{name}"]["info"]["device"]}


def test_homekobo_q1_saved_reports_are_missed_until_a_program_echo() -> None:
    # HomeKobo N-K1-Q1 and N-K2-Q1 select both memories on AA/AB.
    # The base controller currently recognizes only Q2's 0A/0B at discovery.
    snapshot = wire_store.load(family="solace")
    for route in ("home_k1", "home_k2_q1", "home_k2_q2"):
        case = snapshot["scenarios"][f"solace:auto:{route}"]
        q2 = route == "home_k2_q2"
        for instant in (0, 1):
            trace = wire_contract.timeline(case, snapshot["chars"], instant)
            for slot, q1_marker, q2_marker, program in (
                (1, "ffffffff031200aa", "ffffffff0306000a", "ffffffff050000a00a2f07"),
                (2, "ffffffff031200ab", "ffffffff0306000b", "ffffffff050000b00be307"),
            ):
                report = next(
                    row for row in trace.device if row[4] == (q2_marker if q2 else q1_marker)
                )
                key = f"solace_memory_{slot}_selected"
                publication = next(row for row in trace.published if row[3:] == [key, True])
                if q2:
                    assert publication[0] == report[0]
                else:
                    echo = next(row for row in trace.device if row[4] == program)
                    assert report[0] < publication[0] == echo[0]
