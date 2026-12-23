"""Air-Pedic setup, addressing and physical-session boundaries."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import command_scheduler
from custom_components.adjustable_bed.beds.air_pedic.services import register_services
from custom_components.adjustable_bed.codec import air_pedic as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles.air_pedic import BASES, PROFILES, base_frame, route
from scripts import wire_inputs, wire_snapshot
from tests.state_helpers import massage_levels
from tests.test_detection import _make_service_info
from tests.test_personal_comfort import make


@pytest.fixture
async def clock():
    with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
        yield


async def receiver(hass, variant):
    _, c = make()
    c.hass = hass
    c.client.address = c.address = "AA:BB:CC:DD:EE:01"
    c.bed_type = "air_pedic"
    c.entry.data = {"bed_type": "air_pedic", "protocol_variant": variant, "address": c.address}
    _, layout = wire_inputs.case(f"air_pedic:{variant}{'2' if variant.endswith('anm') else ''}")
    c.client.services = wire_snapshot.FakeServices(layout)
    c.client._connected_device = None
    ctrl = await create_controller(c, "air_pedic", variant, c.client)
    c.controller = c.capability_controller = ctrl
    return ctrl, c


@pytest.mark.parametrize(
    ("name", "variant"),
    [
        ("aNm5", "anm"),
        ("RAS", "ras"),
        ("Reverie7", "reverie"),
        ("RPLC", "reverie"),
        ("REV 3", "rev"),
        (" REV", None),
        ("RA", None),
    ],
)
def test_named_candidates(name, variant):
    assert route(name) == variant
    result = detect_bed_type_detailed(_make_service_info(name))
    assert ("air_pedic" in [result.bed_type, *(result.ambiguous_types or ())]) == bool(variant)


@pytest.mark.parametrize("variant", PROFILES)
async def test_native_setup_and_factory(hass, variant):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._manual_data = {"bed_type": "air_pedic"}
    first = await flow.async_step_profile_questions()
    schema = first["data_schema"]
    assert schema is not None
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions(schema({"protocol_variant": variant}))
    data = finish.call_args.args[0]
    assert data["protocol_variant"] == variant
    assert data["has_massage"] == (variant in BASES)
    assert data["disable_angle_sensing"] is True
    ctrl, c = await receiver(hass, variant)
    assert ctrl.profile is PROFILES[variant]
    assert ctrl.supports_motor_control == (variant in BASES)
    assert ctrl.has_lumbar_support == (variant == "rev_lumbar")
    left = c.entry.data
    right = {**left, "address": "AA:BB:CC:DD:EE:02"}
    if variant in BASES:
        assert build_pair_entry_data(left, right, name="Pair")
    with pytest.raises((ValueError, ServiceValidationError)):
        build_pair_entry_data(
            left, {**right, "protocol_variant": "ras" if variant in BASES else variant}, name="Pair"
        )


async def test_refuse_address_and_service_mismatch(hass, clock):
    ctrl, c = await receiver(hass, "rev")
    c.client.address = "AA:BB:CC:DD:EE:02"
    with pytest.raises(ConnectionError):
        await ctrl.start_notify()
    c.client.address = c.address
    c.client.services = wire_snapshot.FakeServices(wire_inputs.case("air_pedic:reverie")[1])
    with pytest.raises(ServiceValidationError):
        await ctrl.start_notify()
    c.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("replacement", [True, False])
async def test_stop_settles_only_on_original_link(hass, clock, replacement):
    ctrl, c = await receiver(hass, "rev_lumbar")
    original = c.client

    async def cancel(_char, packet, **_kwargs):
        if packet == b"\x01":
            c.cancel_command.set()
            if replacement:
                c.client = MagicMock(address=c.address)

    original.write_gatt_char.side_effect = cancel
    with pytest.raises(ConnectionError if replacement else asyncio.CancelledError):
        await ctrl.hold_control("lumbar_up", 1000)
    assert [
        (call.args[0].uuid[:8], call.args[1]) for call in original.write_gatt_char.await_args_list
    ] == [("db801020", b"\x01"), *([] if replacement else [("db801020", b"\x00")])]
    if replacement:
        c.client.write_gatt_char.assert_not_called()


async def full_body(ctrl, step):
    button = next(b for b in ctrl.controller_button_specs if b.key == f"air_pedic_full_{step}")
    await button.press_fn(ctrl)


@pytest.mark.parametrize("variant", sorted(BASES))
@pytest.mark.parametrize(("step", "level"), [(1, 2), (2, 5), (3, 8), (4, 10)])
async def test_full_body_sets_both_zones_for_the_next_adjustment(hass, clock, variant, step, level):
    ctrl, c = await receiver(hass, variant)
    await full_body(ctrl, step)
    assert massage_levels(c.controller_state, "head", "foot") == {"head": level, "foot": level}
    await ctrl.massage_head_up()
    await ctrl.massage_foot_down()
    assert [
        (call.args[0].uuid, call.args[1]) for call in c.client.write_gatt_char.await_args_list
    ] == [
        base_frame(ctrl.profile, f"full_{step}"),
        base_frame(ctrl.profile, "massage_head", min(level + 1, 10)),
        base_frame(ctrl.profile, "massage_foot", level - 1),
    ]


async def test_failed_full_body_write_keeps_independent_levels(hass, clock):
    ctrl, c = await receiver(hass, "rev")
    await ctrl.set_massage_intensity("head", 3)
    await ctrl.set_massage_intensity("foot", 8)
    c.client.write_gatt_char.side_effect = RuntimeError("refused")
    with pytest.raises(RuntimeError, match="refused"):
        await full_body(ctrl, 4)
    c.client.write_gatt_char.side_effect = None
    assert massage_levels(c.controller_state, "head", "foot") == {"head": 3, "foot": 8}
    await ctrl.massage_head_up()
    await ctrl.massage_foot_down()
    assert massage_levels(c.controller_state, "head", "foot") == {"head": 4, "foot": 7}


@pytest.mark.parametrize("disconnect", [False, True])
async def test_interruption_after_full_body_delivery_retains_levels(hass, clock, disconnect):
    ctrl, c = await receiver(hass, "rev")

    async def interrupt(_char, _frame, **_kwargs):
        if disconnect:
            c.client.is_connected = False
        else:
            c.cancel_command.set()

    c.client.write_gatt_char.side_effect = interrupt
    context = command_scheduler.CommandContext(
        scheduler_token=object(),
        cancel_event=c.cancel_command,
        admitted_stop_epoch=0,
        intent_id="air-pedic",
        kind=command_scheduler.CommandKind.COMMAND,
        group_id=None,
        resources=frozenset(),
    )
    with (
        command_scheduler._CURRENT_COMMAND_CONTEXT.set(context),
        pytest.raises(ConnectionError if disconnect else asyncio.CancelledError),
    ):
        await full_body(ctrl, 4)
    assert massage_levels(c.controller_state, "head", "foot") == {"head": 10, "foot": 10}
    new_ctrl, new_c = await receiver(hass, "rev")
    await new_ctrl.massage_head_down()
    assert new_c.client.write_gatt_char.await_args.args[1] == bytes([90])
    await new_ctrl.massage_foot_down()
    assert new_c.client.write_gatt_char.await_args.args[1] == bytes([90])


async def test_silent_test_releases_without_reversing(hass, clock):
    ctrl, c = await receiver(hass, "rev")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(TimeoutError):
        await ctrl.identify()
    assert [call.args[1] for call in c.client.write_gatt_char.await_args_list] == [b"\1", b"\0"]
    with pytest.raises(ServiceValidationError):
        await ctrl.program_memory(1)
    assert all(
        b.requires_confirmation and b.enforce_confirmation
        for b in ctrl.controller_button_specs
        if b.key.startswith(("program_memory", "air_pedic_test"))
    )


async def test_ras_status_and_native_firmness(hass, clock):
    ctrl, c = await receiver(hass, "ras")
    client = c.client
    client.read_gatt_char.side_effect = [
        bytes(2),
        bytes([40, 30, 40]),
        bytes([42, 32, 42]),  # setup
        bytes([0, 7]),  # busy on visual left
        bytes(2),
        bytes([44, 33, 44]),  # live companion pressure
        bytes([0, 7]),
        bytes(2),
        bytes([44, 38, 44]),
    ]
    await ctrl.start_notify()
    with pytest.raises(ServiceValidationError):
        await ctrl.set_display_pressures("left", 38, None)
    client.write_gatt_char.assert_not_awaited()
    assert "left_lumbar_inflating" in c.controller_state.values()

    async def execute(fn, **_kwargs):
        await fn(ctrl)

    c.async_execute_controller_command = AsyncMock(side_effect=execute)
    register_services(hass)
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(c, "both")], []),
    ):
        await hass.services.async_call(
            DOMAIN,
            "air_pedic_firmness",
            {"device_id": ["air"], "sleeper": "left", "middle": 38},
            blocking=True,
        )
    char, packet = client.write_gatt_char.await_args.args
    assert char.uuid.startswith("ace41e3d") and packet == bytes([44, 38, 44])
    assert ctrl.values["right"] == wire.Pressure(38, 44)
    assert ctrl.values["left"] == wire.Pressure(30, 40)
    assert "idle" in c.controller_state.values()


async def test_anm_watchdog_and_zero_delta(hass, clock):
    ctrl, c = await receiver(hass, "anm")
    sent = []

    async def respond(_char, packet, **_kwargs):
        op = packet[2]
        sent.append((asyncio.get_running_loop().time(), packet))
        code = 0x99 if op == 2 else op
        ctrl.receive(wire.ANM_NOTIFY, bytes([85, 2, code, 0, 30, 20, 0, packet[7], 0, 170]))

    c.client.write_gatt_char.side_effect = respond
    await ctrl.start_notify()
    with pytest.raises(ServiceValidationError):
        await ctrl.set_display_pressures("right", None, 15)
    with pytest.raises(TimeoutError):
        await ctrl.set_display_pressures("right", 20, None)
    times = {packet[2]: at for at, packet in sent}
    assert times[4] - times[2] == pytest.approx(90)
    assert [packet.hex() for _, packet in sent if packet[2] == 2] == ["550202001400000370aa"]
    assert [packet[2] for _, packet in sent[-2:]] == [4, 0x83]


async def test_anm_stop_and_next_poll_keep_visual_left(hass, clock):
    ctrl, c = await receiver(hass, "anm")
    loop = asyncio.get_running_loop()
    sent = []

    async def respond(_char, packet, **_kwargs):
        op = packet[2]
        sent.append((loop.time(), packet.hex()))
        if op == 1:
            c.cancel_command.set()
            return
        ctrl.receive(wire.ANM_NOTIFY, bytes([85, 2, op, 0, 20, 35, 0, packet[7], 0, 170]))

    c.client.write_gatt_char.side_effect = respond
    await ctrl.start_notify()
    with pytest.raises(asyncio.CancelledError):
        await ctrl.set_display_pressures("left", 25, None)
    c.cancel_command = asyncio.Event()
    await ctrl.stop_all()
    await asyncio.sleep(0.5)
    await ctrl.async_refresh_diagnostics()
    start = sent[-6][0]
    assert [(round((at - start) * 1000), frame) for at, frame in sent[-6:]] == [
        *((ms, "55020400000000025daa") for ms in (0, 300, 600, 900)),
        (1000, "5502830000000002dcaa"),
        (1500, "5502830000000002dcaa"),
    ]


@pytest.mark.parametrize("source", ["stop", "adjustment"])
async def test_unanswered_anm_read_blocks_reuse(hass, clock, source):
    ctrl, c = await receiver(hass, "anm")
    awaiting_poll = False

    async def respond(_char, packet, **_kwargs):
        nonlocal awaiting_poll
        op = packet[2]
        if op in (3, 4):
            awaiting_poll = True
        if awaiting_poll and op == 0x83:
            # The next adjustment must never mistake this missing pressure
            # reply for its own measurement of the unchanged zone.
            awaiting_poll = False
            return
        ctrl.receive(wire.ANM_NOTIFY, bytes([85, 4, op, 20, 25, 30, 35, packet[7], 0, 170]))

    c.client.write_gatt_char.side_effect = respond
    await ctrl.start_notify()
    with pytest.raises(TimeoutError):
        if source == "stop":
            await ctrl.stop_all()
        else:
            await ctrl.set_display_pressures("right", 25, None)
    assert ctrl.requires_connection_reset


async def test_public_stops_do_not_reconnect(hass, mock_config_entry):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.errors import BedNotConnectedError

    hass.config_entries.async_update_entry(
        mock_config_entry,
        data={**mock_config_entry.data, "bed_type": "air_pedic", "protocol_variant": "rev"},
    )
    bed = AdjustableBedCoordinator(hass, mock_config_entry)
    bed.async_ensure_connected = AsyncMock()
    with pytest.raises(BedNotConnectedError):
        await bed.async_stop_command()
    with pytest.raises(BedNotConnectedError):
        await bed.async_stop_motor(lambda c: c.move_back_stop(), "motor:back")
    bed.async_ensure_connected.assert_not_awaited()


async def test_slow_wake_skips_expired_ticks_but_keeps_release_schedule(hass, clock):
    ctrl, c = await receiver(hass, "rev")
    loop = asyncio.get_running_loop()
    start = loop.time()
    sent = []

    async def respond(_char, packet, **_kwargs):
        sent.append((round((loop.time() - start) * 1000), packet))
        if len(sent) == 1:
            await asyncio.sleep(0.25)

    c.client.write_gatt_char.side_effect = respond
    await ctrl.raise_head_for_wake()
    assert sent[:3] == [(2000, b"\1"), (2250, b"\1"), (2400, b"\1")]
    assert sent[-4:] == [(9800, b"\1"), (12000, b"\0"), (12200, b"\0"), (12400, b"\0")]


@pytest.mark.parametrize(
    ("app", "variant", "others"),
    [
        ("air_pedic", "rev", ("reverie", "rev_lumbar", "ras")),
        ("kingsdown", "epitome", ("reverie", "lifted", "pump")),
        ("mianchong_sleep", "bed_base", ("air_mattress",)),
    ],
)
def test_pairing_suggestion_requires_a_matching_base(app, variant, others):
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.adjustable_bed.pairing_candidates import active_pairing_candidates

    hass = MagicMock()
    entries = []
    hass.config_entries.async_entries.return_value = entries

    def add(variant):
        entry = MagicMock(
            entry_id=str(len(entries)),
            state=ConfigEntryState.LOADED,
            options={},
            data={
                "bed_type": app,
                "address": f"AA:BB:CC:DD:EE:{len(entries):02X}",
                "protocol_variant": variant,
            },
        )
        entries.append(entry)
        return entry

    first = add(variant)
    for other in others:
        add(other)
    assert not active_pairing_candidates(hass)
    matching = add(variant)
    assert active_pairing_candidates(hass) == [first, matching]
