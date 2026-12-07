"""The music page's sound mixer on Bedgear, VivaSleep and MoodBase, through HA entities."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
from tests import test_bedgear as bedgear
from tests import test_moodbase as moodbase
from tests import test_vivasleep as vivasleep
from tests.test_bedgear import name, writes

runtime = bedgear.runtime
clock = bedgear.clock

INSTALL = {"bedgear": bedgear.install, "vivasleep": vivasleep.install, "moodbase": moodbase.install}
MIXER = ("volume", "treble", "bass", "sound_mode")


def entity(co, cls, spec):
    result = cls(co, spec)
    result.hass = co.hass
    result.async_write_ha_state = MagicMock()
    return result


@pytest.mark.parametrize("app", INSTALL)
async def test_sliders_and_modes_send_the_app_frames(runtime, clock, app):
    _hass, co = runtime
    bed = await INSTALL[app](co, name("15", mode="M"))
    numbers = {
        spec.key.removeprefix(f"{app}_"): entity(co, AdjustableBedControllerNumber, spec)
        for spec in bed.controller_number_specs
    }
    (mode,) = (
        entity(co, AdjustableBedControllerSelect, spec)
        for spec in bed.controller_select_specs
        if spec.key == f"{app}_sound_mode"
    )

    await numbers["volume"].async_set_native_value(7)
    await numbers["treble"].async_set_native_value(20)
    await numbers["bass"].async_set_native_value(0)
    await numbers["vibration"].async_set_native_value(22)
    await mode.async_select_option("cinema")
    assert writes(co) == [
        b"$#M07\rR\r",
        b"$#T20\rR\r",
        b"$#B00\rR\r",
        b"$#V22\rR\r",
        b"$#M07\r$#T18\r$#B16\r$#V15\rR\r",
    ]
    assert numbers["vibration"].native_value == 15
    assert mode.current_option == "cinema"

    # Outside Custom only volume and vibration move; vibration stays with its mode.
    assert not numbers["treble"].available and not numbers["bass"].available
    assert numbers["volume"].available and numbers["vibration"].available
    with pytest.raises(ServiceValidationError):
        await numbers["treble"].async_set_native_value(3)
    await numbers["vibration"].async_set_native_value(4)
    await mode.async_select_option("custom")
    assert numbers["treble"].available and numbers["bass"].available
    await mode.async_select_option("cinema")
    assert writes(co)[5:] == [
        b"$#V04\rR\r",
        b"$#M07\r$#T20\r$#B00\r$#V22\rR\r",
        b"$#M07\r$#T18\r$#B16\r$#V04\rR\r",
    ]

    # A drop ends the session; the next one starts from the app's defaults.
    co._on_disconnect(co.client)
    assert numbers["volume"].native_value is None and mode.current_option is None


@pytest.mark.parametrize("app", INSTALL)
async def test_mixer_needs_the_music_page_name(runtime, clock, app):
    _hass, co = runtime
    bed = await INSTALL[app](co, name("15", light="B", mode="E"))
    keys = {spec.key for spec in (*bed.controller_number_specs, *bed.controller_select_specs)}
    assert not keys & {f"{app}_{control}" for control in MIXER}
    # MoodBase's earlier vibration slider stays on name[10] = B, sent without the M envelope.
    assert (f"{app}_vibration" in keys) is (app == "moodbase")
    if app == "moodbase":
        await co.async_execute_controller_command(lambda ctrl: bed.set_vibration(9))
        assert writes(co) == [b"$#V09\r"]


@pytest.mark.parametrize("app", INSTALL)
async def test_a_first_sound_mode_sends_the_page_start_volume(runtime, clock, app):
    """These pages start their volume at 0; a mode chosen first sends that, not 11."""
    _hass, co = runtime
    bed = await INSTALL[app](co, name("15", mode="M"))
    assert bed.unavailable_controller_entity_keys == ()
    await co.async_execute_controller_command(lambda ctrl: bed.set_music_mode("vocal"))
    assert writes(co) == [b"$#M00\r$#T10\r$#B05\r$#V05\rR\r"]
