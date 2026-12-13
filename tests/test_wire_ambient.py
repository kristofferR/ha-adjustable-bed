"""Ambient 1.1.11 A46 source vectors, stateful readback and replay checks."""

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Notify, Route
from scripts.wire_beds.ambient import AmbientBed, build
from scripts.wire_inputs import case

_WRITE = "6e40aa02-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e40aa03-b5a3-f393-e0a9-e50e24dcca9e"
_STATUS = bytes.fromhex("24 23 9c 42 00 00 de 41 0d")
_LEFT_TV = bytes.fromhex("26 25 80 09 aa 00 29 00 10 00 00 00 00 00 00 41 0a 13")
_RIGHT_ZERO_G = bytes.fromhex("26 25 80 09 bb 00 17 00 18 00 00 00 00 00 00 41 0a 13")
_HEAT_QUERY = bytes.fromhex("51 9f 03 01 03 f7")
_HEAT_ACTION = "number:ambient_right_shoulder_heat=30"
_HEAT_CONFIRMED = "519f020803061e000006000930"


def test_split_receiver_moves_only_the_selected_side_and_rejects_an_unknown_selector() -> None:
    scenario, layout = case("ambient:split")
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "arbitrary label", layout, {}))
    assert recipe is not None and recipe.blocked_hold
    reports: list[bytes] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _NOTIFY
        reports.append(frame)

    def write(frame: bytes, now_ms: int) -> None:
        recipe.bed.respond("write", _WRITE, frame, now_ms, notify)

    recipe.bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    # This target follows the split preset's literal layout but selects a new point.
    altered = _RIGHT_ZERO_G[:6] + b"\x37" + _RIGHT_ZERO_G[7:]
    with pytest.raises(ValueError, match="target selector"):
        write(altered[:4] + b"\xcc" + altered[5:], 10)
    write(altered, 10)
    assert not reports
    write(_STATUS, 410)
    write(_STATUS, 1290)
    assert [packet[4:9] for packet in reports] == [
        bytes.fromhex("aa 29 10 07 09"),
        bytes.fromhex("bb 21 18 00 00"),  # 10 steps from 23 toward 55
        bytes.fromhex("aa 29 10 07 09"),
        bytes.fromhex("bb 37 18 00 00"),
    ]


@pytest.mark.parametrize("sid", ["ambient", "ambient:split"])
@pytest.mark.parametrize("instant", [0, 1])
def test_capture_records_side_targets_heat_confirmation_and_cleanup(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="ambient")
    scenario = snapshot["scenarios"][sid]
    info = scenario["info"]
    timeline = wire_contract.timeline(scenario, snapshot["chars"], instant)
    commands = dict(wire_contract.ordered(scenario["commands"], info["second"]["commands"] if instant else {}))
    traffic = timeline.operations

    assert info["time_controls"] == [] and info["no_lease"] == "Controller declares no renewable hold"
    assert all(not key.startswith("lease:") for key in commands)
    assert traffic[0] == (0, "connect", _NOTIFY, "notify", b"")
    assert traffic[-1][1:] == ("link:unsubscribe", _NOTIFY, "unnotify", b"")
    assert all(op.characteristic == _WRITE and op.kind is True for op in traffic[1:-1])
    assert commands["stop_all"]["intended"] and not commands["stop_all"]["writes"]
    if sid == "ambient:split":
        assert commands["preset_flat"]["intended"] and not commands["preset_flat"]["writes"]
        assert [op.payload for op in traffic if op.command == "button:ambient_left_tv"] == [_LEFT_TV]
        assert [op.payload for op in traffic if op.command == "button:ambient_right_zero_g"] == [_RIGHT_ZERO_G]
    else:
        assert [op.payload for op in traffic if op.command == "preset_flat"] == [
            bytes.fromhex("24 23 55 55 00 00 00 41 0d"),
        ]

    heat_ops = {i: op for i, op in enumerate(traffic, 1) if op.command == _HEAT_ACTION}
    assert [op.payload for op in heat_ops.values()] == [
        _HEAT_QUERY,
        bytes.fromhex("51 9f 01 08 03 06 1e 00 00 06 00 09 2f"),
        _HEAT_QUERY,
        _HEAT_QUERY,
        bytes.fromhex("51 9f 55 03 aa 01 02 f5"),
    ]
    heat_reports = [row for row in timeline.device if row[1] in heat_ops]
    assert [row[4] for row in heat_reports] == [
        "519f0208030600000006000912", "519f0208030600000006000912", _HEAT_CONFIRMED,
    ]
    assert heat_reports[2][0] - heat_reports[1][0] == 807  # 800 ms wait plus a 7 ms write
    assert heat_ops[max(heat_ops)].at_ms - heat_reports[2][0] == 3000
    assert [(key, value) for time, _, _, key, value in timeline.published if time == heat_reports[2][0]] == [
        (f"ambient_{side}_{zone}_heat", level)
        for side, levels in (("right", (30, 0, 0)), ("left", (6, 0, 9)))
        for zone, level in zip(("shoulder", "torso", "legs"), levels, strict=True)
    ]
    timer = next(op for op in traffic if op.payload == bytes.fromhex("51 9f 55 03 aa 01 0c ff"))
    assert timer.command == "heat:low_power"
    refresh_query = next(
        i for i, op in enumerate(traffic, 1) if op.command == "heat:expired" and op.payload == _HEAT_QUERY
    )
    expired = next(row for row in timeline.device if row[1] == refresh_query)
    assert expired[0] >= timer.at_ms + 43_200_000
    assert expired[4] == "519f0208030600000000000003"


@pytest.mark.parametrize("altered", ["519f020803061e000006000900", "519f020803061e00000600082f"])
async def test_heat_rejects_a_bad_checksum_or_a_mismatched_peer_zone(
    altered: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    respond = AmbientBed.respond

    def replace_heat_reply(
        bed: AmbientBed, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        def deliver(target: str, frame: bytes) -> None:
            notify(target, bytes.fromhex(altered) if frame.hex() == _HEAT_CONFIRMED else frame)

        return respond(bed, action, uuid, data, now_ms, deliver)

    monkeypatch.setattr(AmbientBed, "respond", replace_heat_reply)
    scenario, layout = case("ambient")
    captured = await wire_snapshot.capture_scenario(scenario, layout)
    result = captured["commands"][_HEAT_ACTION]
    assert (result["status"], result["error"], result["detail"]) == (
        "error", "HomeAssistantError", "The bed did not confirm all six requested heat levels.",
    )
    assert sum(row[4] for row in result["writes"] if row[3] == _HEAT_QUERY.hex()) == 5
    assert all(not row[3].startswith("519f55") for row in result["writes"])
