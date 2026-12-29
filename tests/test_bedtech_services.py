"""Public BedTech app routing, all-target validation and physical STOP ownership."""

import asyncio
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.bedtech.bt9000 import BT9000Controller
from custom_components.adjustable_bed.beds.bedtech.controller import BedTechController
from custom_components.adjustable_bed.beds.bedtech.services import register_services
from custom_components.adjustable_bed.command_scheduler import CommandIntent, CommandOutcome
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_MOTOR_PULSE_COUNT,
    CONF_PAIR_ID,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
)
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.services import handle_stop_all
from tests.test_bedtech_app import controller


def target(model):
    if model == "bt9000":
        bed = BT9000Controller(MagicMock())
        bed._coordinator.motor_pulse_count = 1
        bed._write_gatt_with_retry = AsyncMock()
    else:
        bed = controller(model)
    bed.write_command = AsyncMock()
    child = MagicMock(spec=AdjustableBedCoordinator)
    child.name = model
    child.bed_type = "bedtech"
    child.entry = SimpleNamespace(data={})
    child.controller_side = None
    child.capability_controller = bed
    child.stop_epoch = 0
    child.pairlink_peripheral = False

    async def execute(command, **kwargs):
        if kwargs.get("expected_stop_epoch", child.stop_epoch) == child.stop_epoch:
            await command(bed)

    child.async_execute_controller_command = AsyncMock(side_effect=execute)
    return child, bed


def pair(left, right):
    parent = MagicMock(spec=PairedBedCoordinator)
    children = {SIDE_LEFT: left, SIDE_RIGHT: right}
    parent.children = children
    parent.child_for_side.side_effect = children.get
    parent.targets_for.side_effect = lambda side: (
        list(children.items()) if side == SIDE_BOTH else [(side, children[side])]
    )
    parent.pair_cancel_generation.return_value = (0,)

    async def execute(command, *, side, **kwargs):
        for selected in children if side == SIDE_BOTH else [side]:
            await children[selected].async_execute_controller_command(command)

    parent.async_execute_controller_command = AsyncMock(side_effect=execute)
    return parent


async def call(hass, targets, action, sleeper=None, *, confirm=False):
    register_services(hass)
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=(targets, []),
    ):
        await send(hass, action, sleeper, confirm=confirm)


async def send(hass, action, sleeper=None, *, confirm=False):
    await hass.services.async_call(
        DOMAIN,
        "bedtech_app_command",
        {"device_id": ["bed"], "action": action, "confirm": confirm}
        | ({"sleeper": sleeper} if sleeper is not None else {}),
        blocking=True,
    )


def _attach(coordinator, model):
    client = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
    coordinator._client = client
    coordinator._controller = (
        BT9000Controller(coordinator) if model == "bt9000" else BedTechController(coordinator)
    )
    coordinator._position_connection_generation += 1
    coordinator._link_ready = True
    return client


@pytest.fixture
async def physical_receiver(hass) -> AsyncGenerator:
    runtimes = []

    def make(model, address="AA:BB:CC:DD:EE:01", *, connected=True):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_ADDRESS: address,
                CONF_BED_TYPE: "bedtech",
                CONF_PROTOCOL_VARIANT: model,
                CONF_MOTOR_PULSE_COUNT: 3,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        runtimes.append(coordinator)
        return coordinator, _attach(coordinator, model) if connected else None

    yield make
    for coordinator in runtimes:
        await coordinator.command_scheduler.async_shutdown()
        coordinator._cancel_disconnect_timer()


async def test_app_command_captured_before_lazy_import_cannot_outlive_stop(hass, physical_receiver):
    coordinator, client = physical_receiver("bt3000")
    importing, resume = asyncio.Event(), asyncio.Event()
    targets = [(coordinator, SIDE_BOTH)]

    async def import_modules(*_args):
        importing.set()
        await resume.wait()

    with patch("custom_components.adjustable_bed.beds.bedtech.services.async_import_modules", import_modules):
        command = asyncio.create_task(call(hass, targets, "headDown"))
        try:
            await asyncio.wait_for(importing.wait(), timeout=2)
            with patch("custom_components.adjustable_bed.services._resolve_sided_targets",
                       return_value=(targets, [])):
                await handle_stop_all(SimpleNamespace(hass=hass, data={}))
        finally:
            resume.set()
            await command
    assert coordinator.stop_epoch == 1
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("first_model", ["bt9000", "bt3000fh"])
async def test_app_stop_fans_out_even_when_an_offline_receiver_cannot_connect(
    hass, physical_receiver, first_model,
):
    offline, _ = physical_receiver(first_model, connected=False)
    live, client = physical_receiver("bt9000", "AA:BB:CC:DD:EE:02")
    connect = AsyncMock(return_value=False)
    if first_model == "bt3000fh":
        # Flat may still be running after its receiver disconnected.
        offline.position_started_at = asyncio.get_running_loop().time()
        offline.position_sides = dict.fromkeys((0, 1), offline.position_started_at)
    started, finish = asyncio.Event(), asyncio.Event()

    async def pending(*_args, **_kwargs):
        started.set()
        await finish.wait()

    client.write_gatt_char.side_effect = pending
    register_services(hass)
    live_targets = [(live, SIDE_BOTH)]
    # The two calls overlap and can finish in either order. Patch once for both.
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            side_effect=[(live_targets, []), ([(offline, SIDE_BOTH), *live_targets], [])],
        ),
        patch.object(offline, "async_ensure_connected", connect),
    ):
        move = asyncio.create_task(send(hass, "headDown"))
        await asyncio.wait_for(started.wait(), timeout=2)
        stop = asyncio.create_task(send(hass, "stop"))
        try:
            async with asyncio.timeout(2):
                while not live.stop_epoch and not stop.done():
                    await asyncio.sleep(0)
        finally:
            finish.set()
            await move
        if first_model == "bt3000fh":
            with pytest.raises(BedNotConnectedError):
                await stop
            connect.assert_awaited_once()
        else:
            await stop
            connect.assert_not_awaited()
    assert live.stop_epoch == offline.stop_epoch == 1
    client.write_gatt_char.assert_awaited_once()


@pytest.mark.parametrize("model", ["bt2000", "bt2500", "bt3000", "bt6500", "btx4", "btx5"])
async def test_single_head_movement_ends_flat_before_stop(hass, physical_receiver, model):
    coordinator, client = physical_receiver(model)
    targets = [(coordinator, SIDE_BOTH)]
    await call(hass, targets, "presetFlat")
    await call(hass, targets, "headDown")
    client.write_gatt_char.reset_mock()
    await call(hass, targets, "stop")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("replace_at", "paired"),
    [("waiting_for_writer", False), ("first_tap", False), ("waiting_for_writer", True)],
)
async def test_fh_stop_after_admission_never_taps_or_releases_on_replacement(
    hass, physical_receiver, replace_at, paired,
):
    coordinator, old = physical_receiver("bt3000fh")
    parent = coordinator
    if paired:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={**coordinator.entry.data, CONF_PAIR_ID: "bedtech-pair"},
        )
        entry.add_to_hass(hass)
        parent = SingleAddressPairedCoordinator(hass, entry, coordinator)
    targets = [(parent, SIDE_BOTH)]
    await call(hass, targets, "presetFlat", 3)
    old.write_gatt_char.reset_mock()
    replacement = None

    def replace_link():
        nonlocal replacement
        old.is_connected = False
        replacement = _attach(coordinator, "bt3000fh")

    if replace_at == "waiting_for_writer":
        async with coordinator._command_lock:
            stop = asyncio.create_task(call(hass, targets, "stop", 5))
            async with asyncio.timeout(2):
                while not (parent.stop_count(SIDE_RIGHT) if paired else coordinator.stop_epoch):
                    await asyncio.sleep(0)
            replace_link()
        with pytest.raises(PairedSideError if paired else BedNotConnectedError):
            await stop
        old.write_gatt_char.assert_not_awaited()
    else:
        old.write_gatt_char.side_effect = lambda *_args, **_kwargs: replace_link()
        with pytest.raises(BedNotConnectedError):
            await call(hass, targets, "stop", 5)
        old.write_gatt_char.assert_awaited_once()
        assert old.write_gatt_char.await_args.args[1].hex() == "6e01012494"
    assert replacement is not None
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("model", "action", "first"),
    [
        ("bt3000fh", "connectionTest", "6e01002493"),
        ("bt3000fh", "headMassageUp", "6e01004cbb"),
        ("bt9000", "connectionTest", "ee01050000000100c0"),
        ("bt9000", "rgb", "ee02050509226500c0"),
    ],
)
async def test_bedtech_multi_write_sequences_end_with_the_link(
    hass, physical_receiver, model, action, first,
):
    coordinator, old = physical_receiver(model)
    started, finish = asyncio.Event(), asyncio.Event()

    async def pending(*_args, **_kwargs):
        started.set()
        await finish.wait()

    old.write_gatt_char.side_effect = pending
    if action == "rgb":
        async def set_light(controller):
            await controller.set_light_color_with_level((9, 34, 101), 50)

        command = coordinator.async_execute_controller_command(set_light)
    else:
        command = call(hass, [(coordinator, SIDE_BOTH)], action)
    task = asyncio.create_task(command)
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        old.is_connected = False
        replacement = _attach(coordinator, model)
    finally:
        finish.set()
    with pytest.raises((ConnectionError, BedNotConnectedError)):
        await task
    old.write_gatt_char.assert_awaited_once()
    assert old.write_gatt_char.await_args.args[1].hex() == first
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "action,sleeper,expected",
    [
        ("headUp", 4, [0]),
        ("headUp", 5, [1]),
        ("footUp", 4, [0, 1]),
        ("footMassageUp", 5, [0, 1]),
        ("presetFlat", 3, [0, 1]),
    ],
)
async def test_two_receivers_apply_the_app_shared_foot_routing(hass, action, sleeper, expected):
    left, lbed = target("bt3000")
    right, rbed = target("bt3000")
    parent = pair(left, right)
    await call(hass, [(parent, SIDE_BOTH)], action, sleeper)
    assert [i for i, bed in enumerate((lbed, rbed)) if bed.write_command.await_count] == expected


async def test_shared_foot_stop_cancels_both_receivers(hass):
    left, _ = target("bt3000")
    right, _ = target("bt3000")
    parent = pair(left, right)
    await call(hass, [(parent, SIDE_BOTH)], "stop", 5)
    parent.async_stop_command.assert_awaited_once_with(side=SIDE_BOTH)
    parent.async_execute_controller_command.assert_not_awaited()


@pytest.mark.parametrize(
    ("sleeper", "interrupt"),
    [
        (4, ["6e01002493"] * 2),
        (5, ["6e01012494"] * 2),
        (3, ["6e01002493", "6e01012494"] * 2),
    ],
)
async def test_standalone_fh_stop_uses_selected_preset_banks(hass, sleeper, interrupt):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
            CONF_BED_TYPE: "bedtech",
            CONF_PROTOCOL_VARIANT: "bt3000fh",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = MagicMock(is_connected=True)
    client.write_gatt_char = AsyncMock()
    coordinator._client = client
    coordinator._controller = BedTechController(coordinator)
    coordinator._link_ready = True
    targets = [(coordinator, SIDE_BOTH)]
    scheduler = coordinator.command_scheduler
    started = asyncio.Event()

    async def active(context):
        started.set()
        await context.cancel_event.wait()

    try:
        await call(hass, targets, "presetFlat", 3)
        client.write_gatt_char.assert_awaited_once()
        client.write_gatt_char.reset_mock()
        running = await scheduler.enqueue(CommandIntent(active))
        await asyncio.wait_for(started.wait(), timeout=2)
        queued_operation = AsyncMock()
        queued = await scheduler.enqueue(CommandIntent(queued_operation, cancel_running=False))
        epoch = coordinator.stop_epoch
        await call(hass, targets, "stop", sleeper)
        await running.future
        assert running.outcome is queued.outcome is CommandOutcome.STOPPED
        queued_operation.assert_not_awaited()
        assert coordinator.stop_epoch == epoch + 1
        assert [args.args[1].hex() for args in client.write_gatt_char.await_args_list] == [
            *interrupt, "6e01006edd",
        ]
    finally:
        await scheduler.async_shutdown()
        coordinator._cancel_disconnect_timer()


async def test_child_target_cannot_expand_to_other_receiver(hass):
    left, lbed = target("bt3000")
    right, rbed = target("bt3000")
    parent = pair(left, right)
    with pytest.raises(ServiceValidationError, match="other side"):
        await call(hass, [(parent, SIDE_LEFT)], "footUp", 4)
    lbed.write_command.assert_not_awaited()
    rbed.write_command.assert_not_awaited()


@pytest.mark.parametrize(
    "action,model", [("lightToggle", "bt2500"), ("presetTV", "btx4"), ("headMassageDown", "btx4fh")]
)
async def test_no_target_writes_if_any_model_or_routed_action_is_unsupported(hass, action, model):
    first, bed1 = target("bt3000fh")
    second, bed2 = target(model)
    with pytest.raises(ServiceValidationError):
        await call(hass, [(first, SIDE_BOTH), (second, SIDE_BOTH)], action)
    bed1.write_command.assert_not_awaited()
    bed2.write_command.assert_not_awaited()


async def test_standalone_fh_right_memory_keeps_bank_zero(hass):
    child, bed = target("bt3000fh")
    await call(hass, [(child, SIDE_BOTH)], "memory1Save", 5, confirm=True)
    assert bed.write_command.await_args.args[0].hex() == "6e01002b9a"


async def test_standalone_fh_right_head_and_light_use_distinct_banks(hass):
    child, bed = target("bt3000fh")
    await call(hass, [(child, SIDE_BOTH)], "headUp", 5)
    await call(hass, [(child, SIDE_BOTH)], "lightToggle", 5)
    assert [args.args[0].hex() for args in bed.write_command.await_args_list] == [
        "6e01012494",
        "6e01003cab",
    ]


async def test_later_target_stop_during_preflight_prevents_its_dispatch(hass):
    first, _ = target("bt3000")
    second, bed = target("bt3000")

    async def stop_later(command, **kwargs):
        second.stop_epoch += 1

    first.async_execute_controller_command.side_effect = stop_later
    await call(hass, [(first, SIDE_BOTH), (second, SIDE_BOTH)], "headUp", 1)
    bed.write_command.assert_not_awaited()


async def test_connection_test_cannot_move_first_head_from_a_right_request(hass):
    child, bed = target("bt3000fh")
    with pytest.raises(ServiceValidationError, match="left head"):
        await call(hass, [(child, SIDE_BOTH)], "connectionTest", 5)
    bed.write_command.assert_not_awaited()


@pytest.mark.parametrize("sleeper,expected", [(None, [0]), (2, [1]), (3, [0, 1])])
async def test_bt9000_stock_default_and_explicit_split_targets(hass, sleeper, expected):
    left, lbed = target("bt9000")
    right, rbed = target("bt9000")
    await call(hass, [(pair(left, right), SIDE_BOTH)], "footUp", sleeper)
    assert [i for i, bed in enumerate((lbed, rbed)) if bed._write_gatt_with_retry.await_count] == expected
    for i in expected:
        assert (lbed, rbed)[i]._write_gatt_with_retry.await_args.args[1].hex() == "ee01050000000400c0"


async def test_bt9000_default_never_falls_back_to_an_assigned_right_side(hass):
    left, lbed = target("bt9000")
    right, rbed = target("bt9000")
    parent = pair(left, right)
    del parent.children[SIDE_LEFT]
    with pytest.raises(ServiceValidationError):
        await call(hass, [(parent, SIDE_BOTH)], "headUp")
    lbed._write_gatt_with_retry.assert_not_awaited()
    rbed._write_gatt_with_retry.assert_not_awaited()


@pytest.mark.parametrize(
    "target_side,sleeper,left_assigned,expected",
    [
        (SIDE_BOTH, None, True, SIDE_BOTH),
        (SIDE_BOTH, None, False, SIDE_BOTH),
        (SIDE_BOTH, 2, True, SIDE_RIGHT),
        (SIDE_RIGHT, None, True, SIDE_RIGHT),
    ],
)
async def test_bt9000_stop_defaults_to_all_assigned_receivers(
    hass, target_side, sleeper, left_assigned, expected,
):
    left, lbed = target("bt9000")
    right, rbed = target("bt9000")
    parent = pair(left, right)
    if not left_assigned:
        del parent.children[SIDE_LEFT]
    await call(hass, [(parent, target_side)], "stop", sleeper)
    parent.async_stop_command.assert_awaited_once_with(side=expected)
    parent.async_execute_controller_command.assert_not_awaited()
    lbed._write_gatt_with_retry.assert_not_awaited()
    rbed._write_gatt_with_retry.assert_not_awaited()


@pytest.mark.parametrize("model", ["bt3000", "bt9000"])
async def test_bedtech_memory_save_requires_confirmation_before_command_admission(hass, model):
    child, bed = target(model)
    with pytest.raises(ServiceValidationError):
        await call(hass, [(child, SIDE_BOTH)], "memory1Save")
    child.async_execute_controller_command.assert_not_awaited()
    await call(hass, [(child, SIDE_BOTH)], "memory1Save", confirm=True)
    assert bed.write_command.await_args.args[0].hex() == (
        "ee02050605000000c0" if model == "bt9000" else "6e01002b9a"
    )


@pytest.mark.parametrize("left_assigned", [True, False])
async def test_bt9000_parent_audio_selects_first_assigned_receiver(hass, left_assigned):
    left, lbed = target("bt9000")
    right, rbed = target("bt9000")
    parent = pair(left, right)
    if not left_assigned:
        del parent.children[SIDE_LEFT]
    await call(hass, [(parent, SIDE_BOTH)], "audio_previous")
    sent, idle = (lbed, rbed) if left_assigned else (rbed, lbed)
    assert sent.write_command.await_args.args[0].hex() == "ee01050000000f00c0"
    idle.write_command.assert_not_awaited()
