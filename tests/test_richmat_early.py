"""The five early Richmat remote apps: keys, connection, timing, setup and alarm.

``fixtures/richmat_early/keys.json.gz`` holds every key's bare byte and framed
command per app and layout, read from the accepted reports without any naming.
"""

import asyncio
import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_classic.discovery import matching_apps
from custom_components.adjustable_bed.beds.richmat_early.controller import (
    EarlyRemoteController,
    build_controller,
    select_link,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    CONF_BED_TYPE,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_state import ControllerState, StateUpdate
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import richmat_early as early
from tests.hold_lease_wire import virtual_clock
from tests.test_richmat_family_flow import answer, setup_flow

FROZEN = json.loads(
    gzip.decompress((Path(__file__).parent / "fixtures/richmat_early/keys.json.gz").read_bytes())
)
GAP, GATT = "00001800-0000-1000-8000-00805f9b34fb", "00001801-0000-1000-8000-00805f9b34fb"
OLD_APPS, FRAMED_APPS = ("appinnova", "lp"), ("apprmcontrol", "baileys", "w_silver")

# Keys the reports list that no entity sends, by app, layout and connection.
# The Massage heading of BERM sends the factory reset byte.
UNSENT = {
    **{(app, "BERM", True): {0x62} for app in early.APPS},
    # A hidden key: only the alarm uses its code.
    **{(app, "V4RM", nordic): {0x5D} for app in FRAMED_APPS for nordic in (True, False)},
    # The first apps drew these with another remote's codes: 31 is Flat here.
    **{(app, "TLRM", True): {0x31, 0x38, 0x39} for app in OLD_APPS},
    # Zero gravity's save sends the code that saves memory 3 everywhere else.
    **{(app, "U1RM", True): {0x2D} for app in OLD_APPS},
    # The 30 minute timer sends the factory reset, and TV an unknown code.
    **{(app, "V8RM", False): {0x53, 0x62} for app in ("apprmcontrol", "baileys")},
    ("apprmcontrol", "ZR50", False): {0x62},
    # Flat sends another remote's code; the other four apps send 31.
    ("w_silver", "Y2RM", True): {0x38},
}

# The apps store Y2RM's zero gravity in memory 3's place; it has its own save here.
CORRECTED = {"Y2RM": {0x2D: 0x66}}


def key_frame(code, nordic):
    return f"{code:02x}" if nordic else bytes((0x6E, 1, 0, code, 0x6F + code & 0xFF)).hex()



def characteristic(uuid, handle, *properties):
    return SimpleNamespace(uuid=uuid, handle=handle, properties=properties, descriptors=[])


def client_for(*, nordic, generic=(GAP, GATT), notify=True, first=None, second=None):
    """The command service behind the generic ones, with the roles the app reads by position."""
    reply = ("notify",) if notify else ("read",)
    chars = [
        characteristic("first", 31, *(first or (reply if nordic else ("write",)))),
        characteristic("second", 33, *(second or (("write",) if nordic else reply))),
    ]
    services = [
        SimpleNamespace(uuid=uuid, handle=index + 1, characteristics=[])
        for index, uuid in enumerate(generic)
    ]
    services.append(SimpleNamespace(uuid="command", handle=30, characteristics=chars))
    return SimpleNamespace(
        is_connected=True,
        # Discovery order is not the handle order the app sees.
        services=services[::-1],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )


def coordinator_for(client, app, layout, *, pulses=2, capabilities=None):
    state = ControllerState()

    def receive(*updates: StateUpdate) -> None:
        state.update((update.key, update.value) for update in updates)

    return SimpleNamespace(
        entry=SimpleNamespace(
            data={
                "protocol_variant": app,
                "product_type": layout,
                "capabilities": capabilities or {},
            }
        ),
        client=client,
        cancel_command=asyncio.Event(),
        position_started_at=None,
        position_side=None,
        motor_pulse_count=pulses,
        motor_count=2,
        name="Bed",
        address="11:22:33:44:55:66",
        record_command_trace=Mock(),
        mark_position_estimate_untrusted=Mock(),
        handle_controller_state_update=lambda key, value: receive(key(value)),
        handle_controller_state_updates=receive,
        controller_state=state,
    )


async def connected(app, layout, *, nordic=True, pulses=2, **client):
    device = client_for(nordic=nordic, **client)
    coordinator = coordinator_for(device, app, layout, pulses=pulses)
    controller = EarlyRemoteController(coordinator, app=app, layout=layout, nordic=nordic)
    await controller.async_on_connect(
        SimpleNamespace(
            client=device,
            is_current=lambda: coordinator.client is device,
            async_start_notify=controller.start_notify,
        )
    )
    return controller, device


def sent(client):
    frames = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    client.write_gatt_char.reset_mock()
    return frames


def buttons(controller):
    return {spec.key: spec for spec in controller.controller_button_specs}


async def operate_everything(controller):
    """Every action an entity of this remote can take."""
    for motor in controller.motor_control_specs:
        await motor.open_fn(controller)
        await motor.close_fn(controller)
    for preset in early.STANDARD_PRESETS:
        if getattr(controller, f"supports_preset_{preset}"):
            await getattr(controller, f"preset_{preset}")()
    for slot in range(1, controller.memory_slot_count + 1):
        await controller.preset_memory(slot)
    for spec in controller.controller_button_specs:
        await spec.press_fn(controller)
    if controller.supports_lights:
        await controller.lights_on()
        await controller.lights_off()
    for minutes in controller.massage_timer_options:
        await controller.set_massage_timer(minutes)


@pytest.mark.parametrize(
    ("app", "nordic"),
    [(app, nordic) for app in early.APPS for nordic in (True, False) if nordic or early.APPS[app].framed],
)
async def test_every_layout_sends_exactly_the_keys_its_app_stores(app, nordic):
    assert set(FROZEN[app]) == set(early.layouts(app))
    for layout, keys in FROZEN[app].items():
        expected = {raw if nordic else framed for raw, framed in keys} - {None}
        expected -= {key_frame(code, nordic) for code in UNSENT.get((app, layout, nordic), ())}
        for stored, own in CORRECTED.get(layout, {}).items():
            if expected:
                expected.remove(key_frame(stored, nordic))
                expected.add(key_frame(own, nordic))
        if not expected:
            # The app has nothing to say to this kind of bed.
            with virtual_clock(), pytest.raises(BedNotConnectedError, match="keys do not work"):
                await connected(app, layout, nordic=nordic)
            continue
        with virtual_clock():
            controller, client = await connected(app, layout, nordic=nordic, pulses=1)
            sent(client)
            await operate_everything(controller)
        release = "6e" if nordic else "6e01006edd"
        assert set(sent(client)) - {release, "6d"} == expected, (app, layout)


@pytest.mark.parametrize(
    ("app", "nordic", "frames"),
    [
        ("appinnova", True, ["24", "24", "6e"]),
        ("w_silver", True, ["24", "24", "6e"]),
        ("w_silver", False, ["6e01002493", "6e01002493", "6e01006edd"]),
    ],
)
async def test_a_held_motor_repeats_every_100_ms_and_releases_once(app, nordic, frames):
    with virtual_clock():
        controller, client = await connected(app, "A7RM", nordic=nordic)
        sent(client)
        loop, times = asyncio.get_running_loop(), []
        client.write_gatt_char.side_effect = lambda *_args, **_kw: times.append(loop.time())
        await controller.move_back_up()
        assert sent(client) == frames
        assert [round(b - a, 3) for a, b in zip(times, times[1:], strict=False)][:1] == [0.1]


@pytest.mark.parametrize(
    ("app", "nordic", "recall", "save"),
    [
        # The first two apps write a preset three times.
        ("lp", True, ["45", "45", "45", "6e"], ["66", "66", "66", "6e"]),
        ("apprmcontrol", True, ["45", "6e"], ["66", "6e"]),
        # A framed preset ends without a release; AppRMControl repeats it instead.
        ("apprmcontrol", False, ["6e010045b4"] * 2, ["6e010066d5"]),
        ("baileys", False, ["6e010045b4"], ["6e010066d5"]),
        ("w_silver", False, ["6e010045b4"], ["6e010066d5"]),
    ],
)
async def test_presets_follow_each_apps_long_press_key(app, nordic, recall, save):
    with virtual_clock():
        controller, client = await connected(app, "S9RM", nordic=nordic)
        sent(client)
        await controller.preset_zero_g()
        assert sent(client) == recall
        spec = buttons(controller)["richmat_early_save_zero_g"]
        assert spec.requires_confirmation and spec.enforce_confirmation
        await spec.press_fn(controller)
        assert sent(client) == save


async def test_a_tap_is_released_one_pass_later_even_after_a_stop():
    with virtual_clock():
        controller, client = await connected("w_silver", "S9RM", nordic=False)
        sent(client)
        loop, times = asyncio.get_running_loop(), []
        client.write_gatt_char.side_effect = lambda *_args, **_kw: times.append(loop.time())
        await controller.preset_flat()
        assert sent(client) == ["6e010031a0", "6e01006edd"]
        assert round(times[1] - times[0], 3) == 0.1
        task = asyncio.create_task(controller.preset_flat())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert sent(client) == ["6e010031a0", "6e01006edd"]


async def test_berm_announces_each_press_and_never_offers_its_massage_heading():
    with virtual_clock():
        controller, client = await connected("lp", "BERM")
        axes = {spec.key: spec for spec in controller.motor_control_specs}
        # Head and back share one pair; the back alone has another.
        assert set(axes) == {"head_back", "back", "legs", "pillow"}
        sent(client)
        await axes["pillow"].open_fn(controller)
        assert sent(client) == ["6d", "44", "44", "6e"]
        await controller.preset_flat()
        assert sent(client) == ["6d", "31", "31", "6e"]
        await buttons(controller)["richmat_early_massage_mode"].press_fn(controller)
        assert sent(client) == ["6d", "4a", "6e"]
        assert "richmat_early_reset" not in buttons(controller)


async def test_a_press_cancelled_before_its_first_write_sends_nothing():
    with virtual_clock():
        controller, client = await connected("lp", "BERM")
        sent(client)
        task = asyncio.create_task(controller.move_legs_up())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await controller.stop_all()
        # The next frame is the plain release, without a leftover announcement.
        assert sent(client) == ["6e"]


@pytest.mark.parametrize("layout", ("MLRM", "U9RM", "UBRM"))
@pytest.mark.parametrize("app", early.APPS)
async def test_the_reset_byte_is_only_a_confirmed_reset(app, layout):
    with virtual_clock():
        controller, client = await connected(app, layout)
        sent(client)
        senders = []
        for key, spec in buttons(controller).items():
            await spec.press_fn(controller)
            if "62" in sent(client):
                senders.append((key, spec.requires_confirmation, spec.enforce_confirmation))
        assert senders == [("richmat_early_reset", True, True)]


async def test_u3rm_moves_each_motor_without_choosing_a_preset_first():
    with virtual_clock():
        controller, client = await connected("w_silver", "U3RM", nordic=False, pulses=1)
        axes = {spec.key: spec for spec in controller.motor_control_specs}
        assert set(axes) == {"back", "legs", "motor_3", "motor_4", "motor_5"}
        sent(client)
        for axis, up, down in (("motor_3", "3f", "40"), ("motor_4", "41", "42"), ("motor_5", "71", "72")):
            await axes[axis].open_fn(controller)
            await axes[axis].close_fn(controller)
            frames = sent(client)
            assert [frame[6:8] for frame in frames] == [up, "6e", down, "6e"]
        # Holding Flat for three seconds is the app's factory reset.
        assert buttons(controller)["richmat_early_reset"].requires_confirmation


async def test_gvrm_offers_its_head_and_leg_keys_side_by_side():
    with virtual_clock():
        controller, client = await connected("w_silver", "GVRM", pulses=1)
        axes = {spec.key: spec for spec in controller.motor_control_specs}
        assert set(axes) == {"head", "legs"}
        sent(client)
        await axes["head"].open_fn(controller)
        await axes["legs"].close_fn(controller)
        for key in ("head_toggle", "foot_toggle", "head_massage_up", "foot_massage_down"):
            await buttons(controller)[f"richmat_early_{key}"].press_fn(controller)
        assert sent(client) == ["31", "6e", "34", "6e", "35", "6e", "36", "6e", "37", "6e", "41", "6e"]


@pytest.mark.parametrize(
    ("layout", "axes"),
    [
        ("V9RM", {"motor_1", "legs", "motor_3"}),
        ("VMRM", {"motor_1", "legs", "motor_3"}),
        ("VNRM", {"motor_1", "legs", "motor_3"}),
        ("UNRM", {"back", "legs", "motor_3"}),
        ("T1RM", {"pillow", "back", "thighs", "lower_legs"}),
        ("I5RM", {"head_back", "back", "legs", "pillow"}),
        ("UHRM", {"back", "legs", "lumbar", "lumbar_in_out"}),
        ("UGRM", {"head_left", "head_right", "auxiliary"}),
        ("VRRM", {"back", "legs", "bed_height", "head_end_tilt", "foot_end_tilt"}),
        ("ZR70", {"back", "legs", "back_legs", "bed_height", "bed_tilt"}),
        ("V2RM", {"back", "legs", "lumbar", "pillow"}),
        ("U5RM", {"back", "legs", "lumbar", "pillow"}),
    ],
)
def test_motors_are_named_by_the_layouts_own_pictures(layout, axes):
    assert set(early.remote("w_silver", layout, nordic=True).axes) == axes


def test_the_two_bed_tilt_remotes_keep_their_opposite_keys():
    assert early.remote("w_silver", "ZR70", nordic=True).axes["bed_tilt"] == (0x5B, 0x5C)
    assert early.remote("w_silver", "ZR80", nordic=True).axes["bed_tilt"] == (0x5C, 0x5B)


async def test_a_raise_only_key_is_a_held_button():
    with virtual_clock():
        controller, client = await connected("baileys", "VARM")
        assert "back_legs" not in {spec.key for spec in controller.motor_control_specs}
        spec = buttons(controller)["richmat_early_back_legs_up"]
        assert spec.hold is not None and spec.hold.control in controller.held_control_options
        sent(client)
        await controller.hold_control("back_legs_up", 300)
        assert sent(client) == ["29", "29", "29", "6e"]
        with pytest.raises(ServiceValidationError):
            await controller.hold_control("massage", 300)


async def test_only_held_presets_can_be_held():
    with virtual_clock():
        controller, _ = await connected("w_silver", "D4RM")
        assert controller.standard_button_hold_spec("preset_flat") is None
        controller, client = await connected("lp", "D4RM")
        assert controller.standard_button_hold_spec("preset_flat").control == "flat"
        sent(client)
        await controller.hold_control("tv", 250)
        assert sent(client) == ["58", "58", "58", "6e"]


async def test_an_on_and_an_off_key_make_one_light():
    with virtual_clock():
        controller, client = await connected("apprmcontrol", "I1RM")
        assert controller.supports_discrete_light_control and controller.light_state_is_assumed
        assert not controller.supports_light_toggle_control
        sent(client)
        await controller.lights_on()
        await controller.lights_off()
        assert sent(client) == ["3c", "6e", "75", "6e"]
        # IBRM's light key only ever sends the off code.
        controller, _ = await connected("apprmcontrol", "IBRM")
        assert not controller.supports_lights
        assert "richmat_early_light_off" in buttons(controller)
        with pytest.raises(ServiceValidationError, match="does not support light"):
            await controller.lights_toggle()


async def test_programming_a_position_and_saving_a_memory_ask_first():
    with virtual_clock():
        controller, client = await connected("lp", "ONRM")
        spec = buttons(controller)["richmat_early_set"]
        assert spec.requires_confirmation and spec.enforce_confirmation
        controller, client = await connected("apprmcontrol", "A2RM")
        with pytest.raises(ServiceValidationError):
            await controller.program_memory(2)
        sent(client)
        # The older A2RM remotes swap the saves of memory 2 and 3.
        await buttons(controller)["program_memory_2"].press_fn(controller)
        await buttons(controller)["program_memory_3"].press_fn(controller)
        assert sent(client) == ["2c", "6e", "2d", "6e"]


async def test_only_a_framed_link_is_greeted_and_the_first_apps_never_listen():
    with virtual_clock():
        loop = asyncio.get_running_loop()
        started = loop.time()
        _, client = await connected("baileys", "A7RM", nordic=False)
        assert sent(client) == ["6e02010071"]
        assert loop.time() - started == pytest.approx(0.5)
        client.start_notify.assert_awaited_once()
        _, client = await connected("baileys", "A7RM")
        assert sent(client) == []
        client.start_notify.assert_awaited_once()
        _, client = await connected("baileys", "A7RM", nordic=False, notify=False)
        assert sent(client) == []
        _, client = await connected("lp", "A7RM")
        client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("generic", ((GAP, GATT), (GATT,), ()))
def test_the_link_is_the_third_service_whatever_the_adapter_lists(generic):
    app = early.APPS["w_silver"]
    link = select_link(client_for(nordic=True, generic=generic), app)
    assert (link.tx.uuid, link.notify.uuid, link.single) == ("second", "first", True)
    link = select_link(client_for(nordic=False, generic=generic), app)
    assert (link.tx.uuid, link.notify.uuid, link.single) == ("first", "second", False)


def test_only_an_acknowledged_write_selects_bare_characters():
    unacknowledged = client_for(nordic=False, second=("write-without-response", "notify"))
    link = select_link(unacknowledged, early.APPS["w_silver"])
    assert (link.tx.uuid, link.single) == ("first", False)
    # The first apps always write to the second characteristic.
    link = select_link(unacknowledged, early.APPS["lp"])
    assert (link.tx.uuid, link.notify, link.single) == ("second", None, True)


@pytest.mark.parametrize(
    "client",
    [
        client_for(nordic=False, first=("notify",)),
        SimpleNamespace(services=[SimpleNamespace(uuid=GAP, handle=1, characteristics=[])]),
        SimpleNamespace(
            services=[
                SimpleNamespace(uuid="command", handle=1, characteristics=[]),
                SimpleNamespace(uuid=GAP, handle=5, characteristics=[]),
                SimpleNamespace(uuid=GATT, handle=9, characteristics=[]),
            ]
        ),
    ],
)
def test_a_bed_without_the_apps_channel_is_refused(client):
    with pytest.raises(BedNotConnectedError, match="Bluetooth channel"):
        select_link(client, early.APPS["w_silver"])


def context(client, app="w_silver", layout="VMRM", capabilities=None):
    coordinator = coordinator_for(client, app, layout, capabilities=capabilities)
    stored = (capabilities or {}).get(BED_TYPE_RICHMAT_CLASSIC_APPS)
    return SimpleNamespace(
        coordinator=coordinator, client=client, variant=app, data=coordinator.entry.data,
        stored_capabilities=lambda _namespace: stored,
    )


async def test_the_connection_decides_which_keys_exist():
    """VMRM saves zero gravity on both kinds of bed, but only a bare one has the key."""
    bare = await build_controller(context(client_for(nordic=True)))
    framed = await build_controller(context(client_for(nordic=False)))
    assert bare.supports_preset_zero_g and not framed.supports_preset_zero_g
    # Nothing is known before the first connection, so only the common keys show.
    assert bare.capability_snapshot() is None
    unknown = await build_controller(context(None))
    assert not unknown.supports_preset_zero_g and unknown.supports_preset_flat
    # The first apps only know one kind, so there is nothing to remember.
    first = await build_controller(context(None, app="lp", layout="BERM"))
    assert first.supports_preset_flat and first.capability_snapshot_policy is None
    with pytest.raises(ServiceValidationError):
        await build_controller(context(None, layout="I0RM"))


async def test_a_connected_beds_keys_are_remembered_after_a_restart(
    hass, mock_establish_connection, mock_async_ble_device_from_address
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "11:22:33:44:55:66",
            CONF_NAME: "Bed",
            CONF_BED_TYPE: BED_TYPE_RICHMAT_CLASSIC_APPS,
            CONF_PROTOCOL_VARIANT: "w_silver",
            CONF_PRODUCT_TYPE: "VMRM",
        },
    )
    entry.add_to_hass(hass)
    mock_async_ble_device_from_address.return_value.address = entry.data[CONF_ADDRESS]
    client = client_for(nordic=True)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    mock_establish_connection.side_effect = AsyncMock(return_value=client)
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        await coordinator.async_prime_offline_controller()
        assert not coordinator.capability_controller.supports_preset_zero_g
        with virtual_clock():
            assert await coordinator.async_connect()
    finally:
        await coordinator.async_shutdown()
    restarted = AdjustableBedCoordinator(hass, entry)
    try:
        await restarted.async_prime_offline_controller()
        assert restarted.capability_controller.supports_preset_zero_g
    finally:
        await restarted.async_shutdown()


async def test_a_control_made_on_one_connection_sends_the_other_connections_code():
    """6BRM's motors have another code on each kind of bed, and entities outlive a link."""
    with virtual_clock():
        bare, _ = await connected("baileys", "6BRM")
        framed, client = await connected("baileys", "6BRM", nordic=False, pulses=1)
        sent(client)
        back = next(spec for spec in bare.motor_control_specs if spec.key == "back")
        await back.open_fn(framed)
        assert sent(client) == ["6e01002493", "6e01006edd"]
        await back.timed_move_fn(framed, False, 100)
        assert sent(client) == ["6e01002594", "6e01006edd"]
        motor_3 = next(
            spec for spec in (await connected("w_silver", "U3RM"))[0].motor_control_specs
            if spec.key == "motor_3"
        )
        with pytest.raises(ServiceValidationError):
            await motor_3.open_fn(framed)
        assert sent(client) == []


@pytest.mark.parametrize(
    ("app", "name", "layouts"),
    [
        ("w_silver", "u3rm-0042", ("U3RM",)),
        ("w_silver", "ZR12-0042", ("UMRM",)),
        ("baileys", "ZR90", ("S9RM",)),
        # An alias counts only at the start of the name, and only in two apps.
        ("baileys", "My ZR90", ()),
        ("apprmcontrol", "ZR12-0042", ()),
        ("lp", "ZR90", ()),
        ("apprmcontrol", "ZRS1", ("ZRI0", "I4RM", "I5RM")),
        ("lp", "ZRS1", ()),
        # Diagnostic and tester layouts carry no bed control.
        ("w_silver", "SMART BED 7", ()),
        ("w_silver", "I0RM", ()),
        ("baileys", "TEST", ()),
        ("w_silver", "QRRM123", ()),
        ("lp", None, ()),
    ],
)
def test_the_name_selects_a_layout_as_each_app_does(app, name, layouts):
    assert early.layouts_for_name(app, name) == layouts
    assert (app in matching_apps(name)) == bool(layouts)


@pytest.mark.parametrize(
    ("app", "name", "default", "offered"),
    [
        ("w_silver", "ZR12-01", "UMRM", 135),
        ("apprmcontrol", "ZRS0", None, {"B8TT", "B9TT"}),
        ("lp", "BZRM22", "BZRM", 61),
        ("appinnova", "QRRM", None, 49),
    ],
)
async def test_setup_suggests_the_layout_from_the_name(hass, app, name, default, offered):
    flow = setup_flow(hass, name)
    flow._discovery_info.raw = bytes((len(name) + 1, 9)) + name.encode()
    result, _finish = await answer(flow, app)
    ((marker, selector),) = result["data_schema"].schema.items()
    options = {option["value"] for option in selector.config["options"]}
    assert options == offered if isinstance(offered, set) else len(options) == offered
    layout = default or min(options)
    if default is not None:
        assert marker.default() == default
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions({"product_type": layout})
    saved = finish.call_args.args[0]
    assert (saved["bed_type"], saved["protocol_variant"], saved["product_type"]) == (
        BED_TYPE_RICHMAT_CLASSIC_APPS, app, layout,
    )


def alarm(**changes):
    return AlarmRequest(
        **{
            "enabled": True, "hour": 7, "minute": 30, "wake_action": "zero_g",
            "reference_time": datetime(2026, 12, 22, 6, 0, tzinfo=UTC), **changes,
        }
    )


@pytest.mark.parametrize("nordic", (True, False))
async def test_the_alarm_asks_the_bed_first_and_is_framed_on_both_links(nordic):
    now = datetime(2026, 12, 22, 6, 0, tzinfo=UTC)
    with (
        virtual_clock(),
        patch("custom_components.adjustable_bed.beds.richmat_early.controller.dt_util.now", return_value=now),
    ):
        controller, client = await connected("apprmcontrol", "V4RM", nordic=nordic)
        assert controller.alarm_capability.live_check
        sent(client)
        with pytest.raises(ServiceValidationError, match="did not report an alarm"):
            await controller.configure_alarm(alarm(massage=True))
        assert sent(client) == ["6e08010178"]
        receive = client.start_notify.await_args.args[1]
        receive(SimpleNamespace(uuid="reply"), bytearray.fromhex("6e09010078"))
        # The frozen vector: zero gravity with massage, 90 minutes from now.
        await controller.configure_alarm(alarm(massage=True))
        assert sent(client) == ["6e055a00cd", "6e060079ed"]
        await controller.configure_alarm(alarm(enabled=False))
        assert sent(client) == ["6e05000073", "6e06000074"]
        receive(SimpleNamespace(uuid="reply"), bytearray.fromhex("6e07010177"))
        assert controller.protocol_diagnostics["alarm_stored"] is True
        # The app never counts a full day.
        await controller.configure_alarm(alarm(hour=6, minute=0, wake_action="tv", massage=True))
        assert sent(client) == ["6e059f0012", "6e060577f0"]


def test_alarm_presets_come_from_each_apps_named_keys():
    assert early.alarm_actions("baileys", "IGRM") == {"anti_snore": 0x46, "tv": 0x58}
    assert early.alarm_actions("apprmcontrol", "M3RM") == {}
    assert early.alarm_actions("w_silver", "M3RM") == {"tv": 0x58}
    # IDRM's keys have no framed code, so its app cannot build the alarm.
    assert all(not early.alarm_actions(app, "IDRM") for app in FRAMED_APPS)
    assert not any(early.alarm_actions(app, layout) for app in OLD_APPS for layout in early.layouts(app))
