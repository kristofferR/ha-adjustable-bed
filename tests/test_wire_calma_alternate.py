"""Calma 1.0.1 connection-scan branches, December 5 addendum Q1 and Q2."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from scripts import wire_snapshot, wire_store
from scripts.wire_beds import calma, calma_alternate
from tests.test_wire_calma import (
    DOT,
    INFO,
    MAKER,
    REVISION,
    RX,
    STOP,
    UartTrace,
    check_arrows,
    check_loss,
    omit_release,
    route_for,
    stale_report,
)

_STAR = ("5a0103103000a5", "5a0103103001a5", "5a0103103002a5", "5a0103103003a5")
_STAR_STOP = "5a010310300fa5"
_CB37 = (
    "aa000001010401000000",
    "aa000001010402000000",
    "aa000001010404000000",
    "aa000001010408000000",
)
_CB37_STOP = "aa0000010200"
_PAGE1 = "2a000005810901ffff00002225124b"
_PAGE2 = "2a000005810902ffff00002225124b"
_KEEP = "5a0b00a5"


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("name", "advertisement", "star", "alarm_query"),
    [
        ("cb25", "STAR25", False, "00c0"),
        ("cb25-star", "STAR25", True, "5ac000a5"),
        ("cb254202", "STAR254202", False, "00c0"),
        ("cb254257", "STAR254257", True, None),
        ("f23", "STAR254205", True, None),
        ("kneading", "STAR255402", False, None),
    ],
)
def test_cb25_independent_clock_and_motor_selection(
    name: str,
    advertisement: str,
    star: bool,
    alarm_query: str | None,
    instant: int,
) -> None:
    trace = UartTrace(wire_store.load(family="calma_alternate"), "calma:" + name, instant)
    assert trace.info["setup"]["factory_kwargs"]["advertisement_local_name"] == advertisement
    assert trace.stream.operations[:3] == [
        (0, "connect", REVISION, "read", b""),
        (0, "connect", RX, "notify", b""),
        (0, "connect", MAKER, "read", b""),
    ]
    assert trace.stream.device[:3] == [
        [0, 1, "value", REVISION, "313535"],
        [0, 3, "value", MAKER, "53746172" if star else "4f4b494e"],
        [0, 2, "notify", RX, "a50d00001d17291b11001200000000000000", 0],
    ]
    assert [
        0,
        3,
        "diagnostic",
        "motor_position_percent",
        [29, 41, 17, 18, 23, 27],
    ] in trace.stream.published
    # Non-Star CB254202 revision 155 and F23 derivatives also use the Star clock.
    clock = ("074a010205030405", "074a071004021338")[instant]
    sync = ("074a010205030408", "074a07100402133b")[instant]
    if name != "cb25":
        clock, sync = "5a14" + clock + "a5", "5a14" + sync + "a5"
    startup = [(100, _KEEP), (200, clock)] if star else [(100, clock)]
    refresh = [(93, sync)]
    if alarm_query:
        startup.append((700 if star else 600, alarm_query))
        refresh.append((593, alarm_query))
        for key, flag in (("alarm:anti_snore", "01"), ("alarm:disable", "00")):
            assert trace.writes(key) == [(93, "07058104061e00" + flag + "a5"), (593, alarm_query)]
            reply = "a50c00008104061e00" + flag + "00" * (15 if name == "cb254202" else 7)
            state = trace.feedback(key, reply)
            assert state["calma_alarm_time"] == "06:30"
            assert state["calma_alarm_enabled"] is (flag == "01")
    else:
        assert not any(key.startswith("alarm:") for key in trace.commands)
    assert trace.info["time_controls"] == (["clock", "alarm"] if alarm_query else ["clock"])
    assert trace.writes("connect") == startup
    assert trace.writes("sync_clock") == refresh
    arrows, release, flat = (
        (_STAR, _STAR_STOP, "5a0103103010a5") if star else (DOT, STOP, "05020800000000")
    )
    check_arrows(trace, arrows, release)
    assert trace.writes("preset_flat") == [(93, flat), (193, flat), (293, flat), (393, release)]
    for key in ("memory_recall_1", "memory_program_1"):
        assert not trace.writes(key) and trace.commands[key]["intended"]

    # A changed, still-moving report must be published on the refresh itself.
    for key, first, ticks in (("lease:expire", 29, 20), ("lease:stop", 49, 13)):
        for tick in (0, 1, ticks - 1, ticks):
            stopped = tick == ticks
            value = first + tick
            reply = f"a50d0000{value:02x}17291b110012000000000000{int(not stopped):02x}"
            state = trace.feedback(key, reply, write=tick)
            assert state["motor_position_percent"] == [value, 41, 17, 18, 23, 27]
            assert state["motion_stopped"] is stopped
    state = trace.feedback("cover:motor_2_open", "a50d00001d172a1b11001200000000000001", write=1)
    assert state["motor_position_percent"] == [29, 42, 17, 18, 23, 27]
    if name == "cb25-star":
        check_loss(trace, arrows, release)
        assert (
            trace.feedback("fault:link_loss", "a50d00003e17291b11001200000000000001")[
                "motion_stopped"
            ]
            is False
        )
        state = trace.feedback(
            "after_reconnect:move", "a50d00003e17251b11001200000000000000", subscription=1
        )
        assert state["motor_position_percent"] == [62, 37, 17, 18, 23, 27]
    if name in ("kneading", "cb254257"):
        reports = {key: value for _, _, _, key, value in trace.stream.published}
        if name == "kneading":
            assert trace.stream.device[3] == [0, 2, "notify", RX, "a50f000101020258", 0]
            assert reports["kneading"] == {
                "demo_supported": True,
                "mode": 2,
                "on": True,
                "time": 600,
            }
        else:
            assert trace.stream.device[3] == [0, 2, "notify", RX, "5abc1002000000", 0]
            assert (reports["model"], reports["motor_count"]) == ("XBUQ", 3)


@pytest.mark.parametrize("instant", [0, 1])
def test_cb37_configuration_retry_during_latched_arrow_and_alarm_slot_zero(instant: int) -> None:
    trace = UartTrace(wire_store.load(family="calma_alternate"), "calma:cb37", instant)
    assert trace.info["time_controls"] == ["clock", "alarm"]
    assert trace.stream.operations[0] == (0, "connect", RX, "notify", b"")
    clock = ("aa00000301081a01020503040500", "aa00000301081a07100402133805")[instant]
    sync = ("aa00000301081a01020503040800", "aa00000301081a07100402133b05")[instant]
    query = "2a000003810100"
    assert trace.writes("connect") == [
        (100, _PAGE1),
        (200, clock),
        (300, "2a0000058200"),
        (400, clock),
        (500, _PAGE2),
        (900, query),
    ]
    assert trace.writes("sync_clock") == [(93, sync), (593, query)]
    assert (
        trace.feedback("connect", "aa0000058200313535" + "20" * 10, write=2)["software_revision"]
        == "155"
    )
    check_arrows(trace, _CB37, _CB37_STOP, latched=True)
    assert trace.writes("preset_flat") == [(93, "aa000001030109")]
    assert trace.writes("background") == [(12100, _PAGE1), (12200, _PAGE2)]
    assert [op.payload.hex() for op in trace.stream.operations if 10400 <= op.at_ms <= 12400] == [
        _CB37[0],
        _PAGE1,
        _PAGE2,
        _CB37_STOP,
    ]
    for key, second_write, delay in (("connect", 4, 357), ("background", 1, 7)):
        first = trace.feedback(key, "aa00000581000301" + "00" * 12, write=0, delay=delay)
        second = trace.feedback(key, "aa00000581000302" + "00" * 12, write=second_write)
        assert first["configuration_pages"] == [1] and first["configuration_complete"] is False
        assert second["configuration_pages"] == [1, 2] and second["configuration_complete"] is True
    for key, frame, reply, time, enabled in (
        (
            "alarm:anti_snore",
            "aa000003020800810401061e0000",
            "aa000003810000810001061e000000",
            "06:30",
            True,
        ),
        (
            "alarm:disable",
            "aa00000302080000090000000000",
            "aa0000038100000000000000000000",
            "00:00",
            False,
        ),
    ):
        assert trace.writes(key) == [(93, frame), (593, query)]
        state = trace.feedback(key, reply)
        assert state["calma_alarm_time"] == time and state["calma_alarm_enabled"] is enabled
    assert not any(row[3] == "motor_position_percent" for row in trace.stream.published)


@pytest.mark.parametrize("instant", [0, 1])
def test_elevate_revision_read_required_before_uart_and_no_clock(instant: int) -> None:
    snapshot = wire_store.load(family="calma_alternate")
    trace = UartTrace(snapshot, "calma:elevate", instant)
    assert trace.stream.operations[:2] == [
        (0, "connect", REVISION, "read", b""),
        (0, "connect", RX, "notify", b""),
    ]
    assert trace.stream.device == [[0, 1, "value", REVISION, "313535"]]
    assert trace.writes("connect") == [(100, _KEEP)]
    assert not trace.stream.published and not trace.info["time_controls"]
    assert not trace.writes("sync_clock") and trace.commands["sync_clock"]["intended"]
    check_arrows(
        trace, ("5a0103103040a5", "5a0103103041a5", "5a0103103042a5", "5a0103103043a5"), _STAR_STOP
    )
    assert trace.writes("preset_flat") == [(93, "5a0103103046a5")]
    denied = UartTrace(snapshot, "calma:revision-denied", instant)
    assert denied.stream.operations == [(0, "connect", REVISION, "read", b"")]
    assert not denied.stream.published
    assert denied.stream.device == [
        [0, 1, "read_error", REVISION, "", "Calma revision read denied"]
    ]
    row = denied.commands["connect"]
    assert row["error"] == "BleakError" and row["intended"]


def test_alternate_gatt_and_rejection_boundaries() -> None:
    route = route_for("calma:cb25-star")
    recipe = calma_alternate.build(route)
    assert recipe and not calma.build(route)
    assert not calma_alternate.build(route_for("calma"))
    assert not calma_alternate.build(replace(route, variant="cb25"))
    route.layout["properties"][MAKER] = []
    assert not calma_alternate.build(route)
    route.layout["services"][INFO].remove(MAKER)
    assert calma_alternate.build(route)  # An absent manufacturer keeps non-Star framing.
    route.layout["properties"][REVISION] = []
    assert not calma_alternate.build(route)
    reject = recipe.bed.intended
    detail = "Contract Test Bed does not support memory presets."
    assert reject("memory_recall_1", "ServiceValidationError", detail, declared=False)
    assert not reject("memory_recall_1", "ServiceValidationError", detail, declared=True)
    assert not reject("memory_recall_1", "ServiceValidationError", "other", declared=False)
    assert not reject(
        "sync_clock",
        "ServiceValidationError",
        "Contract Test Bed does not support sync clock.",
        declared=False,
    )
    assert not reject("connect", "BleakError", "Calma revision read denied", declared=False)


async def test_cb37_disallows_a_missing_latched_release(monkeypatch: pytest.MonkeyPatch) -> None:
    await omit_release(
        monkeypatch, "calma_alternate", "calma:cb37", _CB37[0], _CB37_STOP, "missing Calma release"
    )


def test_earlier_valid_motion_report_changes_file_only_replay() -> None:
    snapshot = wire_store.load(family="calma_alternate")
    sid = "calma:cb25-star"
    events = snapshot["scenarios"][sid]["info"]["device"]
    first, refresh, *_ = [e for e in events if e[4].startswith("a50d") and e[4].endswith("01")]
    assert "published" in stale_report(snapshot, sid, first, refresh)


def test_elevate_replay_detects_an_altered_release() -> None:
    snapshot = wire_store.load(family="calma_alternate")
    sid = "calma:elevate"
    row = snapshot["scenarios"][sid]["commands"]["cover:motor_1_open"]
    row["writes"][-1][3] = "5a0103103041a5"
    with asyncio.Runner(debug=False) as runner:
        assert (
            "cover:motor_1_open"
            in runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
        )
