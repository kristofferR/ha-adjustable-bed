"""RMBed and RMSmart Bed: layout choice, reply-gated pages and what each control sends."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_mh import protocol as wire
from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog, details
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    ANGLE_KEYS,
    INTENSITY_KEYS,
    LEGACY_COMMAND_MODE,
    MEMORY_ARRIVAL_KEY,
    WAIST_MODE_KEY,
    resolve_model,
)
from custom_components.adjustable_bed.beds.richmat_mh.rmbed import RMBedController
from custom_components.adjustable_bed.discovery_hints import first_pass
from custom_components.adjustable_bed.profiles import rmbed as app
from custom_components.adjustable_bed.profiles.richmat_mh_apps import variants
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.rmbed_vectors import KEYS, LAYOUT_KEYS, RM_SMART_BED, RMBED
from tests.test_bedtech_classic import frames, make
from tests.test_bluetooth_matchers import _info
from tests.test_richmat_mh import _char, _service
from tests.test_richmat_mh import sleeps as sleeps

END = "6e01006edd"
V1, V2 = "6e900001ff", "6e900002ff"
ALARM, ALARM_SLOTS, LIGHT = "6e09010078", "6e09010179", "6e0e00037f"
_NOW = datetime(2026, 12, 22, 21, 5, 9, tzinfo=timezone(timedelta(hours=1)))
_ALARM = AlarmRequest(
    enabled=True, hour=7, minute=30, wake_action="zero_g", slot_provided=False, reference_time=_NOW
)


def bed(layout: str, build: str = app.RM_SMART_BED, *replies: str) -> RMBedController:
    ctrl = make(layout, receiver=lambda c, variant: RMBedController(c, app=build, variant=variant))
    ctrl.restore_persisted_app_state({})
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, *replies)
    return ctrl


def notify(ctrl: RMBedController, *replies: str) -> None:
    for reply in replies:
        ctrl._handle_notification(None, bytearray.fromhex(reply))


def sent(ctrl: RMBedController) -> list[str]:
    """The frames written since the last call."""
    written = frames(ctrl)
    ctrl.client.write_gatt_char.reset_mock()
    return written


@pytest.fixture
def now() -> Iterator[None]:
    with patch("homeassistant.util.dt.now", return_value=_NOW):
        yield


# ------------------------------------------------------------------ selection


def test_each_build_reads_the_receiver_name_its_own_way() -> None:
    assert len(app.SURFACES) == 573
    assert set(app.surfaces(app.RMBED)) == set(app.SURFACES) - {"vhrn"}
    for key in app.SURFACES:
        if len(key) != 4:
            assert resolve_model(app.RM_SMART_BED, "auto", key)[1] == "no_name"
            continue
        name = f"{key.upper()}0001"
        assert {app.RMBED, app.RM_SMART_BED} <= {
            build for build in (app.RMBED, app.RM_SMART_BED) if first_pass(_info(name=name)).name(build)
        }
        plain = f"{key}_plain" if key in app.UNNUMBERED else key
        assert resolve_model(app.RM_SMART_BED, "auto", name) == (plain, None)
        expected = (None, "unknown_model") if key == "vhrn" else ("6hrm" if key == "6hrm" else "uzrm", None)
        assert resolve_model(app.RMBED, "auto", name) == expected
    for name in ("QRRM0001", "cool touch 2"):
        assert first_pass(_info(name=name)).name(app.RMBED)
        assert resolve_model(app.RMBED, "auto", name) == ("uzrm", None)
        assert resolve_model(app.RM_SMART_BED, "auto", name) == (None, "choose_model")
    assert resolve_model(app.RM_SMART_BED, "auto", "HJ_Bed01") == (None, "unknown_model")


def test_every_number_can_be_chosen_and_the_shared_ones_are_one_table() -> None:
    for build in app.BUILDS:
        choices = variants(build)
        assert set(choices) == {"auto", *(f"model_{key}" for key in catalog(build))}
        for key in catalog(build):
            assert resolve_model(build, f"model_{key}", None) == (key, None)
        for variant in ("model_qrrm", "model_6hrm_mattress", "sleep"):
            assert resolve_model(build, variant, None)[1] == "unknown_model"
    assert "model_vhrn" not in variants(app.RMBED)
    shared = [key for key in LAYOUT_KEYS["shared"] if "@" not in key]
    # URRM differs only in its alarm list; the key lists cannot show that.
    differ = {
        key for key in shared
        if replace(catalog(app.RMBED)[key], app="") != replace(catalog(app.RM_SMART_BED)[key], app="")
        or details(app.RMBED, key).mode_groups != details(app.RM_SMART_BED, key).mode_groups
    }
    assert differ == {"urrm"}
    assert bed("urrm", app.RMBED, ALARM).alarm_capability is not None
    assert bed("urrm", app.RM_SMART_BED, ALARM).alarm_capability is None


def test_motors_are_named_after_the_part_the_app_draws() -> None:
    def names(layout: str) -> dict[str, tuple[str, int]]:
        return {a.key: (a.translation_key, a.up.code) for a in bed(layout)._axes()}

    # A saved number swaps the two pads; a name alone does not.
    assert names("a5rn")["pillow"] == ("pillow", 0x41)
    assert names("a5rn")["lumbar"] == ("lumbar", 0x3F)
    assert names("a5rn_plain")["pillow"] == ("pillow", 0x3F)
    assert names("a5rn_plain")["lumbar"] == ("lumbar", 0x41)
    assert names("cern")["lumbar2"] == ("richmat_mh_lumbar_2", 0x3F)
    # Picture and label contradict each other, so neither part is claimed.
    for layout in ("cyrn", "czrn", "d1rn", "d2rn", "djrn", "dkrn", "hlrm"):
        assert names(layout)["motor3"] == ("motor_3", 0x3F)
        assert not {"pillow", "lumbar"} & set(names(layout))
    assert names("d1rn")["motor4"] == ("motor_4", 0x41)
    # The page a version 1 receiver opens swaps 7IRM's pads.
    assert names("7irm")["pillow"][1] == 0x3F
    assert bed("7irm", app.RM_SMART_BED, V1, ALARM)._axes()[2].up.code == 0x41


# ---------------------------------------------------------------------- pages


@pytest.mark.parametrize(
    ("layout", "version", "page"),
    [
        ("uzrm", "", ""),
        # Version 1 leaves only the pages with a feedback form, version 2 has its own for three.
        ("uzrm", V1, None),
        ("2i", V1, None),
        ("2i", V2, "2i@2"),
        ("3i", V1, "3i@1"),
        ("3i", V2, "3i@2"),
        ("4i", V2, "4i@2"),
        ("4it", V1, "4it@1"),
        ("4it", V2, "4it@1"),
        ("uzrm", V2, ""),
    ],
)
def test_pages_follow_the_version_and_a_feature_answer(
    layout: str, version: str, page: str | None
) -> None:
    def keys(ctrl: RMBedController) -> str:
        return bytes(sorted({c.code for c in ctrl._controls()})).hex()

    tables = LAYOUT_KEYS["shared"] | LAYOUT_KEYS["rm_smart_bed"]
    ctrl = bed(layout, app.RM_SMART_BED, *([version] if version else []))
    # The version answer alone changes no page.
    assert keys(ctrl) == tables[layout]
    notify(ctrl, ALARM)
    assert keys(ctrl) == ("" if page is None else tables[page or layout])


def test_the_light_answer_opens_the_page_the_layout_and_version_allow() -> None:
    def timers(layout: str, *replies: str) -> set[str]:
        return {str(s.key) for s in bed(layout, app.RM_SMART_BED, *replies).controller_number_specs}

    assert timers("cfrm", LIGHT) == {"richmat_mh_light_timer"}
    assert timers("a5rn", LIGHT) == {"richmat_mh_light_timer_minutes"}
    assert timers("6brm", LIGHT) == set() == timers("cfrm")
    # Version 1 gives every layout the colour page, until another answer replaces it.
    assert timers("6brm", V1, LIGHT) == {"richmat_mh_light_timer"}
    assert timers("6brm", V1, LIGHT, ALARM) == set()


# -------------------------------------------------------------------- pressing


async def test_a_hold_repeats_every_80_ms_and_a_tap_releases_after_100() -> None:
    with virtual_clock():
        ctrl = bed("uzrm", app.RMBED)
        at: list[tuple[int, str]] = []

        async def write(_char: object, data: bytes, response: bool) -> None:
            at.append((round(asyncio.get_running_loop().time() * 1000), bytes(data).hex()))

        ctrl.client.write_gatt_char.side_effect = write
        start = round(asyncio.get_running_loop().time() * 1000)
        await ctrl.hold_control("mh_24", 240)
        assert [(t - start, f) for t, f in at] == [
            (0, KEYS[0x24]), (80, KEYS[0x24]), (160, KEYS[0x24]), (360, END)
        ]
        at.clear()
        start = round(asyncio.get_running_loop().time() * 1000)
        await ctrl.preset_zero_g()
        assert [(t - start, f) for t, f in at] == [(0, KEYS[0x45]), (100, END)]


async def test_saving_and_resetting_need_a_confirmation(sleeps) -> None:
    ctrl = bed("uzrm", app.RMBED)
    for key in ("program_memory_1", "richmat_mh_66", "richmat_mh_62"):
        button = next(b for b in ctrl.controller_button_specs if b.key == key)
        assert button.enforce_confirmation and button.hold is None
        with raises_key("button_confirmation_required"):
            await button.press_fn(ctrl)
        assert not sent(ctrl)
        assert button.confirmed_press_fn is not None
        await button.confirmed_press_fn(ctrl)
        assert len(sent(ctrl)) == 2


async def test_only_rmbed_lowers_both_massages_together() -> None:
    for build, keys in ((app.RMBED, {"34", "35"}), (app.RM_SMART_BED, {"34"})):
        shown = {b.key[-2:] for b in bed("6hrm", build).controller_button_specs}
        assert shown & {"34", "35"} == keys


@pytest.mark.parametrize(
    ("layout", "option", "mode"),
    [("6hrm", None, 0), ("6hrm", "right", 1), ("bgrn", None, 1), ("bgrn", "right", 0), ("7irm", "mode3", 2)],
)
async def test_the_chosen_side_or_mode_stays_across_connections(
    sleeps, layout: str, option: str | None, mode: int
) -> None:
    ctrl = bed(layout)
    if option:
        ctrl._select_legacy_command_mode(option)
        assert ctrl._coordinator.controller_state[LEGACY_COMMAND_MODE] == option
    client = ctrl.client
    ctrl.on_disconnect()
    ctrl._owner_client = client
    await ctrl._run_session_setup()
    sent(ctrl)
    await ctrl.move_head_up()
    written = sent(ctrl)
    assert {bytes.fromhex(f)[2] for f in written} == {mode}
    assert written[-1] == wire.stop_frame(mode).hex()
    # A paired side has no picker and keeps the mode the app opens with.
    with patch("custom_components.adjustable_bed.pairing.is_paired", return_value=True):
        assert ctrl._legacy_mode == (1 if layout == "bgrn" else 0)
    # A new controller for the same bed starts from the saved choice.
    fresh = bed(layout)
    fresh.restore_persisted_app_state(ctrl.persisted_app_state or {})
    assert fresh._legacy_mode == mode


async def test_the_mode_is_not_sent_on_a_feedback_page(sleeps) -> None:
    ctrl = bed("7irm")
    ctrl._select_legacy_command_mode("mode2")
    notify(ctrl, V1, ALARM)
    await ctrl.move_head_up()
    assert sent(ctrl)[-1] == END
    await ctrl.set_motor_mode("mode2")
    assert sent(ctrl) == ["6e8818000e"]


# -------------------------------------------------------------------- startup


@pytest.mark.parametrize(
    ("version", "answer_to", "lists"),
    [
        ("", None, (wire.INIT_VER0,)),
        (V1, "6e9a000008", (wire.INIT_VER1,)),
        (V2, "6e9a000008", (wire.INIT_VER2,)),
        # A slow answer lands among the queries of the list for no answer.
        (V1, "6e1a000088", (wire.INIT_VER0, wire.INIT_VER1)),
    ],
)
async def test_startup_sends_the_list_of_the_answered_version(
    sleeps, version: str, answer_to: str | None, lists: tuple[tuple[bytes, ...], ...]
) -> None:
    ctrl = bed("7irm")
    answered = False

    async def write(_char: object, data: bytes, response: bool) -> None:
        nonlocal answered
        if data.hex() == answer_to and not answered:
            answered = True
            notify(ctrl, version)
        elif data.hex() == "6e08010178":
            notify(ctrl, ALARM)

    ctrl.client.write_gatt_char.side_effect = write
    await ctrl._run_session_setup()
    expected = ["6e9a000008"]
    for queries in lists:
        expected += [f.hex() for f in queries]
        if queries is not wire.INIT_VER2:
            expected.append("6e15010185")
    written = sent(ctrl)
    assert written[: len(expected)] == expected
    assert set(expected) <= RM_SMART_BED
    assert ctrl.route == ("C" if version else "L")
    # A feedback alarm page is given the clock.
    assert [f[:4] for f in written[len(expected) :]] == (["6e13", "6e14"] if version else [])


@pytest.mark.parametrize(
    ("properties", "response"),
    [(["write"], True), (["write-without-response"], False), (["write", "write-without-response"], False)],
)
async def test_writes_use_androids_default_type(sleeps, properties: list[str], response: bool) -> None:
    ctrl = bed("uzrm")
    service, tx, rx = wire.GATT_MAPS[4]
    ctrl.client.services = [_service(service, _char(tx, *properties), _char(rx, "notify"))]
    await ctrl.async_discover_capabilities()
    await ctrl.stop_all()
    assert ctrl.client.write_gatt_char.call_args.kwargs["response"] is response


# --------------------------------------------------------- degrees and levels


async def test_version_1_degrees_levels_and_arrivals(sleeps) -> None:
    ctrl = bed("7irm", app.RM_SMART_BED, V1, ALARM_SLOTS)
    state = ctrl._coordinator.controller_state
    limits = {s.key: s for s in ctrl.controller_number_specs}
    assert [limits[ANGLE_KEYS[a]].native_max_value for a in ("back", "foot", "pillow")] == [70, 45, 25]
    assert limits[ANGLE_KEYS["back"]].native_unit_of_measurement == "°"
    for bits, angle, frame in ((0, 30, "6e88301e44"), (1, 45, "6e88342d57"), (3, 25, "6e883c194b")):
        await ctrl.set_angle(bits, angle)
        assert sent(ctrl) == [frame]
        assert frame in RM_SMART_BED
    with raises_key("option_unavailable"):
        await ctrl.set_angle(3, 26)
    # Positive, past the slider's end, and marked negative.
    notify(ctrl, "6e90301ebc", "6e903c7f1a", "6e90350538")
    assert [state[ANGLE_KEYS[a]] for a in ("back", "foot", "pillow")] == [30, 0, 25]
    notify(ctrl, "6e90a011b0")
    assert [state[INTENSITY_KEYS[z]] for z in ("head", "foot")] == [1, 2]
    await ctrl.write_massage_intensity("head", 7)
    await ctrl.change_intensity("foot", -1)
    assert sent(ctrl) == ["6e88a017ad", "6e88a00fa5"]
    notify(ctrl, "6e90402e6c")
    assert state[MEMORY_ARRIVAL_KEY] == "M1"


async def test_version_2_records_and_reported_limits(sleeps) -> None:
    ctrl = bed("4i", app.RM_SMART_BED, V2, ALARM)
    state = ctrl._coordinator.controller_state

    def limits() -> dict[str, float]:
        return {
            axis: s.native_max_value
            for axis in ("back", "foot")
            for s in ctrl.controller_number_specs
            if s.key == ANGLE_KEYS[axis]
        }

    assert limits() == {"back": 35, "foot": 30}
    # Two angles in one record, split over two notifications, then one more joined to the limits.
    angles = _summed("6e200d0103020100" "1202000a")
    limit = _summed("6e2011010502" "0100000028" "020000001e")
    notify(ctrl, angles[:16], angles[16:], _summed("6e200a010302010013") + limit)
    assert [state[ANGLE_KEYS[a]] for a in ("back", "foot")] == [19, 10]
    assert limits() == {"back": 40, "foot": 30}
    assert ctrl.capability_snapshot()["angle_max"] == {"1": 40, "2": 30}
    await ctrl.set_angle(1, 40)
    assert sent(ctrl) == ["6e200a010301010028c6"]
    notify(ctrl, _summed("6e200b02010201030205"))
    assert [state[INTENSITY_KEYS[z]] for z in ("head", "foot")] == [3, 5]
    await ctrl.change_intensity("head", 1)
    await ctrl.write_massage_intensity("foot", 5)
    assert sent(ctrl) == ["6e20090201010104a0", "6e20090201010205a2"]
    wide = bed("2i", app.RM_SMART_BED, V2, ALARM)
    await wide.set_angle(1, 90)
    await wide.set_angle(2, 180)
    assert sent(wide) == ["6e200a01030101005af8", "6e200a0103010200b453"]


def test_angle_reports_reach_only_the_sliders_they_number() -> None:
    # The short report counts the motors from 0, the version 2 record from 1.
    ctrl = bed("4it", app.RM_SMART_BED, V2, ALARM)
    state = ctrl._coordinator.controller_state
    notify(ctrl, "6e90300c3a", "6e90341345")
    record = _summed("6e200d0103020100" "1902000a")
    notify(ctrl, record, _summed("6e2011010502" "0100000028" "020000001e"))
    assert [state.get(ANGLE_KEYS[a]) for a in ("back", "foot", "pillow")] == [12, 19, None]
    assert [high for _, _, _, high, _ in ctrl._angles()] == [75, 30, 25]
    first = bed("4i", app.RM_SMART_BED, V1, ALARM, record)
    assert not {ANGLE_KEYS["back"], ANGLE_KEYS["foot"]} & set(first._coordinator.controller_state)
    extended = bed("4i", app.RM_SMART_BED, V2, ALARM, record)
    notify(extended, "6e90341345")
    state = extended._coordinator.controller_state
    assert [state.get(ANGLE_KEYS[a]) for a in ("back", "foot")] == [25, 10]


async def test_a_move_on_a_feedback_page_is_followed_until_the_angles_settle() -> None:
    from custom_components.adjustable_bed.beds import base

    with virtual_clock(), patch.object(base, "_FOLLOW_BOUND_SECONDS", 60):
        ctrl = bed("7irm", app.RM_SMART_BED, V1, ALARM)
        ctrl._coordinator.command_scheduler.has_pending = False
        ctrl._coordinator.is_connected = True
        travel = [10, 20]

        async def write(_char: object, data: bytes, response: bool) -> None:
            if data.hex() == "6e9a300139":
                angle = travel.pop(0) if travel else 20
                notify(ctrl, wire.finalize([0x6E, 0x90, 0x30, angle, 0]).hex())

        ctrl.client.write_gatt_char.side_effect = write
        await ctrl.set_angle(0, 20)
        written = sent(ctrl)
        assert written[0] == "6e8830143a"
        # Asked again after each answer that moved, then until two agree.
        assert written.count("6e9a300139") == 4
        assert ctrl._coordinator.controller_state[ANGLE_KEYS["back"]] == 20
        # Without feedback there is nothing to follow.
        legacy = bed("7irm")
        await legacy.preset_flat()
        assert sent(legacy) == [KEYS[0x31], END]


# --------------------------------------------------------------------- alarms


async def test_one_shot_alarm_frames_and_choices(sleeps, now) -> None:
    ctrl = bed("uzrm", app.RMBED)
    assert ctrl.alarm_capability is None
    notify(ctrl, ALARM)
    await ctrl.configure_alarm(replace(_ALARM, hour=5, minute=5))
    assert sent(ctrl) == ["6e05e00053", "6e060145ba"]
    await ctrl.configure_alarm(replace(_ALARM, enabled=False, wake_action="none"))
    assert sent(ctrl) == ["6e05000073", "6e06000074"]
    assert bed("uzrm", app.RM_SMART_BED, ALARM).alarm_capability is None


async def test_every_layouts_alarm_list_reaches_the_bed(sleeps, now) -> None:
    combined = 0
    for build in app.BUILDS:
        for key, model in catalog(build).items():
            if not model.features.alarm:
                continue
            ctrl = bed(key, build, ALARM)
            capability = ctrl.alarm_capability
            assert capability is not None
            weekly = key.removesuffix("_plain") in app.WEEKLY
            assert bool(capability.live_slots) == weekly
            codes = set()
            for action in capability.wake_actions:
                if action == "none":
                    continue
                await ctrl.configure_alarm(
                    replace(_ALARM, wake_action=action, confirm_slot_overwrite=weekly)
                )
                ctrl._reserved.clear()
                written = sent(ctrl)
                codes.add(bytes.fromhex(written[0])[10] if weekly else bytes.fromhex(written[1])[3])
                combined += 1
            assert codes == set(model.features.alarm), key
    assert combined > 500


@pytest.mark.parametrize(
    ("layout", "zone", "frame"),
    [("otrm", "head", "6e06007cf0"), ("hsrm", None, "6e06009d11"), ("yirm", 1, "6e0600b024"), ("yirm", 2, "6e0600b125")],
)
async def test_alarm_only_actions(sleeps, now, layout: str, zone: str | int | None, frame: str) -> None:
    ctrl = bed(layout, app.RM_SMART_BED, ALARM)
    alarm = replace(_ALARM, hour=22, minute=35)
    if isinstance(zone, str):
        alarm = replace(alarm, massage=True, massage_zone=zone)
    else:
        alarm = replace(alarm, wake_action=f"wake_mode_{zone}" if zone else "heat")
    await ctrl.configure_alarm(alarm)
    assert sent(ctrl) == ["6e055a00cd", frame]


async def test_weekly_alarms_and_their_clock(sleeps) -> None:
    ctrl = bed("n2rm", app.RM_SMART_BED, ALARM)
    alarm = replace(
        _ALARM, weekdays=(0, 1, 2, 3, 4), slot_provided=True, confirm_slot_overwrite=True
    )
    for action, frame in (
        ("zero_g", "6e200d0501010100071e45f906"),
        ("light", "6e200d0501010100071ebff980"),
        ("massage", "6e200d0501010100071e5df91e"),
    ):
        await ctrl.configure_alarm(replace(alarm, wake_action=action))
        assert sent(ctrl) == [frame, "6e2008050100009c"]
        assert frame in RM_SMART_BED
        notify(ctrl, "6e200d050102" + frame[12:24] + "00")  # A row whose sum is wrong is ignored.
        assert not ctrl._calendar_alarms
        row = bytes.fromhex("6e200d050102" + frame[12:24])
        notify(ctrl, (row + bytes([sum(row) & 255])).hex())
        assert ctrl._calendar_alarms[1]["mode"] == bytes.fromhex(frame)[10]
        alarm = replace(alarm, confirm_slot_overwrite=False)
    await ctrl.delete_alarm(1)
    assert sent(ctrl)[0] == "6e2008050201019f"
    for offset, frame in ((1, "6e200c0802016949a1b001a9"), (-5, "6e200c0802016949a1b0fba3")):
        when = datetime.fromtimestamp(0x6949A1B0, timezone(timedelta(hours=offset)))
        with patch("homeassistant.util.dt.now", return_value=when):
            await ctrl.sync_clock()
        assert sent(ctrl)[0] == frame


async def test_alarm_slots_on_a_version_1_page(sleeps, now) -> None:
    ctrl = bed("7irm", app.RM_SMART_BED, V1, ALARM_SLOTS)
    await ctrl.configure_alarm(
        replace(_ALARM, hour=22, minute=35, slot=2, slot_provided=True, wake_action="none")
    )
    assert sent(ctrl) == ["6e055a02cf", "6e06002fa3"]
    await ctrl.sync_clock()
    assert sent(ctrl) == ["6e1315059b", "6e1409ff8a"]


# ------------------------------------------------------------------ mattresses

def _summed(body: str) -> str:
    raw = bytes.fromhex(body)
    return (raw + bytes([sum(raw) & 255])).hex()


_AIR = "5e1a" "0001" "0102" "0203" "0300" "0400" "0500" "0600" "0700" "0801" "0900" "0b0202071e"


async def test_air_mattress_is_rmbeds_default_layout_on_an_unversioned_bed(sleeps, now) -> None:
    ctrl = bed("uzrm", app.RMBED, _summed(_AIR))
    state = ctrl._coordinator.controller_state
    assert state["ruf_richmat_mattress_left_pressure"] == "medium"
    assert state["ruf_richmat_mattress_left_alarm"] == "07:30"
    for side, setting, option, frame in (
        ("left", "pressure", "medium", "5e01010262"),
        ("right", "heat_level", "high", "5e02020365"),
        ("left", "mode", "decompress", "5e01050367"),
        ("right", "heat_area", "both", "5e02040367"),
        ("right", "sleep_duration", "20_minutes", "5e0209026b"),
    ):
        await ctrl.normal_setting(side, setting, option)
        assert sent(ctrl) == [frame]
        assert frame in RMBED
    await ctrl.normal_setting("left", "mode", "lumbar")
    assert sent(ctrl) == ["5e01050569"]
    await ctrl.normal_pillow("left", 1)
    assert sent(ctrl) == ["5e01060166", "5e01060065"]
    reset = next(b for b in ctrl.controller_button_specs if b.key == "rmbed_reset_right_pillow")
    await reset.press_fn(ctrl)
    assert sent(ctrl) == ["5e02060268"]
    alarm = replace(_ALARM, wake_action="none", massage_intensity=2)
    await ctrl.configure_alarm(replace(alarm, mattress_side="left", weekdays=tuple(range(7))))
    await ctrl.configure_alarm(replace(alarm, mattress_side="right", enabled=False))
    assert sent(ctrl) == ["5e010b0202071e1505ad", "5e020b107b"]
    notify(ctrl, "5e010103" + "63")
    assert state["ruf_richmat_mattress_left_pressure"] == "high"


async def test_air_mattress_is_checked_offline_but_written_only_after_a_fresh_reply(sleeps) -> None:
    ctrl = bed("uzrm", app.RMBED, _summed(_AIR))
    alarm = replace(_ALARM, wake_action="none", mattress_side="left")
    client = ctrl.client
    ctrl.on_disconnect()
    keys = {s.key for s in ctrl.controller_select_specs}
    assert "ruf_richmat_mattress_left_pressure" in keys
    ctrl.validate_alarm(alarm)
    # The next link hears no powered mattress.
    ctrl._owner_client = client
    await ctrl._run_session_setup()
    sent(ctrl)
    with pytest.raises(ValueError):
        await ctrl.normal_setting("left", "pressure", "low")
    assert not sent(ctrl)


async def test_a_late_version_answer_closes_the_air_mattress(sleeps) -> None:
    ctrl = bed("uzrm", app.RMBED)

    async def write(_char: object, data: bytes, response: bool) -> None:
        if data.hex() == "5e1a000179":
            notify(ctrl, _summed(_AIR))
            assert ctrl._normal_ready == (ctrl._pending.version == "0000")
        elif data.hex() == "5e1b00017a":
            notify(ctrl, V1)

    ctrl.client.write_gatt_char.side_effect = write
    await ctrl._run_session_setup()
    assert not ctrl._normal_ready
    assert ctrl.capability_snapshot()["normal_ready"] is False
    # An answer after startup also closes the saved page.
    opened = bed("uzrm", app.RMBED, _summed(_AIR))
    assert opened._stored_snapshot["normal_ready"] is True
    notify(opened, V1)
    assert not opened._normal_ready and opened._stored_snapshot["normal_ready"] is False


@pytest.mark.parametrize(
    ("layout", "build", "replies"),
    [
        ("6hrm", app.RMBED, ()),
        ("uzrm", app.RM_SMART_BED, ()),
        ("uzrm", app.RMBED, (V1, ALARM)),
    ],
)
async def test_no_air_mattress_elsewhere(layout: str, build: str, replies: tuple[str, ...]) -> None:
    ctrl = bed(layout, build, *replies, _summed(_AIR))
    assert not ctrl._normal_ready
    with pytest.raises(ValueError):
        await ctrl.normal_setting("left", "pressure", "low")
    with raises_key("option_unavailable"):
        await ctrl.reset_mattress_pillow(1)
    assert not sent(ctrl)


async def test_waist_mattress_opens_on_any_layout(sleeps, now) -> None:
    status = "5e1b" "0001" "0109" "0201" "0300" "0400" "0502" "0600" "0700" "0802" "0900" "0a00"
    ctrl = bed("6brm", app.RMBED, _summed(status + "0b020103071e"))
    state = ctrl._coordinator.controller_state
    assert state[WAIST_MODE_KEY] == "both_decompress"
    assert state["richmat_mh_waist_left_heat"] == "2_hours"
    for option, frame in (("off", "5e03010062"), ("left_relax", "5e03010163"), ("both_decompress", "5e0301096b")):
        await ctrl.set_waist_mode(option)
        assert sent(ctrl) == [frame]
    # The page has relax and wake for one side and only decompression for both.
    modes = next(s for s in ctrl.controller_select_specs if s.key == WAIST_MODE_KEY).options
    assert modes == ("off", "left_relax", "left_wake", "right_relax", "right_wake", "both_decompress")
    await ctrl.set_waist_setting("right", "pressure", "level_3")
    await ctrl.set_waist_setting("both", "duration", "20_minutes")
    assert sent(ctrl) == ["5e0306036a", "5e030a026d"]
    alarm = replace(_ALARM, wake_action="none", mattress_side="both", massage_intensity=1)
    await ctrl.configure_alarm(alarm)
    assert sent(ctrl) == ["5e030b010301071e1505b0"]
    notify(ctrl, _summed("5e1b" + "00" * 28))
    with raises_key("option_unavailable"):
        ctrl.validate_alarm(alarm)


# -------------------------------------------------------------- other features


async def test_snore_answers_light_aroma_and_locks(sleeps) -> None:
    def snore(layout: str, *replies: str) -> tuple[str, ...]:
        return bed(layout, app.RM_SMART_BED, *replies)._snore_options()

    assert snore("a5rn") == ("off", "anti_snore") == snore("garm") == snore("afrn")
    assert snore("a5rn_plain") == () == snore("cfrm") == snore("virm", "6e21000190")
    assert snore("cfrm", "6e21000190") == ("off", "anti_snore", "zero_g")
    ctrl = bed("cfrm", app.RM_SMART_BED, "6e21000190", LIGHT)
    await ctrl.set_snore("anti_snore")
    await ctrl.set_snore("zero_g")
    await ctrl.set_snore("off")
    assert sent(ctrl) == ["6e130046c7", "6e130045c6", "6e13000081"]
    await ctrl.set_light_color((0xFF, 0x80, 0))
    await ctrl.write_light_timer(60, 60)
    await ctrl.write_light_timer(0, 0)
    assert sent(ctrl) == ["6e0cffff786e0d8000fb", "6e0b003cb5", "6e0bffff77"]
    # The set lock is a toggle without a release. The light lock only reports.
    await ctrl.toggle_smart_set_lock()
    assert sent(ctrl) == [KEYS[0x84]]
    with raises_key("feature_not_supported"):
        await ctrl.toggle_smart_light_lock()
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, "6e23008415", "6e23010a9c")
    state = ctrl._coordinator.controller_state
    assert state["richmat_mh_smart_set_lock"] is True
    assert state["richmat_mh_smart_light_lock"] is False
    assert not bed("cfrm_plain")._smart_set_lock()
    aroma = bed("uyrm", app.RM_SMART_BED, "6e1a000189")
    await aroma.richmat_mh_aroma(30, 10, 2)
    assert sent(aroma) == ["6e1b1e00a7", "6e1c0a0094", "6e1d02008d"]


async def test_usb_music_switch_beside_the_weekly_alarms(sleeps) -> None:
    ctrl = bed("e2rn", app.RM_SMART_BED, "6e90b000ae", "6e200d0501020100071e45818f")
    switches = {s.key: s for s in ctrl.controller_switch_specs}
    assert set(switches) == {"bedtech_usb_music", "doctor_sleep_alarm_1"}
    await switches["bedtech_usb_music"].set_fn(ctrl, True)
    assert sent(ctrl) == [KEYS[0xC4], END]


async def test_voice_phrases_reach_the_part_they_name(sleeps) -> None:
    ctrl = bed("7i")
    # Phrases also cover the two memories this page has no buttons for.
    assert not {0xB2, 0xF4} & {c.code for c in ctrl._controls()}
    for source, code in ((0x3F, 0x41), (0x41, 0x3F), (0xB2, 0xB2), (0xF4, 0xF4)):
        await ctrl.voice_queue(source)
        written = sent(ctrl)
        assert written[0] == KEYS[code]
        assert written[-1] == END
    # Version 1 leaves AFRN nothing but its voice page.
    voice = bed("afrn", app.RM_SMART_BED, V1, ALARM)
    assert not voice._controls()
    assert any(b.key == "doctor_sleep_shortcut_24" for b in voice.controller_button_specs)
    extended = bed("4i", app.RM_SMART_BED, V2, ALARM)
    assert 0x29 in extended._speech and 0x31 not in extended._speech


async def test_self_test_results(sleeps) -> None:
    ctrl = bed("6brm", app.RMBED, "6e90c101c0")
    await ctrl.start_detection()
    await ctrl.stop_detection()
    assert sent(ctrl) == ["6e88c210c8", "6e88c220d8"]
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, _summed("6e90c210"), _summed("6e90c311"), _summed("6e90c323"))
    rows = ctrl._coordinator.controller_state["richmat_mh_diagnostic_rows"]
    assert isinstance(rows, list)
    assert [(r["component"], r["result"]) for r in rows] == [("motor1", "pass"), ("motor2", "unplugged")]


