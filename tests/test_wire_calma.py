"""Calma 1.0.1 CB24 Dot, from the P1 command table and 29 frozen vectors."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route, calma

UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
INFO = "0000180a-0000-1000-8000-00805f9b34fb"

DOT = ("05020000000100", "05020000000200", "05020000000400", "05020000000800")
STOP = "05020000000000"


def route_for(sid: str) -> Route:
    scenario, layout = wire_inputs.case(sid)
    return Route(
        scenario.bed_type,
        scenario.protocol_variant,
        "different-label",
        layout,
        scenario.entry_data,
        scenario.receiver_options,
    )


class UartTrace:
    """Inspect one instant, keeping command offsets and device ordinals together."""

    def __init__(
        self, snapshot: wire_store.Snapshot, sid: str, instant: int, *, response: bool = False
    ) -> None:
        case = snapshot["scenarios"][sid]
        self.info = case["info"]
        delta = self.info["second"] if instant else {}
        self.commands = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
        self.stream = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
        self.services = delta.get("gatt_services", self.info.get("gatt_services", {}))
        assert not delta.get("interrupted_writes", self.info.get("interrupted_writes"))
        gatt = self.info["setup"]["gatt"]
        assert {TX, RX} <= set(dict(gatt["services"])[UART])
        assert gatt["properties"][TX] == ["write" if response else "write-without-response"]
        assert gatt["properties"][RX] in (["notify"], ["indicate"])
        if "session:unsubscribe" in self.commands:
            assert self.stream.operations[-1] == (
                self.commands["session:unsubscribe"]["at_ms"],
                "session:unsubscribe",
                RX,
                "unnotify",
                b"",
            )
        for op in self.stream.operations:
            if op.kind in ("notify", "unnotify"):
                assert op.characteristic == RX
            elif op.kind == "read":
                assert op.characteristic in dict(gatt["services"])[INFO]
                assert gatt["properties"][op.characteristic] == ["read"]
            else:
                assert op.kind is response and op.characteristic == TX

    def writes(self, name: str) -> list[tuple[int, str]]:
        start = self.commands[name].get("at_ms", 0)
        return [
            (op.at_ms - start, op.payload.hex())
            for op in self.stream.operations
            if op.command == name and isinstance(op.kind, bool)
        ]

    def feedback(
        self,
        name: str,
        frame: str,
        *,
        write: int = -1,
        delay: int = 7,
        subscription: int = 0,
    ) -> dict[str, Any]:
        trigger, op = [
            (i, op)
            for i, op in enumerate(self.stream.operations, 1)
            if op.command == name and isinstance(op.kind, bool)
        ][write]
        ((ordinal, event),) = [
            (i, e) for i, e in enumerate(self.stream.device, 1) if e[1] == trigger
        ]
        assert event == [op.at_ms + delay, trigger, "notify", RX, frame, subscription]
        return {
            key: value
            for at, count, _, key, value in self.stream.published
            if (at, count) == (event[0], ordinal)
        }


async def omit_release(
    monkeypatch: pytest.MonkeyPatch,
    family: str,
    sid: str,
    arrow: str,
    release: str,
    error: str,
) -> None:
    """Lose a delivered release at the model boundary, before the next command."""
    original = wire_snapshot.ModelClient.respond
    armed = False

    def suppress(client, trigger, action, uuid, data=b""):
        nonlocal armed
        if action == "write" and data.hex() == arrow:
            armed = True
        if armed and action == "write" and data.hex() == release:
            armed = False
            return b""
        return original(client, trigger, action, uuid, data)

    monkeypatch.setattr(wire_snapshot.ModelClient, "respond", suppress)
    with pytest.raises(ValueError, match=error):
        await wire_snapshot.capture_scenario(*wire_inputs.case(sid), family=family)


def check_arrows(
    trace: UartTrace, arrows: tuple[str, ...], release: str, *, latched: bool = False
) -> None:
    for arrow, key in zip(arrows, ("1_open", "1_close", "2_open", "2_close"), strict=True):
        frames = [(93 + i * 100, arrow) for i in range(1 if latched else 4)]
        assert trace.writes(f"cover:motor_{key}") == [*frames, (493, release)]
    assert trace.writes("stop_all") == [(93, release)]
    for end, count, deadline, stop in (("expire", 20, 2000, 2093), ("stop", 13, 1375, 1393)):
        key = f"lease:{end}"
        row = trace.commands[key]
        assert row["call"]["mode"] == ("latched" if latched else "stream")
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert row["ended_ms"] == deadline
        held = [(93 + 100 * i, arrows[0]) for i in range(1 if latched else count)]
        assert row["before_release"] == len(held)
        assert trace.writes(key) == [*held, (stop, release)]
    for part in ("head", "back", "legs", "feet"):
        for direction in ("up", "down"):
            row = trace.commands[f"{part}_{direction}"]
            assert (
                row["error"] == "ServiceValidationError" and row["intended"] and not row["writes"]
            )
            assert row["detail"] == f"Contract Test Bed does not support {part} movement."


def check_loss(trace: UartTrace, arrows: tuple[str, ...], release: str) -> None:
    fault = trace.commands["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["intended"]
    assert fault["elapsed_ms"] == 193
    assert trace.writes("fault:link_loss") == [(93, arrows[0])]
    assert [e for e in trace.stream.device if e[2] == "disconnect"] == [
        [fault["at_ms"] + 145, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = trace.commands["reconnect:fault:link_loss"]
    assert reconnect["call"]["first_handle"] == 257 and reconnect["status"] == "ok"
    assert trace.writes("after_reconnect:move") == [
        *((93 + i * 100, arrows[3]) for i in range(4)),
        (493, release),
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_dot_vectors_and_clocked_actions(instant: int) -> None:
    snapshot = wire_store.load(family="calma")
    trace = UartTrace(snapshot, "calma", instant)
    assert trace.info["setup"]["factory_kwargs"] == {
        "advertisement_local_name": "SMARTBED2",
        "manufacturer_data": {"1": "444f540002"},
    }
    assert trace.stream.operations[0] == (0, "connect", RX, "notify", b"")
    assert trace.info["time_controls"] == ["clock", "alarm"]
    assert trace.writes("connect") == [
        (100, ("07041a010205030405", "07041a071004021338")[instant]),
        (600, "00c0"),
    ]
    assert trace.writes("sync_clock") == [
        (93, ("07041a010205030414", "07041a07100402140b")[instant]),
        (593, "00c0"),
    ]
    check_arrows(trace, DOT, STOP)
    check_loss(trace, DOT, STOP)
    assert not any(p[2] == "position" for p in trace.stream.published)
    vectors = json.loads((Path(__file__).parent / "fixtures/calma_vectors.json").read_text())
    frames = {op.payload for op in trace.stream.operations if op.kind is False}
    replies = {bytes.fromhex(e[4]) for e in trace.stream.device if e[2] == "notify"}
    assert [
        label
        for label, data, *_ in vectors
        if bytes.fromhex(data) not in (replies if label.startswith("rx-") else frames)
    ] == [
        "clock-sun",
        "clock-tue",
    ]
    for recall, save, key in (
        ("memory_recall_1", "memory_program_1", "05020001000000"),
        ("memory_recall_2", "memory_program_2", "05020004000000"),
        ("preset_zero_g", "button:calma_save_zero_g", "05020000100000"),
        ("preset_anti_snore", "button:calma_save_anti_snore", "05020000800000"),
        ("preset_tv", "button:calma_save_tv", "05020000400000"),
    ):
        assert trace.writes(recall) == [(93, key)]
        assert trace.writes(save) == [(93 + 100 * i, key) for i in range(55)]
    assert trace.writes("button:calma_reset_memory") == [
        (93 + 100 * i, "05020800100000") for i in range(55)
    ]
    assert trace.writes("preset_flat") == [(93, "05020800000000")]
    assert trace.writes("alarm:clear") == [(93, "070500000000000000"), (593, "00c0")]
    assert trace.writes("alarm:anti_snore") == [
        (93, ("07041a010205030439", "07041a071004021430")[instant]),
        (193, "07058104061e000100"),
        (593, "00c0"),
    ]
    assert trace.writes("alarm:disable") == [(93, "07058104061e000000"), (593, "00c0")]
    assert trace.writes("alarm:flat") == [
        (93, ("07041a01020503043a", "07041a071004021431")[instant]),
        (193, "0705c009173b000100"),
        (593, "00c0"),
    ]
    for key, record, time, enabled in (
        ("alarm:clear", "000000000000", "00:00", False),
        ("alarm:anti_snore", "8104061e0001", "06:30", True),
        ("alarm:disable", "8104061e0000", "06:30", False),
        ("alarm:flat", "c009173b0001", "23:59", True),
        ("reconnect:fault:link_loss", "c009173b0001", "23:59", True),
    ):
        state = trace.feedback(
            key, "a50c0000" + record + "00" * 7, subscription=int(key.startswith("reconnect"))
        )
        assert state["calma_alarm_time"] == time and state["calma_alarm_enabled"] is enabled


@pytest.mark.parametrize("instant", [0, 1])
def test_reported_and_unknown_light(instant: int) -> None:
    snapshot = wire_store.load(family="calma")
    trace = UartTrace(snapshot, "calma", instant)
    assert trace.stream.device[0] == [0, 1, "notify", RX, "a50b0000025902030400000000010000", 0]
    assert [0, 1, "state", "under_bed_lights_on", True] in trace.stream.published
    assert [
        0,
        1,
        "diagnostic",
        "bed_status",
        {
            "mode": 2,
            "timer_bucket": 2,
            "light": True,
            "intensity_1": 1,
            "intensity_2": 0,
        },
    ] in trace.stream.published
    for name, value in (("lights_toggle", False), ("lights_on", True), ("lights_off", False)):
        assert trace.writes(name) == [(93, "05020002000000"), (193, "00b0")]
        reply = "a5b0" + "00" * 11 + ("03" if value else "02") + "0000"
        assert trace.feedback(name, reply)["under_bed_lights_on"] is value
    silent = UartTrace(snapshot, "calma:light-silent", instant)
    assert silent.writes("lights_toggle") == trace.writes("lights_toggle")
    assert all(e[4].startswith("a50c") for e in silent.stream.device)
    for name in ("lights_on", "lights_off"):
        row = silent.commands[name]
        assert silent.writes(name) == [(93, "00b0")]
        assert row["error"] == "ServiceValidationError" and row["intended"]
        for feedback in (True, False):
            device = calma.Dot(light_feedback=feedback)
            assert (
                bool(device.intended(name, row["error"], row["detail"], declared=False)) != feedback
            )
            assert not device.intended(name, row["error"], "changed", declared=False)
            assert not device.intended(name, row["error"], row["detail"], declared=True)


def test_dot_requires_both_uart_roles_and_respects_explicit_empty_properties() -> None:
    route = route_for("calma")
    assert calma.build(route)
    assert not calma.build(replace(route, variant="other"))
    assert not calma.build(replace(route, receiver_options={"receiver": "cb25"}))
    assert not calma.build(replace(route, layout={"services": {INFO: [TX, RX]}}))
    props = route.layout["properties"]
    props["*"] = []
    assert calma.build(route)
    del props[RX]
    assert not calma.build(route)
    props["*"] = ["indicate"]
    assert calma.build(route)
    props[RX] = []
    assert not calma.build(route)
    del route.layout["properties"]
    assert calma.build(route)


async def test_dot_cannot_lose_a_release(monkeypatch: pytest.MonkeyPatch) -> None:
    await omit_release(monkeypatch, "calma", "calma", DOT[0], STOP, "missing Calma release")


def stale_report(snapshot: wire_store.Snapshot, sid: str, earlier: list, later: list) -> str:
    assert earlier[0] < later[0] and earlier[4] != later[4]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        later[4] = earlier[4]
        return runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]


def test_stale_light_report_changes_file_only_replay() -> None:
    snapshot = wire_store.load(family="calma")
    events = snapshot["scenarios"]["calma"]["info"]["device"]
    _, bright, dark, _ = [e for e in events if e[4].startswith("a5b0")]
    assert "published" in stale_report(snapshot, "calma", bright, dark)
