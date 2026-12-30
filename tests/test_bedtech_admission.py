"""BedTech review findings exercised through physical admission and entity builders."""

from __future__ import annotations

import asyncio
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.bedtech.bt9000 import BT9000Controller
from custom_components.adjustable_bed.beds.bedtech.controller import BedTechController
from custom_components.adjustable_bed.button import (
    AdjustableBedButton,
    ControllerActionButton,
    PairedBedCombinedButton,
    _button_entities_for,
    _combined_button_entities_for,
)
from custom_components.adjustable_bed.command_scheduler import (
    CommandKind,
    DeviceCommandScheduler,
    current_command_context,
)
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.profiles.richmat import BEDTECH_APP_PROFILES
from custom_components.adjustable_bed.select import (
    AdjustableBedMassageTimerSelect,
    _select_entities_for,
)
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.test_bedtech_app import controller, single_address_pair


def physical(model):
    bed = controller(model)
    runtime = SimpleNamespace(
        capability_controller=bed,
        _bed_type="bedtech",
        _protocol_variant=bed.model,
        _command_scheduler=DeviceCommandScheduler("physical-bed"),
        _cancel_command=asyncio.Event(),
        _cancel_counter=0,
    )
    runtime._protocol_command_resources = MethodType(
        AdjustableBedCoordinator._protocol_command_resources, runtime
    )
    runtime._build_command_intent = MethodType(
        AdjustableBedCoordinator._build_command_intent, runtime
    )
    return runtime


@pytest.mark.parametrize("model", BEDTECH_APP_PROFILES)
@pytest.mark.parametrize("replacement", ["motor:legs", "light"])
async def test_standalone_app_command_replaces_another_axis_even_without_caller_cancel(
    model, replacement
):
    runtime = physical(model)
    started = asyncio.Event()
    ended = asyncio.Event()
    calls = []

    async def old():
        context = current_command_context()
        assert context is not None
        started.set()
        await context.cancel_event.wait()
        ended.set()

    async def new():
        calls.append(replacement)

    scheduler = runtime._command_scheduler
    task = asyncio.create_task(
        scheduler.execute(
            runtime._build_command_intent(
                old,
                resource="motor:back",
                kind=CommandKind.COMMAND,
                cancel_running=True,
            )
        )
    )
    await started.wait()
    await asyncio.wait_for(
        scheduler.execute(
            runtime._build_command_intent(
                new,
                resource=replacement,
                kind=CommandKind.COMMAND,
                cancel_running=False,
            )
        ),
        1,
    )
    await asyncio.wait_for(task, 1)
    assert ended.is_set()
    assert calls == [replacement]


@pytest.mark.parametrize("model", ["auto", "bt3000"])
async def test_single_stream_policy_keeps_physical_receivers_independent(model):
    first, second = physical(model), physical(model)
    started = asyncio.Event()
    release = asyncio.Event()
    observed = []

    async def old():
        context = current_command_context()
        assert context is not None
        observed.append(context)
        started.set()
        await release.wait()

    task = asyncio.create_task(
        second._command_scheduler.execute(
            second._build_command_intent(
                old,
                resource="motor:back",
                kind=CommandKind.COMMAND,
                cancel_running=True,
            )
        )
    )
    await started.wait()
    await first._command_scheduler.execute(
        first._build_command_intent(
            AsyncMock(),
            resource="light",
            kind=CommandKind.COMMAND,
            cancel_running=False,
        )
    )
    assert not observed[0].cancel_event.is_set()
    release.set()
    await task


def test_legacy_keeps_caller_replacement_and_resource_policy():
    runtime = physical("auto")
    intent = runtime._build_command_intent(
        AsyncMock(), resource="motor:legs", kind=CommandKind.COMMAND, cancel_running=False
    )
    assert not intent.cancel_running
    assert intent.resources == frozenset({"motor:legs"})


@pytest.mark.parametrize("model", [*BEDTECH_APP_PROFILES, "auto"])
@pytest.mark.parametrize("side", [SIDE_LEFT, SIDE_RIGHT])
async def test_real_entity_builders_gate_lights_and_expose_only_the_supported_timer(
    hass, model, side
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:51",
            CONF_BED_TYPE: "bedtech",
            CONF_PROTOCOL_VARIANT: model,
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
        },
    )
    entry.add_to_hass(hass)
    runtime = AdjustableBedCoordinator(hass, entry)
    bed = BedTechController(runtime, model)
    runtime._controller = bed
    bed.write_command = AsyncMock()

    async def execute(command, **_kwargs):
        await command(bed)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    with bed.side_scope(side):
        buttons = _button_entities_for(hass, runtime)
        lights = _light_entities_for(hass, runtime)
        selects = _select_entities_for(hass, runtime)
        toggle_buttons = [
            entity
            for entity in buttons
            if isinstance(entity, AdjustableBedButton)
            and entity.entity_description.key == "toggle_light"
        ]
        supported_light = model in {
            "bt3000",
            "bt3000fh",
            "bt6500",
            "btx5",
            "btx5fh",
            "auto",
        }
        assert bool(toggle_buttons) == supported_light
        assert bool(lights) == supported_light
        assert not any(
            isinstance(entity, ControllerActionButton)
            and entity._spec.key == "bedtech_massage_timer_20"
            for entity in buttons
        )
        timers = [
            entity for entity in selects if isinstance(entity, AdjustableBedMassageTimerSelect)
        ]
        assert bool(timers) == (model in {"bt3000", "bt3000fh", "bt6500", "btx5", "btx5fh"})
        if timers:
            assert timers[0].options == (
                ["Off", "10 min", "20 min"]
                if bed.supports_massage_off_control
                else ["10 min", "20 min"]
            )
            await timers[0].async_select_option("20 min")
            assert bed.write_command.await_args.args[0].hex() == "6e010063d2"


@pytest.fixture
def app_entity_runtime(hass):
    def build(model):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:52",
                CONF_BED_TYPE: "bedtech",
                CONF_PROTOCOL_VARIANT: model,
            },
        )
        entry.add_to_hass(hass)
        runtime = AdjustableBedCoordinator(hass, entry)
        bed = BT9000Controller(runtime) if model == "bt9000" else BedTechController(runtime, model)
        runtime._controller = bed
        bed.write_command = AsyncMock()

        async def execute(command, **_kwargs):
            await command(bed)

        runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
        return runtime, bed

    return build


@pytest.mark.parametrize(
    "model,frame",
    [
        ("auto", "6e01002b9a"),
        ("bt3000", "6e01002b9a"),
        ("bt9000", "ee02050605000000c0"),
    ],
)
async def test_save_button_confirmation_is_scoped_to_app_models(
    hass, app_entity_runtime, model, frame
):
    runtime, bed = app_entity_runtime(model)
    (save,) = [
        button
        for button in _button_entities_for(hass, runtime)
        if button.unique_id == runtime.entity_unique_id("program_memory_1")
    ]
    if model == "auto":
        assert isinstance(save, AdjustableBedButton)
        await save.async_press()
    else:
        assert isinstance(save, ControllerActionButton)
        with pytest.raises(ServiceValidationError):
            await save.async_press()
        with pytest.raises(ServiceValidationError):
            await save.async_press_confirmed(False)
        bed.write_command.assert_not_awaited()
        runtime.async_execute_controller_command.assert_not_awaited()
        await save.async_press_confirmed(True)
    bed.write_command.assert_awaited_once_with(bytes.fromhex(frame))


@pytest.mark.parametrize("stop_first", [False, True])
async def test_fh_combined_save_reuses_the_shared_button_and_one_frame(monkeypatch, stop_first):
    pair, inner = single_address_pair()
    inner.has_massage = True
    bed = inner.controller
    bed.write_command = AsyncMock()
    (save,) = [
        button
        for button in _combined_button_entities_for(pair, tuple(pair.children.values()))
        if button.unique_id == pair.entity_unique_id("program_memory_1_both")
    ]
    assert isinstance(save, PairedBedCombinedButton)
    with pytest.raises(ServiceValidationError):
        await save.async_press()
    bed.write_command.assert_not_awaited()
    selection = save.capture_confirmed_stop()
    if stop_first:
        execute = pair.async_execute_controller_command

        async def stop_before_scheduling(*args, **kwargs):
            await pair.async_stop_command(side=SIDE_LEFT)
            bed.write_command.reset_mock()
            return await execute(*args, **kwargs)

        monkeypatch.setattr(pair, "async_execute_controller_command", stop_before_scheduling)
        with pytest.raises(PairedSideError) as err:
            await save.async_press_confirmed(True, selection=selection)
        assert err.value.side_errors["both"].translation_key == "action_stopped"
        bed.write_command.assert_not_awaited()
    else:
        await save.async_press_confirmed(True, selection=selection)
        bed.write_command.assert_awaited_once_with(bytes.fromhex("6e01002b9a"))


async def test_bt9000_native_toggle_is_available_beside_rgb_light(hass, app_entity_runtime):
    runtime, bed = app_entity_runtime("bt9000")
    bed._write_gatt_with_retry = AsyncMock()
    runtime.handle_controller_state_updates(UNDER_BED_LIGHTS_ON(True))
    (light,) = _light_entities_for(hass, runtime)
    (toggle,) = [
        button
        for button in _button_entities_for(hass, runtime)
        if button.unique_id == runtime.entity_unique_id("toggle_light")
    ]
    assert light.is_on
    assert toggle.extra_state_attributes["light_toggle_fallback"] is True
    await toggle.async_press()
    bed._write_gatt_with_retry.assert_awaited_once()
    assert bed._write_gatt_with_retry.await_args.args[1] == bytes.fromhex("ee01050002000000c0")
