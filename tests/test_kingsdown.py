"""Kingsdown SleepSmart: setup, its pump's reservation, and stopping its bases."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.beds.kingsdown.services import register_services
from custom_components.adjustable_bed.codec import air_pedic as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles.kingsdown import BASES, PROFILES, ROUTES, route
from scripts import wire_inputs, wire_snapshot
from tests import kingsdown_vectors as vectors
from tests.test_detection import _make_service_info
from tests.test_personal_comfort import make

NOTIFY = wire.ANM_NOTIFY


@pytest.fixture
async def clock():
    with wire_snapshot.virtual_time(wire_snapshot.FakeClock()):
        yield


async def device(hass, variant):
    _, c = make()
    c.hass = hass
    c.client.address = c.address = "AA:BB:CC:DD:EE:01"
    c.bed_type = "kingsdown"
    c.entry.data = {"bed_type": "kingsdown", "protocol_variant": variant, "address": c.address}
    _, layout = wire_inputs.case("kingsdown" if variant == "pump" else f"kingsdown:{variant}")
    c.client.services = wire_snapshot.FakeServices(layout)
    c.client._connected_device = None
    ctrl = await create_controller(c, "kingsdown", variant, c.client)
    c.controller = c.capability_controller = ctrl
    return ctrl, c


def sent(c):
    return [call.args[1].hex() for call in c.client.write_gatt_char.await_args_list]


def frame(text):
    return bytes.fromhex(text)


def reply(op, side, values=bytes(4)):
    body = bytes((0x55, 4, op)) + values + bytes((side,))
    return body + bytes((sum(body) & 255, 0xAA))


# Frames and replies


def test_pump_frames_are_the_apps():
    for side, action, expected in vectors.PUMP:
        built = (
            wire.anm(4, wire.TARGET, side, wire.Pressure(*action))
            if isinstance(action, tuple)
            else wire.anm(4, action, side)
        )
        assert built == frame(expected)


@pytest.mark.parametrize("variant", sorted(BASES))
def test_base_frames_are_the_apps(variant):
    profile = PROFILES[variant]
    levels = {
        "massage_head": vectors.HEAD_MASSAGE,
        "massage_foot": vectors.FOOT_MASSAGE,
    } if variant == "reverie" else {}
    assert profile.codes.keys() == vectors.BASES[variant].keys() | levels.keys()
    for action, expected in vectors.BASES[variant].items():
        assert profile.frame(action) == (vectors.WRITE[variant], frame(expected))
    for action, frames in levels.items():
        for level, expected in enumerate(frames):
            assert profile.frame(action, level) == (vectors.WRITE[variant], frame(expected))


async def test_pressure_reply_keeps_only_readings_above_zero(hass):
    ctrl, c = await device(hass, "pump")
    for text, right, left in vectors.PRESSURES:
        c.controller_state.clear()
        ctrl.receive(NOTIFY, frame(text))
        for side, zones in (("right", right), ("left", left)):
            shown = tuple(c.controller_state.get(f"kingsdown_{side}_{z}") for z in ("middle", "ends"))
            assert shown == (zones or (None, None))


# Setup


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ANM-0123", "pump"),
        ("anm-0123", "pump"),
        ("ANM5", None),
        ("Reverie", "reverie"),
        ("REVERIE 9", "reverie"),
        ("U3RM0012", None),
        ("bed-u3rm", None),
    ],
)
def test_names_offer_the_app_to_new_beds_only(name, expected):
    info = _make_service_info(name)
    assert route(name) == expected
    result = detect_new_bed(info)
    offered = {result.bed_type, *(result.ambiguous_types or ())}
    assert ("kingsdown" in offered) == (name != "ANM5")
    configured = detect_bed_type_detailed(info)
    assert "kingsdown" not in {configured.bed_type, *(configured.ambiguous_types or ())}
    if configured.bed_type is not None:
        assert (result.bed_type, result.confidence) == (configured.bed_type, configured.confidence)


@pytest.mark.parametrize("variant", ROUTES)
async def test_setup_builds_the_chosen_device(hass, variant):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._manual_data = {"bed_type": "kingsdown", "ble_device_name": "U3RM0012"}
    form = await flow.async_step_profile_questions()
    schema = form["data_schema"]
    assert schema is not None
    # A ZedBed name does not say which of the three models it is.
    with pytest.raises(Exception, match="required key not provided"):
        schema({})
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_profile_questions(schema({"protocol_variant": variant}))
    data = finish.call_args.args[0]
    assert data["protocol_variant"] == variant
    assert data["motor_count"] == (3 if variant == "epitome" else 2)
    assert data["has_massage"] == (variant in ("reverie", "epitome"))
    ctrl, c = await device(hass, variant)
    await ctrl.start_notify()
    assert ctrl.supports_motor_control == (variant in BASES)
    # The bases are told nothing on connect.
    assert bool(c.client.write_gatt_char.await_count) == (variant == "pump")


@pytest.mark.parametrize("name", ["ANM-0123", "Reverie 1"])
async def test_setup_suggests_the_named_device(hass, name):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._manual_data = {"bed_type": "kingsdown", "ble_device_name": name}
    schema = (await flow.async_step_profile_questions())["data_schema"]
    assert schema is not None
    assert schema({})["protocol_variant"] == route(name)


def test_a_split_bed_is_two_bases_of_one_model():
    left = {"bed_type": "kingsdown", "address": "AA:BB:CC:DD:EE:01", "protocol_variant": "epitome"}
    right = {**left, "address": "AA:BB:CC:DD:EE:02"}
    assert build_pair_entry_data(left, right, name="Pair")
    for other in ("lifted", "pump"):
        with pytest.raises(ServiceValidationError):
            build_pair_entry_data(left, {**right, "protocol_variant": other}, name="Pair")
    with pytest.raises(ServiceValidationError):
        build_pair_entry_data(
            {**left, "protocol_variant": "pump"}, {**right, "protocol_variant": "pump"}, name="Pair"
        )


async def test_a_base_without_the_chosen_controls_names_the_alternative(hass, clock):
    ctrl, c = await device(hass, "lifted")
    c.client.services = wire_snapshot.FakeServices(wire_inputs.case("kingsdown:epitome")[1])
    with pytest.raises(ServiceValidationError) as error:
        await ctrl.start_notify()
    assert "ZedBed Epitome" in str(error.value.translation_placeholders)
    c.client.write_gatt_char.assert_not_awaited()


async def test_a_characteristic_in_another_service_is_used(hass, clock):
    ctrl, c = await device(hass, "epitome")
    char = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
    c.client.services = wire_snapshot.FakeServices(
        {"services": {"0000fff0-0000-1000-8000-00805f9b34fb": [char]}, "properties": {}}
    )
    await ctrl.start_notify()
    await ctrl.preset_flat()
    assert sent(c) == ["6e", "31"]


# Bases


@pytest.mark.parametrize(
    ("variant", "up", "stop"), [("epitome", "24", "6e"), ("lifted", "550154", "55ffaa")]
)
@pytest.mark.parametrize("ending", ["finished", "cancelled", "task_cancelled"])
async def test_a_held_zedbed_direction_repeats_and_always_stops(
    hass, clock, variant, up, stop, ending
):
    ctrl, c = await device(hass, variant)
    loop = asyncio.get_running_loop()
    times = []
    c.client.write_gatt_char.side_effect = lambda *_a, **_k: times.append(round(loop.time(), 3))
    start = loop.time()
    hold = asyncio.create_task(ctrl.hold_control("head_up", 1200))
    if ending == "finished":
        await hold
    else:
        await asyncio.sleep(0.7)
        if ending == "cancelled":
            c.cancel_command.set()
        else:
            hold.cancel()
        with pytest.raises(asyncio.CancelledError):
            await hold
    repeats = [0, 0.5, 1.0] if ending == "finished" else [0, 0.5]
    assert sent(c) == [up] * len(repeats) + [stop]
    end = 1.2 if ending == "finished" else 0.7
    assert [t - start for t in times] == pytest.approx([*repeats, end + 0.1], abs=0.01)


async def test_a_reverie_direction_is_sent_once_and_stops_when_cancelled(hass, clock):
    ctrl, c = await device(hass, "reverie")
    hold = asyncio.create_task(ctrl.hold_control("feet_up", 2000))
    await asyncio.sleep(1.3)
    c.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await hold
    assert sent(c) == ["550257", "55ffaa"]


@pytest.mark.parametrize("variant", ["pump", "reverie"])
async def test_the_stop_button_reconnects_first(hass, clock, mock_config_entry, variant):
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data={**mock_config_entry.data, "bed_type": "kingsdown", "protocol_variant": variant},
    )
    bed = AdjustableBedCoordinator(hass, mock_config_entry)
    ctrl, c = await device(hass, variant)

    async def connect(**_kwargs):
        ctrl._coordinator = bed
        bed._client, bed._controller = c.client, ctrl
        c.client.address = bed.address
        return True

    bed.async_ensure_connected = AsyncMock(side_effect=connect)
    await bed.async_stop_command()
    bed.async_ensure_connected.assert_awaited()
    assert sent(c) == (
        ["550404000000000360aa", "55040400000000025faa"] if variant == "pump" else ["55ffaa"]
    )


async def test_a_stop_never_reaches_a_replacement_link(hass, clock):
    ctrl, c = await device(hass, "epitome")
    first = c.client

    def drop(*_args, **_kwargs):
        c.client = MagicMock(address=c.address)

    first.write_gatt_char.side_effect = drop
    with pytest.raises(ConnectionError):
        await ctrl.hold_control("head_up", 1000)
    assert first.write_gatt_char.await_count == 1
    c.client.write_gatt_char.assert_not_called()


async def test_saving_a_position_needs_confirmation(hass, clock):
    ctrl, c = await device(hass, "epitome")
    saves = {b.key: b for b in ctrl.controller_button_specs if b.confirmed_press_fn}
    assert saves.keys() == {
        "program_memory_1", "program_memory_2", "save_anti_snore", "save_tv",
    }
    assert all(b.requires_confirmation and b.enforce_confirmation for b in saves.values())
    with pytest.raises(ServiceValidationError):
        await ctrl.program_memory(2)
    assert not sent(c)
    for button in saves.values():
        await button.confirmed_press_fn(ctrl)
    assert sent(c)[1::2] == ["2b", "64", "69", "65"]
    assert set(sent(c)[::2]) == {"6e"}


async def test_reverie_massage_starts_at_five_and_full_body_sets_both(hass, clock):
    ctrl, c = await device(hass, "reverie")
    await ctrl.massage_head_up()
    await ctrl.massage_head_up()
    await ctrl.set_full_body(3)
    await ctrl.massage_foot_down()
    await ctrl.massage_off()
    assert sent(c) == ["55530503", "55530600", "554316", "55540706", "553560"]


# Pump


class Pump:
    """Answers like the app's parser expects, and records what it was asked."""

    def __init__(self, ctrl, c, *, grant=wire.RESERVE, reach=True):
        self.ctrl, self.grant, self.reach = ctrl, grant, reach
        self.zones = {2: (25, 30), 3: (35, 40)}
        self.log = []
        c.client.write_gatt_char.side_effect = self.write

    async def write(self, _char, packet, **_kwargs):
        op, side = packet[2], packet[7]
        self.log.append(packet.hex())
        if op == wire.PRESSURE:
            zones = bytes(self.zones[side])
            values = zones + bytes(2) if side == 2 else bytes(2) + zones
            self.ctrl.receive(NOTIFY, reply(op, side, values))
        elif op == wire.RESERVE and self.grant is not None:
            self.ctrl.receive(NOTIFY, reply(self.grant, side))
        elif op == wire.TARGET and self.reach:
            self.zones[side] = packet[3], packet[4]
            self.ctrl.receive(NOTIFY, reply(wire.COMPLETE, side))

    def ops(self):
        return [frame(text)[2] for text in self.log]


async def connected(hass, **behaviour):
    ctrl, c = await device(hass, "pump")
    pump = Pump(ctrl, c, **behaviour)
    await ctrl.start_notify()
    pump.log.clear()
    return ctrl, c, pump


async def test_one_zone_keeps_the_other_as_it_is_now(hass, clock):
    ctrl, c, pump = await connected(hass)
    await ctrl.set_pressures("left", 20, None)
    assert pump.log == [
        reply(wire.PRESSURE, 3).hex(),
        reply(wire.RESERVE, 3).hex(),
        reply(wire.TARGET, 3, bytes((20, 40, 0, 0))).hex(),
    ]
    assert not ctrl.requires_connection_reset
    assert c.controller_state["kingsdown_left_middle"] == 20
    assert c.controller_state["personal_comfort_adjustment"] == "idle"


async def test_presets_set_both_zones(hass, clock):
    ctrl, c, pump = await connected(hass)
    select = next(s for s in ctrl.controller_select_specs if s.key == "kingsdown_right_preset")
    assert select.options == ("plush", "plush_medium", "medium", "firm")
    for option, level in (("firm", 50), ("medium", 37), ("plush_medium", 24), ("plush", 10)):
        await select.select_fn(ctrl, option)
        assert pump.zones[2] == (level, level)
        assert c.controller_state["kingsdown_right_preset"] == option
    await ctrl.set_pressures("right", 12, None)
    assert c.controller_state["kingsdown_right_preset"] is None


async def test_a_busy_pump_gets_no_target_and_no_stop(hass, clock):
    ctrl, c, pump = await connected(hass, grant=wire.BUSY)
    with pytest.raises(ServiceValidationError):
        await ctrl.set_pressures("right", 20, 30)
    assert pump.ops() == [wire.RESERVE]
    assert c.controller_state["personal_comfort_adjustment"] == "busy"
    assert not ctrl.requires_connection_reset


async def test_an_unanswered_reservation_is_released_without_a_target(hass, clock):
    ctrl, _, pump = await connected(hass, grant=None)
    with pytest.raises(HomeAssistantError):
        await ctrl.set_pressures("right", 20, 30)
    assert pump.ops() == [wire.RESERVE, wire.STOP]
    assert ctrl.requires_connection_reset


async def test_the_other_sides_answer_is_not_a_grant(hass, clock):
    ctrl, _, pump = await connected(hass, grant=None)
    change = asyncio.create_task(ctrl.set_pressures("right", 20, 30))
    await asyncio.sleep(1)
    ctrl.receive(NOTIFY, reply(wire.RESERVE, 3))
    await asyncio.sleep(1)
    assert pump.ops() == [wire.RESERVE]
    ctrl.receive(NOTIFY, reply(wire.RESERVE, 2))
    await change
    assert pump.ops() == [wire.RESERVE, wire.TARGET]


@pytest.mark.parametrize("during", ["reservation", "adjustment"])
@pytest.mark.parametrize("task", [True, False])
async def test_a_cancelled_change_stops_the_pump(hass, clock, during, task):
    ctrl, c, pump = await connected(
        hass, grant=None if during == "reservation" else wire.RESERVE, reach=False
    )
    change = asyncio.create_task(ctrl.set_pressures("left", 20, 30))
    await asyncio.sleep(1)
    if task:
        change.cancel()
    else:
        c.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await change
    assert pump.ops() == [
        wire.RESERVE, *([wire.TARGET] if during == "adjustment" else []), wire.STOP
    ]
    assert pump.log[-1] == "550404000000000360aa"
    assert c.controller_state["personal_comfort_adjustment"] == "idle"
    # A late answer to this change must not pass for the next one's.
    assert ctrl.requires_connection_reset


async def test_a_change_that_never_ends_is_stopped(hass, clock):
    ctrl, _, pump = await connected(hass, reach=False)
    with pytest.raises(HomeAssistantError):
        await ctrl.set_pressures("left", 20, 30)
    assert pump.ops() == [wire.RESERVE, wire.TARGET, wire.STOP]


async def test_a_dropped_link_stops_the_pump_once_on_the_next_connection(hass, clock):
    ctrl, c, _ = await connected(hass, reach=False)
    change = asyncio.create_task(ctrl.set_pressures("right", 20, 30))
    await asyncio.sleep(1)
    c.client.is_connected = False
    ctrl.on_disconnect()
    with pytest.raises(ConnectionError):
        await change
    for expected in (["55040400000000025faa"], []):
        ctrl, c = await device(hass, "pump")
        pump = Pump(ctrl, c)
        await ctrl.start_notify()
        assert [text for text in pump.log if frame(text)[2] == wire.STOP] == expected


async def test_a_failed_stop_keeps_the_side_for_a_new_connection(hass, clock):
    ctrl, c, pump = await connected(hass, reach=False)
    change = asyncio.create_task(ctrl.set_pressures("left", 20, 30))
    await asyncio.sleep(1)
    c.client.write_gatt_char.side_effect = RuntimeError("refused")
    c.cancel_command.set()
    with pytest.raises(RuntimeError):
        await change
    assert ctrl.requires_connection_reset
    ctrl, c = await device(hass, "pump")
    pump = Pump(ctrl, c)
    await ctrl.start_notify()
    assert pump.log[0] == "550404000000000360aa"


async def test_only_this_reads_own_reply_keeps_the_other_zone(hass, clock):
    ctrl, c, pump = await connected(hass)
    c.client.write_gatt_char.side_effect = lambda _char, packet, **_k: pump.log.append(packet.hex())
    # A refresh that a change preempts still gets its reply first.
    refresh = asyncio.create_task(ctrl.async_refresh_diagnostics())
    await asyncio.sleep(0.1)
    refresh.cancel()
    with pytest.raises(asyncio.CancelledError):
        await refresh
    change = asyncio.create_task(ctrl.set_pressures("left", 20, None))
    await asyncio.sleep(0.1)
    ctrl.receive(NOTIFY, reply(wire.PRESSURE, 3, bytes((0, 0, 9, 9))))
    await asyncio.sleep(0.1)
    assert wire.RESERVE not in pump.ops()
    # Its own reply has no reading for this side, so an older one is not used.
    ctrl.receive(NOTIFY, reply(wire.PRESSURE, 3))
    with pytest.raises(HomeAssistantError):
        await change
    assert wire.RESERVE not in pump.ops()


async def test_an_unanswered_read_needs_a_new_connection(hass, clock):
    ctrl, c, pump = await connected(hass)
    c.client.write_gatt_char.side_effect = lambda _char, packet, **_k: pump.log.append(packet.hex())
    with pytest.raises(HomeAssistantError):
        await ctrl.set_pressures("left", 20, None)
    assert pump.ops() == [wire.PRESSURE]
    assert ctrl.requires_connection_reset


async def test_one_lost_reply_does_not_freeze_the_readings(hass, clock):
    ctrl, c, pump = await connected(hass)
    answer = c.client.write_gatt_char.side_effect
    c.client.write_gatt_char.side_effect = None
    with pytest.raises(HomeAssistantError):
        await ctrl.async_refresh_diagnostics()
    c.client.write_gatt_char.side_effect = answer
    pump.zones = {2: (11, 12), 3: (13, 14)}
    await ctrl.async_refresh_diagnostics()
    assert c.controller_state["kingsdown_left_middle"] == 13
    assert c.controller_state["kingsdown_right_ends"] == 12
    # The next change still starts on a new connection.
    assert ctrl.requires_connection_reset


async def test_the_first_answer_to_a_reservation_counts(hass, clock):
    ctrl, _, pump = await connected(hass, grant=None)
    change = asyncio.create_task(ctrl.set_pressures("right", 20, 30))
    await asyncio.sleep(1)
    ctrl.receive(NOTIFY, reply(wire.BUSY, 2) + reply(wire.RESERVE, 2))
    with pytest.raises(ServiceValidationError):
        await change
    assert wire.TARGET not in pump.ops()


async def test_stop_covers_both_sides(hass, clock):
    ctrl, _, pump = await connected(hass)
    await ctrl.stop_all()
    assert pump.log == ["550404000000000360aa", "55040400000000025faa"]


@pytest.mark.parametrize("target", [(4, None), (None, 51), (20.5, None), (None, None), (0, 0)])
async def test_levels_outside_the_apps_range_are_refused(hass, clock, target):
    ctrl, _, pump = await connected(hass)
    with pytest.raises(ServiceValidationError):
        await ctrl.set_pressures("left", *target)
    assert not pump.log


async def test_firmness_action_sets_both_zones_in_one_change(hass, clock):
    ctrl, c, pump = await connected(hass)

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
            "kingsdown_firmness",
            {"device_id": ["pump"], "mattress_side": "right", "middle": 20, "head_foot": 30},
            blocking=True,
        )
    assert pump.ops() == [wire.RESERVE, wire.TARGET]
    assert pump.log[-1] == "550403141e00000290aa"
