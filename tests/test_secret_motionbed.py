"""Exercise Secret Motion Bed's sealed traffic through the HA controller and pair."""

from __future__ import annotations

import asyncio
import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components.button import DATA_COMPONENT
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _build_paired_children
from custom_components.adjustable_bed.beds.secret_motionbed import SecretMotionBedController
from custom_components.adjustable_bed.button import PairedBedCombinedButton
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_SECRET_MOTIONBED,
    CONF_BED_TYPE,
    CONF_SECRET_MOTIONBED_RECEIVER,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import secret_motionbed as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from tests.form_helpers import NEW_BED_ROUTES, form_fields, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info

VECTORS = json.loads(Path(__file__).with_name("fixtures").joinpath("secret_motionbed_vectors.json").read_text())
TX = {action: bytes.fromhex(frame) for action, frame in VECTORS["tx"].items()}
ADDRESS = "AA:BB:CC:DD:EE:71"
SECOND = "AA:BB:CC:DD:EE:72"
BUSY = bytes.fromhex("2a 40 00 01 03 01 09")
INIT_REPLY = bytes.fromhex("2a 00 00 05 81")


def entry_data(address=ADDRESS, confirmed=None):
    return {
        CONF_ADDRESS: address,
        CONF_BED_TYPE: BED_TYPE_SECRET_MOTIONBED,
        CONF_SECRET_MOTIONBED_RECEIVER: confirmed if confirmed is not None else address,
    }


def test_sealed_transmit_vectors():
    assert TX["init"] == app.INIT
    assert TX["stop"] == app.STOP
    assert dict(zip(("head_up", "head_down", "foot_up", "foot_down"), app.MOVES.values(), strict=True)) == {
        name: TX[name] for name in ("head_up", "head_down", "foot_up", "foot_down")
    }
    assert {name: TX[name] for name in ("flat", "zero_g", "anti_snore")} == app.PRESETS
    # The stock Android writes the standard CCCD value. Bleak handles it after
    # the controller qualifies the exact characteristic and descriptor.
    assert TX["cccd"] == b"\x01\x00"


@pytest.mark.parametrize("name, uuids", [("Smartbed71", []), ("Shared UART", [app.SERVICE])])
def test_shared_discovery_only_offers_explicit_app(name, uuids):
    result = detect_bed_type_detailed(_make_service_info(name=name, service_uuids=uuids))
    assert result.bed_type != BED_TYPE_SECRET_MOTIONBED
    assert BED_TYPE_SECRET_MOTIONBED in result.ambiguous_types


def test_setup_requires_per_address_confirmation(hass):
    data = entry_data(confirmed=SECOND)
    profile = setup_profile_for(data)
    assert profile is not None
    assert profile.errors(data, FlowContext(hass)) == {CONF_SECRET_MOTIONBED_RECEIVER: "secret_motionbed_confirm_receiver"}
    confirmed = entry_data(confirmed=ADDRESS.lower())
    assert profile.errors(confirmed, FlowContext(hass)) == {}
    assert profile.settled(confirmed)["motor_count"] == 2


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_setup_app_route_requires_the_receivers_address(hass, route):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name="Smartbed71", address=ADDRESS)
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, route, BED_TYPE_SECRET_MOTIONBED, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    assert CONF_SECRET_MOTIONBED_RECEIVER in form_fields(form["data_schema"])
    wrong = await flow.async_step_profile_questions({CONF_SECRET_MOTIONBED_RECEIVER: SECOND})
    assert wrong["errors"] == {CONF_SECRET_MOTIONBED_RECEIVER: "secret_motionbed_confirm_receiver"}
    confirmed = await flow.async_step_profile_questions({CONF_SECRET_MOTIONBED_RECEIVER: ADDRESS})
    assert confirmed["step_id"] == "finish_settings"
    settings = form_fields(confirmed["data_schema"])
    assert not {"motor_count", "has_massage", "has_light"} & settings.keys()


class FakeReceiver:
    def __init__(self, address=ADDRESS, *, outbound=None):
        self.writer = SimpleNamespace(
            uuid=app.WRITE, handle=2, properties=["write-without-response"],
            max_write_without_response_size=20,
        )
        self.notifier = SimpleNamespace(
            uuid=app.NOTIFY, handle=3, properties=["notify"],
            descriptors=[SimpleNamespace(uuid=app.CCCD, handle=4)],
        )
        self.service = SimpleNamespace(uuid=app.SERVICE, characteristics=[self.writer, self.notifier])
        self.client = MagicMock(address=address, is_connected=True, services=[self.service])
        self.client.start_notify = AsyncMock()
        self.client.stop_notify = AsyncMock()
        async def disconnect():
            self.client.is_connected = False

        self.client.disconnect = AsyncMock(side_effect=disconnect)
        self.client.write_gatt_char = AsyncMock(side_effect=self.write)
        self.replies = {TX["init"]: INIT_REPLY, TX["stop"]: TX["stop"]}
        self.outbound = outbound if outbound is not None else []

    async def write(self, char, frame, *, response):
        assert char is self.writer
        assert response is False
        self.outbound.append((self.client.address, frame))
        if (reply := self.replies.get(frame)) is not None:
            self.emit(reply)

    def emit(self, frame):
        assert self.client.start_notify.await_args.args[0] is self.notifier
        self.client.start_notify.await_args.args[1](self.notifier, bytearray(frame))

    @property
    def writes(self):
        return [args.args[1] for args in self.client.write_gatt_char.await_args_list]


async def attach(coord, receiver):
    coord._client = receiver.client
    control = await create_controller(coord, BED_TYPE_SECRET_MOTIONBED, "auto", receiver.client)
    assert isinstance(control, SecretMotionBedController)
    coord._controller = control
    return control


async def single(hass, receiver, *, confirmed=None):
    entry = MockConfigEntry(domain=DOMAIN, data=entry_data(confirmed=confirmed))
    entry.add_to_hass(hass)
    coord = AdjustableBedCoordinator(hass, entry)
    return coord, await attach(coord, receiver)


async def pair(hass, left, right):
    entry = MockConfigEntry(
        domain=DOMAIN, data=build_pair_entry_data(entry_data(), entry_data(SECOND), name="Secret"),
    )
    entry.add_to_hass(hass)
    children = _build_paired_children(hass, entry)
    controls = (await attach(children["left"], left), await attach(children["right"], right))
    bed = PairedBedCoordinator(hass, entry, children, connection_mode=PAIR_CONNECTION_MODE_CONCURRENT)
    return bed, children, controls


@pytest.mark.parametrize("failure", ["address", "client", "service", "write", "notify", "cccd", "size", "subscribe"])
async def test_no_write_before_receiver_and_gatt_admission(hass, failure):
    rx = FakeReceiver(SECOND if failure == "client" else ADDRESS)
    coord, control = await single(hass, rx, confirmed=SECOND if failure == "address" else None)
    if failure == "service":
        rx.service.uuid = app.WRITE
    elif failure == "write":
        rx.writer.properties = ["write"]
    elif failure == "notify":
        rx.notifier.properties = ["indicate"]
    elif failure == "cccd":
        rx.notifier.descriptors = []
    elif failure == "size":
        rx.writer.max_write_without_response_size = 14
    elif failure == "subscribe":
        rx.client.start_notify.side_effect = BleakError("subscribe failed")
    try:
        with pytest.raises((BedNotConnectedError, BleakError)):
            await control.start_notify()
        with pytest.raises(BedNotConnectedError):
            await control.preset_flat()
        rx.client.write_gatt_char.assert_not_awaited()
    finally:
        await coord.async_shutdown()


@pytest.mark.parametrize("vector", VECTORS["rx"], ids=lambda row: row["id"])
async def test_sealed_rx_predicates(hass, vector):
    rx = FakeReceiver()
    coord, control = await single(hass, rx)
    control._primary = vector["inputs"]["primary"]
    frame = bytes.fromhex(vector["bytes"])
    expected = vector["expected_events"]
    state = vector["inputs"]["state"]
    try:
        with virtual_clock() as clock:
            if state == "INITIALIZING":
                rx.replies[TX["init"]] = frame
                if "ready" in expected:
                    await control.start_notify()
                    assert rx.writes == [TX["init"]]
                    assert clock.now == pytest.approx(app.INIT_DELAY_S)
                else:
                    with pytest.raises(BedNotConnectedError):
                        await control.start_notify()
                    assert rx.writes == [TX["init"]] * app.INIT_ATTEMPTS
                    assert clock.now == pytest.approx(app.INIT_DELAY_S + app.INIT_ATTEMPTS * app.INIT_WAIT_S)
                return
            await control.start_notify()
            rx.client.write_gatt_char.reset_mock()
            if vector["id"].startswith("stop-"):
                rx.replies[TX["stop"]] = frame
                await control.stop_all()
                assert rx.writes == [TX["stop"]] * (1 if "stop_ack" in expected else 2)
            elif vector["inputs"]["last_preset"]:
                if vector["inputs"]["already_retried"]:
                    rx.replies[TX["flat"]] = BUSY

                    original = rx.client.write_gatt_char.side_effect

                    async def busy_again(char, value, *, response):
                        await original(char, value, response=response)
                        if value == TX["flat"]:
                            rx.emit(frame)

                    rx.client.write_gatt_char.side_effect = busy_again
                else:
                    rx.replies[TX["flat"]] = frame
                before = clock.now
                await control.preset_flat()
                assert rx.writes == [TX["flat"]] * (
                    2 if set(expected) & {"reserve_retry_700ms", "busy_again"} else 1
                )
                assert clock.now - before == pytest.approx(app.BUSY_RETRY_S if control._primary else 0)
            else:
                rx.emit(frame)
                assert rx.writes == []
                assert await control.async_validate_linked_readiness() is None
    finally:
        await coord.async_shutdown()


async def test_hold_cadence_and_release_on_cancel(hass):
    rx = FakeReceiver()
    coord, control = await single(hass, rx)
    try:
        with virtual_clock() as clock:
            await control.start_notify()
            points = []
            original = rx.client.write_gatt_char.side_effect
            start = clock.now

            async def write(char, frame, *, response):
                points.append((round((clock.now - start) * 1000), frame))
                await original(char, frame, response=response)
                if len(points) == 3:
                    coord.cancel_command.set()

            rx.client.write_gatt_char.side_effect = write
            with pytest.raises(asyncio.CancelledError):
                await control.hold_control("legs_up", 2_000)
            assert points == [
                (0, TX["foot_up"]), (300, TX["foot_up"]), (600, TX["foot_up"]), (600, TX["stop"]),
            ]
    finally:
        await coord.async_shutdown()


async def test_pending_busy_retry_cannot_write_after_disconnect(hass):
    rx = FakeReceiver()
    coord, control = await single(hass, rx)
    try:
        with virtual_clock():
            await control.start_notify()
            rx.replies[TX["flat"]] = BUSY
            old_notify = rx.client.start_notify.await_args.args[1]
            replacement = FakeReceiver()

            async def swap_link():
                await asyncio.sleep(0.1)
                control.on_disconnect()
                coord._client = replacement.client
                await control.start_notify()
                old_notify(rx.notifier, bytearray(BUSY))

            swapping = asyncio.create_task(swap_link())
            with pytest.raises(BedNotConnectedError):
                await control.preset_flat()
            await swapping
            assert rx.writes == [TX["init"], TX["flat"]]
            assert replacement.writes == [TX["init"]]
    finally:
        await coord.async_shutdown()


@pytest.mark.parametrize("vector", VECTORS["routing"], ids=lambda row: row["id"])
async def test_frozen_routes_through_pair(hass, vector):
    outbound = []
    left, right = FakeReceiver(outbound=outbound), FakeReceiver(SECOND, outbound=outbound)
    target, children, controls = await pair(hass, left, right)
    side = {"FIRST": "left", "SECOND": "right", "BOTH": "both"}[vector["inputs"]["target"]]
    second_ready = vector["inputs"]["second_ready"]
    action = vector["inputs"]["action"]
    try:
        with virtual_clock(), ExitStack() as patches:
            await controls[0].start_notify()
            if second_ready:
                await controls[1].start_notify()
                # Only primary notices the echo. The ready second link still retries.
                assert not controls[1]._primary
            else:
                right.client.is_connected = False
            for child, ready in zip(children.values(), (True, second_ready), strict=True):
                patches.enter_context(patch.object(child, "async_ensure_connected", AsyncMock(return_value=ready)))
            outbound.clear()

            if action == "stop":
                await target.async_stop_command(side=side)
                first_round = outbound[:len(vector["expected_links"])]
                assert first_round == [
                    ({"first": ADDRESS, "second": SECOND}[link], TX["stop"])
                    for link in vector["expected_links"]
                ]
                assert outbound[len(first_round):] == (
                    [(SECOND, TX["stop"])] if second_ready and side != "left" else []
                )
            elif not second_ready:
                # Never promote right-only movement to the left receiver on a lost link.
                with pytest.raises((BedNotConnectedError, PairedSideError)):
                    await target.async_execute_controller_command(
                        lambda ctrl: ctrl.hold_control("back_up", 100), side=side,
                    )
                assert outbound == []
            else:
                await target.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("back_up", 100), side=side,
                )
                assert [address for address, frame in outbound if frame == TX["head_up"]] == [
                    {"first": ADDRESS, "second": SECOND}[link] for link in vector["expected_links"]
                ]
    finally:
        await target.async_shutdown()


async def test_both_presets_retry_once_on_primary_busy(hass):
    outbound = []
    left, right = FakeReceiver(outbound=outbound), FakeReceiver(SECOND, outbound=outbound)
    target, children, controls = await pair(hass, left, right)
    left.replies[TX["zero_g"]] = BUSY
    right.replies[TX["zero_g"]] = BUSY
    try:
        with virtual_clock(), ExitStack() as patches:
            for child, control in zip(children.values(), controls, strict=True):
                await control.start_notify()
                patches.enter_context(patch.object(child, "async_ensure_connected", AsyncMock(return_value=True)))
            outbound.clear()
            await target.async_execute_controller_command(lambda ctrl: ctrl.preset_zero_g())
            assert outbound == [(SECOND, TX["zero_g"]), (ADDRESS, TX["zero_g"])] * 2
    finally:
        await target.async_shutdown()


async def test_explicit_stop_preempts_a_queued_preset_retry(hass):
    rx = FakeReceiver()
    coord, control = await single(hass, rx)
    rx.replies[TX["flat"]] = BUSY
    try:
        with virtual_clock(), patch.object(coord, "async_ensure_connected", AsyncMock(return_value=True)):
            await control.start_notify()
            rx.outbound.clear()
            preset = asyncio.create_task(coord.async_execute_controller_command(lambda ctrl: ctrl.preset_flat()))
            await asyncio.sleep(0.1)
            assert rx.outbound == [(ADDRESS, TX["flat"])]
            await coord.async_stop_command()
            await preset
            assert rx.outbound[1:]
            assert all(frame == TX["stop"] for _, frame in rx.outbound[1:])
    finally:
        await coord.async_shutdown()


@pytest.mark.parametrize(
    ("operation", "drop_side"),
    [
        ("timed_move", "left"), ("timed_move", "right"),
        ("busy_flat", "left"), ("busy_flat", "right"),
        ("no_busy_flat", "left"), ("no_busy_flat", "right"),
        ("queued_refresh", "left"), ("right_hold", "left"),
    ],
)
async def test_registered_action_stays_on_admitted_links(hass, operation, drop_side):
    outbound = []
    receivers = {
        "left": FakeReceiver(outbound=outbound),
        "right": FakeReceiver(SECOND, outbound=outbound),
    }
    target, children, controls = await pair(hass, *receivers.values())
    side = "right" if drop_side == "left" else "left"
    survivor = receivers[side]
    dropped = receivers[drop_side]
    moving = operation in ("timed_move", "queued_refresh", "right_hold")
    frame = TX["foot_up"] if moving else TX["flat"]
    if operation == "busy_flat":
        receivers["left"].replies[frame] = BUSY

    target.entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[target.entry.entry_id] = target
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=target.entry.entry_id, identifiers={(DOMAIN, target.pair_id)},
    )
    if moving:
        await async_register_services(hass)
        domain = DOMAIN
        if operation == "right_hold":
            service = "hold_control"
            data = {"device_id": [device.id], "side": "right", "control": "legs_up", "duration": 0.8}
        else:
            service = "timed_move"
            data = {"device_id": [device.id], "motor": "legs", "direction": "up", "duration_ms": 1200}
    else:
        assert await async_setup_component(hass, "button", {})
        buttons = hass.data[DATA_COMPONENT]
        assert await buttons.async_setup_entry(target.entry)
        flat = next(
            entity for entity in buttons.entities
            if isinstance(entity, PairedBedCombinedButton) and entity.entity_description.key == "preset_flat"
        )
        domain, service = "button", "press"
        data = {"entity_id": flat.entity_id}

    try:
        with virtual_clock() as clock, ExitStack() as patches:
            for child, control in zip(children.values(), controls, strict=True):
                await control.start_notify()
                child._link_ready = True
                patches.enter_context(patch.object(child, "async_ensure_connected", AsyncMock(return_value=True)))
            outbound.clear()

            stop_times = []
            original_write = survivor.client.write_gatt_char.side_effect

            async def write(char, packet, *, response):
                if packet == TX["stop"]:
                    stop_times.append(clock.now)
                await original_write(char, packet, response=response)

            survivor.client.write_gatt_char.side_effect = write
            action = asyncio.create_task(hass.services.async_call(domain, service, data, blocking=True))
            await asyncio.sleep(0.1)
            initial = [(SECOND, frame)]
            if operation != "right_hold":
                initial.append((ADDRESS, frame))
            assert outbound == initial

            if operation == "queued_refresh":
                # The second right refresh has passed the ordered writer but
                # is still queued on its GATT lane. The left callback is delayed.
                async with controls[1].ble_lock:
                    await asyncio.sleep(0.3)
                    assert outbound == initial
                    lost_at = clock.now
                    dropped.client.is_connected = False
                await asyncio.sleep(0.01)
                assert stop_times == [pytest.approx(lost_at)]
            else:
                lost_at = clock.now
                dropped.client.is_connected = False
            children[drop_side]._on_disconnect(dropped.client)
            error = (await asyncio.gather(action, return_exceptions=True))[0]

            stops = [(survivor.client.address, TX["stop"])] * (1 if side == "left" else 2)
            if operation == "right_hold":
                assert error is None
                assert outbound == [(SECOND, frame)] * 3 + stops
            else:
                assert isinstance(error, PairedSideError)
                assert outbound == initial + stops
                assert stop_times[0] == pytest.approx(lost_at)
    finally:
        await target.async_shutdown()


async def test_failed_secondary_explicit_stop_still_attempts_primary(hass):
    outbound = []
    left, right = FakeReceiver(outbound=outbound), FakeReceiver(SECOND, outbound=outbound)
    target, _, controls = await pair(hass, left, right)
    try:
        with virtual_clock():
            for control in controls:
                await control.start_notify()
            outbound.clear()

            async def reject(char, frame, *, response):
                await right.write(char, frame, response=response)
                raise BleakError("simulated rejection")

            right.client.write_gatt_char.side_effect = reject
            with pytest.raises(PairedSideError):
                await target.async_stop_command(side="right")
            assert outbound == [(SECOND, TX["stop"]), (ADDRESS, TX["stop"]), (SECOND, TX["stop"])]
    finally:
        await target.async_shutdown()
