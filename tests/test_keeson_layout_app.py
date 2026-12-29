"""Accepted Keeson layout app packet, caller-domain, session and state conformance."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.alarm_table import (
    AlarmTableSchedule,
    OneTimeAlarmRecord,
    WeeklyAlarmRecord,
)
from custom_components.adjustable_bed.bed_traits import bed_traits
from custom_components.adjustable_bed.beds.keeson.layout_app import (
    FFE4,
    FFE9,
    NUS_RX,
    NUS_TX,
    AppController,
    name_frame,
)
from custom_components.adjustable_bed.beds.serta_mp_remote import (
    FOOT_TABLE,
    HEAD_TABLE,
    SertaMPRemoteController,
    pulse_angle,
)
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_SERTA_MP_REMOTE,
    KEESON_BASE_NOTIFY_SERVICE_UUID,
    KEESON_BASE_SERVICE_UUID,
)
from custom_components.adjustable_bed.profiles.keeson import (
    APP_LAYOUTS,
    RECALL_LIMIT_MS,
    app_profile,
)
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import state_writer

FIXTURES = json.loads((Path(__file__).parent / "fixtures/keeson_layout_app/vectors.json").read_text())
STRINGS = Path(__file__).parent.parent / "custom_components/adjustable_bed/strings.json"
QPLUS_FRAMES = json.loads(
    (Path(__file__).parent / "fixtures/keeson_layout_app/qplus_frames.json").read_text()
)
APPS = tuple(APP_LAYOUTS)
ALARM_APPS = tuple(app for app in APPS if app_profile(app).alarm is not None)
MASSAGE_ALARM_APPS = tuple(app for app in ALARM_APPS if not app_profile(app).alarm.wake_actions)
NOW = datetime(2026, 10, 27, 10, 0, tzinfo=ZoneInfo("Europe/Oslo"))


@pytest.mark.parametrize(("mask", "frames"), QPLUS_FRAMES["p1"].items())
def test_qplus_19_p1_codec_matches_all_frozen_selectors(mask, frames):
    word = int(mask, 16)
    for side, expected in frames.items():
        packed = (
            codec.frame(word)
            if side == "Both"
            else codec.frame(word, header=0xE6, side={"A": 1, "B": 2, "Right": 0}[side])
        )
        assert packed == bytes.fromhex(expected)


@pytest.mark.parametrize(("mask", "expected"), QPLUS_FRAMES["mx"].items())
def test_qplus_19_mx_codec_matches_all_reachable_masks(mask, expected):
    assert codec.p2(int(mask, 16)) == bytes.fromhex(expected)


def coordinator():
    result = MagicMock()
    result.client.is_connected = True
    result.client.start_notify = AsyncMock()
    result.client.stop_notify = AsyncMock()
    result.client.write_gatt_char = AsyncMock()
    result.motor_pulse_count = 3
    result.motor_count = 2
    result._cancel_command = asyncio.Event()
    result.cancel_command = result._cancel_command
    result.controller_state = {}
    result.handle_controller_state_updates.side_effect = state_writer(result.controller_state)
    rx = MagicMock(uuid=FFE4, properties=["notify"])
    tx = MagicMock(uuid=FFE9, properties=["write"])
    result.client.services = [
        MagicMock(uuid=KEESON_BASE_NOTIFY_SERVICE_UUID, characteristics=[rx]),
        MagicMock(uuid=KEESON_BASE_SERVICE_UUID, characteristics=[tx]),
    ]
    return result


async def ready(app="tempur_curve", layout=None):
    coord = coordinator()
    ctrl = AppController(coord, app_profile(app, layout))
    ctrl._wait = AsyncMock(return_value=False)
    await ctrl.start_notify()
    coord.client.write_gatt_char.reset_mock()
    ctrl._wait.reset_mock()
    return ctrl, coord


def packets(coord):
    return [bytes(call.args[1]) for call in coord.client.write_gatt_char.await_args_list]


def schedule(**kwargs):
    return AlarmTableSchedule(weekly=(), one_time=(), dispatch="both", reference_time=NOW, **kwargs)


KEY_VECTORS = []
for package, fixture in FIXTURES.items():
    for vector in fixture["vectors"]:
        inputs = vector.get("inputs", {})
        expected = vector.get("expected_bytes")
        try:
            wire = bytes.fromhex(expected)
        except ValueError, TypeError:
            continue
        if len(wire) == 8 and wire[:3] == b"\xe5\xfe\x16" and vector.get("protocol") != "P2":
            key = next(
                (inputs[k] for k in ("key", "key_code", "mask", "code") if k in inputs), None
            )
            if key is not None:
                KEY_VECTORS.append(
                    pytest.param(
                        int(key, 0) if isinstance(key, str) else key,
                        wire,
                        id=f"{package}:{vector['id']}",
                    )
                )


@pytest.mark.parametrize(("key", "expected"), KEY_VECTORS)
def test_accepted_control_vectors(key, expected):
    """Independent frozen bytes cover each package's shared low32 arithmetic."""
    ctrl = AppController(coordinator(), app_profile("tempur_curve"))
    assert ctrl._frame(key) == expected


@pytest.mark.parametrize(
    "side,expected",
    [
        ("both", "e5fe160100000005"),
        ("side_a", "e6fe16010000000103"),
        ("side_b", "e6fe16000000000203"),
    ],
)
def test_qplus_p1_side_vectors(side, expected):
    ctrl = AppController(coordinator(), app_profile("qplus_app", "M2"), side=side)
    assert ctrl._frame(0 if side == "side_b" else 1).hex() == expected


@pytest.mark.parametrize(
    "bound,expected",
    [
        ("left", "e6fe16010000000103"),
        ("right", "e6fe16010000000202"),
        ("both", "e5fe160100000005"),
    ],
)
def test_qplus_one_address_pair_side_picks_the_selector(bound, expected):
    """A pair's left side sends A and its right side B, whatever the bed's own selection."""
    ctrl = AppController(coordinator(), app_profile("qplus_app", "H"), side="side_b")
    with ctrl.side_scope(bound):
        assert ctrl._frame(1).hex() == expected
    assert ctrl._frame(1).hex() == "e6fe16010000000202"


@pytest.mark.parametrize(
    "mask,expected",
    [
        (0x100, "040200000100"),
        (0x8000, "040200008000"),
        (0x10000, "040200010000"),
        (0x8000000, "040208000000"),
        (3, "040200000000"),
    ],
)
def test_mx_sparse_builder_vectors(mask, expected):
    ctrl = AppController(coordinator(), app_profile("qplus_app", "MX"))
    assert ctrl._frame(mask).hex() == expected


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Bed", "ef0242656400000000000000000000000003"),
        ("é", "ef02c300000000000000000000000000004b"),
    ],
)
def test_name_copy_uses_source_unit_count(name, expected):
    assert name_frame(name).hex() == expected


@pytest.mark.parametrize("name", ["", "A" * 16])
def test_name_rejects_empty_or_unsafe_payload_overflow(name):
    with pytest.raises(ValueError):
        name_frame(name)


@pytest.mark.parametrize("app", APPS)
async def test_rename_trace_keeps_the_typed_name_out(app):
    ctrl, coord = await ready(app)
    if not ctrl.supports_device_rename:
        return
    await ctrl.rename_device("PrivateBed")
    assert packets(coord) == [name_frame("PrivateBed")]
    payload = coord.record_command_trace.call_args.kwargs["payload"]
    assert payload == {"redacted": True, "length": 18, "command": "rename"}



@pytest.mark.parametrize("app", MASSAGE_ALARM_APPS)
def test_alarm_exact_weekday_wake_fields_and_disabled_rows(app):
    spec = app_profile(app).alarm
    value = AlarmTableSchedule(
        weekly=(
            WeeklyAlarmRecord(enabled=False, hour=23, minute=59),
            WeeklyAlarmRecord(enabled=True, hour=6, minute=45, weekdays=(0, 2, 6), wake=True),
        ),
        one_time=(
            OneTimeAlarmRecord(enabled=False),
            OneTimeAlarmRecord(enabled=True, hour=12, minute=3, wake=True),
        ),
        dispatch="both",
        reference_time=NOW.replace(second=56),
    )
    weekly, one_time = spec.encode(value)
    marker = 0 if app in ("omazz_adjusto_iii", "ergomotion_app") else 128
    wake = 16 if app == "qplus_app" else 3
    assert weekly[:7] == bytes((0xED, 0x80, 3, 6, 45, marker | 11, wake))
    assert one_time[:7] == bytes((0xED, 0x80, 2, 2, 2, 4, wake))
    assert weekly[7:15] == one_time[7:15] == bytes(8)
    assert (sum(weekly) & 255) == (sum(one_time) & 255) == 255


@pytest.mark.parametrize("app", ALARM_APPS)
@pytest.mark.parametrize("dispatch", ["both", "weekly", "one_time"])
@pytest.mark.parametrize("table", ["weekly", "one_time"])
async def test_either_table_overflow_aborts_before_checksum_and_send(app, dispatch, table):
    ctrl, coord = await ready(app)
    value = AlarmTableSchedule(
        weekly=(WeeklyAlarmRecord(enabled=True, weekdays=(0,)),) * (4 if table == "weekly" else 1),
        one_time=(OneTimeAlarmRecord(enabled=True, hour=12),) * (4 if table == "one_time" else 1),
        dispatch=dispatch,
        reference_time=NOW,
    )
    with patch.object(
        type(ctrl.profile.alarm), "encode", wraps=ctrl.profile.alarm.encode
    ) as encode:
        with pytest.raises(ValueError, match="three|3"):
            ctrl.alarm_table_schedule_spec.validate(value)
        encode.assert_not_called()
    with pytest.raises(ValueError):
        await ctrl.configure_alarm_table_schedule(value)
    assert packets(coord) == []


@pytest.mark.parametrize("app", ALARM_APPS)
@pytest.mark.parametrize(
    "dispatch,headers,waits",
    [("both", [3, 2], [500, 500]), ("weekly", [3], [500]), ("one_time", [2], [500])],
)
async def test_alarm_dispatch_empty_table_is_attempted_wire(app, dispatch, headers, waits):
    ctrl, coord = await ready(app)
    await ctrl.configure_alarm_table_schedule(replace(schedule(), dispatch=dispatch))
    assert [p[2] for p in packets(coord)] == headers
    expected = waits if ctrl.profile.alarm.pause_after_both or dispatch != "both" else waits[:-1]
    assert [x.args[0] for x in ctrl._wait.await_args_list] == expected
    assert all(p[3:15] == bytes(12) for p in packets(coord))


def alarm(slot, enabled=True, **fields):
    return AlarmRequest(enabled=enabled, slot=slot, reference_time=fields.pop("now", NOW), **fields)


@pytest.mark.parametrize("app", MASSAGE_ALARM_APPS)
async def test_alarm_slots_keep_three_repeating_and_three_one_time(app):
    ctrl, coord = await ready(app)
    assert ctrl.alarm_capability.slots == 6
    marker = 0 if app in ("omazz_adjusto_iii", "ergomotion_app") else 128
    wake = 16 if app == "qplus_app" else 3
    first = bytes((6, 45, marker | 0b1011, wake))  # Monday, Wednesday and Sunday
    second = bytes((7, 0, marker | 0b100, 0))  # Tuesday
    lunch = bytes((2, 3, 0, 0))  # 12:03, two hours and three minutes from NOW

    async def send(request):
        coord.client.write_gatt_char.reset_mock()
        ctrl.validate_alarm(request)
        await ctrl.configure_alarm(request)
        return packets(coord)

    assert await send(alarm(1, hour=6, minute=45, weekdays=(0, 2, 6), massage=True)) == [
        codec.alarm_table(3, first)
    ]
    assert await send(alarm(2, hour=7, weekdays=(1,))) == [codec.alarm_table(3, first + second)]
    assert await send(alarm(5, hour=12, minute=3)) == [codec.alarm_table(2, lunch)]
    # Turning a middle slot off rewrites only its table.
    assert await send(alarm(2, enabled=False)) == [codec.alarm_table(3, first)]
    # Moving a slot to the other table rewrites both.
    assert await send(alarm(1, hour=12, minute=3)) == [
        codec.alarm_table(3, b""), codec.alarm_table(2, lunch + lunch)
    ]
    coord.save_app_state.assert_called_with(ctrl)

    # A rebuilt controller keeps the stored slots, and a gone-off one-time alarm drops out.
    rebuilt, coord = await ready(app)
    rebuilt.restore_persisted_app_state(ctrl.persisted_app_state)
    later = NOW.replace(hour=13)
    coord.client.write_gatt_char.reset_mock()
    await rebuilt.configure_alarm(alarm(3, hour=6, minute=45, weekdays=(0, 2, 6), massage=True, now=later))
    assert packets(coord) == [codec.alarm_table(3, first)]
    assert rebuilt.persisted_app_state == {"alarms": {"3": [6, 45, [0, 2, 6], True, None]}}


async def test_a_one_time_alarm_from_an_earlier_day_is_not_sent_again():
    ctrl, coord = await ready()
    await ctrl.configure_alarm(alarm(1, hour=12))
    assert ctrl.persisted_app_state == {"alarms": {"1": [12, 0, [], False, "2026-10-27"]}}
    coord.client.write_gatt_char.reset_mock()
    tomorrow = NOW.replace(day=28)
    await ctrl.configure_alarm(alarm(2, hour=11, now=tomorrow))
    assert packets(coord) == [codec.alarm_table(2, bytes((1, 0, 0, 0)))]
    assert set(ctrl.persisted_app_state["alarms"]) == {"2"}


@pytest.mark.parametrize("app", ALARM_APPS)
async def test_alarm_slots_refuse_a_fourth_alarm_of_one_kind(app):
    ctrl, coord = await ready(app)
    for slot in (1, 2, 3):
        await ctrl.configure_alarm(alarm(slot, hour=slot, weekdays=(0,)))
    coord.client.write_gatt_char.reset_mock()
    with pytest.raises(ValueError, match="at most 3"):
        ctrl.validate_alarm(alarm(4, hour=4, weekdays=(1,)))
    ctrl.validate_alarm(alarm(4, hour=12))
    assert packets(coord) == []


async def test_turning_off_an_unknown_slot_clears_both_tables():
    ctrl, coord = await ready()
    await ctrl.configure_alarm(alarm(1, enabled=False))
    assert packets(coord) == [codec.alarm_table(3, b""), codec.alarm_table(2, b"")]


async def test_offline_and_live_controllers_share_the_alarm_slots():
    ctrl, coord = await ready()
    coord.hass = SimpleNamespace(data={})
    coord.address = "AA:BB:CC:DD:EE:FF"
    offline = AppController(coord, app_profile("tempur_curve"))
    live = AppController(coord, app_profile("tempur_curve"))
    live._wait = AsyncMock(return_value=False)
    await live.start_notify()
    for slot in (1, 2, 3):
        await live.configure_alarm(alarm(slot, hour=slot, weekdays=(0,)))
    with pytest.raises(ValueError, match="at most 3"):
        offline.validate_alarm(alarm(4, hour=4, weekdays=(0,)))
    await live.configure_alarm(alarm(2, enabled=False))
    offline.validate_alarm(alarm(4, hour=4, weekdays=(0,)))


def command_context(coord):
    return CommandContext(
        scheduler_token=object(),
        cancel_event=coord.cancel_command,
        admitted_stop_epoch=0,
        intent_id="alarm",
        kind=CommandKind.COMMAND,
        group_id=None,
        resources=frozenset({"configuration"}),
    )


async def test_stored_slots_change_only_when_every_table_reached_the_bed():
    ctrl, coord = await ready()
    await ctrl.configure_alarm(alarm(2, hour=7, weekdays=(1,)))
    stored = ctrl.persisted_app_state
    coord.client.write_gatt_char.reset_mock()
    token = _CURRENT_COMMAND_CONTEXT.set(command_context(coord))
    try:
        # STOP while waiting between the two tables: the second stays unsent.
        ctrl._wait = AsyncMock(return_value=True)
        await ctrl.configure_alarm(alarm(2, hour=12))
        assert len(packets(coord)) == 1
        assert ctrl.persisted_app_state == {**stored, "needs_both_tables": True}
        # STOP before the write: nothing is sent and nothing is stored.
        coord.cancel_command.set()
        await ctrl.configure_alarm(alarm(1, hour=6, weekdays=(0,)))
        assert ctrl.persisted_app_state == {**stored, "needs_both_tables": True}
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)


async def test_slots_are_kept_when_cancelled_after_the_last_table_went_out():
    ctrl, coord = await ready()
    await ctrl.configure_alarm(alarm(2, hour=7, weekdays=(1,)))
    coord.client.write_gatt_char.reset_mock()
    token = _CURRENT_COMMAND_CONTEXT.set(command_context(coord))
    try:
        # An unload cancels the task in the pause after the only table write.
        ctrl._wait = AsyncMock(side_effect=asyncio.CancelledError)
        with pytest.raises(asyncio.CancelledError):
            await ctrl.configure_alarm(alarm(2, hour=8, weekdays=(1,)))
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert len(packets(coord)) == 1
    assert ctrl.persisted_app_state == {"alarms": {"2": [8, 0, [1], False, None]}}


@pytest.mark.parametrize("during", ["pause", "second write"])
async def test_slots_are_not_kept_when_cancelled_between_two_tables(during):
    ctrl, coord = await ready()
    await ctrl.configure_alarm(alarm(2, hour=7, weekdays=(1,)))
    stored = ctrl.persisted_app_state
    coord.client.write_gatt_char.reset_mock()
    token = _CURRENT_COMMAND_CONTEXT.set(command_context(coord))
    try:
        # Moving the slot to the one-time table writes both; an unload cancels
        # the task in the pause between them, or before the second frame goes out.
        if during == "pause":
            ctrl._wait = AsyncMock(side_effect=asyncio.CancelledError)
        else:
            coord.client.write_gatt_char.side_effect = [None, asyncio.CancelledError]
        with pytest.raises(asyncio.CancelledError):
            await ctrl.configure_alarm(alarm(2, hour=12))
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    # The second write was attempted, but raised before its frame went out.
    assert len(packets(coord)) == (1 if during == "pause" else 2)
    assert ctrl.persisted_app_state == {**stored, "needs_both_tables": True}
    restored, coord = await ready()
    restored.restore_persisted_app_state(ctrl.persisted_app_state)
    await restored.configure_alarm(alarm(1, hour=6, weekdays=(0,)))
    assert [frame[2] for frame in packets(coord)] == [3, 2]
    assert "needs_both_tables" not in restored.persisted_app_state


@pytest.mark.parametrize("state", [
    {"alarms": {"7": [7, 0, [], False, "2026-10-27"]}},
    {"alarms": {"1": [7, 60, [], False, "2026-10-27"]}},
    {"alarms": {"1": [7, 0, [0], 1, None]}},
    {"alarms": {"1": [7, 0, [], False, None]}},
    {"alarms": {"1": [7, 0, [0], False, "2026-10-27"]}},
    {"alarms": {"1": [7, 0]}},
])
async def test_invalid_stored_alarm_slots_are_refused(state):
    ctrl, _ = await ready()
    with pytest.raises(ValueError):
        ctrl.restore_persisted_app_state(state)


@pytest.mark.parametrize(
    "row",
    [
        WeeklyAlarmRecord(enabled=True),
        WeeklyAlarmRecord(weekdays=(0, 0)),
        WeeklyAlarmRecord(weekdays=(7,)),
        WeeklyAlarmRecord(hour=24),
        WeeklyAlarmRecord(minute=-1),
    ],
)
def test_weekly_invalid_domain(row):
    with pytest.raises(ValueError):
        app_profile("tempur_curve").alarm.validate(replace(schedule(), weekly=(row,)))


@pytest.mark.parametrize(
    "now,hour,minute",
    [
        (NOW, 10, 0),
        (NOW, 9, 59),
        (datetime(2026, 3, 29, 0, 0, tzinfo=ZoneInfo("Europe/Oslo")), 2, 30),
        (datetime(2026, 10, 25, 0, 0, tzinfo=ZoneInfo("Europe/Oslo")), 2, 30),
    ],
)
def test_one_time_past_equal_dst_invalid_and_ambiguous(now, hour, minute):
    value = replace(
        schedule(),
        reference_time=now,
        one_time=(OneTimeAlarmRecord(enabled=True, hour=hour, minute=minute),),
    )
    with pytest.raises(ValueError):
        app_profile("tempur_au").alarm.encode(value)


def test_positive_subsecond_truncation_is_not_rejected_as_equal_time():
    value = replace(
        schedule(),
        reference_time=NOW.replace(second=59, microsecond=900000),
        one_time=(OneTimeAlarmRecord(enabled=True, hour=10, minute=1),),
    )
    assert app_profile("tempur_curve").alarm.encode(value)[1][3:7] == bytes(4)


@pytest.mark.parametrize("app", APPS)
async def test_current_session_requires_both_roles_and_ignores_stale_notifications(app):
    ctrl, coord = await ready(app)
    old_callback = coord.client.start_notify.await_args.args[1]
    ctrl.on_disconnect()
    old_callback(None, bytearray(20))
    coord.handle_controller_state_updates.assert_not_called()
    with pytest.raises(ConnectionError):
        await ctrl.write_command(b"x")
    assert packets(coord) == []
    # Emmas Remote needs its write characteristic only.
    replies, keys = coord.client.services
    (keys if app == "emmas_remote" else replies).characteristics = []
    with pytest.raises(ConnectionError):
        await ctrl.start_notify()


async def test_qplus_independent_last_gatt_matches_not_style_or_service_pair():
    ctrl, coord = await ready("qplus_app", "H")
    service = MagicMock()
    rx = MagicMock(uuid=NUS_RX, properties=["notify"])
    tx = MagicMock(uuid=NUS_TX, properties=["write-without-response"])
    service.characteristics = [rx]
    later = MagicMock()
    later.characteristics = [tx]
    coord.client.services += [service, later]
    ctrl.on_disconnect()
    coord.client.start_notify.reset_mock()
    await ctrl.start_notify()
    assert ctrl._rx is rx and ctrl._tx is tx
    assert coord.client.write_gatt_char.await_args.args[0] is tx
    assert coord.client.write_gatt_char.await_args.kwargs["response"] is False
    earlier, last = [call.args for call in coord.client.start_notify.await_args_list]
    assert earlier[0].uuid == FFE4 and last[0] is rx
    for (characteristic, notify), code in ((earlier, 1), (last, 2)):
        report = bytearray(16)
        report[14] = code
        notify(characteristic, report)
        assert coord.controller_state["app_timer_status"] == code * 10


async def test_qplus_extra_reader_refusal_keeps_selected_reader():
    from bleak.exc import BleakError

    ctrl, coord = await ready("qplus_app", "H")
    rx = MagicMock(uuid=NUS_RX, properties=["notify"])
    coord.client.services += [MagicMock(characteristics=[rx])]
    coord.client.start_notify.side_effect = [BleakError("Unsupported CCCD"), None]
    ctrl.on_disconnect()
    await ctrl.start_notify()
    assert ctrl._subscribed == [rx]
    assert packets(coord) == [bytes.fromhex("e5fe160000000006")]


@pytest.mark.parametrize(
    "app,layout", [(app, layout) for app, layouts in APP_LAYOUTS.items() for layout in layouts]
)
async def test_declared_actions_dispatch_exact_event_lifecycle(app, layout):
    ctrl, coord = await ready(app, layout)
    for action in ctrl.profile.actions:
        coord.client.write_gatt_char.reset_mock()
        ctrl._wait.reset_mock()
        with virtual_clock():
            await ctrl._run_action(action.key)
        wire = packets(coord)
        assert wire[0] == ctrl._frame(action.mask)
        if action.mode in ("held", "held_zeros"):
            assert wire[:3] == [ctrl._frame(action.mask)] * 3
            if app == "qplus_app" and layout == "MX":
                assert wire[3:] == [b"\0\xb0"] * 3
                assert [w.args[0] for w in ctrl._wait.await_args_list] == [100] * 3 + [300] * 3
            else:
                assert wire[3] == codec.frame(0)
                assert not any(p[:3] == b"\xe5\xfe\x16" and len(p) != 8 for p in wire)
        elif action.mode == "pulse":
            assert wire == [ctrl._frame(action.mask), codec.frame(0)]
        elif action.mode == "tap_zeros":
            assert wire[1:] == [codec.frame(0)] * 3
            assert [w.args[0] for w in ctrl._wait.await_args_list] == [300, 100, 100]
        elif action.mode == "double":
            assert wire == [ctrl._frame(action.mask)] * 2
            assert [w.args[0] for w in ctrl._wait.await_args_list] == [100]
        elif app == "qplus_app" and layout == "MX":
            assert wire[1:] == [b"\0\xb0"] * (
                5 if action.key in {"massage_head", "massage_foot", "massage_timer"} else 2
            )
        else:
            assert wire == [ctrl._frame(action.mask)]


@pytest.mark.parametrize(
    "app", ["tempur_curve", "qplus_app", "ergomotion_app", "tempur_au", "ergo_slim"]
)
async def test_cancelled_hold_has_fresh_release_and_no_late_control_packets(app):
    ctrl, coord = await ready(app, "MX" if app == "qplus_app" else None)

    async def wait(ms, **kwargs):
        if not kwargs.get("cleanup"):
            coord._cancel_command.set()
            return True
        return False

    ctrl._wait.side_effect = wait
    await ctrl.hold_control("head_up", 60000)
    assert packets(coord)[0] == ctrl._frame(1)
    assert packets(coord)[1:] == ([b"\0\xb0"] * 3 if app == "qplus_app" else [codec.frame(0)])


@pytest.mark.parametrize(
    ("app", "layout", "control", "held_ms"),
    [
        ("serta_mp_remote", None, "lounge", RECALL_LIMIT_MS),
        ("tempur_curve", None, "anti_snore_I", RECALL_LIMIT_MS),
        ("qplus_app", "M2", "tv", RECALL_LIMIT_MS),
        # Motors move on, and Reset needs the five seconds.
        ("serta_mp_remote", None, "head_up", 8000),
        ("serta_mp_remote", None, "reset", 8000),
    ],
)
async def test_a_held_position_is_released_before_the_bed_saves_over_it(
    app, layout, control, held_ms
):
    ctrl, coord = await ready(app, layout)
    at = []

    async def wait(ms, **_kwargs):
        await asyncio.sleep(ms / 1000)
        return False

    ctrl._wait.side_effect = wait
    with virtual_clock() as clock:
        coord.client.write_gatt_char.side_effect = lambda *_a, **_k: at.append(clock.now)
        await ctrl.hold_control(control, 8000)
    assert round((at[-1] - at[0]) * 1000) == held_ms


@pytest.mark.parametrize(
    ("layout", "head", "foot"),
    [
        ("Zero-G Box", "bed_tilt_up", "bed_tilt_down"),
        ("Elevate", "massage_head_up", "massage_foot_up"),
    ],
)
def test_row_names_the_two_top_keys_after_what_its_remote_shows(layout, head, foot):
    """The Zero-G Box remote draws a tilting bed on the keys its code calls massage."""
    ctrl = AppController(coordinator(), app_profile("row_control", layout))
    specs = {spec.key: spec for spec in ctrl.controller_button_specs}
    assert specs["massage_head"].translation_key == head
    assert specs["massage_foot"].translation_key == foot


async def test_mx_zero_g_is_a_single_preset_followed_by_status_queries():
    ctrl, coord = await ready("qplus_app", "MX")
    preset = next(s for s in ctrl.controller_button_specs if s.key == "zero_g")
    assert preset.translation_key == "preset_zero_g"
    assert preset.hold is None
    await preset.press_fn(ctrl)
    assert packets(coord) == [bytes.fromhex("040200001000"), b"\0\xb0", b"\0\xb0"]
    assert [wait.args[0] for wait in ctrl._wait.await_args_list] == [500, 300]


async def test_mx_massage_queries_remain_on_the_session_that_sent_the_key():
    coord = coordinator()
    ctrl = AppController(coord, app_profile("qplus_app", "MX"))
    first, next_client = coord.client, coordinator().client

    async def replace_client():
        await asyncio.sleep(0.55)
        ctrl.on_disconnect()
        coord.client = next_client
        await ctrl.start_notify()

    with virtual_clock():
        await ctrl.start_notify()
        first.write_gatt_char.reset_mock()
        await asyncio.gather(ctrl._run_action("massage_timer"), replace_client())

    assert [call.args[1] for call in first.write_gatt_char.await_args_list] == [
        bytes.fromhex("040200000200"), codec.STATUS_QUERY,
    ]
    assert packets(coord) == [codec.STATUS_QUERY] * 3  # Only the new link's startup.


async def test_mx_tv_key_is_a_preset_not_a_light():
    """The remote draws a TV on the key the app's code calls light."""
    ctrl, coord = await ready("qplus_app", "MX")
    tv = next(s for s in ctrl.controller_button_specs if s.key == "light")
    assert (tv.translation_key, tv.card.section) == ("preset_tv", "presets")
    await tv.press_fn(ctrl)
    assert packets(coord)[0] == bytes.fromhex("040200004000")


async def test_mx_memory1_is_opaque_held_action_and_release_has_no_zero():
    ctrl, coord = await ready("qplus_app", "MX")
    memory = next(s for s in ctrl.controller_button_specs if s.key == "mx_memory1")
    # An opaque app preset: shown as the app labels it, never as a memory slot.
    assert (memory.name, memory.translation_key) == ("Memory 1", "catalog_preset")
    assert not ctrl.supports_memory_presets and not ctrl.supports_memory_programming
    await memory.press_fn(ctrl)
    assert packets(coord) == [bytes.fromhex("040200010000")] * 3 + [b"\0\xb0"] * 3
    assert (
        "mx_memory1"
        not in AppController(coordinator(), app_profile("qplus_app", "M2")).held_control_options
    )


@pytest.mark.parametrize(
    "app,length,flag_offset,status_offset,accept",
    [
        ("tempur_curve", 19, 14, 15, True),
        ("omazz_adjusto_iii", 19, None, 15, False),
        ("omazz_adjusto_iii", 23, None, 15, True),
        ("ergomotion_app", 19, None, 15, True),
        ("row_control", 19, 14, 15, True),
        ("tempur_au", 19, 14, 15, True),
        ("ergo_slim", 19, None, 15, False),
        ("serta_mp_remote", 20, None, 14, False),
    ],
)
def test_exact_parser_lengths_and_gates(app, length, flag_offset, status_offset, accept):
    coord = coordinator()
    ctrl = AppController(coord, app_profile(app))
    data = bytearray(length)
    data[status_offset] = 3
    ctrl._parse_notification(data)
    assert coord.controller_state.get("app_timer_status") == (30 if accept else None)
    if flag_offset is not None:
        coord.controller_state.clear()
        data[flag_offset] = 32
        ctrl._parse_notification(data)
        assert coord.controller_state == {}


@pytest.mark.parametrize("app", APPS)
def test_unknown_status_and_malformed_frames_retain_previous_state(app):
    coord = coordinator()
    ctrl = AppController(coord, app_profile(app))
    for n in range(24):
        data = bytearray(n)
        if n >= 15:
            data[14] = 3
        ctrl._parse_notification(data)
    old = coord.controller_state.copy()
    for n in range(24):
        ctrl._parse_notification(bytes([0x55]) * n)
    assert coord.controller_state == old


def test_qplus_prefix_precedence_and_all_current_side_selector_fates():
    for side in ("both", "side_a", "side_b"):
        coord = coordinator()
        ctrl = AppController(coord, app_profile("qplus_app"), side=side)
        data = bytearray(16)
        data[:5] = bytes.fromhex("a50b0d0259")  # 601 seconds -> the 20 minute timer
        data[13] = 32
        ctrl._parse_notification(data)
        assert coord.controller_state["app_timer_status"] == 20
        data = bytearray(19)
        data[15], data[16] = 3, 2
        ctrl._parse_notification(data)
        assert coord.controller_state["app_timer_status"] == 20
        data[16] = 1
        ctrl._parse_notification(data)
        assert coord.controller_state["app_timer_status"] == 30


SERTA_PULSES = [
    pytest.param(v, id=v["id"])
    for v in FIXTURES["com-ore-serta330"]["vectors"]
    if v["protocol"] == "P1" and "head_pulse" in v["inputs"]
]


@pytest.mark.parametrize("vector", SERTA_PULSES)
def test_serta_accepted_angle_pulse_vectors(vector):
    inputs = vector["inputs"]
    assert codec.position_target(inputs["head_pulse"], inputs["foot_pulse"]) == bytes.fromhex(
        vector["expected_bytes"]
    )


def test_serta_calibration_midpoint_lower_and_inverted_boundaries():
    assert pulse_angle(168, HEAD_TABLE, 15430) == 0
    assert pulse_angle(169, HEAD_TABLE, 15430) == 1
    assert pulse_angle(65535, HEAD_TABLE, 15430) == 0
    assert pulse_angle(32768, HEAD_TABLE, 15430) == 60
    assert pulse_angle(11668, FOOT_TABLE, 11667) == 45


async def test_serta_local_memory_separate_from_m4_and_progress_equality_wins():
    coord = coordinator()
    ctrl = SertaMPRemoteController(coord)
    ctrl._wait = AsyncMock(return_value=False)
    callback = MagicMock()
    await ctrl.start_notify(callback)
    await ctrl.preset_memory(1)
    assert packets(coord) == [bytes.fromhex("e5fe177d0ca324b5")]
    assert ctrl.alarm_table_schedule_spec is None
    assert ctrl._memory_target == (15, 35)
    ctrl._memory_active = True
    data = bytearray(16)
    data[3:7] = bytes.fromhex("7d0ca324")
    data[13] = 3
    ctrl._parse_notification(data)
    assert coord.controller_state["app_memory_request"] == "inactive"
    assert coord.controller_state["app_memory_progress_visible"] is False
    callback.assert_any_call("back", 15.0)
    callback.assert_any_call("legs", 35.0)
    await ctrl.set_motor_position("back", 15)
    assert packets(coord)[-1] == codec.position_target(3197, 0x8000)
    ctrl.on_disconnect()
    assert all(handle.cancelled() for handle in ctrl._setters)


ACTION_RECEIPTS = json.loads(
    (Path(__file__).parent / "fixtures/keeson_layout_app/action_receipts.json").read_text()
)["receipts"]


@pytest.mark.parametrize("receipt", ACTION_RECEIPTS, ids=lambda r: r["id"])
async def test_source_action_receipts(receipt):
    """Profile gates and bytes are checked against an independent source fixture."""
    ctrl, coord = await ready(receipt["app"], receipt["layout"])
    await ctrl._run_action(receipt["key"])
    expected = receipt["attempted_frames_300ms_adapter"]
    if (receipt["app"], receipt["layout"]) == ("qplus_app", "MX") and receipt["key"] in {
        "massage_head", "massage_foot", "massage_timer"
    }:
        expected = [*expected, "00b0", "00b0"]
    assert [p.hex() for p in packets(coord)] == expected


async def test_old_session_writer_waiting_for_ble_lane_cannot_write_to_new_client():
    ctrl, coord = await ready("omazz_adjusto_iii")
    await ctrl.ble_lock.acquire()
    pending = asyncio.create_task(ctrl.write_command(codec.frame(1)))
    await asyncio.sleep(0)
    ctrl.on_disconnect()
    coord.client = coordinator().client
    await ctrl.start_notify()
    ctrl.ble_lock.release()
    with pytest.raises(ConnectionError, match="expired session"):
        await pending
    assert packets(coord) == []


async def test_mx_periodic_queries_use_existing_diagnostic_hook_with_first5_then30_cadence():
    ctrl, coord = await ready("qplus_app", "MX")
    loop = asyncio.get_running_loop()
    base = loop.time()
    ctrl._next_query = base + 5
    with patch.object(loop, "time", return_value=base + 4.99):
        await ctrl.async_refresh_diagnostics()
    assert packets(coord) == []
    with patch.object(loop, "time", return_value=base + 5):
        await ctrl.async_refresh_diagnostics()
    assert packets(coord) == [b"\0\xb0"]
    with patch.object(loop, "time", return_value=base + 34.99):
        await ctrl.async_refresh_diagnostics()
    assert packets(coord) == [b"\0\xb0"]
    with patch.object(loop, "time", return_value=base + 35):
        await ctrl.async_refresh_diagnostics()
    assert packets(coord) == [b"\0\xb0"] * 2
    ctrl.on_disconnect()
    await ctrl.async_refresh_diagnostics()
    assert packets(coord) == [b"\0\xb0"] * 2


async def test_serta_angle_edit_holds_locally_then_sends_one_bounded_target_on_release():
    coord = coordinator()
    ctrl = SertaMPRemoteController(coord)
    ctrl._wait = AsyncMock(return_value=False)
    await ctrl.start_notify()
    ctrl._angles = 59, 0
    await ctrl.hold_control("head_target_up", 401)
    assert packets(coord) == [codec.position_target(HEAD_TABLE[60], 0x8000)]
    assert [x.args[0] for x in ctrl._wait.await_args_list] == [200, 200, 1]
    ctrl.on_disconnect()


@pytest.mark.parametrize(
    "app,expected,waits",
    [
        ("tempur_curve", ["e780017e091b0a0000eb"], [2000, 500]),
        ("qplus_app", ["e5fe160000000006"], []),
        ("omazz_adjusto_iii", [], []),
        ("ergomotion_app", [], []),
        ("serta_mp_remote", [], []),
        ("lotus_slimflex", [], []),
        ("emmas_remote", [], []),
    ],
)
async def test_initialization_source_frames_and_gates(app, expected, waits):
    coord = coordinator()
    ctrl = AppController(coord, app_profile(app))
    ctrl._wait = AsyncMock(return_value=False)
    with patch("custom_components.adjustable_bed.beds.keeson.layout_app.dt_util.now", return_value=NOW):
        await ctrl.start_notify()
    assert [p.hex() for p in packets(coord)] == expected
    assert [c.args[0] for c in ctrl._wait.await_args_list] == waits


@pytest.mark.parametrize(
    "app",
    [
        "tempur_curve",
        "omazz_adjusto_iii",
        "ergomotion_app",
        "row_control",
        "ergo_slim",
        "tempur_au",
    ],
)
async def test_clock_uses_exact_local_calendar_fields(app):
    ctrl, coord = await ready(app)
    ctrl._wait.reset_mock()
    with patch("custom_components.adjustable_bed.beds.keeson.layout_app.dt_util.now", return_value=NOW):
        await ctrl.sync_clock()
    assert packets(coord) == [bytes.fromhex("e780017e091b0a0000eb")]
    ctrl._wait.assert_awaited_once_with(500)


@pytest.mark.parametrize(
    "app,count,gap",
    [
        ("tempur_curve", 2, 400),
        ("qplus_app", 4, 200),
        ("row_control", 2, 400),
        ("ergo_slim", 4, 200),
        ("tempur_au", 2, 400),
    ],
)
async def test_alarm_dismissal_source_count_and_gap(app, count, gap):
    ctrl, coord = await ready(app)
    await ctrl.stop_wake_routine()
    assert packets(coord) == [bytes.fromhex("e180049a")] * count
    assert [c.args[0] for c in ctrl._wait.await_args_list] == [gap] * count


@pytest.mark.parametrize(
    "app,prefix,status_offset,flag_offset",
    [
        ("ergomotion_app", 0xF1, 14, None),
        ("ergomotion_app", 0xF4, 15, None),
        ("ergo_slim", 0xF1, 14, None),
        ("ergo_slim", 0xF4, 15, None),
        ("tempur_curve", 0, 15, 14),
        ("row_control", 0, 15, 14),
        ("tempur_au", 0, 15, 14),
    ],
)
def test_parser_branch_vector_cases(app, prefix, status_offset, flag_offset):
    coord = coordinator()
    ctrl = AppController(coord, app_profile(app))
    data = bytearray(19)
    data[0], data[status_offset] = prefix, 255
    ctrl._parse_notification(data)
    assert coord.controller_state["app_timer_status"] == 0
    data[status_offset] = 2
    ctrl._parse_notification(data)
    assert coord.controller_state["app_timer_status"] == 20
    if flag_offset is not None:
        data[flag_offset] = 32
        data[status_offset] = 3
        ctrl._parse_notification(data)
        assert coord.controller_state["app_timer_status"] == 20
    ctrl._parse_notification(None)
    assert coord.controller_state["app_timer_status"] == 20


def test_absolute_java_date_milliseconds_are_chosen_before_delta_division():
    value = replace(
        schedule(),
        reference_time=NOW.replace(microsecond=999),
        one_time=(OneTimeAlarmRecord(enabled=True, hour=10, minute=1),),
    )
    # Java Date stores now at 10:00:00.000, so the derived interval is 60s.
    assert app_profile("tempur_curve").alarm.encode(value)[1][3:7] == bytes((0, 1, 0, 0))


@pytest.mark.parametrize("slot,head,foot", [(1, 15, 35), (2, 15, 35), (3, 15, 35), (4, 15, 0)])
async def test_serta_four_local_memory_defaults_and_configuration_are_not_physical_saves(
    slot, head, foot
):
    coord = coordinator()
    ctrl = SertaMPRemoteController(coord)
    # The factory stamps the bed type's traits, which carry its travel limits.
    ctrl.static_traits = bed_traits(BED_TYPE_SERTA_MP_REMOTE)
    ctrl._wait = AsyncMock(return_value=False)
    await ctrl.start_notify()
    try:
        await ctrl.preset_memory(slot)
        assert packets(coord) == [codec.position_target(HEAD_TABLE[head], FOOT_TABLE[foot])]
        assert not ctrl.supports_memory_programming
        assert ctrl.motor_max_angles == {"back": 60.0, "legs": 45.0}
    finally:
        ctrl.on_disconnect()
    with pytest.raises(ValueError):
        SertaMPRemoteController(coord, memories=((61, 0),) * 4)


@pytest.mark.parametrize("app", APPS)
def test_unavailable_layout_control_is_refused_before_any_wire(app):
    coord = coordinator()
    ctrl = AppController(coord, app_profile(app))
    assert not ctrl.controller_button_available("not_in_this_layout")
    with pytest.raises(ValueError):
        ctrl.validate_hold_control("not_in_this_layout", 1000)
    assert packets(coord) == []


@pytest.mark.parametrize("flags,accepted", [(0, True), (1, True), (2, False), (3, False)])
def test_qplus_19byte_flags_have_no_invented_both_side_override(flags, accepted):
    coord = coordinator()
    ctrl = AppController(coord, app_profile("qplus_app"))
    data = bytearray(19)
    data[15], data[16] = 3, flags
    ctrl._parse_notification(data)
    assert coord.controller_state == ({"app_timer_status": 30} if accepted else {})


@pytest.mark.parametrize(
    "duration,expected_masks",
    [
        (100, [0x8001000, 0, 0, 0, 0]),
        (700, [0x8001000] * 3 + [0x8001000, 0, 0x8001000, 0, 0x8001000, 0, 0x8001000, 0]),
    ],
)
async def test_ergomotion_held_down_zeros_keep_original_offsets_and_early_release(
    duration, expected_masks
):
    ctrl, coord = await ready("ergomotion_app", "B2")
    await ctrl.hold_control("reset", duration)
    assert packets(coord) == [codec.frame(mask) for mask in expected_masks]


async def test_pulse_write_failure_still_attempts_protocol_release():
    from bleak.exc import BleakError

    ctrl, coord = await ready("tempur_curve")
    coord.client.write_gatt_char.side_effect = [BleakError("failed write callback"), None]
    with pytest.raises(BleakError):
        await ctrl._run_action("massage_timer")
    assert packets(coord) == [codec.frame(0x200), codec.frame(0)]


async def test_diagnostic_callback_change_does_not_repeat_session_initialization_or_subscription():
    ctrl, coord = await ready("qplus_app", "MX")
    callback = MagicMock()
    await ctrl.start_notify(callback)
    assert coord.client.start_notify.await_count == 1
    assert ctrl._notify_callback is callback
    assert packets(coord) == []


# Key to shown name, one group per remote picture.
SHOWN_NAMES = {
    ("tempur_curve", "standard"): "anti_snore_I=Position I, lounge_II=Position II, tv_III=Position III",
    ("omazz_adjusto_iii", "RemoteB"): (
        "lounge=Position I, TV=Position II, music=Memory, demonstration=Demonstration"
    ),
    ("ergomotion_app", "B1"): "tv=TV, lounge=Lounge, level=Massage all",
    ("ergomotion_app", "B2"): (
        "level1=Massage level 1, level2=Massage level 2, level3=Massage level 3"
    ),
    ("tempur_au", "B2"): (
        "memory_level_1=Massage level 1, memory_level_2=Massage level 2, "
        "memory_level_3=Massage level 3"
    ),
    ("tempur_au", "E1"): (
        "lounge=Position I, anti_snooze=Position II, tv=Position III, music=Memory"
    ),
    ("ergo_slim", "A"): "lounge=Position I, tv=Position II, level=Massage off, light=Light",
    ("ergo_slim", "B"): (
        "anti_snore=Position I, lounge=Position II, tv=Position III, music=Memory"
    ),
    ("ergo_slim", "C"): (
        "memory_4=Position I, memory_2=Position II, memory_3=Position III, "
        "m3_out=Head tilt up, m3_in=Head tilt down"
    ),
    ("row_control", "Elevate"): "anti_snore=Position I, lounge=Position II, tv=Position III",
    ("row_control", "Lifestyle Plus"): "lounge=Position I, anti_snore=Anti-snore, tv=Position II",
    ("row_control", "Zero-G Box"): "lounge=Position I, anti_snore=Anti-snore, tv=TV",
    ("serta_mp_remote", "standard"): "lounge=Lounge, tv=TV, level=Massage pattern",
    ("qplus_app", "H"): (
        "tv=Position I, read=Position II, music=Position III, level=Massage off, "
        "tilt_up=Head tilt up, lumbar_up=Lumbar up"
    ),
    ("qplus_app", "M2"): (
        "tv=Memory 1, read=Memory 2, anti_snore=Anti-snore, level=Massage all, "
        "tilt_down=Head tilt down"
    ),
    ("qplus_app", "M3"): "read=Memory, level=Massage all",
    ("qplus_app", "MX"): "light=TV, mx_memory1=Memory 1, tilt_up=Head tilt up",
}


@pytest.mark.parametrize(("app", "layout"), SHOWN_NAMES)
def test_buttons_are_named_after_what_the_remote_shows(app, layout):
    ctrl = AppController(coordinator(), app_profile(app, layout))
    strings = json.loads(STRINGS.read_text())["entity"]["button"]
    shown = {
        spec.key: strings[spec.translation_key]["name"].format(**spec.translation_placeholders or {})
        for spec in ctrl.controller_button_specs
    }
    names = dict(pair.split("=") for pair in SHOWN_NAMES[app, layout].split(", "))
    assert {key: shown[key] for key in names} == names


@pytest.mark.parametrize(
    ("app", "layout", "keys"),
    [
        ("omazz_adjusto_iii", "RemoteB", {"music"}),
        ("ergomotion_app", "B2", {"level1", "level2", "level3"}),
        ("ergo_slim", "C", {"m3_out", "m3_in"}),
        ("tempur_au", "B2", set()),
    ],
)
def test_extras_that_became_real_controls_are_enabled_on_startup(app, layout, keys):
    ctrl = AppController(coordinator(), app_profile(app, layout))
    assert ctrl.newly_enabled_entities == {("button", key) for key in keys}
    specs = {spec.key: spec for spec in ctrl.controller_button_specs}
    assert all(specs[key].entity_registry_enabled_default for key in keys)
