"""Richmat MotionFlex 1.0.2 vectors, selector gates and recorded exchanges."""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.motionflex import build

_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_W4_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_W4_RX = "0000fff1-0000-1000-8000-00805f9b34fb"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_ALT_RX = "6e400004-b5a3-f393-e0a9-e50e24dcca9e"
_LEGACY = {"sn300", "sn500", "hc800"}
_SIG = "-0000-1000-8000-00805f9b34fb"
_W5 = "-3c17-d293-8e48-14fe2e4da212"
_LINKS = {
    "w1": (_W1_TX, _W1_RX),
    "w2": ("d44bc439-abfd-45a2-b575-925416129622", "d44bc439-abfd-45a2-b575-925416129611"),
    "w3": ("0000ffe2" + _SIG, "0000ffe1" + _SIG),
    "w4": (_W4_TX, _W4_RX),
    "w5": ("00000002" + _W5, "00000003" + _W5),
    "n1": (_N1_TX, "6e400003-b5a3-f393-e0a9-e50e24dcca9e"),
    "w4-n1": (_W4_TX, _W4_RX),
    "n1-w4": (_N1_TX, _ALT_RX),
}


def test_source_vectors_and_virtual_travel() -> None:
    data = wire_inputs.load_inputs("motionflex")
    route = Route(
        "motionflex",
        "series_3",
        "renamed",
        data.layouts["motionflex:w1"],
        {},
    )
    recipe = build(route)
    assert recipe is not None
    receiver = recipe.bed
    replies: list[str] = []

    def notify(uuid: str, frame: bytes) -> None:
        assert uuid == _W1_RX
        replies.append(frame.hex())

    def write(at: int, payload: str, uuid: str = _W1_TX) -> None:
        assert receiver.respond("write", uuid, bytes.fromhex(payload), at, notify) == b""

    with pytest.raises(ValueError, match="unexpected MotionFlex GATT"):
        write(0, "6e02010071")
    receiver.respond("subscribe", _W1_RX, b"", 0, notify)
    write(0, "6e02010071")
    write(100, "6e200c08020112345678fbb4")  # E27 sync-fixed-clock, negative UTC offset.
    with pytest.raises(ValueError, match="calendar required"):
        write(200, "6e200c08020112345678fbb4")
    write(200, "6e200d080301380b1b0a141e41")
    write(300, "6e08010178")
    write(600, "6e0a000179")
    write(900, "6e15010185")
    assert replies == ["6e09010078", "6e0e00037f", "6e16010186", "6e90b000ae"]

    write(1000, "6e01002493")
    assert replies[-1] == "6e200e01020200012c022d006461"  # E29, raw angle 45.
    with pytest.raises(ValueError, match="release"):
        receiver.respond("before", "-", b"", 1040, notify)
    # Both the checksum and side matter. Wrong-role TX must fail before decoding.
    with pytest.raises(ValueError, match="checksum"):
        write(1050, "6e01002494")
    with pytest.raises(ValueError, match="simple command"):
        write(1100, "6e01012494")
    with pytest.raises(ValueError, match="unexpected MotionFlex GATT"):
        write(1150, "6e01002493", _W1_RX)
    with pytest.raises(ValueError, match="without STOP"):
        write(1200, "6e01002594")
    write(1500, "6e01002493")
    assert replies[-1] == "6e200e01020200012c0232006466"
    write(2000, "6e01006edd")
    # E29 rx-motor with only the synthetic angle changed from 45 to 55.
    assert replies[-1] == "6e200e01020200012c023700646b"
    receiver.respond("before", "-", b"", 2400, notify)
    write(2500, "6e01006edd")
    assert len(replies) == 7

    write(2600, "6e2008050100009c")
    assert replies[-1] == "6e200d0501020300071e81014d"  # Dec 5 Q2 list sample.
    write(2800, "6e200d0501010100061e45f905")  # Dec 5b Q1 corrected add literal.
    write(3000, "6e2008050100009c")
    assert replies[-1] == "6e200d0501020300071e81014d6e200d0501020100061ef94506"
    write(3200, "6e2008050201019f")
    write(3400, "6e2008050100009c")
    assert replies[-1] == "6e200d0501020300071e81014d"
    with pytest.raises(ValueError, match="repeat alarm"):
        write(3600, "6e2008050201019f")
    # The rejection only explains a missing row 3 after deletion.
    detail = "Refresh the bed alarm list and choose a current alarm number."
    assert (
        receiver.intended("repeat_alarm:deleted", "ServiceValidationError", detail, declared=True)
        is None
    )
    write(3800, "6e200805020103a1")
    assert receiver.intended(
        "repeat_alarm:deleted", "ServiceValidationError", detail, declared=True
    )
    assert (
        receiver.intended(
            "repeat_alarm:deleted", "ServiceValidationError", "different", declared=True
        )
        is None
    )

    # Save the stopped position, flatten the bed and restore that slot.
    write(3900, "6e01002b9a")
    write(4000, "6e010031a0")
    write(4100, "6e01006edd")
    write(4200, "6e01002493")
    assert replies[-1] == "6e200e01020200012c0200006434"
    write(4300, "6e01006edd")
    write(4400, "6e01002e9d")
    write(4500, "6e01002493")
    assert replies[-1] == "6e200e01020200012c023700646b"
    write(4600, "6e01006edd")


def test_wwr_only_is_not_a_writer() -> None:
    layout = wire_inputs.load_inputs("motionflex").layouts["motionflex:w1"]
    layout["properties"][_W1_TX] = ["write-without-response"]
    recipe = build(Route("motionflex", "series_2", "renamed", layout, {}))
    assert recipe is not None
    with pytest.raises(ValueError, match="unexpected MotionFlex GATT"):
        recipe.bed.respond("subscribe", _W1_RX, b"", 0, lambda *_: None)


def test_series_two_replay_detects_repeated_alarm_reply_in_place_of_light() -> None:
    sid = "motionflex:series_2:w1"
    data = wire_store.load(family="motionflex")
    replies = data["scenarios"][sid]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(data, [sid], require_full=True)) == {}
        replies[1][4] = replies[0][4]
        # Neither menu controls this product, so the old writes still match.
        diff = runner.run(wire_snapshot.replay(data, [sid], require_full=True))
        assert "published" in diff[sid]


def _simple(opcode: int, nordic: bool) -> str:
    return f"{opcode:02x}" if nordic else f"6e0100{opcode:02x}{(0x6F + opcode) % 256:02x}"


def _expect_clock(payloads: list[str], now: datetime) -> None:
    offset = now.utcoffset()
    assert offset is not None
    epoch = bytes.fromhex("6e200c080201") + int(now.timestamp()).to_bytes(4, "big")
    epoch += bytes((int(offset / timedelta(hours=1)) & 255,))
    local = bytes.fromhex("6e200d080301") + bytes(
        (now.year - 1970, now.month, now.day, now.hour, now.minute, now.second)
    )
    assert payloads == [(body + bytes((sum(body) % 256,))).hex() for body in (epoch, local)]


def _check_lease_feedback(
    wire: wire_contract.Timeline, rows: dict, legacy: bool, nordic: bool
) -> None:
    head_up, stop = _simple(0x24, nordic), _simple(0x6E, nordic)
    diagnostics = {(t, i): value for t, i, _, key, value in wire.published if key == "observed"}
    angle = 0  # Flat and the earlier balanced pairs left the head down.
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        first = (93 if end == 2000 else 0) if legacy else 100
        ticks = list(range(first, end, 100))
        release = [first + 100 * len(ticks)] if end == 2000 else [1400, 1500]
        assert (row["before_release"], row["ended_ms"]) == (len(ticks), end)
        ops = [(i, op) for i, op in enumerate(wire.operations, 1) if op.command == name]
        assert [(op.at_ms - row["at_ms"], op.payload.hex()) for _, op in ops] == [
            *((t, head_up) for t in ticks),
            *((t, stop) for t in release),
        ]
        # Every sample must be caused by this write, then decoded at delivery.
        # The 500 ms samples include refreshes before and after renewal.
        samples = {
            trigger: (i, t, bytes.fromhex(frame))
            for i, (t, trigger, kind, _, frame, _) in enumerate(wire.device, 1)
            if kind == "notify"
        }
        for index in [*range(0, len(ticks), 5), len(ticks)]:
            ordinal, op = ops[index]
            number, at, frame = samples[ordinal]
            assert at == op.at_ms + 7
            assert frame[:10] == bytes.fromhex("6e200e01020200012c02")
            assert frame[10] == angle + index == diagnostics[at, number]["angle"]
            if index and index < len(ticks):
                assert op.payload.hex() == head_up and at < row["at_ms"] + end
        angle += len(ticks)


def _check_controls(variant: str, nordic: bool, rows: dict, writes: dict) -> None:
    stop = _simple(0x6E, nordic)
    assert bool(writes["hold_head_feet_up"]) == (variant in {"series_1", "series_2", "sn300"})
    assert bool(writes["hold_lumbar_up"]) == (variant in {"series_3", "sn500", "hc800"})
    assert bool(writes["hold_pillow_up"]) == (variant in {"series_3", "sn500"})
    assert writes["preset_flat"] == [_simple(0x31, nordic), stop]
    for preset, recall, save in (
        ("zero_g", 0x45, 0x66),
        ("anti_snore", 0x46, 0x69),
        ("tv", 0x58, 0x64),
        ("lounge", 0x59, 0x65),
    ):
        available = (
            preset in {"zero_g", "anti_snore"}
            or variant == "series_1"
            or (preset == "tv" and variant == "sn300")
        )
        assert writes[f"preset_{preset}"] == ([_simple(recall, nordic)] if available else [])
        assert writes[f"button:motionflex_save_{preset}"] == (
            [_simple(save, nordic)] if available else []
        )
    if variant == "series_2":
        assert writes["lights_toggle"] == [_simple(0x3C, nordic), stop]
        assert writes["memory_recall_2"] == [_simple(0x2F, nordic)]
        assert writes["memory_program_2"] == [_simple(0x2C, nordic)]
    if variant == "sn500":
        assert all(
            rows[name]["intended"] and not writes[name]
            for name in ("memory_program_1", "memory_recall_1")
        )
    else:
        assert writes["memory_recall_1"] == [_simple(0x2E, nordic)]
        assert writes["memory_program_1"] == [_simple(0x2B, nordic)]
    strength = "toggle" if variant in _LEGACY else "up"
    # The December correction also requires STOP after mode, off and all timers.
    for name, opcode in (
        (f"massage_head_{strength}", 0x4C),
        (f"massage_foot_{strength}", 0x4E),
        ("massage_off", 0x5E),
        ("massage_mode_step", 0x48),
        ("massage_timer_10", 0x5F),
        ("massage_timer_20", 0x63),
        ("massage_timer_30", 0x61),
    ):
        assert writes[name] == ([] if variant == "series_1" else [_simple(opcode, nordic), stop])


def _check_repeat_alarms(wire: wire_contract.Timeline, rows: dict, writes: dict) -> None:
    query = "6e2008050100009c"
    assert writes["repeat_alarm:add"] == [query, "6e200d0501010100061e45f905", query]
    assert writes["repeat_alarm:edit"] == [query, "6e200d0501010300072d460120", query]
    assert writes["repeat_alarm:delete"] == [query, "6e200805020103a1", query]
    assert writes["repeat_alarm:deleted"] == [query] and rows["repeat_alarm:deleted"]["intended"]
    # The final Dec 5 addendum swaps preset/mask on TX only. RX remains mask/preset.
    listed = "6e200d0501020300071e81014d"
    added = "6e200d0501020100061ef94506"
    edited = "6e200d0501020300072d014621"
    reports = [
        (t, i, frame)
        for i, (t, trigger, kind, _, frame, _) in enumerate(wire.device, 1)
        if kind == "notify" and wire.operations[trigger - 1].payload.hex() == query
    ]
    assert [frame for _, _, frame in reports] == [
        listed,
        listed,
        listed + added,
        listed + added,
        edited + added,
        edited + added,
        added,
        added,
    ]
    readbacks = [(t, i, value) for t, i, _, key, value in wire.published if key == "repeat_alarms"]
    assert [(t, i) for t, i, _ in readbacks] == [(t, i) for t, i, _ in reports[2:7:2]]
    add, edit, delete = [value for _, _, value in readbacks]
    assert add[0] == {
        "id": 3,
        "auxiliary": 0,
        "enabled": True,
        "hour": 7,
        "minute": 30,
        "weekdays": ["monday"],
        "preset_code": 1,
    }
    assert add[1] == {
        "id": 1,
        "auxiliary": 0,
        "enabled": True,
        "hour": 6,
        "minute": 30,
        "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
        "preset_code": 0x45,
    }
    assert edit == [{**add[0], "minute": 45, "weekdays": [], "preset_code": 0x46}, add[1]]
    assert delete == [add[1]]


def _check_countdown(wire: wire_contract.Timeline, writes: dict, instant: int) -> None:
    assert writes["countdown:enable"] == ["6e05fa006d" if instant else "6e05ce0041", "6e060045b9"]
    assert writes["countdown:cancel"] == ["6e05000073", "6e06000074"]
    for event, expected, ack in zip(
        wire.device[-2:], ("6e060045b9", "6e06000074"), ("6e07010177", "6e07010278"), strict=True
    ):
        trigger = wire.operations[event[1] - 1]
        assert (trigger.payload.hex(), trigger.at_ms + 7, event[4]) == (expected, event[0], ack)
    alarms = [
        row[4] for row in wire.published if row[3] == "motionflex_alarm" and row[4] is not None
    ]
    enabled = {"enabled": True, "hour": 6, "minute": 30, "wake_action": "zero_g"}
    # Cancel ACK publishes the previous alarm until both writes complete.
    assert alarms == [enabled, enabled, {**enabled, "enabled": False, "wake_action": "none"}]


@pytest.mark.parametrize("instant", (0, 1))
def test_captured_routes(instant: int) -> None:
    snapshot = wire_store.load(family="motionflex")
    settings = snapshot["capture"]["instants"][instant]
    frozen = (
        datetime.fromisoformat(settings["utc"])
        .replace(tzinfo=UTC)
        .astimezone(ZoneInfo(settings["zone"]))
    )
    selectors: dict[str, set[str]] = defaultdict(set)
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        wire = wire_contract.timeline(case, snapshot["chars"], instant)
        setup = info["setup"]
        variant = setup["protocol_variant"]
        legacy = variant in _LEGACY
        rgb = legacy or variant == "series_3"
        malformed = sid == "motionflex:series_3:malformed"
        layout = setup["layout_id"].split(":")[1]
        selectors[variant].add(layout)
        assert info["receiver"] == "model"
        assert not wire_contract.missing_time_controls(case)
        assert not any(row[2] == "position" for row in wire.published)
        # First matched TX/notify; final recognized service independently sets framing.
        tx, rx = _LINKS[layout]
        nordic = layout in {"n1", "w4-n1"}
        response = layout == "w4-n1"
        props = setup["gatt"]["properties"]
        assert props[tx] == (["write"] if response else ["write", "write-without-response"])
        assert props[rx] == ["notify"]
        reconnect = "reconnect:fault:link_loss"
        fault_case = sid == "motionflex:series_3:w1"
        assert [op.characteristic for op in wire.operations if op.kind == "notify"] == [rx] * (
            2 if fault_case else 1
        )
        assert all(evt[3] == rx for evt in wire.device if evt[2] == "notify")
        writes: dict[str, list[str]] = defaultdict(list)
        offsets: dict[str, list[int]] = defaultdict(list)
        for op in wire.operations:
            if op.kind == "notify":
                assert op.command in {"connect", reconnect}
                continue
            assert op.characteristic == tx and op.kind is response
            writes[op.command].append(op.payload.hex())
            offsets[op.command].append(op.at_ms - rows[op.command]["at_ms"])
        startup = (
            ["00", "01", "01", "01"]
            if nordic
            else ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
        )
        if legacy:
            startup.pop()
        if rgb:
            _expect_clock(writes["connect"][1:3], frozen)
            _expect_clock(
                writes["sync_clock"], frozen + timedelta(milliseconds=rows["sync_clock"]["at_ms"])
            )
            assert offsets["sync_clock"][1] - offsets["sync_clock"][0] == 100
            assert writes["connect"][:1] + writes["connect"][3:] == startup
            assert offsets["connect"] == [0, 100, 200, 507, 814] + ([] if legacy else [1121])
        else:
            assert writes["connect"] == startup
            assert offsets["connect"] == [0, 307, 614, 921] and not info["time_controls"]
        _check_lease_feedback(wire, rows, legacy, nordic)
        _check_controls(variant, nordic, rows, writes)
        observed = [row[4] for row in wire.published if row[3] == "observed"]
        if malformed:
            assert [event[4] for event in wire.device[:2]] == ["6e09010079", "6e0e00037f00"]
            assert observed[:2] == [{}, {}]
            for name in (
                "lights_off",
                "light_color",
                "rgb:source_vector",
                "alarm:missing_capability",
                "async_prepare_alarm_capability",
            ):
                assert rows[name]["intended"] and not writes[name]
            assert info["time_controls"] == ["clock"]
            assert (
                "repeat_alarm:add" not in rows and "button:motionflex_music_pause_play" not in rows
            )
            continue
        assert [event[4] for event in wire.device[:2]] == ["6e09010078", "6e0e00037f"]
        assert observed[:2] == [
            {"alarm_capability": True},
            {"alarm_capability": True, "light_capability": True},
        ]
        if not rgb:
            assert (
                not writes["lights_off"]
                and not writes["sync_clock"]
                and "repeat_alarm:add" not in rows
            )
            continue
        assert info["time_controls"] == ["clock", "alarm"]
        assert rows["lights_on"]["intended"] and not writes["lights_on"]
        assert writes["lights_off"] == [_simple(0x75, nordic)]
        assert writes["rgb:source_vector"] == ["6e0cff128b6e0d345605"]
        assert writes["light_timer_Always On"] == ["6e0bffff77"]
        assert writes["light_timer_15 min"] == ["6e0b038400"]
        assert any(v.get("rgb") == [18, 52, 86] and v["seconds"] == 900 for v in observed)
        if legacy:
            _check_countdown(wire, writes, instant)
            continue
        assert [evt[4] for evt in wire.device[2:4]] == ["6e16010186", "6e90b000ae"]
        assert [
            row[3:]
            for row in wire.published
            if row[1] == 4 and row[3].startswith("motionflex_music_")
        ] == [["motionflex_music_bluetooth", False], ["motionflex_music_source", "Bluetooth"]]
        assert writes["button:motionflex_music_pause_play"] == [_simple(0xD7, nordic)]
        assert writes["button:motionflex_music_shake_mode"] == [_simple(0xD6, nordic)]
        _check_repeat_alarms(wire, rows, writes)
        if fault_case:
            fault = rows["fault:link_loss"]
            assert fault["intended"] and fault["elapsed_ms"] == 200
            assert writes["fault:link_loss"] == ["6e01002493"]
            assert [event for event in wire.device if event[2] == "disconnect"] == [
                [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
            ]
            assert rows[reconnect]["handles"] == [[258, _W1_TX], [259, _W1_RX]]
            assert writes[reconnect][:1] + writes[reconnect][3:] == startup
            _expect_clock(
                writes[reconnect][1:3], frozen + timedelta(milliseconds=rows[reconnect]["at_ms"])
            )
            assert [event[4] for event in wire.device if event[5] == 1] == [
                "6e09010078",
                "6e0e00037f",
                "6e16010186",
                "6e90b000ae",
                "6e20090404020000a1",
            ]
            assert writes["after_reconnect:lights_off"] == ["6e010075e4"]
    assert set(selectors) == _LEGACY | {"series_1", "series_2", "series_3"}
    assert selectors["series_2"] == set(_LINKS)
    assert all({"n1", "w1", "w2", "w3", "w4", "w5"} <= routes for routes in selectors.values())
