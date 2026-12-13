"""Svane Remote 1.8 movement, release and opaque memory vectors."""

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Notify
from scripts.wire_beds.svane import SvaneBed
from scripts.wire_inputs import case


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


def test_p1_release_only_stops_its_direction_role() -> None:
    bed = SvaneBed(p2=False)

    def gatt(action: str, service: str, char: str, data: str, at_ms: int) -> bytes:
        return bed.respond_gatt(action, _uuid(service), _uuid(char), bytes.fromhex(data), at_ms, lambda *_: None)

    gatt("write", "abcb", "01ac", "0100", 0)
    gatt("write", "c258", "bae9", "0100", 100)
    with pytest.raises(ValueError, match="Unexpected Svane write"):
        gatt("write", "abcb", "bae9", "0000", 300)
    gatt("write", "abcb", "01ac", "0000", 300)
    assert gatt("read", "abcb", "143d", "", 500).hex() == "8438"
    assert gatt("read", "c258", "143d", "", 500).hex() == "7d13"
    gatt("write", "c258", "bae9", "0000", 500)
    assert gatt("read", "c258", "143d", "", 850).hex() == "7d13"
    gatt("write", "abcb", "143d", "923405", 850)
    assert gatt("read", "abcb", "143d", "", 900).hex() == "923405"


@pytest.mark.parametrize(("sid", "p2", "response"), [
    ("svane", False, False),
    ("svane:props_write", False, True),
    ("svane:props_wwr", False, False),
    ("svane:svane_remote_jmc", True, False),
])
@pytest.mark.parametrize("instant", [0, 1])
def test_capture_motion_release_and_memory(sid: str, p2: bool, response: bool, instant: int) -> None:
    snapshot = wire_store.load(family="svane")
    scenario = snapshot["scenarios"][sid]
    info = scenario["info"]
    timeline = wire_contract.timeline(scenario, snapshot["chars"], instant)
    overlay = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(scenario["commands"], overlay.get("commands", {})))
    targets = overlay.get("gatt_services", info.get("gatt_services", {}))
    services = {
        uuid: service for service, uuids in info["setup"]["gatt"]["services"] for uuid in uuids
    }

    def service_at(index: int) -> str:
        return targets.get(str(index), services[timeline.operations[index - 1].characteristic])[4:8]

    def writes(command: str) -> list[tuple[int, str, str, str]]:
        rows = [(index, op) for index, op in enumerate(timeline.operations, 1)
                if op.command == command and isinstance(op.kind, bool)]
        assert rows and all(op.kind is response for _, op in rows)
        return [
            (op.at_ms - commands[command]["at_ms"], service_at(index),
             op.characteristic[4:8], op.payload.hex())
            for index, op in rows
        ]

    def values(command: str) -> list[tuple[str, str]]:
        return [
            (service_at(trigger), raw)
            for _, trigger, kind, _, raw, *_ in timeline.device
            if kind == "value" and raw and timeline.operations[trigger - 1].command == command
        ]

    assert info["receiver"] == "model"
    assert info["time_controls"] == [] and not overlay.get("gaps", info.get("gaps"))
    assert writes("connect") == [(100, "f92a", "a592", "040000000000")]
    combined = writes("hold_head_up_feet_down")
    if p2:
        assert combined[:2] == [(0, "1234", "1111", "102100000000"), (107, "1234", "1111", "102100000000")]
        assert combined[-1] == (1000, "1234", "1111", "100000000000")
        assert writes("preset_zero_g") == [(0, "1234", "1111", "108100000000")]
        assert writes("memory_recall_1") == [(0, "1234", "1111", "100481388113")]
    else:
        assert combined[:2] == [(0, "abcb", "01ac", "0100"), (107, "c258", "bae9", "0100")]
        assert combined[-2:] == [(1000, "abcb", "01ac", "0000"), (1007, "c258", "bae9", "0000")]
        assert writes("preset_zero_g") == [(0, "abcb", "fb6e", "0300")]
        assert commands["memory_recall_1"]["intended"] and not commands["memory_recall_1"]["writes"]

    start, release = (
        (("1234", "1111", "100200000000"), ("1234", "1111", "100000000000")) if p2
        else (("abcb", "bae9", "0100"), ("abcb", "bae9", "0000"))
    )
    for ending in ("expire", "stop"):
        command = f"lease:{ending}"
        frames = writes(command)
        assert commands[command]["call"]["move"]["method"] == "hold_control"
        assert frames[0][1:] == start and frames[-1][1:] == release
        assert frames[-1][0] >= commands[command]["ended_ms"]

    overlap = writes("motion:overlap")
    if p2:
        assert list(dict.fromkeys(row[3] for row in overlap)) == [
            "100100000000", "102100000000", "102000000000", "100000000000",
        ]
    else:
        head_release = next(i for i, row in enumerate(overlap) if row[1:] == ("abcb", "01ac", "0000"))
        assert ("c258", "bae9", "0100") in [row[1:] for row in overlap[head_release + 1:]]
        assert overlap[-1][1:] == ("c258", "bae9", "0000")

    saved = values("memory_program_1")
    at_rest = values("motion:read_at_rest")
    assert at_rest and at_rest != saved
    assert at_rest == values("motion:read_after_leases")
    assert commands["motion:read_at_rest"]["at_ms"] - commands["motion:read_after_leases"]["at_ms"] >= 500
    assert saved == values("memory:read_recalled_1")
    recalled = writes("memory:recall_saved_1")
    if p2:
        assert recalled == [(0, "1234", "1111", "1004" + saved[0][1][4:])]
        reports = [row[4] for row in timeline.device if row[2] == "notify" and row[5] == 0]
        assert len(set(reports)) > 1 and all(raw.startswith("10") and len(raw) == 12 for raw in reports)
        published = {value for _, _, _, key, value in timeline.published if key == "svane_position_raw"}
        assert all(raw[4:] in published for raw in reports)
    else:
        assert recalled == [(0, "abcb", "143d", saved[0][1]), (1007, "c258", "143d", saved[1][1])]
        assert all(
            any(key == f"svane_{axis}_raw" and value == raw for _, _, _, key, value in timeline.published)
            for axis, (_, raw) in zip(("head", "feet"), saved, strict=True)
        )
    assert not any(kind == "position" for _, _, kind, _, _ in timeline.published)
    subscriptions = {
        (service_at(index), op.characteristic[4:8])
        for index, op in enumerate(timeline.operations, 1) if op.kind == "notify"
    }
    assert subscriptions == ({("1234", "1111")} if p2 else {
        ("1234", "1111"), ("abcb", "143d"), ("c258", "143d"),
    })
    assert subscriptions == {
        (service_at(index), op.characteristic[4:8])
        for index, op in enumerate(timeline.operations, 1) if op.kind == "unnotify"
    }


async def test_p2_save_rejects_truncated_reads_even_with_valid_notifications(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    respond = SvaneBed.respond_gatt

    def truncate(
        bed: SvaneBed, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        result = respond(bed, action, service, uuid, data, now_ms, notify)
        return result[:5] if action == "read" and uuid == _uuid("1111") else result

    monkeypatch.setattr(SvaneBed, "respond_gatt", truncate)
    scenario, layout = case("svane:svane_remote_jmc")
    captured = await wire_snapshot.capture_scenario(scenario, layout)
    assert captured["gaps"] == ["memory_program_1", "memory_program_2"]
    assert any(row[2] == "notify" for row in captured["device"])
    for action in ("memory_program_1", "memory_program_2"):
        result = captured["commands"][action]
        assert (result["status"], result["error"], result["detail"]) == (
            "error", "ValueError", "The bed did not report its position. Reconnect it and try again",
        )
    assert [row[3] for row in captured["commands"]["memory_recall_2"]["writes"]] == ["100482738204"]


async def test_replay_rejects_identical_frames_sent_to_the_other_motor() -> None:
    snapshot = wire_store.load(family="svane")
    record = snapshot["scenarios"]["svane"]
    trace = wire_contract.timeline(record, snapshot["chars"], 0)
    index = next(
        i for i, op in enumerate(trace.operations, 1)
        if op.command == "lease:stop" and op.payload == b"\0\0"
    )
    services = record["info"]["gatt_services"]
    assert services[str(index)] == _uuid("abcb")
    services[str(index)] = _uuid("c258")
    assert "gatt_services" in (await wire_snapshot.replay(snapshot, ["svane"]))["svane"]
