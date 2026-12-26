"""Sealy Smart Life China 1.2.6 (126) type-12 remote, both receiver names."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.sealy_smart_life import SealySmartLife, build

_SERVICE = "000000ee-0000-1000-8000-00805f9b34fb"
_TX = "0000ff04-0000-1000-8000-00805f9b34fb"
_RX = "0000ff02-0000-1000-8000-00805f9b34fb"
_VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/sealy_smart_life_vectors.json").read_bytes()
)
_TX_BYTES = {
    int(row["id"].removeprefix("event-"))
    if row["id"].startswith("event-")
    else row["id"]: bytes.fromhex(row["expected_bytes"])
    for row in _VECTORS["tx"]
}
_EVENT = {json.loads(packet)["cmd"]: event for event, packet in _TX_BYTES.items()}
_REPORTS = {row["id"]: row["notification"].encode() for row in _VECTORS["rx"]}
_KSPS = b"KSPSBEDDEMO"
_KSSL = b"KSSLBED00DEMO"
_STOP = 10001
_ZERO = 10002


@pytest.mark.parametrize("side", ["00", "03", "06", "09"])
def test_stored_aliases_share_one_poll_receiver(side: str) -> None:
    _, layout = wire_inputs.case("sealy_smart_life")
    route = Route(
        "sealy_smart_life", None, "independent", layout, {"ble_device_name": f"KSSLBED{side}DEMO"}
    )
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="receiver"):
        bed.respond("write", _TX, _TX_BYTES["poll"], 2000, notify)
    bed.respond("write", _TX, _TX_BYTES["poll"].replace(_KSPS, _KSSL), 2000, notify)
    assert json.loads(notify.call_args.args[1])["id"] == _KSSL.decode()


def test_route_requires_a_matching_name_service_and_both_gatt_roles() -> None:
    scenario, layout = wire_inputs.case("sealy_smart_life")
    route = Route(scenario.bed_type, None, "independent", layout, scenario.entry_data)
    assert build(route)
    assert not build(replace(route, entry_data={"ble_device_name": "KSSLBED01DEMO"}))
    props = layout["properties"]
    props["*"] = []
    assert build(route)
    del props[_TX]
    assert not build(route)
    del props["*"]
    assert build(route)
    props[_TX] = []
    assert not build(route)
    props[_TX] = ["write-without-response"]
    props[_RX] = ["indicate"]
    assert not build(route)
    props[_RX] = ["notify"]
    assert build(route)
    layout["services"]["other"] = layout["services"].pop(_SERVICE)
    assert not build(route)


async def test_live_name_must_match_the_normalized_selection_before_subscribing() -> None:
    scenario, layout = wire_inputs.case("sealy_smart_life")
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.virtual_time(clock):
        scenario, client = wire_snapshot.capture_client(
            replace(scenario, environment={"device_name": "KSSLBED03DEMO"}),
            recorder,
            layout,
            family="sealy_smart_life",
        )
        controller = await wire_snapshot._build(scenario, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
    assert result["error"] == "BedNotConnectedError"
    assert "do not match the selected Sealy Smart Life China receiver" in result["detail"]
    assert not recorder.operations and not recorder.device


def test_receiver_enforces_envelopes_timing_and_separate_release_types() -> None:
    bed, notify = SealySmartLife(_KSPS.decode()), Mock()

    def write(packet: bytes, ms: int) -> None:
        bed.respond("write", _TX, packet, ms, notify)

    press = _TX_BYTES[10007]
    with pytest.raises(ValueError, match="readiness"):
        write(press, 0)
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="Premature"):
        write(_TX_BYTES["poll"], 1999)
    with pytest.raises(ValueError, match="timestamp"):
        write(press.replace(b"1700000000", b"0"), 2000)
    with pytest.raises(ValueError, match="Unknown"):
        write(press.replace(b"F84D", b"F94D"), 2000)
    write(press, 2000)
    with pytest.raises(ValueError, match="400 ms"):
        write(press, 2200)
    with pytest.raises(ValueError, match="same held record"):
        write(press.replace(b"1700000000", b"1700000001"), 2400)
    with pytest.raises(ValueError, match="held STOP"):
        write(_TX_BYTES[_ZERO], 2400)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 2400, notify)
    write(_TX_BYTES[_STOP], 2400)
    with pytest.raises(ValueError, match="200 ms"):
        write(_TX_BYTES[10024], 2599)
    write(_TX_BYTES[10024], 2600)
    with pytest.raises(ValueError, match="zero key"):
        write(_TX_BYTES[_STOP], 2800)
    with pytest.raises(ValueError, match="zero key"):
        write(_TX_BYTES["poll"], 2800)
    write(_TX_BYTES[_ZERO], 2800)
    notify.assert_not_called()


def _capture(sid: str, receiver: bytes, instant: int):
    snapshot = wire_store.load(family="sealy_smart_life")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    overlay = info["second"] if instant else {}
    assert not info["time_controls"] and not overlay.get(
        "interrupted_writes", info.get("interrupted_writes")
    )
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    setup = info["setup"]
    acknowledged = receiver == _KSPS
    assert setup["entry_data"]["ble_device_name"] == (
        "KSPSBEDDEMO" if acknowledged else "KSSLBED03DEMO"
    )
    assert setup["environment"]["device_name"] == receiver.decode()
    assert setup["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    assert setup["gatt"]["properties"] == {
        _TX: ["write"] if acknowledged else ["write", "write-without-response"],
        _RX: ["notify"],
    }
    reconnect = "reconnect:fault:link_loss"
    assert rows[reconnect]["handles"] == [[258, _TX], [259, _RX]]
    assert [op for op in stream.operations if not op.payload] == [
        (0, "connect", _RX, "notify", b""),
        (rows[reconnect]["at_ms"], reconnect, _RX, "notify", b""),
    ]

    # Compare the full frozen JSON bytes, including mixed case and key order. A
    # held key reuses its first timestamp. Follow-ups are built on delivery.
    epoch = (1767323045, 1784147696)[instant]
    frames: dict[str, list[tuple[int, int | str]]] = defaultdict(list)
    built_at: dict[str, int] = {}
    for op in stream.operations:
        if not op.payload:
            continue
        assert op.characteristic == _TX and op.kind is acknowledged
        event = _EVENT[json.loads(op.payload)["cmd"]]
        start = rows[op.command]["at_ms"]
        sent = frames[op.command]
        if not sent or sent[-1][1] != event:
            built_at[op.command] = start + (sent[-1][0] + 7 if sent else 0)
        built = built_at[op.command]
        assert op.payload == _TX_BYTES[event].replace(_KSPS, receiver).replace(
            b"1700000000", str(epoch + built // 1000).encode()
        )
        sent.append((op.at_ms - start, event))
    assert {event for sent in frames.values() for _, event in sent} == _TX_BYTES.keys()
    return rows, stream, frames


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "receiver"), [("sealy_smart_life", _KSSL), ("sealy_smart_life:kspsbed", _KSPS)]
)
def test_type_12_remote_and_release_sequences(sid: str, receiver: bytes, instant: int) -> None:
    rows, stream, frames = _capture(sid, receiver, instant)
    assert frames["head_up"] == [(0, 10007), (400, 10007), (800, _STOP)]
    assert frames["stop_all"] == [(193, _STOP)]
    recall_then_stop = frames["stop_after_flat"]
    assert [command for _, command in recall_then_stop] == [10003, _ZERO, 10007, 10007, _STOP]
    assert [
        second[0] - first[0] for first, second in zip(recall_then_stop, recall_then_stop[1:], strict=False)
    ] == [200, 200, 400, 200]
    for direction, key in (
        ("back_up", 10007),
        ("back_down", 10008),
        ("legs_up", 10005),
        ("legs_down", 10006),
    ):
        assert frames["hold_" + direction] == [(193, key), (593, key), (993, key), (1193, _STOP)]
    for preset, key in (
        ("memory_recall_1", 10047),
        ("preset_tv", 10048),
        ("preset_reading", 10049),
    ):
        assert frames[preset] == [(193, key), (393, _STOP)]
    for slot, key in (("memory_1", 10047), ("tv", 10048), ("reading", 10049)):
        assert frames["button:program_" + slot] == [
            *((193 + 400 * i, key) for i in range(16)),
            (6593, _STOP),
        ]
    assert frames["memory_program_1"] == frames["button:program_memory_1"]
    for name, key in {
        "preset_flat": 10003,
        "button:pressure_relief": 10004,
        "lights_toggle": 10024,
        "massage_off": 10019,
        "button:leg_massage": 10021,
        "button:massage_timer": 10026,
        "button:sleep": 10032,
        "massage_mode_step": 10044,
        "button:pre_relax": 10050,
    }.items():
        assert frames[name] == [(193, key), (393, _ZERO)]
    for height, level in enumerate(("low", "medium", "high"), 1):
        assert frames["button:anti_snore_demo_" + level] == [(193, f"demo-{height}")]

    for name, end, count in (("lease:expire", 2000, 5), ("lease:stop", 1375, 4)):
        call = rows[name]["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (rows[name]["ended_ms"], rows[name]["before_release"]) == (end, count)
    assert frames["lease:expire"] == [*((193 + i * 400, 10007) for i in range(5)), (2000, _STOP)]
    # The explicit scheduler STOP is distinct from the interrupted gesture's cleanup.
    assert frames["lease:stop"] == [
        *((i * 400, 10007) for i in range(4)),
        (1400, _STOP),
        (1600, _STOP),
    ]
    fault = rows["fault:link_loss"]
    assert fault["intended"] and fault["elapsed_ms"] == 800
    assert fault["error"] == "BedNotConnectedError" and fault["call"]["expect"] == "supported"
    assert fault["detail"] == (
        "The bed is not connected. Check that it is powered on and in range, then try again."
    )
    assert frames["fault:link_loss"] == [(0, 10007), (400, 10007)]
    assert stream.device[3] == [
        fault["at_ms"] + 550,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert rows["reconnect:fault:link_loss"]["at_ms"] == fault["at_ms"] + 800


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "receiver"), [("sealy_smart_life", _KSSL), ("sealy_smart_life:kspsbed", _KSPS)]
)
def test_polls_drive_conditional_light_commands_and_full_feedback(
    sid: str, receiver: bytes, instant: int
) -> None:
    rows, stream, frames = _capture(sid, receiver, instant)
    layout_2e = receiver == _KSPS
    toggle = [(193, "poll"), (393, 10024), (593, _ZERO)]
    assert frames["lights_on"] == ([(193, "poll")] if layout_2e else toggle)
    assert frames["lights_off"] == toggle
    assert frames["async_refresh_diagnostics"] == [(193, "poll")]
    assert frames["after_reconnect:lights_off"] == [(2000, "poll")]
    assert len(stream.device) == 5
    reference = _REPORTS["layout-2e" if layout_2e else "layout-other"]
    assert bytes.fromhex(stream.device[0][4]) == reference.replace(_KSPS, receiver)
    levels = (10, 3, 6, 2) if layout_2e else (21, 3, 1, 3)
    for n, name, values in (
        (1, "lights_on", (layout_2e, *levels)),
        (2, "lights_off", (True, *levels)),
        (3, "async_refresh_diagnostics", (False, 0, 0, 0, 0)),
        (5, "after_reconnect:lights_off", (False, 10, 0, 1, 1)),
    ):
        at, trigger, kind, char, _, subscription = stream.device[n - 1]
        poll = stream.operations[trigger - 1]
        assert poll.command == name and poll.payload == _TX_BYTES["poll"].replace(_KSPS, receiver)
        assert (at, kind, char, subscription) == (poll.at_ms + 7, "notify", _RX, int(n == 5))
        assert [event[2:] for event in stream.published if event[:2] == [at, n]] == [
            ["state", "under_bed_lights_on", values[0]],
            ["state", "massage_timer", values[1]],
            ["diagnostic", "head_massage_level", values[2]],
            ["diagnostic", "leg_massage_level", values[3]],
            ["diagnostic", "massage_mode", values[4]],
        ]
    assert [event for event in stream.published if event[1] == 4] == [
        [at, 4, "state", key, None]
        for at in (stream.device[3][0], rows["reconnect:fault:link_loss"]["at_ms"])
        for key in ("under_bed_lights_on", "massage_timer")
    ]


async def test_replay_rejects_a_stale_report_even_when_the_light_matches() -> None:
    snapshot = wire_store.load(family="sealy_smart_life")
    sid = "sealy_smart_life"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    device = snapshot["scenarios"][sid]["info"]["device"]
    device[-1][4] = device[2][4]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published at" in failures[sid]
