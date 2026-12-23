"""花花卡莎: layouts, names, timing, alarms and the air mattress against its report."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog
from custom_components.adjustable_bed.beds.richmat_mh.controller import resolve_model
from custom_components.adjustable_bed.beds.richmat_mh.fafacasa import FafacasaController
from custom_components.adjustable_bed.discovery_hints import first_pass
from custom_components.adjustable_bed.profiles import fafacasa as app
from custom_components.adjustable_bed.profiles.richmat_mh_apps import variants
from tests.error_helpers import raises_key
from tests.fafacasa_vectors import FROZEN_FRAMES, LAYOUTS, QUERIES
from tests.hold_lease_wire import virtual_clock
from tests.test_bedtech_classic import frames, make
from tests.test_bluetooth_matchers import _info
from tests.test_richmat_mh import sleeps as sleeps

END = "6e01006edd"
ALARM, LIGHT, AROMA = "6e09010078", "6e0e00037f", "6e1a000189"
# The report's full state: warmth 4 hours, leg pillow 20 minutes, wake-up 07:30 or not set.
AWAKE = "5e1a00010102020103020403050006000701080109020b0203071ee7"
NOT_SET = "5e1a00010102020103020403050006000701080109020b01010000bf"
LEFT_ALARM = "ruf_richmat_mattress_left_alarm"
_NOW = datetime(2026, 12, 23, 22, 5, tzinfo=timezone(timedelta(hours=1)))
_ALARM = AlarmRequest(
    enabled=True, hour=7, minute=30, wake_action="zero_g", slot_provided=False, reference_time=_NOW
)


def bed(layout: str, *replies: str, name: str | None = None) -> FafacasaController:
    ctrl = make(layout, receiver=lambda c, variant: FafacasaController(c, variant=variant, name=name))
    ctrl.restore_persisted_app_state({})
    ctrl._classifier.rx_type = "INIT"
    notify(ctrl, *replies)
    return ctrl


def notify(ctrl: FafacasaController, *replies: str) -> None:
    for reply in replies:
        ctrl._handle_notification(None, bytearray.fromhex(reply))


def sent(ctrl: FafacasaController) -> list[str]:
    """The frames written since the last call."""
    written = frames(ctrl)
    ctrl.client.write_gatt_char.reset_mock()
    return written


@pytest.fixture
def now() -> Iterator[None]:
    with patch("homeassistant.util.dt.now", return_value=_NOW):
        yield


def test_every_layout_has_the_reports_keys_and_alarms() -> None:
    table = catalog(app.APP)
    assert set(table) == set(LAYOUTS) and len(table) == 304
    for layout, (keys, alarms) in LAYOUTS.items():
        ours = {f"{c.code:02X}" + "*" * bool(c.keep_ms) for c in table[layout].controls}
        assert ours == set(keys.split()), layout
        assert {f"{code:02X}" for code in table[layout].features.alarm} == set(alarms.split()), layout


def test_the_name_picks_the_layout_and_qrrm_opens_uzrm() -> None:
    assert set(variants(app.APP)) == {"auto", *(f"model_{layout}" for layout in LAYOUTS)}
    for layout in LAYOUTS:
        name = f"{layout.upper()}0001"
        assert first_pass(_info(name=name)).name(app.APP)
        assert resolve_model(app.APP, "auto", name) == (layout, None)
    assert first_pass(_info(name="QRRM0001")).name(app.APP)
    assert resolve_model(app.APP, "auto", "QRRM0001") == ("uzrm", None)
    # Pages of other builds, and the separate pillow.
    for name in ("CFRM0001", "6HRM0001", "HJ_Bed01"):
        assert resolve_model(app.APP, "auto", name) == (None, "unknown_model")
    assert resolve_model(app.APP, "sleep", None)[0] is None


async def test_the_bed_is_asked_what_it_has_but_not_its_version() -> None:
    with virtual_clock():
        ctrl = bed("uzrm")
        at: list[tuple[int, str]] = []
        start = asyncio.get_running_loop().time()

        async def write(_char: object, data: bytes, response: bool) -> None:
            at.append((round((asyncio.get_running_loop().time() - start) * 1000), bytes(data).hex()))

        ctrl.client.write_gatt_char.side_effect = write
        await ctrl._run_session_setup()
        assert at == [(300 * i, query) for i, query in enumerate(QUERIES)]


async def test_a_hold_repeats_every_120_ms_and_ends_at_once() -> None:
    with virtual_clock():
        ctrl = bed("uzrm")
        at: list[tuple[int, str]] = []
        start = asyncio.get_running_loop().time()

        async def write(_char: object, data: bytes, response: bool) -> None:
            at.append((round((asyncio.get_running_loop().time() - start) * 1000), bytes(data).hex()))

        ctrl.client.write_gatt_char.side_effect = write
        await ctrl.hold_control("mh_24", 360)
        assert at == [*((t, "6e01002493") for t in (0, 120, 240)), (360, END)]


async def test_saving_and_resetting_need_a_confirmation(sleeps) -> None:
    ctrl = bed("v1rm")
    keys = {b.key: b for b in ctrl.controller_button_specs}
    guarded = [b for b in keys.values() if b.name.startswith("Save ") or b.key.endswith("_62")]
    assert len(guarded) > 1
    for button in guarded:
        assert button.enforce_confirmation and button.hold is None, button.name
        assert button.entity_registry_enabled_default == (button.name != "Factory reset")
        with raises_key("button_confirmation_required"):
            await button.press_fn(ctrl)
        assert not sent(ctrl)
        assert button.confirmed_press_fn is not None
        await button.confirmed_press_fn(ctrl)
        assert len(sent(ctrl)) == 2
    assert ctrl.memory_programming_requires_confirmation


async def test_uzrm_names_its_keys_after_what_they_show(sleeps) -> None:
    ctrl = bed("uzrm")
    names = {b.name: b for b in ctrl.controller_button_specs}
    assert ctrl.memory_slot_names == ("Movie", "Nursing", "Anti-snore")
    for slot, code in ((1, "2e"), (2, "2f"), (3, "30")):
        await ctrl.preset_memory(slot)
        assert sent(ctrl)[0][6:8] == code
    for name, code in (
        ("Reading", 0x58), ("Yoga", 0x59), ("Save reading", 0x64), ("Save yoga", 0x65),
        ("Save movie", 0x2B), ("Save nursing", 0x2C), ("Save anti-snore", 0x2D),
    ):
        await (names[name].confirmed_press_fn or names[name].press_fn)(ctrl)
        assert sent(ctrl)[0][6:8] == f"{code:02x}", name
    # Both of these start and stop the massage.
    for code in ("5E", "47"):
        layout = next(k for k, (keys, _) in LAYOUTS.items() if code in keys.split())
        buttons = {b.key: b.name for b in bed(layout).controller_button_specs}
        assert buttons[f"richmat_mh_{code.lower()}"] == "Massage on/off"


async def test_every_alarm_of_every_layout_reaches_the_bed(sleeps, now) -> None:
    for layout, (_keys, alarms) in LAYOUTS.items():
        ctrl = bed(layout, ALARM)
        capability = ctrl.alarm_capability
        if not alarms:
            assert capability is None, layout
            continue
        assert capability is not None
        assert "both" not in capability.massage_zones
        codes = set()
        for action in capability.wake_actions:
            if action == "none":
                continue
            await ctrl.configure_alarm(replace(_ALARM, wake_action=action))
            low, high = sent(ctrl)
            assert low.startswith("6e05")
            codes.add(high[6:8].upper())
        assert codes == set(alarms.split()), layout


async def test_an_alarm_takes_one_massage_zone(sleeps, now) -> None:
    ctrl = bed("uzrm", ALARM)
    capability = ctrl.alarm_capability
    assert capability is not None
    assert {"reading", "yoga"} <= set(capability.wake_actions)
    assert not {"tv", "lounge"} & set(capability.wake_actions)
    alarm = replace(_ALARM, hour=23, minute=35, massage=True)
    for wake, zone, frame in (
        ("reading", "head", "6e06007aee"),
        ("yoga", "feet", "6e0600ae22"),
        ("memory_3", "head", "6e0600aa1e"),
        ("none", "feet", "6e06004ec2"),
    ):
        await ctrl.configure_alarm(replace(alarm, wake_action=wake, massage_zone=zone))
        assert sent(ctrl) == ["6e055a00cd", frame]
        assert frame in FROZEN_FRAMES
    await ctrl.configure_alarm(replace(alarm, enabled=False, massage=False, wake_action="none"))
    assert sent(ctrl) == ["6e05000073", "6e06000074"]


async def test_colour_and_aroma_only_on_their_layouts(sleeps) -> None:
    ctrl = bed("virm", LIGHT)
    assert ctrl.supports_light_color_control
    await ctrl.set_light_color((255, 255, 255))
    assert sent(ctrl) == ["6e0cffff786e0dffff79"]
    # The app never sends its light timer.
    assert not [s for s in ctrl.controller_number_specs if "timer" in s.key]
    assert not bed("uzrm", LIGHT).supports_light_color_control
    ctrl = bed("uyrm", AROMA)
    await ctrl.richmat_mh_aroma(10, 5, 2)
    assert sent(ctrl) == ["6e1b0a0093", "6e1c05008f", "6e1d02008d"]


async def test_the_air_mattress_opens_on_its_own_report(sleeps, now) -> None:
    assert not bed("a8rm", AWAKE)._normal_ready
    ctrl = bed("uzrm", AWAKE)
    state = ctrl._coordinator.controller_state
    assert state["ruf_richmat_mattress_left_heat_duration"] == "4_hours"
    assert state[LEFT_ALARM] == "07:30"
    for side_no, side in ((1, "left"), (2, "right")):
        for setting, (field, options) in ctrl.normal_settings.items():
            for option, value in options.items():
                await ctrl.normal_setting(side, setting, option)
                (frame,) = sent(ctrl)
                assert frame.startswith(f"5e{side_no:02x}{field:02x}{value:02x}")
                assert frame in FROZEN_FRAMES
    assert "lumbar" not in ctrl.normal_settings["mode"][1]
    await ctrl.normal_pillow("left", 1)
    assert sent(ctrl) == ["5e01060166", "5e01060065"]
    reset = next(b for b in ctrl.controller_button_specs if b.key == "fafacasa_reset_right_pillow")
    await reset.press_fn(ctrl)
    assert sent(ctrl) == ["5e02060268"]
    alarm = replace(_ALARM, wake_action="none", massage_intensity=3)
    await ctrl.configure_alarm(replace(alarm, mattress_side="left", weekdays=tuple(range(7))))
    await ctrl.configure_alarm(replace(alarm, mattress_side="right", enabled=False))
    assert sent(ctrl) == ["5e010b0203071e1605af", "5e020b107b"]


async def test_midnight_and_no_wake_up_look_the_same(sleeps) -> None:
    ctrl = bed("uzrm", AWAKE)
    state = ctrl._coordinator.controller_state
    for report, shown in (
        ("5e010b010100006c", None),
        ("5e010b0102071e92", "07:30"),
        ("5e010b107a", "off"),
        ("5e010b0102071e92", "07:30"),
        (NOT_SET, None),
    ):
        notify(ctrl, report)
        assert state[LEFT_ALARM] == shown, report
