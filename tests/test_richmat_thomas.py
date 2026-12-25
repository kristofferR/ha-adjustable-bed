"""Thomas Cole Sleep startup, release, and accessory admission on one link."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.exc import BleakError
from dbus_fast import MessageType
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    ALARM_STATUS_KEY,
    ANGLE_KEYS,
    INTENSITY_KEYS,
)
from custom_components.adjustable_bed.beds.richmat_mh.thomas import ThomasController
from custom_components.adjustable_bed.beds.richmat_mh.thomas_sleep import ThomasSleepController
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.const import BED_TYPE_RICHMAT_THOMAS, DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import AdjustableBedLight, _light_entities_for
from custom_components.adjustable_bed.services import async_register_services
from tests.hold_lease_wire import _tool, virtual_clock
from tests.state_helpers import state_writer

ADDRESS = "11:22:33:44:55:66"
SERVICE = "0000fee9-0000-1000-8000-00805f9b34fb"
WRITE = "d44bc439-abfd-45a2-b575-925416129600"
NOTIFY = "d44bc439-abfd-45a2-b575-925416129601"
VERSION = "6e9a000008"
WAIST = "5e1b00017a"
POWERED = "5e1b000100000000000000000000000000000000000000000000000000007a"
UNPOWERED = "5e1b0000000000000000000000000000000000000000000000000000000079"
RELEASE = "6e01006edd"
COMMON_INIT = [
    "6e02010071",
    "6e08010178",
    "6e0a000179",
    "6e1a000088",
    "5e1a000179",
    WAIST,
    "6e2100008f",
    "6e22000090",
]
LEGACY_INIT = [VERSION, *COMMON_INIT, "6e9ac000c8", "6e15010185"]
VER1_INIT = [
    VERSION,
    *COMMON_INIT,
    "6e9a100018",
    "6e9a300139",
    "6e9a30023a",
    "6e9a30033b",
    "6e9a30043c",
    "6e9aa000a8",
    "6e9ab000b8",
    "6e15010185",
]
VER2_INIT = [
    VERSION,
    "6e9a100018",
    "6e9a300139",
    "6e9aa000a8",
    "6e08010178",
    "6e2008010300009a",
    "6e2008010500009c",
    "6e20080b020000a3",
    "6e20080201000099",
]


def receiver(*, address=ADDRESS, write=("write",), notify=("notify",)):
    table = _tool().FakeServices(
        {
            "services": {SERVICE: [WRITE, NOTIFY]},
            "properties": {WRITE: list(write), NOTIFY: list(notify)},
        }
    )
    return SimpleNamespace(
        address=address,
        services=table,
        is_connected=True,
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )


async def build(client, model="y5rm", *, snapshot=None, motor_group=None):
    data = {"capabilities": {"richmat_mh": snapshot}} if snapshot else {}
    if motor_group is not None:
        data["richmat_thomas_motor_group"] = motor_group
    variant = f"model_{model}" if model is not None else "auto"
    coordinator = _tool().Coordinator(BED_TYPE_RICHMAT_THOMAS, variant, data)
    coordinator.address = ADDRESS
    coordinator.client = client
    coordinator.motor_pulse_count = 3
    coordinator.remember_richmat_mh_snapshot = lambda _snapshot: None
    coordinator.handle_controller_state_updates = state_writer(coordinator.controller_state)
    coordinator.handle_controller_state_update = coordinator.controller_state.__setitem__
    controller = await create_controller(coordinator, BED_TYPE_RICHMAT_THOMAS, variant, client)
    assert isinstance(controller, ThomasController)
    coordinator.controller = controller
    return coordinator, controller


def notify(client, packet, *, wrong_handle=False):
    characteristic, callback = client.start_notify.await_args.args
    callback(None if wrong_handle else characteristic, bytearray.fromhex(packet))


def replies(client, *, version=None, waist=None):
    async def write(_characteristic, frame, *, response):
        if frame.hex() == VERSION and version is not None:
            notify(client, version)
        if frame.hex() == WAIST and waist is not None:
            notify(client, waist[:40])
            notify(client, waist[40:])

    client.write_gatt_char.side_effect = write


def frames(client) -> list[str]:
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def rgb_light(hass: HomeAssistant, coordinator, controller: ThomasController) -> AdjustableBedLight:
    runtime = MagicMock(
        capability_controller=controller,
        controller_state=coordinator.controller_state,
        async_execute_controller_command=coordinator.async_execute_controller_command,
        entity_side=None,
    )
    (light,) = _light_entities_for(hass, runtime)
    assert isinstance(light, AdjustableBedLight)
    light.async_write_ha_state = MagicMock()
    return light


async def connect(controller):
    await controller.async_discover_capabilities()
    with virtual_clock():
        await controller.start_notify()


@pytest.mark.parametrize("version", [None, "6e90000200"])
async def test_legacy_layout_uses_stock_fallback_and_sends_release(version):
    client = receiver(write=("write", "write-without-response"))
    replies(client, version=version)
    _, controller = await build(client)
    await connect(controller)
    assert frames(client) == LEGACY_INIT
    assert all(not call.kwargs["response"] for call in client.write_gatt_char.await_args_list)
    client.write_gatt_char.reset_mock()

    with virtual_clock():
        await controller.move_axis("head", "up")
        await controller.preset_memory(1)
        await controller.program_memory(1)
        await controller.preset_flat()
        await controller.stop_all()
    assert frames(client) == [
        "6e01002493",
        "6e01002493",
        "6e01002493",
        RELEASE,
        "6e01002e9d",
        RELEASE,
        "6e01002b9a",
        RELEASE,
        "6e010031a0",
        RELEASE,
        "6e01002493",  # Flat still runs.
        "6e01002493",
        RELEASE,
    ]


async def test_ver1_keeps_only_powered_waist_controls():
    client = receiver()
    replies(client, version="6e900001ff", waist=POWERED)
    _, controller = await build(client)
    await connect(controller)
    assert frames(client) == VER1_INIT
    assert not controller.motor_control_specs and not controller.memory_slot_count
    assert len(controller.controller_select_specs) == 10
    assert controller.alarm_capability is not None
    client.write_gatt_char.reset_mock()
    await controller.set_waist_mode("both_relax")
    await controller.set_waist_mode("off")
    await controller.set_waist_setting("left", "heat", "2_hours")
    await controller.set_waist_setting("right", "pressure", "level_2")
    await controller.set_waist_setting("both", "duration", "30_minutes")
    await controller.richmat_mh_waist_alarm(
        enabled=True,
        waist_side="both",
        hour=6,
        minute=30,
        now_hour=7,
        now_minute=21,
        repeat="daily",
        intensity=2,
    )
    assert frames(client) == [
        "5e03010769",
        "5e03010062",
        "5e03020164",
        "5e03060269",
        "5e030a036e",
        "5e030b020302061e0715b3",
    ]
    notify(client, UNPOWERED)
    with pytest.raises(ServiceValidationError):
        await controller.write_command(bytes.fromhex("5e03010062"))
    assert len(frames(client)) == 6


async def test_garm_separates_pillow_lumbar_and_child_lock():
    client = receiver()
    _, controller = await build(client, model="garm")
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.move_axis("pillow", "up")
        await controller.move_axis("lumbar", "up")
        await controller.set_massage_timer(20)
        await controller.lights_toggle()
        await controller.toggle_child_lock()
    assert frames(client) == [
        *(["6e01003fae"] * 3),
        RELEASE,
        *(["6e010041b0"] * 3),
        RELEASE,
        "6e010063d2",
        RELEASE,
        "6e01003cab",
        RELEASE,
        "6e010084f3",
    ]


async def test_garm_public_accessories_require_stock_page_flags(hass: HomeAssistant):
    client = receiver()
    coordinator, controller = await build(client, model="garm")
    await connect(controller)
    assert not controller.supports_light_color_control
    assert controller.alarm_capability is None
    assert not any("light_lock" in spec.key for spec in controller.controller_button_specs)
    notify(client, "6e0e00037f", wrong_handle=True)
    notify(client, "6e09010079")  # Invalid checksum.
    assert not controller.supports_light_color_control
    assert controller.alarm_capability is None
    notify(client, "6e0e00037f")
    notify(client, "6e09010078")
    assert controller.supports_light_color_control
    assert controller.richmat_mh_alarm_positions == ("memory_1",)
    light = rgb_light(hass, coordinator, controller)
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    assert not any("light_lock" in key for key in buttons)
    # The legacy page's volume and vibration cards; D8 renders as a massage-intensity card.
    assert {f"richmat_mh_{code}" for code in ("d4", "d5", "d6")} <= buttons.keys()
    assert "richmat_mh_d8" not in buttons
    snore = next(spec for spec in controller.controller_select_specs if "snore" in spec.key)
    assert controller.light_timer_options[-1] == "15 min"
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await light.async_turn_off()
        await controller.set_light_color((0x12, 0x34, 0x56))
        await controller.set_light_timer("15 min")
        await controller.set_light_timer("Always on")
        await snore.select_fn(controller, "anti_snore")
        await snore.select_fn(controller, "off")
        await controller.richmat_mh_alarm(
            enabled=True,
            minutes=350,
            position="memory_1",
            massage=(),
            slot=None,
        )
        await controller.richmat_mh_alarm(
            enabled=False,
            minutes=0,
            position=None,
            massage=(),
            slot=None,
        )
    assert frames(client) == [
        "6e010075e4",
        RELEASE,
        "6e0cff128b6e0d345605",
        "6e0b038400",
        "6e0bffff77",
        "6e130046c7",
        "6e13000081",
        "6e055e00d1",
        "6e06012ea3",
        "6e05000073",
        "6e06000074",
    ]
    notify(client, "6e07010177")
    notify(client, "6e07010278")  # The same reply also acknowledges clearing anti-snore.
    assert coordinator.controller_state[ALARM_STATUS_KEY] == "set"


async def test_garm_does_not_reuse_an_offline_capability_on_a_fresh_link(hass: HomeAssistant):
    client = receiver()
    coordinator, controller = await build(
        client,
        model="garm",
        snapshot={
            "app": "thomas",
            "model": "garm",
            "version": "0000",
            "dev": {"led": True, "alarm": True},
        },
    )
    assert controller.supports_light_color_control and controller.alarm_capability
    light = rgb_light(hass, coordinator, controller)
    await connect(controller)
    assert not controller.supports_light_color_control
    assert controller.alarm_capability is None
    with pytest.raises(ServiceValidationError) as exc:
        await light.async_turn_off()
    assert exc.value.translation_key == "richmat_thomas_control"
    assert frames(client) == LEGACY_INIT


async def test_earm_legacy_presets_and_sleep_route_are_independent():
    client = receiver()
    _, controller = await build(client, model="earm")
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.preset_anti_snore()
        movie = next(
            spec for spec in controller.controller_button_specs if spec.key == "richmat_mh_58"
        )
        await movie.press_fn(controller)
        assert not controller.supports_preset_yoga
        await controller.program_memory(2)
        await controller.lights_toggle()
    assert frames(client) == [
        "6e010046b5",
        RELEASE,
        "6e010058c7",
        RELEASE,
        "6e01002c9b",
        RELEASE,
        "6e01003cab",
        RELEASE,
    ]


@pytest.mark.parametrize(("model", "slots"), [("2i", 1), ("3i", 2), ("4i", 3)])
async def test_idea_layout_uses_only_matching_ver2_pages(model, slots):
    client = receiver()
    replies(client, version="6e900002ff")
    coordinator, controller = await build(client, model=model)
    await connect(controller)
    assert frames(client) == VER2_INIT
    assert controller.memory_slot_count == slots
    assert not controller.alarm_capability
    notify(client, "6e09010078")
    assert controller.richmat_mh_alarm_positions == ("memory_1",)
    notify(client, "6e200d01030201001702000fca")
    assert coordinator.controller_state[ANGLE_KEYS["back"]] == 23
    assert coordinator.controller_state[ANGLE_KEYS["foot"]] == 15


async def test_idea_typed_number_and_button_entry_points(monkeypatch):
    client = receiver()
    replies(client, version="6e900002ff")
    coordinator, controller = await build(client, model="4i")
    await connect(controller)
    notify(client, "6e20110105020100000020")
    notify(client, "0200000019e3")  # Live range is 32° head, 25° foot.
    notify(client, "6e200b02010201040205aa")
    assert coordinator.controller_state[INTENSITY_KEYS["head"]] == 4
    assert coordinator.controller_state[INTENSITY_KEYS["foot"]] == 5
    specs = {spec.state_key: spec for spec in controller.controller_number_specs}
    assert specs[ANGLE_KEYS["back"]].native_max_value == 32
    assert specs[ANGLE_KEYS["foot"]].native_max_value == 25
    button = next(
        spec
        for spec in controller.controller_button_specs
        if spec.key == "richmat_thomas_combined_up"
    )
    monkeypatch.setattr(controller, "follow_autonomous_move", AsyncMock())
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await specs[ANGLE_KEYS["foot"]].set_fn(controller, 26)
        await specs[ANGLE_KEYS["back"]].set_fn(controller, 25)
        await specs[INTENSITY_KEYS["foot"]].set_fn(controller, 5)
        await button.press_fn(controller)
    assert frames(client) == [
        "6e200a010301010019b7",
        "6e20090201010205a2",
        "6e01002998",
        "6e01002998",
        "6e01002998",
        RELEASE,
    ]


async def test_idea_capability_gates_clock_and_countdown(monkeypatch):
    from custom_components.adjustable_bed.beds.richmat_mh import thomas

    client = receiver()
    replies(client, version="6e900002ff")
    _, controller = await build(client, model="2i")
    await connect(controller)
    assert not controller.supports_clock_sync
    notify(client, "6e09010078")
    assert controller.supports_clock_sync
    monkeypatch.setattr(thomas.dt_util, "now", lambda: datetime(2026, 12, 3, 7, 21, 30))
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.configure_alarm(
            AlarmRequest(
                enabled=True,
                hour=13,
                minute=11,
                wake_action="memory_1",
                reference_time=datetime(2026, 12, 3, 7, 21, 30),
            )
        )
    assert frames(client) == ["6e1307159d", "6e141eff9f", "6e055e00d1", "6e06012ea3"]


async def test_uzrm_reset_requires_confirmation_and_releases_on_the_selected_mode(hass):
    client = receiver()
    _, controller = await build(client, model="uzrm")
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.preset_tv()
        await controller.preset_lounge()
        await controller.program_memory(3)
        with pytest.raises(ServiceValidationError):
            await controller.tap(0x62)
    assert frames(client) == ["6e010058c7", RELEASE, "6e010059c8", RELEASE, "6e01002d9c", RELEASE]
    client.write_gatt_char.reset_mock()
    spec = next(spec for spec in controller.controller_button_specs if spec.key == "richmat_thomas_factory_reset")
    assert spec.enforce_confirmation and spec.requires_confirmation and spec.hold is None

    async def execute(press, **_kwargs):
        await press(controller)

    runtime = MagicMock(
        capability_controller=controller, controller_side=None,
        async_execute_controller_command=AsyncMock(side_effect=execute),
    )
    entity = ControllerActionButton(runtime, spec)
    entity.hass = hass
    with pytest.raises(ServiceValidationError):
        await entity.async_press()
    with pytest.raises(ServiceValidationError):
        await entity.async_press_confirmed(False)
    runtime.async_execute_controller_command.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    controller.set_transmit_mode("2")
    with virtual_clock():
        await entity.async_press_confirmed(True)
    assert frames(client) == ["6e010262d3", "6e01026edf"]


@pytest.mark.parametrize("model", ["acrn", "l7rm"])
async def test_synchronize_uses_the_selected_mode_and_the_legacy_release(model):
    client = receiver()
    _, controller = await build(client, model=model)
    await connect(controller)
    client.write_gatt_char.reset_mock()
    sync = next(spec for spec in controller.controller_button_specs if spec.key == "richmat_thomas_synchronize")
    with virtual_clock():
        for mode in ("0", "1", "2"):
            controller.set_transmit_mode(mode)
            await sync.press_fn(controller)
    assert frames(client) == ["6e0100bc2b", RELEASE, "6e0101bc2c", "6e01016ede", "6e0102bc2d", "6e01026edf"]


async def test_mode_change_during_motion_takes_effect_on_the_next_gesture():
    client = receiver()
    _, controller = await build(client)
    await connect(controller)
    client.write_gatt_char.reset_mock()
    controller.set_transmit_mode("1")
    submitted = asyncio.Event()
    finish_write = asyncio.Event()

    async def write(_characteristic, _data, *, response):
        if not submitted.is_set():
            submitted.set()
            await finish_write.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(controller.move_axis("head", "up"))
            await submitted.wait()
            assert frames(client) == ["6e01012494"]
            controller.set_transmit_mode("2")
            finish_write.set()
        assert frames(client) == ["6e01012494"] * 3 + ["6e01016ede"]

        client.write_gatt_char.reset_mock()
        await controller.move_axis("head", "up")
    assert frames(client) == ["6e01022495"] * 3 + ["6e01026edf"]


async def test_thomas_transmit_mode_service_does_not_send_a_write(hass, monkeypatch):
    client = receiver()
    coordinator, controller = await build(client, model="uzrm")
    coordinator.capability_controller = controller
    coordinator.async_execute_controller_command = AsyncMock()
    coordinator.stop_epoch = 0
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args: ([(coordinator, "both")], []),
    )
    await async_register_services(hass)
    await hass.services.async_call(DOMAIN, "richmat_mh_control", {
        "device_id": ["bed"], "action": "app_mode", "transmit_mode": "mode_2",
    }, blocking=True)
    assert controller.capability_snapshot()["transmit_mode"] == 2
    coordinator.async_execute_controller_command.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def build_sleep():
    service = "2320567c-05cf-6eb4-c341-772851827e1b"
    characteristic = "26f66991-68ee-c2be-444d-b95c3f2dc38a"
    client = receiver()
    client.services = _tool().FakeServices(
        {
            "services": {service: [characteristic]},
            "properties": {characteristic: ["write-without-response", "notify"]},
        }
    )
    coordinator = _tool().Coordinator("richmat_sleep_receiver", "thomas", {"address": ADDRESS})
    coordinator.address, coordinator.client = ADDRESS, client
    coordinator.handle_controller_state_updates = state_writer(coordinator.controller_state)
    coordinator.handle_controller_state_update = coordinator.controller_state.__setitem__
    controller = await create_controller(coordinator, "richmat_sleep_receiver", "thomas", client)
    assert isinstance(controller, ThomasSleepController)
    await controller.async_discover_capabilities()
    return client, controller


async def test_sleep_receiver_attempts_three_subscriptions_in_total():
    client, controller = await build_sleep()
    client.start_notify.side_effect = BleakError("subscribe failed")
    with virtual_clock(), pytest.raises(BleakError, match="subscribe failed"):
        await controller.start_notify()
    assert client.start_notify.await_count == 3
    assert not frames(client)


@pytest.mark.parametrize("fragmented", [True, False], ids=["fragmented", "complete"])
async def test_separate_receiver_reads_attributes_before_writing_settings(fragmented):
    client, controller = await build_sleep()
    with virtual_clock():
        await controller.start_notify()
        try:
            with pytest.raises(ServiceValidationError, match="current settings"):
                await controller.set_sleep_option("mode", "double")
            # A CRC-valid null attribute is acknowledged even though it clears settings.
            notify(client, "fa0671126e756c6c")
            first = "fa2a28127b2253444d6f6465223a322c2253444d6f6465536574223a322c224c49223a312c225249"
            last = "223a307d"
            if fragmented:
                notify(client, first)
                notify(client, last)
            else:
                notify(client, first + last)
            await controller.set_sleep_option("right_intervention", "on")
            notify(client, "fa05a9a5140300")  # Stock treats other-than-2 mode as single.
            with pytest.raises(ServiceValidationError, match="two sleepers"):
                await controller.set_sleep_option("right_intervention", "off")
        finally:
            await controller.stop_notify()
    assert "fa055214010201" in frames(client)
    assert frames(client).count("fa0330a512") == 2
    assert all(not call.kwargs["response"] for call in client.write_gatt_char.await_args_list)


async def test_ver2_blocks_startup_and_commands():
    client = receiver()
    replies(client, version="6e900002ff")
    _, controller = await build(client)
    with pytest.raises(BedNotConnectedError, match="firmware"):
        await connect(controller)
    with pytest.raises(NotImplementedError):
        await controller.move_axis("head", "up")
    assert frames(client) == [VERSION]


async def test_idea_selection_has_a_separate_legacy_surface_on_ver0():
    client = receiver()
    _, controller = await build(client, model="4i")
    await connect(controller)
    assert controller.motor_control_specs
    assert not controller.controller_number_specs
    assert frames(client) == LEGACY_INIT


async def test_late_fragmented_ver1_switches_branch_before_motion_is_enabled():
    client = receiver()

    async def write(_characteristic, data, *, response):
        if data.hex() == LEGACY_INIT[1] and frames(client).count(LEGACY_INIT[1]) == 1:
            notify(client, "6e0901")  # An unrelated incomplete startup reply.
            notify(client, "6e90")
            notify(client, "0001ff")
        if data.hex() == WAIST:
            notify(client, POWERED)

    client.write_gatt_char.side_effect = write
    _, controller = await build(client)
    await connect(controller)
    assert frames(client) == [VERSION, LEGACY_INIT[1], *VER1_INIT[1:]]
    assert controller.version == "0001"
    assert not controller.motor_control_specs


@pytest.mark.parametrize("prefix", ["6e90", "6e900002"])
async def test_partial_version_blocks_legacy_startup_and_admission(prefix):
    client = receiver()
    replies(client, version=prefix)
    _, controller = await build(client)
    await connect(controller)
    assert frames(client) == [VERSION]
    notify(client, "6e09010078")
    with pytest.raises(BedNotConnectedError):
        await controller.move_axis("head", "up")
    notify(client, "0002ff" if prefix == "6e90" else "ff")
    assert controller.version == "0002"
    assert frames(client) == [VERSION]


async def test_malformed_partial_version_resumes_legacy_startup():
    client = receiver()
    replies(client, version="6e900002")
    _, controller = await build(client)
    await connect(controller)
    assert frames(client) == [VERSION]
    with virtual_clock():
        notify(client, "00")
        assert controller._link is not None and controller._link.startup_task is not None
        await controller._link.startup_task
    assert frames(client) == LEGACY_INIT


async def test_ver1_reply_after_connect_restarts_startup_on_current_link():
    client = receiver()
    coordinator, controller = await build(client)
    await connect(controller)
    replies(client, waist=POWERED)
    coordinator.async_execute_controller_query = AsyncMock(
        wraps=coordinator.async_execute_controller_query
    )
    with virtual_clock():
        notify(client, "6e900001")
        with pytest.raises(BedNotConnectedError):
            await controller.move_axis("head", "up")
        notify(client, "ff")
        assert not controller.motor_control_specs
        assert controller._link is not None and controller._link.startup_task is not None
        await controller._link.startup_task
    coordinator.async_execute_controller_query.assert_awaited_once()
    assert frames(client) == [*LEGACY_INIT, *VER1_INIT[1:]]
    assert controller.version == "0001" and controller.alarm_capability is not None


@pytest.mark.parametrize("replace", [False, True])
async def test_second_bluez_release_attempt_requires_original_link(replace):
    client, replacement = receiver(), receiver()
    coordinator, controller = await build(client)
    await connect(controller)
    char = client.services.get_characteristic(WRITE)
    char.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)
    attempts = []

    async def bus_call(message):
        frame = bytes(message.body[0]).hex()
        attempts.append(frame)
        if frame == RELEASE and attempts.count(RELEASE) == 1:
            if replace:
                coordinator.client = replacement
                coordinator.connection_generation += 1
            return SimpleNamespace(error_name="org.bluez.Error.InProgress")
        return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN)

    client._backend = MagicMock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=bus_call))
    with virtual_clock():
        if replace:
            with pytest.raises(BedNotConnectedError):
                await controller.move_axis("head", "up")
        else:
            await controller.move_axis("head", "up")
    assert attempts == [*(["6e01002493"] * 3), *([RELEASE] * (1 if replace else 2))]
    replacement.write_gatt_char.assert_not_awaited()


async def test_unsupported_selection_or_incomplete_roles_send_no_queries():
    client = receiver()
    _, controller = await build(client, model=None)
    with pytest.raises(BedNotConnectedError, match="layout"):
        await connect(controller)
    _, controller = await build(client)
    client.address = "11:22:33:44:55:77"
    with pytest.raises(BedNotConnectedError, match="receiver"):
        await connect(controller)
    client = receiver(notify=("read",))
    _, controller = await build(client)
    with pytest.raises(BedNotConnectedError, match="receiver"):
        await connect(controller)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_replacing_connection_does_not_send_old_release_to_new_link():
    client, replacement = receiver(), receiver()
    coordinator, controller = await build(client, model="6brm")
    await connect(controller)
    client.write_gatt_char.reset_mock()

    def replace_link(*args, **kwargs):
        coordinator.connection_generation += 1
        coordinator.client = replacement

    client.write_gatt_char.side_effect = replace_link
    with virtual_clock(), pytest.raises(ConnectionError):
        await controller.move_axis("head_feet", "down")
    assert frames(client) == ["6e01002a99"]
    replacement.write_gatt_char.assert_not_awaited()


async def test_cancelled_hold_releases_after_the_in_flight_write():
    client = receiver()
    coordinator, controller = await build(client)
    await connect(controller)
    client.write_gatt_char.reset_mock()
    entered, complete = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, *, response):
        if frame.hex() != RELEASE:
            entered.set()
            await complete.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        task = asyncio.create_task(controller.move_axis("head", "up"))
        await entered.wait()
        coordinator.cancel_command.set()
        task.cancel()
        assert frames(client) == ["6e01002493"]
        complete.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert frames(client) == ["6e01002493", RELEASE]


_MUSIC_GROUPS = {
    **dict.fromkeys(
        ("a5rn", "afrn", "dtrm", "garm", "gkrm", "glrm", "gqrm", "hwrm", "hyrm", "ltrm"), ("d4", "d5", "d6")
    ),
    **dict.fromkeys(("alrn", "amrn", "born", "crrn", "ddrn", "hxrm", "kgrm"), ("d4", "d5", "d7", "d6")),
    **dict.fromkeys(
        ("aern", "d1rn", "e2rn", "fgrm", "fmrm", "fnrm", "k5rm", "mprm"), ("d2", "d3", "d4", "d5", "d7", "d6")
    ),
}


@pytest.mark.parametrize(("model", "codes"), _MUSIC_GROUPS.items())
async def test_legacy_massage_page_music_cards_send_their_codes(model, codes):
    """The cards the app renders: one press, then the legacy release."""
    client = receiver()
    _, controller = await build(client, model)
    await connect(controller)
    assert controller.route == "L"
    specs = {spec.key: spec for spec in controller.controller_button_specs}
    for code in codes:
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await specs[f"richmat_mh_{code}"].press_fn(controller)
        press = bytes((0x6E, 0x01, 0x00, int(code, 16)))
        assert frames(client) == [(press + bytes((sum(press) & 0xFF,))).hex(), RELEASE]
    # The functions with no music card of their own (B7-B9, D8, C4) send nothing as music.
    assert not {"richmat_mh_b7", "richmat_mh_d8", "richmat_mh_c4"} & specs.keys()


async def test_music_cards_stay_on_the_legacy_page():
    client = receiver()
    replies(client, version="6e900001ff")
    _, controller = await build(client, "amrn")
    await connect(controller)
    assert controller.route != "L"
    keys = {spec.key for spec in controller.controller_button_specs}
    assert not {"richmat_mh_d4", "richmat_mh_d5", "richmat_mh_d6", "richmat_mh_d7"} & keys
