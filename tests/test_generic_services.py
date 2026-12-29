"""Generic hold_control, rename, sync_clock and goto_preset duration actions."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.timotion_ahf import TiMOTIONAhfController
from custom_components.adjustable_bed.command_scheduler import (
    CommandContext,
    CommandIntent,
    DeviceCommandScheduler,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_KEESON,
    BED_TYPE_LINAK,
    BED_TYPE_SVANE,
    BED_TYPE_TIMOTION_AHF,
    DOMAIN,
    SIDE_BOTH,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key

ROOT = Path(__file__).parents[1] / "custom_components" / "adjustable_bed"


def target(
    bed_type: str = BED_TYPE_KEESON,
    name: str = "Bed",
    family: type | None = None,
    **capabilities: object,
):
    """A coordinator whose capability controller declares only ``capabilities``.

    ``family`` makes the controller a mock of that controller class, so family
    actions find their interface.
    """
    members: dict[str, object] = {
        "controller_button_specs": (),
        "held_control_options": (),
        "held_control_options_require_live": False,
        "validate_hold_control": MagicMock(),
        "hold_control_requires_confirmation": MagicMock(return_value=False),
        "hold_control": AsyncMock(),
        "supports_device_rename": False,
        "device_rename_needs_live_validation": False,
        "disconnects_after_rename": False,
        "validate_device_rename": MagicMock(),
        "rename_device": AsyncMock(),
        "supports_clock_sync": False,
        "validate_clock_sync": MagicMock(),
        "sync_clock": AsyncMock(),
        "supports_memory_presets": True,
        "memory_slot_count": 4,
        "supports_held_memory_recall": False,
        "validate_memory_recall": MagicMock(),
        "validate_memory_programming": MagicMock(),
        "preset_memory": AsyncMock(),
        "recall_memory": AsyncMock(),
        "requires_disconnected_transport": False,
        "requires_connection_reset": False,
        **capabilities,
    }
    controller = SimpleNamespace(**members) if family is None else MagicMock(spec=family)
    if family is not None:
        for key, value in members.items():
            setattr(controller, key, value)
    if "supports_memory_recall_duration" not in capabilities:
        controller.supports_memory_recall_duration = lambda _slot: controller.supports_held_memory_recall
    coordinator = MagicMock(spec=AdjustableBedCoordinator)
    coordinator.name = name
    coordinator.bed_type = bed_type
    coordinator.entry = SimpleNamespace(data={})
    coordinator.controller_side = None
    coordinator.capability_controller = controller
    coordinator.stop_epoch = 0
    controller._coordinator = coordinator

    async def execute(command, **kwargs):
        await command(controller)

    coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    return coordinator, controller


@pytest.fixture
async def resolve(hass: HomeAssistant):
    await async_register_services(hass)
    with patch("custom_components.adjustable_bed.services._resolve_sided_targets") as patched:
        yield patched


def select(resolve, *targets) -> None:
    resolve.return_value = ([(coordinator, SIDE_BOTH) for coordinator, _ in targets], [])


async def test_every_action_and_field_is_named_in_both_translation_files() -> None:
    """The two files ship together, and an unnamed action or field shows its raw key."""
    services = yaml.safe_load((ROOT / "services.yaml").read_text())
    strings = json.loads((ROOT / "strings.json").read_text())
    assert strings == json.loads((ROOT / "translations" / "en.json").read_text())
    translated = strings["services"]
    for name, spec in services.items():
        assert translated[name]["name"], name
        for field in spec.get("fields") or {}:
            assert translated[name]["fields"][field]["name"], (name, field)


async def test_every_registered_action_is_described(hass: HomeAssistant) -> None:
    await async_register_services(hass)
    services = yaml.safe_load((ROOT / "services.yaml").read_text())
    # Confirmation registers when the button platform adds an entity; cancellation
    # is registered centrally so its routing also works during platform setup.
    assert set(hass.services.async_services()[DOMAIN]) == set(services) - {"press_confirmed"}


async def test_hold_control_runs_a_declared_control(hass: HomeAssistant, resolve) -> None:
    coordinator, controller = target(held_control_options=("head_up", "flat"))
    select(resolve, (coordinator, controller))
    await hass.services.async_call(
        DOMAIN, "hold_control",
        {"device_id": "bed", "control": "flat", "duration": 1.25}, blocking=True,
    )
    controller.validate_hold_control.assert_called_once_with("flat", 1250)
    controller.hold_control.assert_awaited_once_with("flat", 1250)
    assert coordinator.async_execute_controller_command.await_args.kwargs["cancel_running"]


async def test_hold_control_admission_survives_stop_during_live_preflight(
    hass: HomeAssistant,
    resolve,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.adjustable_bed import services

    scheduler = DeviceCommandScheduler("pairlink-admission")
    controller = SimpleNamespace(
        controller_button_specs=(),
        held_control_options=("back_up",),
        validate_hold_control=MagicMock(),
        hold_control_requires_confirmation=MagicMock(return_value=False),
        hold_control=AsyncMock(),
        requires_disconnected_transport=False,
    )
    coordinator = SimpleNamespace(
        name="Pairlink",
        bed_type="reverie_pairlink",
        entry=SimpleNamespace(data={}),
        capability_controller=controller,
        stop_epoch=scheduler.stop_epoch,
    )
    observed_stop_epochs: list[int | None] = []

    async def execute(command, *, expected_stop_epoch=None, **_kwargs) -> None:
        observed_stop_epochs.append(expected_stop_epoch)

        async def operation(_context: CommandContext) -> None:
            await command(controller)

        await scheduler.execute(
            CommandIntent(operation),
            expected_stop_epoch=expected_stop_epoch,
        )

    coordinator.async_execute_controller_command = execute
    resolve.return_value = ([(coordinator, SIDE_BOTH)], [])
    preflight_started = asyncio.Event()
    finish_preflight = asyncio.Event()

    async def paused_preflight(
        targets: list[tuple[object, str]],
        check: Callable[[object, object], None],
        *,
        require_live: Callable[[object], bool] | None = None,
        inspection: bool = False,
        retain_sequential_link: Callable[[object], bool] | None = None,
        admit_retained_link: Callable[[], None] | None = None,
        use_ready_link: bool = False,
    ) -> list[tuple[object, object]]:
        assert inspection and use_ready_link
        assert retain_sequential_link is None
        preflight_started.set()
        await finish_preflight.wait()
        for _target, _side in targets:
            check(coordinator, controller)
        return []

    monkeypatch.setattr(services, "_preflight_each", paused_preflight)
    service_task = asyncio.create_task(
        hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": "bed", "control": "back_up", "duration": 1},
            blocking=True,
        )
    )
    await preflight_started.wait()
    stop_epoch = scheduler.request_stop()
    scheduler.finish_stop(stop_epoch)
    finish_preflight.set()
    await service_task

    assert stop_epoch == 1
    assert observed_stop_epochs == [0]
    controller.hold_control.assert_not_awaited()


async def test_hold_control_lists_valid_controls_before_any_write(
    hass: HomeAssistant, resolve
) -> None:
    first, first_controller = target(held_control_options=("head_up", "flat"))
    second, second_controller = target(name="Other", held_control_options=("head_up",))
    select(resolve, (first, first_controller), (second, second_controller))
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "hold_control",
            {"device_id": ["bed", "other"], "control": "flat", "duration": 1}, blocking=True,
        )
    assert raised.value.translation_key == "held_control_not_supported"
    assert raised.value.translation_placeholders == {
        "device_name": "Other", "control": "flat", "valid_controls": "head_up",
    }
    first_controller.hold_control.assert_not_awaited()


async def test_hold_control_rejects_a_bed_without_held_controls(
    hass: HomeAssistant, resolve
) -> None:
    select(resolve, target())
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "hold_control",
            {"device_id": "bed", "control": "flat", "duration": 1}, blocking=True,
        )
    assert raised.value.translation_key == "held_controls_not_supported"


async def test_hold_control_profile_constraint_becomes_validation_error(
    hass: HomeAssistant, resolve
) -> None:
    coordinator, controller = target(
        held_control_options=("wave_up",),
        validate_hold_control=MagicMock(side_effect=ValueError("needs active massage")),
    )
    select(resolve, (coordinator, controller))
    with pytest.raises(ServiceValidationError, match="needs active massage"):
        await hass.services.async_call(
            DOMAIN, "hold_control",
            {"device_id": "bed", "control": "wave_up", "duration": 1}, blocking=True,
        )
    controller.hold_control.assert_not_awaited()


@pytest.mark.parametrize(
    ("status_ready", "lock_mask", "message"),
    [
        (False, 0, "valid status frame"),
        (True, 0x01, "locked on the bed"),
    ],
)
async def test_ahf_hold_control_preflights_status_and_lock_before_writes(
    hass: HomeAssistant,
    resolve,
    status_ready: bool,
    lock_mask: int,
    message: str,
) -> None:
    """The existing generic service rejects unsafe AHF holds before dispatch."""
    runtime = SimpleNamespace(
        client=SimpleNamespace(is_connected=True),
        address="AA:BB:CC:DD:EE:39",
        motor_count=2,
        motor_pulse_count=10,
        motor_pulse_delay_ms=100,
        _cancel_command=asyncio.Event(),
    )
    runtime.cancel_command = runtime._cancel_command
    controller = TiMOTIONAhfController(runtime)
    controller._status_ready = status_ready
    controller._feature_mask = lock_mask
    coordinator, _ = target(BED_TYPE_TIMOTION_AHF)
    coordinator.controller_side = None
    coordinator.capability_controller = controller
    select(resolve, (coordinator, controller))

    with pytest.raises(ServiceValidationError, match=message):
        await hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": "bed", "control": "control_1_up", "duration": 0.5},
            blocking=True,
        )

    coordinator.async_execute_controller_command.assert_not_awaited()


async def test_hold_control_cannot_mix_live_session_profiles(
    hass: HomeAssistant, resolve
) -> None:
    select(
        resolve,
        target(BED_TYPE_SVANE, held_control_options=("head_up",)),
        target(held_control_options=("head_up",)),
    )
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "hold_control",
            {"device_id": ["a", "b"], "control": "head_up", "duration": 1}, blocking=True,
        )
    assert raised.value.translation_key == "mixed_profile_targets"


async def test_rename_validates_every_target_before_writing(
    hass: HomeAssistant, resolve
) -> None:
    first, first_controller = target(supports_device_rename=True)
    second, second_controller = target(
        name="Other",
        supports_device_rename=True,
        validate_device_rename=MagicMock(side_effect=ValueError("too long")),
    )
    select(resolve, (first, first_controller), (second, second_controller))
    with pytest.raises(ServiceValidationError, match="too long"):
        await hass.services.async_call(
            DOMAIN, "rename", {"device_id": ["a", "b"], "name": "Bed"}, blocking=True,
        )
    first_controller.rename_device.assert_not_awaited()


async def test_rename_rejects_unsupported_bed(hass: HomeAssistant, resolve) -> None:
    select(resolve, target())
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "rename", {"device_id": "bed", "name": "Bed"}, blocking=True,
        )
    assert raised.value.translation_key == "device_rename_not_supported"


@pytest.mark.parametrize(("service", "disconnects"), [("rename", False), ("rename", True)])
async def test_rename_disconnects_only_where_the_controller_asks(
    hass: HomeAssistant, resolve, service, disconnects
) -> None:
    coordinator, controller = target(
        BED_TYPE_LINAK, supports_device_rename=True, disconnects_after_rename=disconnects
    )
    select(resolve, (coordinator, controller))
    await hass.services.async_call(
        DOMAIN, service, {"device_id": "bed", "name": "Bedroom"}, blocking=True,
    )
    controller.rename_device.assert_awaited_once_with("Bedroom")
    assert coordinator.async_execute_controller_command.await_args.kwargs["resource"] == (
        "configuration"
    )
    assert coordinator.async_disconnect.await_count == int(disconnects)


@pytest.mark.parametrize("service", ["sync_clock"])
async def test_sync_clock_writes_through_configuration_lane(
    hass: HomeAssistant, resolve, service
) -> None:
    coordinator, controller = target(supports_clock_sync=True)
    select(resolve, (coordinator, controller))
    await hass.services.async_call(DOMAIN, service, {"device_id": "bed"}, blocking=True)
    controller.sync_clock.assert_awaited_once()
    kwargs = coordinator.async_execute_controller_command.await_args.kwargs
    assert kwargs["resource"] == "configuration" and kwargs["cancel_running"] is False


async def test_sync_clock_rejects_unsupported_bed(hass: HomeAssistant, resolve) -> None:
    select(resolve, target())
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(DOMAIN, "sync_clock", {"device_id": "bed"}, blocking=True)
    assert raised.value.translation_key == "clock_sync_not_supported"


async def test_goto_preset_duration_uses_held_recall(hass: HomeAssistant, resolve) -> None:
    coordinator, controller = target(supports_held_memory_recall=True)
    select(resolve, (coordinator, controller))
    await hass.services.async_call(
        DOMAIN, "goto_preset", {"device_id": "bed", "preset": 2, "duration": 1.5}, blocking=True,
    )
    controller.recall_memory.assert_awaited_once_with(2, hold_ms=1500)
    controller.preset_memory.assert_not_awaited()


async def test_goto_preset_duration_rejected_where_unsupported(
    hass: HomeAssistant, resolve
) -> None:
    coordinator, controller = target()
    select(resolve, (coordinator, controller))
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "goto_preset", {"device_id": "bed", "preset": 1, "duration": 1}, blocking=True,
        )
    assert raised.value.translation_key == "preset_duration_not_supported"
    controller.recall_memory.assert_not_awaited()
    await hass.services.async_call(
        DOMAIN, "goto_preset", {"device_id": "bed", "preset": 1}, blocking=True,
    )
    controller.preset_memory.assert_awaited_once_with(1)


async def test_percentage_bed_without_sliders_accepts_no_set_position_motor() -> None:
    """A direct percentage bed with no sliders never falls back to generic motors."""
    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.beds.base import BedController
    from custom_components.adjustable_bed.const import BED_TYPE_SLEEP_NUMBER

    controller = MagicMock(
        spec=BedController,
        supports_direct_position_control=True,
        reports_percentage_position=True,
        position_number_specs=(),
        requires_disconnected_transport=False,
    )
    coordinator, _ = target(BED_TYPE_SLEEP_NUMBER)
    coordinator.entry = SimpleNamespace(data={"bed_type": BED_TYPE_SLEEP_NUMBER})
    coordinator.capability_controller = controller
    coordinator.disable_angle_sensing = False
    with raises_key("invalid_motor_for_bed_type", ServiceValidationError):
        await services._set_position_plan(coordinator, coordinator, [], "back", 50)


async def test_jalon_programming_hold_is_rejected_before_an_earlier_target_moves(
    hass: HomeAssistant, resolve
) -> None:
    from custom_components.adjustable_bed.beds.keeson.jalon import JalonController
    from tests.test_controller_contract import _FactoryCoordinator

    first, first_controller = target(held_control_options=("memory_1",))
    jalon = JalonController(_FactoryCoordinator(), protocol="P3", layout="0")
    second, second_controller = target(
        bed_type="jalon", held_control_options=jalon.held_control_options,
        validate_hold_control=jalon.validate_hold_control,
    )
    select(resolve, (first, first_controller), (second, second_controller))
    with pytest.raises(ServiceValidationError, match="Save preset action"):
        await hass.services.async_call(
            DOMAIN, "hold_control",
            {"device_id": ["first", "second"], "control": "memory_1", "duration": 6},
            blocking=True,
        )
    first_controller.hold_control.assert_not_awaited()
    second_controller.hold_control.assert_not_awaited()


@pytest.mark.parametrize("slot", [2.9, True, "two", float("inf"), float("-inf"), float("nan")])
async def test_set_alarm_rejects_a_slot_that_is_not_a_whole_number(
    hass: HomeAssistant, resolve, slot
) -> None:
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False, "slot": slot}, blocking=True
        )
    assert raised.value.translation_key == "whole_number_required"


@pytest.mark.parametrize("action", ["goto_preset", "save_preset"])
async def test_memory_actions_refuse_a_fractional_slot(
    hass: HomeAssistant, resolve, action
) -> None:
    """Memory 1.7 is a mistake, not memory 1."""
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, action, {"device_id": "bed", "preset": 1.7}, blocking=True
        )
    assert raised.value.translation_key == "whole_number_required"
    resolve.assert_not_called()


def test_selector_option_keys_are_valid_translation_keys() -> None:
    import re

    selectors = json.loads((ROOT / "strings.json").read_text())["selector"]
    pattern = re.compile(r"[a-z0-9]([a-z0-9_-]*[a-z0-9])?")
    bad = {
        key: option
        for key, spec in selectors.items()
        for option in spec.get("options", {})
        if not pattern.fullmatch(option)
    }
    assert not bad

async def test_goto_preset_duration_is_validated_per_slot_for_every_target(
    hass: HomeAssistant, resolve
) -> None:
    held = target(supports_held_memory_recall=True)
    mixed = target(
        supports_held_memory_recall=True,
        supports_memory_recall_duration=lambda slot: slot == 1,
    )
    select(resolve, held, mixed)
    with raises_key("preset_duration_not_supported"):
        await hass.services.async_call(
            DOMAIN, "goto_preset", {"device_id": ["first", "second"], "preset": 2, "duration": 1},
            blocking=True,
        )
    for _, controller in (held, mixed):
        controller.recall_memory.assert_not_awaited()
