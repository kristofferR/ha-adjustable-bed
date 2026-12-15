"""TALY SLEEP 0.2.84 ordinary routes and synthetic FFE1 feedback."""

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.taly import TalyReceiver, build
from scripts.wire_inputs import case

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe3-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe1-0000-1000-8000-00805f9b34fb"
_VECTORS = {
    row["id"]: bytes.fromhex(row["expected"]).hex()
    for row in wire_contract.read_json(Path(__file__).parent / "fixtures/taly_vectors.json")[
        "frames"
    ]
}
# Application address and check header by exact route. FE is broadcast on
# transmission and can carry the panel's application address on receipt.
_AUTH = {
    "bedstead": ("a1234567", "01002b140f"),
    "hub-a3": ("f1312345", "fd14020600"),
    "airbag-a3": ("a1312345", "ff14021100"),
    "airbag-a6": ("a1612345", "ff14021100"),
    "airbag-a12": ("a0112345", "ff14021100"),
    "sealy-trial": ("a0123456", "ff14021100"),
    "mono-v1": ("b0112345", "fe14000b00"),
    "mono-v2": ("b0112345", "fe14000b00"),
    "stereo-v2": ("b0212345", "fe14000b00"),
}


def _seal(prefix: str) -> str:
    """Check variable fields independently, including signed vectors retargeted to a slot."""
    data = bytes.fromhex(prefix)
    if data[4] == 1:
        check = sum(data) & 0xFFFF
    else:
        table = (
            0,
            0xCC01,
            0xD801,
            0x1400,
            0xF001,
            0x3C00,
            0x2800,
            0xE401,
            0xA001,
            0x6C00,
            0x7800,
            0xB401,
            0x5000,
            0x9C01,
            0x8801,
            0x4400,
        )
        check = 0xFFFF
        for byte in data:
            check ^= byte
            check = (check >> 4) ^ table[check & 15]
            check = (check >> 4) ^ table[check & 15]
    return prefix + check.to_bytes(2, "little").hex()


def _check(variant: str, pin: str = "ffffff") -> tuple[str, str]:
    address, header = _AUTH[variant]
    tx = "ffffffff" if header.startswith("fe") else address
    response = "01002b14af" if variant == "bedstead" else header
    result = "aa" if pin == "ffffff" else "bb"
    return _seal(
        tx + header + "aabbccddeeff" + pin
    ), address + response + "00" * 6 + result + "00" * 4


@dataclass
class _Trace:
    run: wire_contract.Timeline
    rows: dict
    writes: dict[str, list[tuple[int, str]]]

    def diagnostics(self, key: str) -> list[dict]:
        return [r[4] for r in self.run.published if r[2:4] == ["diagnostic", key]]


def _trace(sid: str, instant: int) -> _Trace:
    snapshot = wire_store.load(family="taly")
    scenario = snapshot["scenarios"][sid]
    info = scenario["info"]
    rows = dict(
        wire_contract.ordered(scenario["commands"], info["second"]["commands"] if instant else {})
    )
    run = wire_contract.timeline(scenario, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = {name: [] for name in rows}
    for op in run.operations:
        if isinstance(op.kind, bool):
            writes[op.command].append(
                (op.at_ms - rows[op.command].get("at_ms", 0), op.payload.hex())
            )
    return _Trace(run, rows, writes)


@pytest.mark.parametrize("instant", (0, 1))
def test_endpoints_admission_and_local_time(instant: int) -> None:
    snapshot = wire_store.load(family="taly")
    for sid, scenario in snapshot["scenarios"].items():
        info = scenario["info"]
        assert info["receiver"] == "model" and not info.get("gaps")
        variant = info["setup"]["protocol_variant"]
        single = sid == "taly:hub-a3:single"
        trace = _trace(sid, instant)
        run = trace.run
        request, reply = _check(variant)
        assert run.operations[:2] == [
            (0, "connect", _NOTIFY, "notify", b""),
            (0, "connect", _WRITE, single, bytes.fromhex(request)),
        ]
        assert run.device[0] == [7, 2, "notify", _NOTIFY, reply, 0]
        unsubscribe = next(i for i, op in enumerate(run.operations) if op.kind == "unnotify")
        assert run.operations[unsubscribe][1:] == ("session:unsubscribe", _NOTIFY, "unnotify", b"")
        # The final drain can still poll the connected device, without delivery.
        assert all(op.command == "background" for op in run.operations[unsubscribe + 1 :])
        assert not any(row[2] == "position" for row in run.published)
        for i, op in enumerate(run.operations, 1):
            if single:
                assert info["gatt_services"][str(i)] == _SERVICE
            if op.kind in ("notify", "unnotify"):
                assert op.characteristic == _NOTIFY
            else:
                assert op.characteristic == _WRITE and op.kind is single
        for at, trigger, kind, uuid, payload, sub in run.device:
            if kind == "disconnect":
                assert sid == "taly" and trigger == "before:fault:link_loss"
                continue
            assert trigger <= unsubscribe
            op = run.operations[trigger - 1]
            assert (at, kind, uuid) == (op.at_ms + 7, "notify", _NOTIFY)
            assert sub == int(sid == "taly" and at > trace.rows["fault:link_loss"]["at_ms"])
            if op.payload[4:5] == b"\xfe" and len(op.payload) >= 10:
                assert payload.startswith("a1234570" if variant == "hub-a3" else _AUTH[variant][0])
        if variant == "bedstead":
            expected = ["clock", "alarm"]
            clock = ("ffffffff01000111030410052601025404", "ffffffff01000111022001042607167904")
        elif variant == "hub-a3":
            expected = ["clock", "alarm"] if single else ["clock"]
            clock = (
                "f1312345fd14030400000304050526010200c5db",
                "f1312345fd1403040000021956042607160017b4",
            )
        elif variant.startswith(("mono", "stereo")):
            expected = ["clock"]
            clock = (
                "fffffffffe14000700002601020304050500aedf",
                "fffffffffe1400070000260716021956040001e6",
            )
        else:
            # Old direct method probe. No air-only clock is advertised.
            expected = []
            clock = ("ffffffff01000111030405052601024904", "ffffffff0100011102195604260716c704")
            assert "expect" not in trace.rows["sync_clock"]["call"]
        assert info["time_controls"] == expected
        assert trace.writes["sync_clock"] == [(0, clock[instant])]
        if "alarm" in expected:
            assert trace.writes["alarm:enabled_0715"] == [
                (0, "ffffffff01000213010715000a000101013c04")
            ]
            at = trace.rows["alarm:enabled_0715"]["at_ms"] + 7
            saved = next(i for i, r in enumerate(run.device, 1) if r[0] == at)
            assert run.device[saved - 1][4] == "ffffffff010004130f0715000a000101010000"
            assert [at, saved, "state", "taly_alarm_enabled", True] in run.published
            for report in trace.diagnostics("bed"):
                assert report["right" if single else "direct"]["alarm"] == {
                    "enabled": True,
                    "time": "07:15",
                    "kind": "standard",
                    "wake_action": "zero_g",
                    "weekdays": [0, 2],
                    "massage": True,
                    "ring": True,
                }
        else:
            assert all(not op.payload.hex().startswith("ffffffff010002") for op in run.operations)


@pytest.mark.parametrize("sid", ("taly", "taly:hub-a3", "taly:sealy-trial", "taly:mono-v2"))
async def test_pin_denial_ends_startup_before_any_control(sid: str) -> None:
    scenario, layout = case(sid)
    assert scenario.protocol_variant
    request, reply = _check(scenario.protocol_variant, "dd12ab")
    denied = replace(scenario, entry_data={**scenario.entry_data, "taly_pin": "12AB"})
    recipe = build(
        Route(denied.bed_type, denied.protocol_variant, "label", layout, denied.entry_data)
    )
    assert recipe is not None
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    client = wire_snapshot.ModelClient(recorder, layout, recipe)
    with wire_snapshot.virtual_time(clock):
        controller = await wire_snapshot._build(denied, client)
        result = await wire_snapshot._connect(controller, recorder, clock)
        await asyncio.sleep(2)
        client.check_model()
    assert result["status"] == "error" and result["error"] == "BedGattAccessDeniedError"
    assert result["detail"] == "The receiver denied access to its Bluetooth feedback channel."
    assert recorder.events == [
        (0, _NOTIFY, "notify", b""),
        (0, _WRITE, False, bytes.fromhex(request)),
    ]
    assert recorder.device == [[7, 2, "notify", _NOTIFY, reply, 0]]
    assert not recorder.background
    assert recorder.published == (
        [[7, 1, "state", "under_bed_lights_on", None], [7, 1, "state", "light_level", None]]
        if sid == "taly"
        else []
    )


@pytest.mark.parametrize("instant", (0, 1))
def test_bedstead_holds_light_memory_and_recovery(instant: int) -> None:
    trace = _trace("taly", instant)
    writes, rows, run = trace.writes, trace.rows, trace.run
    start, down, stop = (_VECTORS[k] for k in ("back-raise", "back-lower", "stop"))
    assert writes["connect"][2:] == [
        (114, _VECTORS["observer-presence"]),
        (221, _VECTORS["features"]),
        (328, _VECTORS["light-memory"]),
        (435, "a123456701001c1404000000000000000000a501"),
    ]
    assert writes["hold_back_up"] == [(0, start), (1007, stop)]
    assert writes["stop:back_open"] == [(0, start), (300, stop), (407, stop)]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        cmd = f"lease:{end}"
        assert rows[cmd]["call"]["renew_after_ms"] == 750
        assert (rows[cmd]["before_release"], rows[cmd]["ended_ms"]) == (1, deadline)
        assert writes[cmd] == [(0, start), (deadline, stop)] + (
            [(deadline + 107, stop)] if end == "stop" else []
        )
    assert writes["memory_program_1"] == [
        (0, "a1234567050000af0a904e"),
        (7, _VECTORS["memory1-save"]),
    ]
    assert writes["light_level_10"] == [(0, "a1234567050000102321a0")]
    # The 4B report cleared the level before the first save. Setting it
    # again stores decimal ten in light memory, not the key's BCD 10.
    assert writes["button:save_light_memory"] == [(0, "a123456701001c1403000003000000000000a701")]
    assert writes["memory:save_lit"] == [
        (0, "a1234567050000102321a0"),
        (7, "a123456701001c1403000a03000000000000b101"),
    ]
    initial, reloaded = trace.diagnostics("bed")
    assert initial["direct"]["light_memory"] == [0, 3]
    assert reloaded["direct"]["light_memory"] == [10, 3]
    assert reloaded["direct"]["presets_saved"] == {
        "television": False,
        "zero_gravity": False,
        "memory_1": True,
        "memory_2": True,
        "anti_snore": False,
    }
    fault = rows["fault:link_loss"]["at_ms"]
    assert [fault + 100, "before:fault:link_loss", "disconnect", "-", "", "link_loss"] in run.device
    assert writes["fault:link_loss"] == [(0, start)]
    reconnect = "reconnect:fault:link_loss"
    assert rows[reconnect]["at_ms"] == fault + 307
    assert rows[reconnect]["handles"] == [[258, _WRITE], [259, _NOTIFY]]
    assert writes[reconnect][0] == writes["connect"][0]
    assert writes[reconnect][2:] == writes["connect"][2:]
    assert writes["recovered:back_down"] == [(0, down), (307, stop)]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("single", (False, True))
def test_hub_inventory_keeps_side_and_scope(instant: int, single: bool) -> None:
    trace = _trace("taly:hub-a3:single" if single else "taly:hub-a3", instant)
    slots = [[1, 0, 8], [1, 1, 8], [2, 0, 8], [3, 1, 8]]
    if single:
        slots.pop(0)
    assert trace.diagnostics("slots") == [slots]
    assert trace.diagnostics("hub_features") == [3]
    assert trace.writes["connect"][2] == (14, _VECTORS["pair-inventory"])
    for index in range(len(slots)):
        assert trace.writes["connect"][3 + index] == (
            21 + 7 * index,
            _seal(f"ffffffff0100261402{index:02x}" + "00" * 8),
        )
    right_start = "a123456805000000032d47"
    right_stop = "a123456805000000006d46"
    assert trace.writes["lease:expire"] == [(0, right_start), (1000, right_stop)]
    assert trace.writes["lease:stop"] == [(0, right_start), (500, right_stop)] + (
        [(607, right_stop)] if single else [(607, _VECTORS["stop"]), (614, right_stop)]
    )
    assert trace.writes["button:right_memory_2"] == []
    assert trace.writes["memory:right_save_recall"] == [
        (0, "a1234568050000b00b5941"),
        (7, "a1234568050000b10b58d1"),
    ]
    bed = trace.diagnostics("bed")[-1]
    assert bed["right"]["presets_saved"]["memory_2"] is True
    if not single:
        assert bed["left"]["presets_saved"]["memory_2"] is False
        assert trace.writes["button:left_memory_2"] == []
    assert trace.writes["button:left_back_massage"] == [(0, "a1234569ff0b011000eaa7")]
    assert trace.diagnostics("temperature")[0]["right"]["water_temperature"] == 23.5


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("variant", ("airbag-a3", "airbag-a6", "airbag-a12", "sealy-trial"))
def test_airbag_layouts_and_fragmented_settings(instant: int, variant: str) -> None:
    trace = _trace(f"taly:{variant}", instant)
    address = _AUTH[variant][0]
    count = {"airbag-a3": 3, "airbag-a6": 6, "airbag-a12": 12, "sealy-trial": 12}[variant]
    assert trace.writes["connect"][1:] == [(7, _seal(address + _VECTORS["airbag-features"][8:-4]))]
    widths = {3: [20], 6: [20, 9], 12: [20, 20, 7]}[count]
    parts = trace.writes["air:save_pressures"]
    assert [len(data) // 2 for _, data in parts] == widths
    assert [offset for offset, _ in parts] == [57 * i for i in range(len(parts))]
    expected = "010a00011400011e00012800013200013c00" * 2
    assert "".join(data for _, data in parts) == _seal(
        address + f"ff{sum(widths):02x}030500" + expected[: 6 * count]
    )
    assert trace.writes["air:timer"] == [(0, _seal(address + "ff1403100001221506450a010000"))]
    state = trace.diagnostics("airbag")[0]["direct"]
    assert state["autofit_pressures"] == ([1, 2, 3, 4, 5, 6] * 2)[:count]
    assert state["autofit_enabled"] and state["autofit_weekdays"] == [0, 2]
    assert (state["autofit_start"], state["autofit_end"]) == ("22:15", "06:45")
    samples = trace.run.device
    assert any(r[4][8:16] == f"ff{sum(widths):02x}0204" for r in samples)
    if variant == "sealy-trial":
        assert state["autofit_interval_seconds"] == 30
        assert state["autofit_tolerance"] == [2.5, 1.5]
    else:
        mode = 10 if count == 3 else 5
        key = 0x10 if count == 3 else 5
        assert state[f"massage_{mode}"] == [3.7, 2]
        assert bytes.fromhex(samples[1][4])[11] == (1 if count == 3 else 2)
        assert state["pump_count"] == (2 if count == 3 else 4)
        assert trace.writes["air:massage"] == [
            (0, _seal(address + f"ff14030e00{mode:02x}2500010002000000"))
        ]
        for end, deadline in (("expire", 5), ("stop", 3)):
            name = f"lease:{end}"
            assert trace.rows[name]["call"]["mode"] == "finite_probe"
            assert trace.rows[name]["ended_ms"] == deadline
            assert (
                trace.writes[name]
                == trace.writes["button:back_massage"]
                == [(0, _seal(address + f"ff0b01{key:02x}00"))]
            )
        assert trace.rows["lease:stop"]["call"]["cancel_only"]


@pytest.mark.parametrize("instant", (0, 1))
def test_trial_pressure_and_sequence_readback(instant: int) -> None:
    trace = _trace("taly:sealy-trial", instant)
    writes = trace.writes
    for chamber in range(1, 13):
        mask = (1 << (chamber - 1)).to_bytes(2, "little").hex()
        prefix = "a0123456ff0d0101" + mask
        for action, code in (("inflate", "10"), ("deflate", "01")):
            key = f"{action}_chamber_{chamber}"
            for command, end in ((f"hold_{key}", 1104), (f"button:{key}", 404)):
                assert writes[command] == [(0, _seal(prefix + code)), (end, _seal(prefix + "00"))]
    for end, deadline in (("expire", 1000), ("stop", 500)):
        name = f"lease:{end}"
        assert trace.rows[name]["ended_ms"] == deadline
        assert writes[name] == [
            (0, "a0123456ff0d0101000410764c"),
            (deadline + 97, "a0123456ff0d01010004007780"),
        ]
    assert writes["taly:target_pressure"] == [(0, "a0123456ff0f01170004f40100e51d")]
    assert writes["air:pressure"] == [(0, "a0123456ff0f01170004f50000b54d")]
    steps = writes["air:save_sequence"]
    assert [(at, len(data) // 2) for at, data in steps] == [(0, 20), (57, 20), (114, 20), (171, 12)]
    assert "".join(data for _, data in steps) == _seal(
        "a0123456" + _VECTORS["sealy-sequence-save"][8:-4]
    )
    run = trace.run
    for name, reply in (("air:save_sequence", "ff4803000001"), ("air:read_sequence", "ff47020100")):
        events = [r for r in run.device if run.operations[r[1] - 1].command == name]
        assert len(events) == 1
        assert events[0][0] == trace.rows[name]["at_ms"] + writes[name][-1][0] + 7
        assert events[0][4] == "a0123456" + reply + "0b20002d00" + "00" * 57
    state = trace.diagnostics("airbag")[0]["direct"]
    assert state["sequence"] == [{"chamber": 11, "inflate": 3.2, "deflate": 4.5}]
    assert state["pressures"] == [5.1, 36.7] + [20] * 8 + [24.5, 20]
    assert writes["air:read_after_jog"][:2] == [
        (0, "a0123456ff0d0101000401b640"),
        (604, "a0123456ff0d01010004007780"),
    ]
    assert trace.diagnostics("airbag")[1]["direct"]["pressures"] == [
        *state["pressures"][:10],
        24.0,
        20,
    ]
    pressure = [p for p in run.published if p[3] == "taly_pressure_11"]
    assert pressure[0][4] == 50 and [p[4] for p in pressure[-2:]] == [24.5, 24.0]
    for at, ordinal, _, _, value in pressure:
        event = run.device[ordinal - 1]
        query = run.operations[event[1] - 1]
        assert query.payload.hex() == "a0123456ff0d020000ff0f3148"
        assert event[0] == at == query.at_ms + 7
        assert int.from_bytes(bytes.fromhex(event[4])[31:33], "little") == value * 10


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("variant", ("mono-v1", "mono-v2", "stereo-v2"))
def test_temperature_alarm_and_power_feedback(instant: int, variant: str) -> None:
    trace = _trace(f"taly:{variant}", instant)
    writes = trace.writes
    info = _VECTORS["temp-info"]
    assert writes["connect"][2] == (114, info)
    first, last = [d["direct"] for d in trace.diagnostics("temperature")]
    assert first["water_temperature"] == last["water_temperature"] == 23.5
    assert trace.rows["lease:stop"]["call"]["cancel_only"]
    assert trace.rows["lease:expire"]["ended_ms"] == 10
    assert trace.rows["lease:stop"]["ended_ms"] == 3
    boost = _VECTORS["temp-v2-super-cold"]
    if variant == "mono-v1":
        history = "fffffffffe10000a00000000000067f4"
        assert writes["lease:stop"] == [(0, history)]
        assert writes["lease:expire"] == [(0, history), (7, boost)]
        assert writes["temperature:save_alarm"] == [
            (0, info),
            (7, "fffffffffe14000200000625000120000000b88a"),
            (114, "fffffffffe100003000001000000ff08"),
            (221, "fffffffffe100004000020010000d234"),
        ]
        assert last["alarm_enabled"] and (last["alarm_hour"], last["alarm_minute"]) == (6, 37)
        assert (last["alarm_mode"], last["alarm_gear"]) == (1, 32)
        assert last["last_execution"]["hot_gear"] == 32
    else:
        schedule = "fffffffffe1400110000000000000000000021e6"
        assert writes["lease:stop"] == writes["lease:expire"] == [(0, schedule)]
        assert writes["taly:super_cool"] == [(0, schedule), (107, boost)]
        assert writes["taly:save_schedule"] == [
            (0, "fffffffffe1400120002010a001c00010100dd9c"),
            (157, "fffffffffe1400020000152d00020a0000003c4b"),
            (264, info),
        ]
        assert (first["alarm_hour"], first["alarm_minute"]) == (21, 45)
        assert first["alarm_enabled"] and first["schedule"]["flags"] == 1
        assert (first["alarm_mode"], first["alarm_gear"]) == (2, 10)
        if variant == "stereo-v2":
            assert writes["switch:temperature_power=on"] == [
                (0, _VECTORS["temp-v2-slave-on"]),
                (107, info),
            ]
            assert writes["temperature:slave_schedule"] == [
                (0, _VECTORS["temp-v2-save-schedule"]),
                (157, _VECTORS["temp-v2-save-alarm-time"]),
                (264, info),
            ]
            assert last["subordinate_alarm_enabled"] and last["subordinate_gear"] == 2
            assert last["schedule"] == {
                "mode": 2,
                "flags": 16,
                "cold": 10,
                "cold_slave": 2,
                "hot": 45,
                "hot_slave": 3,
                "cold_duration": 1,
                "hot_duration": 2,
            }
        else:
            assert not last["subordinate_enabled"] and last["schedule"]["flags"] == 0
    for state in (True, False):
        command = "switch:temperature_power=" + ("on" if state else "off")
        at = trace.rows[command]["at_ms"] + writes[command][-1][0] + 7
        assert any(
            row[0] == at and row[3:] == ["taly_temperature_power", state]
            for row in trace.run.published
        )


def test_receiver_rejects_incomplete_records_and_wrong_release() -> None:
    scenario, layout = case("taly:sealy-trial")
    route = Route(
        scenario.bed_type, scenario.protocol_variant, "arbitrary", layout, scenario.entry_data
    )
    assert build(replace(route, variant="airbag-a12")) is None
    blocked = {**layout, "properties": {"*": ["notify", "write"], _NOTIFY: []}}
    assert build(replace(route, layout=blocked)) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, TalyReceiver)
    bed = recipe.bed
    notify = Mock()

    def write(frame: str, now: int) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), now, notify)

    with pytest.raises(ValueError, match="wrong service"):
        bed.respond_gatt("subscribe", "decoy", _NOTIFY, b"", 0, notify)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="PIN check"):
        write(_VECTORS["sealy-inflate"], 0)
    write(_check("sealy-trial")[0], 7)
    with pytest.raises(ValueError, match="unowned scope"):
        write(_VECTORS["sealy-inflate"], 8)
    with pytest.raises(ValueError, match="checksum"):
        write("a0123456ff0d0101000410764d", 9)
    write("a0123456ff0d0101000410764c", 10)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 20, notify)
    with pytest.raises(ValueError, match="wrong movement release"):
        write("a0123456ff0d01010002007420", 120)
    write("a0123456ff0d01010004007780", 121)
    write("a0123456ff48030000010b20002d000000000000", 180)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 200, notify)
    with pytest.raises(ValueError, match="fragment gap"):
        write("00" * 20, 210)
    assert notify.call_count == 1


@pytest.mark.parametrize(
    ("sid", "prefix", "mismatch"),
    [
        ("taly:sealy-trial", "a0123456ff250200", "published"),
        ("taly", "a123456701001c1403", "gaps: ['memory:save_lit'"),
    ],
)
def test_file_replay_rejects_a_stale_pressure_or_save_reply(
    sid: str, prefix: str, mismatch: str
) -> None:
    snapshot = wire_store.load(family="taly")
    events = snapshot["scenarios"][sid]["info"]["device"]
    reports = [r for r in events if r[4].startswith(prefix)]
    assert reports[0][4] != reports[-1][4]
    reports[-1][4] = reports[0][4]
    with asyncio.Runner(debug=False) as runner:
        changes = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
    assert changes[sid].startswith(mismatch)
