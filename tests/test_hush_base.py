"""Hush Base catalog vectors, target ownership and public surface."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.adjustable_bed.beds.casper_base.protocol import Request
from custom_components.adjustable_bed.beds.hush_base.catalog import ACTIONS, INDICES, PRODUCTS
from custom_components.adjustable_bed.beds.hush_base.controller import HushBaseController
from custom_components.adjustable_bed.beds.hush_sleep.controller import (
    HushRemoteController,
    HushSleepController,
)
from custom_components.adjustable_bed.codec.richmat import function
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profiles.hush import HUSH_BASE_VARIANTS
from custom_components.adjustable_bed.validators import get_variants_for_bed_type
from tests.hush_vectors import FROZEN_FRAMES
from tests.test_casper_base import frames, make

FIXTURE = json.loads((Path(__file__).parent / "fixtures/hush_catalog.json").read_text())


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    real = asyncio.sleep

    async def tick(_):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", tick)


def hush(model="hushl400", *, transport=1, kind=None):
    _, c = make(transport=transport, kind=kind)
    controller = HushSleepController(c, kind=kind) if kind else HushBaseController(c, product=model)
    c.controller = controller
    return controller, c


@pytest.mark.parametrize("product", FIXTURE["products"][1:], ids=lambda p: p["name"])
async def test_all_exact_ordered_memberships_and_capabilities(product):
    key = product["name"].removeprefix("product").lower()
    controller, c = hush(key)
    actual = PRODUCTS[key]
    assert INDICES[key] == product["index"]
    assert list(actual[6:]) == product["flags"]
    for group, descriptors in zip(actual[1:6], product["groups"], strict=True):
        assert [list(ACTIONS[i]) for i in group] == [FIXTURE["descriptors"][d] for d in descriptors]
    # Actions take the shared catalog shapes, not a per-bed key.
    assert not any(
        (s.translation_key or "").startswith(("hush", "casper"))
        for s in controller.controller_button_specs
    )
    assert supports_single_address_pairing("hush_base", key) == product["flags"][-1]
    assert not controller.supports_single_address_pairing
    assert all("None" not in s.key for s in controller.controller_button_specs)
    assert not frames(c)


@pytest.mark.parametrize("transport", range(6))
@pytest.mark.parametrize("side", [None, "left", "right", "both"])
async def test_transport_side_stop_and_initialization(transport, side):
    controller, c = hush("hushs575sh", transport=transport)
    await controller.start_notify()
    assert frames(c)[:4] == (
        ["00", "01", "01", "01"]
        if transport == 0
        else ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]
    )
    c.client.write_gatt_char.reset_mock()
    # command_side is bound by the coordinator's context manager in real use.
    token = controller._command_side.set(side)
    try:
        if side is not None and transport == 0:
            with pytest.raises(ValueError):
                await controller.stop_all()
            return
        c.cancel_command.set()
        await controller.move_back_up()
    finally:
        controller._command_side.reset(token)
    expected_sides = (0, 1) if side == "both" else (1,) if side == "right" else (0,)
    assert frames(c) == [function(0x6E, s, single=transport == 0).hex() for s in expected_sides]


async def test_profile_is_explicit_and_light_policy_follows_the_flags():
    assert set(get_variants_for_bed_type("hush_base")) == set(PRODUCTS)
    assert "restored" not in HUSH_BASE_VARIANTS["hushs175sh"]
    assert "restored" in HUSH_BASE_VARIANTS["casperpro"]
    with pytest.raises(ValueError):
        HushBaseController(MagicMock(), product="auto")
    # A restored product with the RGB strip flag uses the strip records only.
    rgb, c = hush("nisconup355b")
    with pytest.raises(ValueError, match="not reported its light"):
        rgb.validate_casper_base_request(Request("rgb_power"))
    rgb.events["light_available"] = {}
    await rgb.start_notify()
    c.client.write_gatt_char.reset_mock()
    await rgb.async_execute_casper_base_request(Request("rgb_power", enabled=True))
    assert frames(c) == ["6e20090404010001a1"]
    with pytest.raises(ValueError):
        rgb.validate_casper_base_request(Request("light_rgb"))


# Light and calendar frames, as the Hush Base report's vectors send them.
_ORDINARY_LIGHT = {
    Request("light_rgb", rgb=(255, 0, 0)): "6e0cffff786e0d00007b",
    Request("light_seconds", value=900): "6e0b038400",
    Request("light_off"): "6e010075e4",
}
_CALENDAR = "6e200d080301380b030c223853"  # 2026-11-03 12:34:56 local


@pytest.mark.parametrize("key", sorted(FROZEN_FRAMES))
async def test_light_and_calendar_follow_each_products_report(key):
    """The app's own products reach exactly the light and calendar frames their report sends.

    The light tab opens on the light flag and its reply; only the RGB strip flag
    turns it into the strip page. The calendar follows the alarm positions.
    """
    frozen = FROZEN_FRAMES[key]
    controller, c = hush(key)
    controller.events["light_available"] = {}
    with patch(
        "homeassistant.util.dt.now",
        return_value=datetime(2026, 11, 3, 12, 34, 56, tzinfo=ZoneInfo("Europe/Oslo")),
    ):
        await controller.start_notify()
    assert frames(c).count(_CALENDAR) == int(_CALENDAR in frozen)
    for request, frame in _ORDINARY_LIGHT.items():
        c.client.write_gatt_char.reset_mock()
        if frame in frozen:
            await controller.async_execute_casper_base_request(request)
            assert frames(c) == [frame]
        else:
            with pytest.raises(ValueError):
                controller.validate_casper_base_request(request)
    # None of the app's own products has the RGB strip page.
    with pytest.raises(ValueError):
        controller.validate_casper_base_request(Request("rgb_power"))


@pytest.mark.parametrize("model", ["hushl400", "hushl500"])
async def test_countdown_only_time_sync_requires_the_clock_reply(model):
    controller, c = hush(model)
    await controller.start_notify()
    with pytest.raises(ValueError, match="not reported its clock"):
        controller.validate_casper_base_request(Request("time_sync"))
    controller.events["clock_available"] = {}
    with pytest.raises(ValueError, match="no repeating alarm"):
        controller.validate_casper_base_request(Request("repeat_query"))
    c.client.write_gatt_char.reset_mock()
    with patch(
        "homeassistant.util.dt.now",
        return_value=datetime(2026, 11, 3, 12, 34, 56, tzinfo=ZoneInfo("Europe/Oslo")),
    ):
        await controller.async_execute_casper_base_request(Request("time_sync"))
    assert frames(c) == [_CALENDAR]


def test_clock_reply_cannot_enable_time_sync_without_an_alarm():
    no_alarm, _ = hush("hushl400sh")
    no_alarm.events["clock_available"] = {}
    with pytest.raises(ValueError):
        no_alarm.validate_casper_base_request(Request("time_sync"))


async def test_alarm_order_fan_release_and_saved_light():
    controller, c = hush()
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    controller.events["clock_available"] = {}
    await controller.async_execute_casper_base_request(Request("alarm_cancel"))
    assert frames(c) == ["6e05000073", "6e06000074"]
    fan, c = hush("niscobaseplus")
    await fan.start_notify()
    c.client.write_gatt_char.reset_mock()
    await fan.async_perform_casper_base_action("FanWaveMode")
    assert frames(c) == ["6e0100a514", "6e01006edd"]
    controller.restore_persisted_app_state({"light_seconds": 720, "light_color": [1, 2, 3]})
    assert controller.persisted_app_state == {"light_seconds": 720, "light_color": [1, 2, 3]}
    with pytest.raises(ValueError):
        controller.restore_persisted_app_state({"light_seconds": True})


async def test_disconnect_during_tick_does_not_write_new_target(monkeypatch):
    controller, c = hush()
    await controller.start_notify()
    old = c.client
    assert isinstance(controller, HushBaseController)

    async def replace(_):
        controller.on_disconnect()
        c.client = MagicMock(is_connected=True)
        c.client.write_gatt_char = AsyncMock()

    monkeypatch.setattr(asyncio, "sleep", replace)
    old.write_gatt_char.reset_mock()
    with pytest.raises(ConnectionError):
        await controller._send(b"\x24")
    old.write_gatt_char.assert_not_awaited()
    c.client.write_gatt_char.assert_not_awaited()


async def test_remote_is_connect_only():
    _, c = hush()
    remote = HushRemoteController(c)
    await remote.start_notify()
    await remote.async_execute_casper_base_request(Request("remote_find"))
    c.client.write_gatt_char.assert_not_awaited()
    assert remote.supports_hush_base_controls


async def test_dedicated_music_descriptors_and_phone_only_exclusion():
    controller, c = hush("nisconup355b")
    await controller.start_notify()
    c.client.write_gatt_char.reset_mock()
    controller.events["music_available"] = {}
    assert (
        len(
            [
                s
                for s in controller.controller_button_specs
                if s.key.startswith("casper_music_page_")
            ]
        )
        == 7
    )
    await controller.async_perform_casper_base_action("MusicSwitchSoundTrack", music_page=True)
    assert frames(c) == ["6e0100d847", "6e0100c433"]
    # The page shows Bluetooth audio on once its switch went out.
    assert controller._music_bluetooth
    for key in PRODUCTS:
        other, _ = hush(key)
        assert "PhoneLight" not in other.actions


@pytest.mark.parametrize("model", PRODUCTS)
async def test_massage_timer_actions_are_one_select(model):
    from tests.test_casper_base import assert_timer_select_sends_the_timer_actions

    await assert_timer_select_sends_the_timer_actions(lambda: hush(model))
