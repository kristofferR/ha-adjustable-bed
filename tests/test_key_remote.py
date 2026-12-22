"""iFLEX Remote and Power Bob Plus: setup, every control's frames, and their releases."""

import asyncio
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.key_remote import resolve_roles
from custom_components.adjustable_bed.button import (
    BUTTON_DESCRIPTIONS,
    AdjustableBedButton,
    ControllerActionButton,
    PairedBedCombinedMotorButton,
    PairedBedGestureReleaseButton,
    _combined_button_entities_for,
)
from custom_components.adjustable_bed.codec.lowrider import frame
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_KINGTRONIC,
    BED_TYPE_POWER_BOB_PLUS,
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_new_bed, get_bed_type_options
from custom_components.adjustable_bed.discovery_hints import first_pass
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles.kingtronic import KINGTRONIC
from custom_components.adjustable_bed.profiles.power_bob_plus import POWER_BOB_PLUS
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import form_fields, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.key_remote_vectors import SEQUENCES
from tests.test_config_flow import _patch_gate

ADDRESS = "AA:BB:CC:DD:EE:FF"
FF02 = "0000ff02-0000-1000-8000-00805f9b34fb"
FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
C002 = "0000c002-0000-1000-8000-00805f9b34fb"
IFLEX, BOB = BED_TYPE_KINGTRONIC, BED_TYPE_POWER_BOB_PLUS
APPS = (IFLEX, BOB)
FRAMES = SEQUENCES[IFLEX]
BOB_FRAMES = SEQUENCES[BOB]


def receiver(bed_type=IFLEX):
    """Both characteristics carry one UUID, so only their position tells them apart.

    iFLEX Remote must go by handle, whatever order they are listed in. Power Bob
    Plus takes the last one listed.
    """
    chars = [
        SimpleNamespace(uuid=C002, handle=2, properties=["notify"]),
        SimpleNamespace(uuid=C002, handle=4, properties=["write", "write-without-response"]),
    ]
    client = MagicMock(
        address=ADDRESS,
        is_connected=True,
        services=[SimpleNamespace(uuid=FF02, characteristics=chars[:: -1 if bed_type == IFLEX else 1])],
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
    )
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    return client, *chars


def written(client):
    return [args.args[1] for args in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("remote", [KINGTRONIC, POWER_BOB_PLUS], ids=lambda remote: remote.key)
def test_codec_reproduces_every_frozen_sequence(remote):
    assert {
        name: [frame(code) for code in (press.press, *press.releases)]
        for name, press in remote.controls.items()
    } == SEQUENCES[remote.key]


@pytest.mark.parametrize(
    ("name", "service", "found"),
    [
        ("RLBLE:1234", FFF0, True),
        ("x RLBLE:", FFF0.upper(), True),
        ("rlble:1234", FFF0, False),
        ("RLBLE", FFF0, False),
        ("RLBLE:1234", FF02, False),
        ("Other bed", FFF0, False),
    ],
)
def test_only_the_iflex_remote_scan_rule_selects_its_receiver(name, service, found):
    info = SimpleNamespace(
        address=ADDRESS, name=name, service_uuids=[service], service_data={}, manufacturer_data={},
        rssi=-55, raw=None, source="hci0", device=SimpleNamespace(name=name),
        advertisement=SimpleNamespace(local_name=name),
    )
    result = detect_new_bed(info)
    assert (result.bed_type == IFLEX) is found
    assert not found or result.confidence >= 0.8 and not result.ambiguous_types
    if name == "Other bed":
        # Another bed on the generic FFF0 service is never offered this app.
        assert IFLEX not in first_pass(info).bed_types


@pytest.mark.parametrize("bed_type", APPS)
@pytest.mark.parametrize(
    "case",
    ["valid", "unnamed", "other_name", "no_service", "one_characteristic", "read_only", "other_peer"],
)
async def test_setup_checks_the_apps_write_role_without_moving_the_bed(hass, bed_type, case):
    assert bed_type in [row["value"] for row in get_bed_type_options()]
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    client, notifier, writer = receiver(bed_type)
    gate = _patch_gate("hci0", -55)
    gate._result[1].name = {"unnamed": None, "other_name": "Bedroom"}.get(case, "RLBLE:Bedroom")
    if case == "no_service":
        client.services[0].uuid = FFF0
    elif case == "one_characteristic":
        # The app's second role is missing. Power Bob Plus looks for C002 instead.
        notifier.uuid = "0000c001-0000-1000-8000-00805f9b34fb"
        client.services[0].characteristics = [notifier]
    elif case == "read_only":
        writer.properties = notifier.properties = ["read"]
    elif case == "other_peer":
        client.address = "AA:BB:CC:DD:EE:01"

    form = await start_new_bed(flow, "typed", bed_type, address=ADDRESS)
    assert form["step_id"] == "finish_settings"
    with (
        gate,
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch(
            "custom_components.adjustable_bed.config_flow.async_last_advertised_local_name",
            return_value=None,
        ),
    ):
        progress = await flow.async_step_finish_settings({})
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        verify = await flow.async_step_verify_connection()
        client.disconnect.assert_awaited()
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
        # Power Bob Plus lists every named device. iFLEX Remote needs its own name.
        if case != "valid" and (case, bed_type) != ("other_name", BOB):
            assert "finish" not in options_of(form_fields(verify["data_schema"])["action"])
            return
        result = await flow.async_step_verify_connection({"action": "finish"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[CONF_BED_TYPE] == bed_type and data[CONF_HAS_MASSAGE] is True
    assert data[CONF_MOTOR_COUNT] == (3 if bed_type == IFLEX else 2)
    assert not reads_positions(data)


BUTTONS = {
    "flat": "preset_flat",
    "zero_g": "preset_zero_g",
    "incline": "preset_incline",
    "lounge": "preset_lounge",
    "light": "toggle_light",
    "massage_off": "massage_all_off",
}


@pytest.mark.parametrize("sid", [IFLEX, f"{IFLEX}:write", BOB, f"{BOB}:write"])
async def test_every_app_button_is_an_entity_that_sends_its_sequence(sid):
    bed_type = sid.removesuffix(":write")
    drive = await entity_sends(scenario(sid))
    assert not drive.failures
    sent = defaultdict(list)
    for send in drive.sends:
        sent[send.source].append(send.payload)
    for control, sequence in SEQUENCES[bed_type].items():
        axis, _, direction = control.rpartition("_")
        if axis in ("head", "feet", "waist"):
            source = f"cover:{axis}:{'open' if direction == 'up' else 'close'}"
        else:
            source = f"button:{BUTTONS.get(control, control)}:press"
        assert sent[source] == sequence, control
        # Everything with a release can also be held for as long as the user wants.
        held = f"action:hold_control={control}:1000ms"
        assert sent.get(held, sequence) == sequence
        assert (held in sent) is (len(sequence) > 1)


@pytest.fixture
async def make_bed(hass):
    coordinators = []

    async def make(bed_type):
        address = f"{ADDRESS[:-1]}{len(coordinators)}"
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: address, CONF_BED_TYPE: bed_type, CONF_HAS_MASSAGE: True},
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        client, notifier, writer = receiver(bed_type)
        client.address = address
        coordinator._client = client
        coordinator._controller = await create_controller(coordinator, bed_type, "auto", client)
        coordinator.async_ensure_connected = AsyncMock(return_value=True)
        return coordinator, client, notifier, writer

    yield make
    for coordinator in coordinators:
        await coordinator.async_shutdown()


async def connect(coordinator, client):
    await coordinator.controller.async_on_connect(
        SimpleNamespace(
            client=client, address=client.address, is_current=lambda: coordinator.client is client
        )
    )


async def press(coordinator, key):
    description = next((desc for desc in BUTTON_DESCRIPTIONS if desc.key == key), None)
    if description is not None:
        button = AdjustableBedButton(coordinator, description)
    else:
        specs = coordinator.controller.controller_button_specs
        button = ControllerActionButton(coordinator, next(s for s in specs if s.key == key))
    button.hass = coordinator.hass
    await button.async_press()


@pytest.mark.parametrize("subscribed", [True, False])
async def test_iflex_remote_takes_roles_by_position_and_works_without_notifications(
    make_bed, subscribed
):
    coordinator, client, notifier, writer = await make_bed(IFLEX)
    if not subscribed:
        client.start_notify.side_effect = BleakError("no descriptor")
    await connect(coordinator, client)
    assert client.start_notify.await_args.args[0] is notifier
    with virtual_clock():
        await press(coordinator, "preset_flat")
    assert all(args.args[0] is writer for args in client.write_gatt_char.await_args_list)
    assert written(client) == FRAMES["flat"]
    # A report is kept for support captures; the app reads nothing from it.
    seen = []
    coordinator.controller.set_raw_notify_callback(lambda *report: seen.append(report))
    client.start_notify.await_args.args[1](notifier, bytearray(b"ATCP"))
    assert seen == [(C002, b"ATCP")]


async def test_power_bob_plus_never_subscribes(make_bed):
    coordinator, client, _, _ = await make_bed(BOB)
    await connect(coordinator, client)
    client.start_notify.assert_not_awaited()


def test_iflex_remote_uses_the_first_ff02_service():
    client, notifier, writer = receiver()
    client.services.append(
        SimpleNamespace(uuid=FF02, characteristics=[SimpleNamespace(uuid=C002, handle=9)])
    )
    assert resolve_roles(client, ADDRESS) == (notifier, writer)


@pytest.mark.parametrize(
    ("hold_ms", "stop_after", "releases"),
    [
        (100, None, [0.5, 1.0]),  # a short tap still releases half a second after the press
        (2000, None, [2.0, 2.5]),
        (5000, 0.1, [0.5, 1.0]),
        (5000, 1.25, [1.25, 1.75]),
    ],
)
async def test_iflex_remote_releases_twice_no_sooner_than_half_a_second(
    make_bed, hold_ms, stop_after, releases
):
    coordinator, client, _, _ = await make_bed(IFLEX)
    await connect(coordinator, client)
    times = []
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: times.append(
        asyncio.get_running_loop().time()
    )
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("head_up", hold_ms)
            )
        )
        if stop_after is not None:
            await asyncio.sleep(stop_after)
            await coordinator.async_stop_command()
        await asyncio.gather(move, return_exceptions=True)
        assert written(client) == FRAMES["head_up"]
        assert [at - times[0] for at in times[1:]] == pytest.approx(releases)
        # The next button waits out the app's pause after the last release.
        await press(coordinator, "preset_flat")
    assert written(client)[3:] == FRAMES["flat"]
    assert times[3] - times[2] == pytest.approx(0.5)


@pytest.mark.parametrize("following", ["massage_wave_2", "massage_all_off", "massage_foot_up"])
async def test_power_bob_plus_massage_release_never_swallows_the_next_button(make_bed, following):
    coordinator, client, _, _ = await make_bed(BOB)
    await connect(coordinator, client)
    control = {"massage_all_off": "massage_off"}.get(following, following)
    with virtual_clock():
        await press(coordinator, "massage_head_up")
        await press(coordinator, following)
    assert written(client) == [*BOB_FRAMES["massage_head_up"], *BOB_FRAMES[control]]


@pytest.mark.parametrize("bed_type", APPS)
async def test_a_lost_lift_release_blocks_movement_until_stop_repeats_it(make_bed, bed_type):
    coordinator, client, _, _ = await make_bed(bed_type)
    await connect(coordinator, client)
    frames = SEQUENCES[bed_type]
    with virtual_clock():
        client.write_gatt_char.side_effect = [None, *[BleakError("failed")] * (len(frames["head_up"]) - 1)]
        with pytest.raises(BedNotConnectedError, match="original"):
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
        client.write_gatt_char.side_effect = None
        for blocked in ("preset_flat", "preset_zero_g"):
            with pytest.raises(HomeAssistantError, match="original"):
                await press(coordinator, blocked)
        await press(coordinator, "massage_all_off")
        client.write_gatt_char.reset_mock()
        await coordinator.async_stop_command()
        assert not coordinator.has_failed_hold_release
        assert written(client) == frames["head_up"][1:]
        await press(coordinator, "preset_flat")
    assert written(client)[-len(frames["flat"]) :] == frames["flat"]


@pytest.mark.parametrize(
    ("bed_type", "control", "resolved"),
    [
        (IFLEX, "head_up", True),  # The repeated frame lets go of the same key.
        (BOB, "massage_head_up", False),  # C2 still goes out, but C1 is lost.
    ],
)
async def test_a_lost_first_release_does_not_hold_back_the_second(
    make_bed, bed_type, control, resolved
):
    coordinator, client, _, _ = await make_bed(bed_type)
    await connect(coordinator, client)
    client.write_gatt_char.side_effect = [None, BleakError("failed"), None]

    def hold(ctrl):
        return ctrl.hold_control(control, 1000)

    with virtual_clock():
        if resolved:
            await coordinator.async_execute_controller_command(hold)
        else:
            with pytest.raises((BleakError, HomeAssistantError)):
                await coordinator.async_execute_controller_command(hold)
    assert written(client) == SEQUENCES[bed_type][control]
    assert not coordinator.has_failed_hold_release


@pytest.mark.parametrize("bed_type", APPS)
async def test_a_lost_massage_release_does_not_block_movement(make_bed, bed_type):
    coordinator, client, _, _ = await make_bed(bed_type)
    await connect(coordinator, client)
    with virtual_clock():
        client.write_gatt_char.side_effect = [None, *[BleakError("failed")] * 2]
        with pytest.raises((BleakError, HomeAssistantError)):
            await press(coordinator, "massage_head_up")
        client.write_gatt_char.side_effect = None
        client.write_gatt_char.reset_mock()
        assert not coordinator.has_failed_hold_release
        await press(coordinator, "preset_flat")
    assert written(client) == SEQUENCES[bed_type]["flat"]


async def test_only_the_iflex_remote_card_holds_its_buttons(make_bed):
    iflex, bob = (await make_bed(IFLEX))[0].controller, (await make_bed(BOB))[0].controller
    for control, key in (("flat", "preset_flat"), ("light", "toggle_light"),
                         ("massage_off", "massage_all_off"), ("massage_head_up", "massage_head_up")):
        assert iflex.standard_button_hold_spec(key).control == control
        assert bob.standard_button_hold_spec(key) is None
    assert iflex.standard_button_hold_spec("connect") is None
    release, *buttons = iflex.controller_button_specs
    assert release.release_only and release.hold is None
    assert all(spec.hold.control == spec.key for spec in buttons)
    assert all(spec.hold is None for spec in bob.controller_button_specs)


@pytest.mark.parametrize("bed_type", APPS)
async def test_letting_go_of_a_both_side_arrow_releases_both_beds(hass, make_bed, bed_type):
    left, right = [await make_bed(bed_type) for _ in range(2)]
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=build_pair_entry_data(left[0].entry.data, right[0].entry.data, name="Pair"),
    )
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, entry, {"left": left[0], "right": right[0]})
    for coordinator, client, *_ in (left, right):
        await connect(coordinator, client)
        coordinator.async_connect = AsyncMock(return_value=True)
    arrow = next(
        button
        for button in _combined_button_entities_for(pair, list(pair.children.values()))
        if isinstance(button, PairedBedCombinedMotorButton)
        and button.extra_state_attributes.get("held_control") == "head_up"
    )
    # The dashboard keeps an arrow disabled that has nothing to let it go.
    assert arrow.extra_state_attributes["hold_release_button_key"] == "release_held_control"
    with virtual_clock():
        move = asyncio.create_task(
            pair.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("head_up", 5000), side="both"
            )
        )
        await asyncio.sleep(1)
        await PairedBedGestureReleaseButton(pair).async_press()
        await asyncio.gather(move, return_exceptions=True)
    for _, client, *_ in (left, right):
        assert written(client) == SEQUENCES[bed_type]["head_up"]
