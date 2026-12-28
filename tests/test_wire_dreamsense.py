"""DreamSense app catalogs and literal wire examples, including scoped partial reports."""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.dreamsense import build
from scripts.wire_contract import Timeline

_FIXTURES = Path(__file__).parent / "fixtures"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_W1 = "d44bc439-abfd-45a2-b575-925416129600"
_N1 = "d44bc439-abfd-45a2-b575-925416129601"
_RAW_SPLIT = "flexx_link:QSRN-SH:gatt:0"
_SPLIT = "flexx_link:QSRN-SH:gatt:1"
_MONITORED = "flexx_link:QSRN-SH:gatt:2"
_CLOCKS = (
    datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
    datetime(2026, 7, 16, 2, 19, 56, tzinfo=timezone(timedelta(minutes=345))),
)
_LIST = "6e2008050100009c"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="dreamsense")


def _timeline(snapshot: wire_store.Snapshot, sid: str, instant: int = 0) -> Timeline:
    return wire_contract.timeline(
        snapshot["scenarios"][sid], snapshot["chars"], instant, write_ms=7
    )


def _writes(trace: Timeline, command: str) -> list[str]:
    return [
        op.payload.hex()
        for op in trace.operations
        if op.command == command and isinstance(op.kind, bool)
    ]


def _published(trace: Timeline, key: str) -> list:
    return [value for _, _, _, name, value in trace.published if name == key and value is not None]


def _catalog_command(product: str, action: str, save: bool, *, right: bool = False) -> str:
    if action.endswith("MinuteTimer"):
        return ("right:timer:" if right else "massage_timer_") + action[7:9]
    if action in ("SyncOn", "SyncOff") and product == "E3RM":
        return "switch:dreamsense_sync=" + action[4:].lower()
    if action == "BedLightClose":
        return "button:dreamsense_light_close"
    if action == "STOP/release":
        return "lease:expire" if right else "stop_all"
    if right and action == "HeadUp":
        return "lease:expire"
    return ("right:" if right else "button:") + ("save_" if save else "") + action


def test_product_actions_match_frozen_catalogs(snapshot: wire_store.Snapshot) -> None:
    """Match by product, route, action and gesture, including per-product overrides."""
    cases = snapshot["scenarios"]
    catalog = json.loads((_FIXTURES / "dreamsense/catalog.json").read_bytes())
    for product, menu, action, save, _, raw, framed in catalog:
        if menu == "off_30":  # Wake choices are fields of alarms, not ordinary keys.
            continue
        key = _catalog_command(product, action, save)
        assert cases[f"dreamsense:{product}"]["commands"][key]["writes"][0][3] == framed
        if product == "blue":
            assert cases["dreamsense"]["commands"][key]["writes"][0][3] == raw

    with gzip.open(_FIXTURES / "flexx_motion/full.json.gz") as stream:
        bindings = json.load(stream)["bindings"]
    for binding in bindings:
        product = binding["label"]
        action = binding["action"].removeprefix("deviceFunctionItem").removesuffix(" save/program")
        for route, frame in binding["bytes_by_route"].items():
            layout = 0 if route == "P1" else 1
            sid = f"flexx_motion:{product}:gatt:{layout}"
            key = _catalog_command(
                product, action, binding["press"] == "long", right=route == "P2.side1"
            )
            writes = cases[sid]["commands"][key]["writes"]
            assert writes[-1 if binding["role"] == "release" else 0][3] == frame, (sid, key)


@pytest.mark.parametrize("instant", [0, 1])
def test_renewal_and_both_endings_on_every_motor_route(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for sid, case in snapshot["scenarios"].items():
        if sid in {_RAW_SPLIT, "likimio:no_product"}:
            continue
        info = case["info"]
        app = info["bed_type"]
        setup = info["setup"]
        _, (tx, rx) = setup["gatt"]["services"][0]
        framed = tx != _TX
        right = "select:dreamsense_selected_side=right" in case["commands"]
        control = "FootBoxUp" if setup["protocol_variant"] == "BYRN" else "HeadUp"
        up, stop = ("6e01012494", "6e01016ede") if right else ("6e01002493", "6e01006edd")
        if not framed:
            assert not right
            up, stop = "24", "6e"
        trace = _timeline(snapshot, sid, instant)
        assert (trace.operations[0].kind, trace.operations[0].characteristic) == ("notify", rx)
        assert all(
            op.characteristic == tx and op.kind is (sid == "dreamsense:orange:write")
            for op in trace.operations
            if isinstance(op.kind, bool)
        )
        rows = dict(
            wire_contract.ordered(
                case["commands"], info["second"].get("commands", {}) if instant else {}
            )
        )
        # The explicit STOP invokes both the hold's cleanup and the independent
        # STOP operation. Some apps pace both writes, others just wait for GATT.
        stop_times = [1375, 1382] if app in {"flexx_motion", "flexx_link", "xpbase"} else [1400, 1500]
        # On the two short menus the final refresh wins the tie at 2000 ms.
        last_tick = setup["protocol_variant"] in {"BYRN", "JJRM"}
        expiry = (20, [2007 if app == "flexx_motion" else 2100]) if last_tick else (19, [2000])
        first, second = stop_times
        after = [(second, stop)]
        if app == "xpbase":
            # Its app has an all-off key, which Stop presses.
            all_off = {"6e": "47", "6e01006edd": "6e010047b6"}.get(stop, "6e010147b7")
            after = [(second, all_off), (second + 107, stop)]
        if right:
            # A position still runs on the left side, so the bed's Stop ends it there first.
            ends = (
                [(0, "6e010047b6"), (107, "6e01006edd")] if app == "xpbase"
                else [(0, "6e01002493"), (100, "6e01002493"), (207, "6e01006edd")]
            )
            after = [(second + ms, frame) for ms, frame in ends] + [
                (at + ends[-1][0] + second - first, frame) for at, frame in after
            ]
        endings = [(first, stop), *after]
        for key, ticks, releases in (
            ("lease:expire", expiry[0], [(ms, stop) for ms in expiry[1]]),
            ("lease:stop", 13, endings),
        ):
            row = rows[key]
            assert row["call"]["move"] == {
                "method": "hold_control",
                "args": [control, 30000],
                "kwargs": {},
            }
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert row["before_release"] == ticks
            writes = [
                (op.at_ms - row["at_ms"], op.payload.hex())
                for op in trace.operations
                if op.command == key
            ]
            assert writes == [(i * 100, up) for i in range(1, ticks + 1)] + releases, sid


@pytest.mark.parametrize("instant", [0, 1])
def test_clock_calendar_and_local_countdowns(snapshot: wire_store.Snapshot, instant: int) -> None:
    start = _CLOCKS[instant]
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        if not info["time_controls"]:
            continue
        rows = dict(
            wire_contract.ordered(
                case["commands"], info["second"].get("commands", {}) if instant else {}
            )
        )
        trace = _timeline(snapshot, sid, instant)
        if "clock" in info["time_controls"]:
            for key in ("connect", "sync_clock", *(k for k in rows if k.startswith("reconnect:"))):
                frames = [
                    op.payload
                    for op in trace.operations
                    if op.command == key
                    and op.payload.startswith(b"\x6e\x20")
                    and op.payload[3] == 8
                ]
                epoch, calendar = frames
                # Startup samples time after ExitLimit is delivered. An explicit
                # sync samples it before waiting for the next free write slot.
                local = start + timedelta(
                    milliseconds=rows[key]["at_ms"] + (0 if key == "sync_clock" else 7)
                )
                assert epoch[:6].hex() == "6e200c080201"
                assert int.from_bytes(epoch[6:10]) == int(local.timestamp())
                assert epoch[10] == (5 if instant else 0)
                assert calendar[:6].hex() == "6e200d080301"
                assert tuple(calendar[6:-1]) == (
                    56,
                    local.month,
                    local.day,
                    local.hour,
                    local.minute,
                    local.second,
                )
                assert all(sum(b[:-1]) % 256 == b[-1] for b in frames)
        if "alarm" not in info["time_controls"]:
            continue
        row = rows["alarm:enable"]
        request = row["call"]["steps"][-1]["args"][0]["alarm"]
        assert request["reference_time"] == "local_start" and request["enabled"]
        writes = _writes(trace, "alarm:enable")
        if writes[0].startswith("6e20"):
            # Dream Sense reads the list before its first add on a connection.
            assert [frame for frame in writes if frame != _LIST] in (
                ["6e200d0501010100071e45010e"], ["6e200d0501010100071e45f906"],
            )
            continue
        local = start + timedelta(milliseconds=row["at_ms"])
        minutes = ((request["hour"] - local.hour) * 60 + request["minute"] - local.minute) % 1440
        low, high = map(bytes.fromhex, writes)
        assert low[:4] == bytes((0x6E, 5, minutes & 255, 0)), sid
        wake = {"zero_g": 0x45, "memory_1": 0x2E, "tv": 0x58}[request["wake_action"]]
        assert high[:4] == bytes((0x6E, 6, minutes >> 8, wake)), sid
        assert _writes(trace, "alarm:disable") == ["6e05000073", "6e06000074"]
        assert _published(trace, "dreamsense_alarm_ack")[-2:] == ["alarm_added", "alarm_cancelled"]


@pytest.mark.parametrize("instant", [0, 1])
def test_sync_callbacks_send_one_frame_without_a_movement_stop(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for product, key, frame in (
        ("E3RM", "switch:dreamsense_sync=on", "6e0100bc2b"),
        ("E3RM", "switch:dreamsense_sync=off", "6e0100bd2c"),
        ("AFEG300-SH", "button:SyncOn", "6e0100bc2b"),
        ("AFEG300-SH", "right:SyncOn", "6e0101bc2c"),
    ):
        for sid in (f"dreamsense:{product}", f"flexx_motion:{product}:gatt:1"):
            assert _writes(_timeline(snapshot, sid, instant), key) == [frame]


def test_probes_gates_and_model_specific_frames(snapshot: wire_store.Snapshot) -> None:
    epoch, wall = "6e200c080201695735a5003f", "6e200d080301380102030405ee"
    framed = ["6e08010178", "6e0a000179", "6e15010185"]
    orange = _timeline(snapshot, "dreamsense:orange")
    assert _writes(orange, "connect") == ["6e02010071", epoch, wall, *framed, "6e20080b020000a3"]
    assert _writes(orange, "right:timer:10") == ["6e01015fcf", "6e01016ede"]
    assert _writes(orange, "right:close_light") == ["6e010075e4"]
    assert _writes(orange, "switch:dreamsense_split=on") == ["6e20090b02010000a5"]
    assert _writes(orange, "switch:dreamsense_split=off") == ["6e20090b02010002a7"]
    assert [row[4] for row in orange.device if row[4].startswith("6e20090b")] == [
        "6e20090b02020002a8",
        "6e20090b02030000a7",
        "6e20090b02030002a9",
    ]
    assert [
        v for _, seen, _, key, v in orange.published if key == "dreamsense_split" and 3 <= seen <= 5
    ] == [False, True, True, False, False]

    raw = _timeline(snapshot, "muuegm:ABF03:gatt:0")
    assert _writes(raw, "connect") == ["00", epoch, wall, "01", "01", "01"]
    assert [(t, trigger, data) for t, trigger, _, _, data, _ in raw.device[:2]] == [
        (314, 5, "6e09010078"),
        (614, 6, "6e0e00037f"),
    ]
    assert _writes(raw, "button:dreamsense_light_close") == ["75"]
    assert _published(raw, "muuegm_alarm_active") == [True, False]
    no_light = _timeline(snapshot, "muuegm:NUPG400:gatt:1")
    assert _writes(no_light, "connect") == ["6e02010071", *framed]
    assert no_light.device[1][4] == "6e0e00037f"
    assert (
        "button:dreamsense_light_close"
        not in snapshot["scenarios"]["muuegm:NUPG400:gatt:1"]["commands"]
    )
    assert _writes(_timeline(snapshot, "muuegm:ABF07:gatt:1"), "button:MassageModeAllOff") == [
        "6e01005ecd", "6e01006edd",
    ]

    ergo = _timeline(snapshot, "nordic_ergo:AFEG200:dreamsense:gatt:1")
    assert _writes(ergo, "connect") == ["6e02010071", epoch, wall, "6e08010178", "6e0a000179"]
    assert _writes(ergo, "alarm:enable") == ["6e052c009f", "6e06012ea3"]
    assert _published(ergo, "nordic_ergo_alarm_confirmation") == ["saved", "cancelled"] * 2
    assert _writes(_timeline(snapshot, "nordic_ergo"), "button:MotorReset") == ["31"]

    link = _timeline(snapshot, _SPLIT)
    assert _writes(link, "connect") == ["6e02010071", *framed]
    assert _writes(link, "button:MotorReset") == ["6e010031a0"]
    assert _writes(link, "button:MassageModeChange") == ["6e010048b7", "6e01006edd"]
    assert _writes(link, "light:rgb") == ["6e0b012ca6", "6e0cff128b6e0d345605"]
    assert _published(link, "observations") == [{"rgb": [18, 52, 86]}]
    alarms = _timeline(snapshot, "flexx_link")
    assert _writes(alarms, "connect") == ["6e02010071", epoch, wall, *framed, _LIST]
    assert _writes(alarms, "alarm:enable") == [_LIST, "6e200d0501010100071e45f906", _LIST]


@pytest.mark.parametrize("instant", [0, 1])
def test_live_repeat_allocation_and_record_readback(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    dream = _timeline(snapshot, "dreamsense:ABF07", instant)
    assert _writes(dream, "button:dreamsense_refresh_alarms") == [_LIST]
    assert _writes(dream, "alarm:enable") == [_LIST, "6e200d0501010100071e45010e", _LIST]
    assert _writes(dream, "alarm:next_slot") == ["6e200d0501010200162d2ef90e", _LIST]
    assert _writes(dream, "alarm:disable") == [_LIST, "6e200d0501010100071e45000d", _LIST]
    lists = [v for v in _published(dream, "dreamsense_alarms") if "2" in v]
    assert lists[0]["1"]["repeat"] == 1
    assert lists[-1]["1"]["repeat"] == 0
    assert lists[-1]["2"] == {
        "number": 2,
        "hour": 22,
        "minute": 45,
        "mode": 46,
        "repeat": 249,
        "reserved": 0,
    }
    assert lists[-1]["3"] == lists[0]["3"]
    for sid in ("muuegm:ABF07:gatt:0", "flexx_motion:PB325:gatt:1"):
        t = _timeline(snapshot, sid, instant)
        auto = sid.startswith("muuegm")
        for key, data, reply in (
            ("alarm:enable", "6e200d0501010100071e45f906", "6e200d0501020100071e45f907"),
            ("alarm:disable", "6e200d0501010100071e45f805", "6e200d0501020100071e45f806"),
        ):
            assert _writes(t, key) == ([data, _LIST] if auto else [data])
            query = key if auto else key + ":read"
            trigger = next(r[1] for r in t.device if r[4] == reply)
            assert t.operations[trigger - 1].command == query
            assert t.operations[trigger - 1].payload.hex() == _LIST
        stored = [v["1"] for v in _published(t, "dreamsense_alarms") if v and "1" in v]
        if auto:
            assert [v["repeat_mask"] for v in stored] == [249, 248]
        else:
            assert [v["enabled"] for v in stored] == [True, False]
            assert stored[-1]["weekdays"] == [
                "monday",
                "tuesday",
                "wednesday",
                "thursday",
                "friday",
            ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "key", "field"),
    [
        ("awmotion:HC800:gatt:1", "awmotion_reports", "motor_1"),
        ("muuegm:ABF07:gatt:0", "muuegm_notifications", "deviceVersionOneMotorAngleEvent"),
        ("flexx_motion:PB325:gatt:1", "flexx_motion_details", "motor_channel"),
        (_MONITORED, "motor_feedback", "angles_by_position"),
    ],
)
def test_reports_are_published_during_motion(
    snapshot: wire_store.Snapshot, instant: int, sid: str, key: str, field: str
) -> None:
    trace = _timeline(snapshot, sid, instant)
    samples: dict[str, list[int]] = defaultdict(list)
    for seen, (at, trigger, _, _, frame, _) in enumerate(trace.device, 1):
        if not frame.startswith(("6e9035", "6e200a0103030100")):
            continue
        tick = trace.operations[trigger - 1]
        assert tick.payload.hex() in {"24", "6e01002493", "6e01012494"}
        assert tick.at_ms + 7 == at
        assert trace.operations[trigger].command == tick.command
        assert trace.operations[trigger].at_ms > at
        report = next(
            v[field]
            for when, count, _, name, v in trace.published
            if (when, count, name) == (at, seen, key)
        )
        if sid == _MONITORED:
            report = report["1"]
            assert report["app_axis"] == "back" and report["position"] == 1
        else:
            assert report.get("no", report.get("number")) == 1 and report["status"] == 1
        assert report["angle"] == bytes.fromhex(frame)[-2]
        samples[tick.command].append(report["angle"])
    assert samples["lease:expire"] == [26, 27, 28, 29]
    assert samples["lease:stop"] == [30, 31]


def test_link_loss_resets_the_session_and_uses_fresh_handles(snapshot: wire_store.Snapshot) -> None:
    for sid in (_SPLIT, "dreamsense:ABF07"):
        trace = _timeline(snapshot, sid)
        commands = snapshot["scenarios"][sid]["commands"]
        loss = commands["fault:link_loss"]
        assert _writes(trace, "fault:link_loss") == [
            "6e01012494" if sid == _SPLIT else "6e01002493"
        ]
        assert [v for v in trace.device if v[2] == "disconnect"] == [
            [loss["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        assert commands["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
        assert [op.kind for op in trace.operations if op.command == "reconnect:fault:link_loss"][
            0
        ] == "notify"
        fresh = [row[4] for row in trace.device if row[2] == "notify" and row[5] == 1]
        assert ("6e09010078" in fresh) is (sid == _SPLIT)
        assert "6e0e00037f" in fresh
        assert _writes(trace, "motion:reconnected") == ["6e01002493"] * 11 + ["6e01006edd"]
    negative = snapshot["scenarios"]["dreamsense:ABF07"]["commands"]["alarm:without_clock"]
    assert negative["status"] == "error" and negative["intended"] and not negative["writes"]


def test_music_page_requires_feedback_and_tracks_bluetooth_and_zen(
    snapshot: wire_store.Snapshot,
) -> None:
    aw = _timeline(snapshot, "awmotion:HC800:gatt:1")
    assert _writes(aw, "switch:awmotion_zen_mode=on") == ["6e0100d847", "6e0100c433"]
    assert _writes(aw, "switch:awmotion_zen_mode=off") == []  # Still inside the guard.
    assert _published(aw, "awmotion_zen_mode")[:3] == [False, False, True]
    assert _writes(aw, "speaker:controls") == [
        "6e0100d241",
        "6e0100d342",
        "6e0100d544",
        "6e0100d443",
        "6e0100d847",
        "6e0100d847",
    ]
    assert _published(aw, "dreamsense_music_bluetooth")[-2:] == [False, True]
    assert any(row[4] == "6e200b040102001234563c" for row in aw.device)
    assert _published(aw, "awmotion_reports")[-1]["color"]["rgb"] == [18, 52, 86]
    assert _writes(_timeline(snapshot, "dreamsense"), "button:music_source") == ["d8", "c4"]
    assert _writes(_timeline(snapshot, "awmotion"), "button:dreamsense_vibration") == []


def test_likimio_fallback_cancels_only_a_complete_alarm_pair(snapshot: wire_store.Snapshot) -> None:
    assert _writes(_timeline(snapshot, "likimio"), "light:rgb") == [
        "6e0b012ca6",
        "6e0cffff786e0d00118c",
    ]
    silent = snapshot["scenarios"]["likimio:nordic"]
    assert silent["commands"]["light:without_reply"]["intended"]
    assert not silent["info"]["device"]
    trace = _timeline(snapshot, "likimio:no_product")
    assert _writes(trace, "button:likimio_cancel_alarm") == ["6e05000073", "6e06000074"]
    for key in ("lease:stop", "lease:expire"):
        assert _writes(trace, key) == ["6e05000073"]
    assert [r[4] for r in trace.device] == ["6e09010078", "6e07010278"]
    assert _published(trace, "dreamsense_alarm_ack") == ["alarm_cancelled"]


def _route(sid: str) -> Route:
    inputs = wire_inputs.load_inputs("dreamsense")
    row = inputs.scenarios[sid]
    layout = wire_inputs.effective_layout(row, inputs.layouts[row.layout_id or sid])
    return Route(
        row.bed_type,
        row.protocol_variant,
        "unrelated label",
        layout,
        row.entry_data,
        row.receiver_options or {},
    )


def test_only_a_matching_writer_can_address_split_head(snapshot: wire_store.Snapshot) -> None:
    route = _route(_SPLIT)
    assert build(route) is not None
    assert build(replace(route, entry_data={"protocol_variant": "QSRN"})) is None
    wrong = deepcopy(route.layout)
    wrong["properties"][_W1] = ["write-without-response"]
    assert build(replace(route, layout=wrong)) is None
    mixed = deepcopy(route.layout)
    next(iter(mixed["services"].values()))[1] = _RX
    assert build(replace(route, layout=mixed)) is None
    refused = build(_route(_RAW_SPLIT))
    assert refused
    trace = _timeline(snapshot, _RAW_SPLIT)
    assert not trace.operations and not trace.device
    rows = snapshot["scenarios"][_RAW_SPLIT]["commands"]
    assert rows["connect"]["intended"] and rows["head_up"]["intended"]
    detail = rows["head_up"]["detail"]
    assert refused.bed.intended("head_up", "ServiceValidationError", detail, declared=False)
    assert (
        refused.bed.intended("head_up", "ServiceValidationError", "changed", declared=False) is None
    )
    assert refused.bed.intended("other", "ServiceValidationError", detail, declared=False) is None


def test_rejects_wrong_order_characteristic_checksum_and_release() -> None:
    recipe = build(_route("dreamsense:orange"))
    assert recipe
    respond, notify = recipe.bed.respond, Mock()

    def send(value: str, at: int = 0) -> None:
        respond("write", _W1, bytes.fromhex(value), at, notify)

    with pytest.raises(ValueError, match="unexpected operation"):
        send("6e02010071")
    respond("subscribe", _N1, b"", 0, notify)
    with pytest.raises(ValueError, match="expected setup"):
        send("6e08010178")
    send("6e02010071")
    send("6e200c0802016a57eef00549")
    with pytest.raises(ValueError, match="calendar"):
        send("6e200d080301380102030405ee")
    send("6e200d08030138071002133843")
    with pytest.raises(ValueError, match="expected setup"):
        send("6e0a000179")
    for query in ("6e08010178", "6e0a000179", "6e15010185", "6e20080b020000a3"):
        send(query)
    assert notify.call_args_list == [
        call(_N1, bytes.fromhex(value))
        for value in ("6e09010078", "6e0e00037f", "6e20090b02020002a8")
    ]
    with pytest.raises(ValueError, match="unexpected operation"):
        respond("write", _RX, b"\x24", 0, notify)
    for bad in (
        "24",
        "6e01012493",
        "6e01013faf",
        "6e01022495",
        "6e0cff128b",
        "6e0cff128b6e0d345604",
    ):
        with pytest.raises(ValueError):
            send(bad)
    send("6e01012494", 100)
    with pytest.raises(ValueError, match="100 ms"):
        send("6e01012494", 150)
    send("6e01012494", 200)
    with pytest.raises(ValueError, match="same-side"):
        send("6e01006edd", 300)
    with pytest.raises(ValueError, match="before release"):
        respond("before", "-", b"", 300, notify)
    send("6e01016ede", 300)
    respond("before", "-", b"", 300, notify)


async def test_replay_rejects_a_stale_alarm_confirmation(snapshot: wire_store.Snapshot) -> None:
    sid = "nordic_ergo:AFEG200:dreamsense"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    changed = {**snapshot, "scenarios": {sid: deepcopy(snapshot["scenarios"][sid])}}
    events = changed["scenarios"][sid]["info"]["device"]
    assert events[-1][4] == "6e07010278"
    events[-1][4] = "6e07010177"  # Save confirmation while waiting for cancellation.
    assert sid in await wire_snapshot.replay(changed, [sid], require_full=True)


@pytest.mark.parametrize("model", ["FMRM", "FNRM"])
@pytest.mark.parametrize("layout", [0, 1])
def test_xpbase_control_and_release_literals(snapshot, model, layout):
    from tests.xpbase_vectors import KEYS

    sid = f"xpbase:{model}:dreamsense" + (":gatt:1" if layout else "")
    trace = _timeline(snapshot, sid)
    commands = snapshot["scenarios"][sid]["commands"]
    assert ("select:dreamsense_selected_side=right" in commands) == (model == "FNRM" and layout == 1)
    assert ("button:MusicSwitchSoundTrack" in commands) == (model == "FNRM")
    for route in ([1, 2] if layout and model == "FNRM" else [layout]):
        right = route == 2
        for key, frames in KEYS.items():
            if key in ("ExitLimit", "CheckClock", "CheckLight", "Stop"):
                continue
            if key == "MusicSwitchSoundTrack" and model == "FMRM":
                continue
            if key == "MemoryPosition1":
                command = "right:memory" if right else "memory_recall_1"
            else:
                command = _catalog_command(model, key, False, right=right)
            writes = _writes(trace, command)
            if key.startswith("save_") or key in (
                "ZeroGravity", "AntiSnoring", "MemoryPosition1", "ControlBoxLock", "xpbase_lock_long"
            ):
                assert writes == [frames[route]], (sid, command)
            else:
                assert writes[-1] == KEYS["Stop"][route], (sid, command)
                assert writes[:-1] and set(writes[:-1]) == {frames[route]}, (sid, command)
