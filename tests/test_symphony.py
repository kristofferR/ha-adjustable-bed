"""Symphony's product dispatch, source parser boundaries and owned movement."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.symphony import state
from custom_components.adjustable_bed.beds.symphony import state_keys as k
from custom_components.adjustable_bed.beds.symphony.controller import SymphonyController
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import symphony as app
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import state_writer
from tests.test_controller_contract import _FactoryCoordinator


def bed(product="0", selector=4):
    coordinator = _FactoryCoordinator()
    coordinator.handle_controller_state_updates = state_writer(coordinator.controller_state)
    ctrl = SymphonyController(coordinator, app.SymphonyProfile(app.PRODUCTS[product], selector))
    coordinator.client = SimpleNamespace(is_connected=True)
    ctrl._link, ctrl._ready = coordinator.client, True
    ctrl._writer = SimpleNamespace(uuid="writer", properties=["write"])
    ctrl._reader = SimpleNamespace(uuid="notify")
    return ctrl


@pytest.mark.parametrize("product", app.PRODUCTS)
@pytest.mark.parametrize("selector", (0, 2, 3, 4, 5, 6, 7, 8, 9))
def test_product_and_selector_dispatch_are_independent(product, selector):
    ctrl = bed(product, selector)
    spec = app.PRODUCTS[product]
    assert tuple(row.key for row in ctrl.motor_control_specs) == (
        *spec.axes,
        *(("head_foot",) if spec.combined else ()),
    )
    assert ctrl.app.wire == ("P1" if selector == 4 else "P2" if selector in (8, 9) else "P3")
    assert ctrl.app.position_wire == (
        "P1" if product == "15" else "P3" if product == "10" else ctrl.app.wire
    )
    assert ctrl.supports_massage == (selector in (8, 9) or spec.massage is not None)
    assert ctrl.supports_single_address_pairing == (product in ("10", "15"))
    assert ctrl.execution.hold == "latched" and not ctrl.execution.concurrent
    assert all(row.hold and row.hold.stop_scope == "side" for row in ctrl.motor_control_specs)
    assert not ctrl.position_number_specs
    assert ctrl.supports_lights == (product not in ("2", "16", "20"))
    assert ctrl.memory_slot_count == (0 if product in ("1", "16") else 1 if product == "20" else 2)
    assert bool(ctrl.app.saves) == (product in ("12", "13", "20"))


@pytest.mark.parametrize(
    "name,manufacturer,expected",
    [
        ("", {}, 2),
        ("SLEEP", {}, 2),
        ("X-SLEEP", {89: bytes((0, 1, 2, 3, 4, 5, 128))}, 9),
        ("SMARTBED", {89: bytes((0, 1, 2, 3, 5))}, 5),
        ("SMARTBED417", {}, 6),
        ("prefix smartbed466 suffix", {}, 6),
        ("SMARTBED466 SMARTBED7404", {}, 7),
        ("SMARTBED466 OKIN", {}, 4),
        ("SMARTBED7404", {}, 7),
        ("smartbed7411", {}, 8),
        ("Smartbed8401", {}, 8),
        ("SMARTBEDD6 OKIN SLEEP", {89: bytes(7)}, 4),
        ("unknown", {}, 0),
    ],
)
def test_scan_overwrite_order(name, manufacturer, expected):
    assert app.selector_from_scan(name, manufacturer) == expected
    assert app.selector_from_scan(name, manufacturer, 6) == 6
    assert not app.scan_matches("SLEEP", {})


@pytest.mark.parametrize(
    "selector,release,delay",
    [
        (4, ["e6fe16000000000005"], 0.3),
        (3, ["05020000000000"], 0.1),
        (9, ["aa000001010400000000", "aa0000010200"], 0),
    ],
)
@pytest.mark.parametrize("ack", (0, 0.02, 2))
async def test_latched_duration_absorbs_fast_and_slow_ack(selector, release, delay, ack):
    ctrl = bed("0", selector)
    writes = []
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()

        async def write(frame, **kwargs):
            writes.append((loop.time() - start, frame.hex(), kwargs))
            if not kwargs.get("cancel_event"):
                await asyncio.sleep(ack)

        ctrl.write_command = write
        await ctrl.hold_control("head_up", 1000)
        assert len(writes) == 1 + len(release)
        assert [row[1] for row in writes[1:]] == release
        assert writes[1][0] == pytest.approx(1 + delay)
        assert all(not row[2]["cancel_event"].is_set() for row in writes[1:])


async def test_cancel_captures_original_side_and_repeated_cancel_waits_for_cleanup():
    ctrl = bed("15", 4)
    writes = []
    ctrl.write_command = AsyncMock(side_effect=lambda frame, **kwargs: writes.append(frame.hex()))
    with virtual_clock():
        with ctrl.side_scope("right"):
            task = asyncio.create_task(ctrl.hold_control("head_up", 30000))
        await asyncio.sleep(0.1)
        ctrl._coordinator.cancel_command.set()
        task.cancel()
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert writes == ["e6fe164000000002c3", "e6fe16000000000203"]


async def test_disconnect_discards_old_fragment_callbacks_and_delayed_stop():
    ctrl = bed("15", 4)
    old_link, old_generation = ctrl._link, ctrl._generation
    ctrl._notify(old_generation, old_link, bytes.fromhex("f4fe16") + bytes(17))
    assert ctrl._assembler.pending
    ctrl.write_command = AsyncMock()
    with virtual_clock():
        task = asyncio.create_task(ctrl._cleanup((app.stops(ctrl.app, 2),), old_generation, old_link))
        await asyncio.sleep(0.01)
        ctrl.on_disconnect()
        ctrl._link = ctrl._coordinator.client = SimpleNamespace(is_connected=True)
        ctrl._ready = True
        ctrl._notify(old_generation, old_link, b"\x01\x02\x03")
        with pytest.raises(BedNotConnectedError):
            await task
    assert ctrl._assembler.pending == b""
    ctrl.write_command.assert_not_awaited()


def test_dispatch_buffers_only_original_twenty_byte_fe16():
    parser = state.Assembler()
    prefix = b"\x00\xfe\x16" + bytes(17)
    assert parser.feed(prefix) is None
    assert parser.feed(b"\x01") is None and parser.pending == prefix
    assert parser.feed(b"\x01\x02\x03") == prefix + b"\x01\x02\x03"
    p2 = bytes.fromhex("2a0000078109") + bytes(14)
    assert parser.feed(p2) == p2 and not parser.pending


@pytest.mark.parametrize(
    "packet,expected",
    [
        ("2a000006810b0024360000040058025902", state.Massage(True, 2, 4, 1, 2, False, 3, True, 2)),
        ("2a000006810b0024360100040058025902", state.Massage(True, 0, 0, 1, 2, True, 3, True, 2)),
        ("2a000006810b0000000000040058025902", state.Massage(False, 0, 0, 0, 0, False, 0, True, 0)),
        # The prompt volume is the high nibble of byte 8; a prompt-mute nibble
        # other than 0 in byte 12 means unmuted.
        ("2a000006810b00f4c60000041058025902", state.Massage(True, 2, 4, 1, 2, False, 12, False, 15)),
    ],
)
def test_source_sonic_massage_valid_notifications(packet, expected):
    assert state.soundwave(bytes.fromhex(packet)) == expected


@pytest.mark.parametrize(
    "product,selector,packet,side,expected",
    [
        ("0", 3, "a50c0e003e05071e0001", 1, state.Alarm(True, 62, 5, 7, 30)),
        ("3", 5, "a50c0e003e0207300001", 1, state.Alarm(True, 62, 2, 7, 30)),
        ("1", 5, "a50c0e003e0107300001", 1, state.Alarm(True, 62, 1, 7, 48)),
        ("20", 4, "ed8003071e3e11", 1, state.Alarm(True, 62, 17, 7, 30)),
        ("15", 4, "ed800300000000071e3e11083b810d00", 2, state.Alarm(True, 129, 13, 8, 59)),
        ("10", 6, "a50cff003e05071e0001008105083b0001", 2, state.Alarm(True, 129, 5, 8, 59)),
        ("12", 9, "2a0000038107013e0501071e00", 1, state.Alarm(True, 62, 5, 7, 30, 0)),
    ],
)
def test_all_seven_alarm_consumers_keep_their_source_fields(
    product, selector, packet, side, expected
):
    assert (
        state.alarm(
            app.SymphonyProfile(app.PRODUCTS[product], selector), bytes.fromhex(packet), side
        )
        == expected
    )


@pytest.mark.parametrize(
    "frame", ["2a000007810901", "2a0000078109010203", "2a0000038107013e0500", "2a000006810b0000"]
)
def test_short_matching_p2_packets_cannot_partially_corrupt_state(frame):
    ctrl = bed("12", 9)
    before = dict(ctrl._coordinator.controller_state)
    ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex(frame))
    assert ctrl._coordinator.controller_state == before


async def test_p2_source_fields_exact_light_length_and_disabled_alarm_cache():
    ctrl = bed("12", 9)

    def notify(packet):
        ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex(packet))

    notify("2a0000048106020300000032")
    values = ctrl._coordinator.controller_state
    assert (values[k.COLOR], values[k.BRIGHTNESS], values[k.LIGHT_ON]) == (3, 50, True)
    notify("2a000004810602070000005000")
    assert values[k.COLOR] == 3
    notify("2a0000038107013e0501071e00")
    notify("2a000003810701000000000000")
    assert values[k.ALARM] is False and values[k.WEEK] == 62 and values[k.HOUR] == 7
    notify("2a000007810901020300000100000000")
    assert values[k.SNORE] is True and values[k.STRENGTH] == 3 and values[k.PRIVACY] is True


def test_massage_timer_reads_in_minutes():
    """Timer step 2 is the app's 20 minute timer (step * 600 seconds)."""
    ctrl = bed("12", 9)
    ctrl._notify(ctrl._generation, ctrl._link, bytes.fromhex("2a000006810b0024360000040058025902"))
    assert ctrl._coordinator.controller_state[k.TIMER] == 20
    spec = next(s for s in ctrl.controller_state_sensor_specs if s.key == "symphony_massage")
    assert spec.native_unit_of_measurement == "min"


def test_premier_F1_time_projection_and_other_five_consumers():
    packet = bytearray.fromhex("f4fe1600000000000000000305000000000000000004")
    profile = app.SymphonyProfile(app.PRODUCTS["3"], 4)
    value = state.legacy_massage(profile, bytes(packet), 1)
    assert value.running and value.timer_index == 0 and value.wave is None
    packet[19] = 3
    assert state.legacy_massage(profile, bytes(packet), 1).timer_index == 3
    for product in ("0", "11", "14", "15", "10"):
        profile = app.SymphonyProfile(app.PRODUCTS[product], 4)
        value = state.legacy_massage(profile, bytes(packet), 1)
        assert value.running and value.timer_index == 3 and value.wave == 4
        assert (value.foot is not None) == (product in ("14", "15"))


def test_alarm_bindings_and_opposite_side_time_predicate():
    p1 = bytes.fromhex("ed800300000000071e3e11083b800d3c")
    split = app.SymphonyProfile(app.PRODUCTS["15"], 4)
    assert state.alarm(split, p1, 1) == state.Alarm(True, 62, 17, 7, 30)
    assert state.alarm(split, p1, 2).enabled is False
    assert state.alarm(app.SymphonyProfile(app.PRODUCTS["0"], 4), p1, 1) is None
    dual = bytearray.fromhex("a50c0e003e05071e000100803e05071e0001")
    dual[11:17] = bytes((129, 5, 7, 30, 0, 1))
    assert state.opposite_alarm_conflict(bytes(dual), 1, 7, 30)
    dual[11] = 0  # No week overlap is required.
    assert state.opposite_alarm_conflict(bytes(dual), 1, 7, 30)
    dual[16] = 2
    assert not state.opposite_alarm_conflict(bytes(dual), 1, 7, 30)
    with pytest.raises(ValueError):
        state.opposite_alarm_conflict(bytes(dual[:14]), 1, 7, 30)


async def test_unknown_light_companion_requires_explicit_fields_and_child_mode_allows_stop():
    ctrl = bed("12", 9)
    ctrl.write_command = AsyncMock()
    with virtual_clock(), pytest.raises(ValueError, match="both"):
        await ctrl.set_light(color=3)
    ctrl.write_command.assert_awaited_once_with(
        bytes.fromhex("2a0000048100"), on_submit=ctrl._light_received.clear,
    )
    ctrl.write_command.reset_mock()
    await ctrl.set_light(color=3, brightness=50)
    assert ctrl.write_command.call_args_list[0].args[0].hex() == "aa0000040105020300000032"
    ctrl.local.child = True
    with pytest.raises(ValueError, match="child"):
        await ctrl.hold_control("head_up", 1000)
    await ctrl.stop_all()
    assert ctrl.write_command.call_args.args[0].hex() == "aa0000010200"


@pytest.mark.parametrize(
    "product,selector,name,expected",
    [
        ("12", 4, "zero_g", "aa000001030101"),
        ("20", 4, "reading", "05020000200000"),
        ("20", 9, "tv", "05020000400000"),
    ],
)
async def test_fixed_preset_builders_do_not_inherit_generic_selector(
    product, selector, name, expected
):
    ctrl = bed(product, selector)
    ctrl.write_command = AsyncMock()
    with virtual_clock():
        await ctrl.recall(name)
    assert ctrl.write_command.call_args_list[0].args[0].hex() == expected
    ctrl.write_command.reset_mock()
    with virtual_clock():
        await ctrl.recall(name, save=True)
    assert ctrl.write_command.await_count == ((3 if selector == 9 else 2) if product == "20" else 1)


@pytest.mark.parametrize(
    "protocol,firmware,expected",
    [
        ("SENSOR_VOICE", "1.1", True),
        ("SENSOR_VOICE", "2", True),
        ("SENSOR_VOICE", "1.0", False),
        ("sensor_voice", "2.0", False),
        ("SENSOR_VOICE", "bad", False),
    ],
)
def test_exact_voice_firmware_gate(protocol, firmware, expected):
    assert state.offline_voice(protocol, firmware) is expected


@pytest.mark.parametrize("product", app.PRODUCTS)
@pytest.mark.parametrize("selector", (8, 9))
async def test_sonic_selectors_keep_the_products_own_massage_switch(product, selector):
    ctrl = bed(product, selector)
    switch = next((s for s in ctrl.controller_switch_specs if s.key == "symphony_bed_massage"), None)
    assert (switch is not None) == (app.PRODUCTS[product].massage in ("normal", "premier", "ss400", "kgd"))
    if switch is None:
        return
    ctrl.write_command = AsyncMock()
    with virtual_clock():
        await switch.set_fn(ctrl, True)
        await switch.set_fn(ctrl, False)
    expected = ["aa000002010140", "aa000002010141"]
    if product == "17":
        query = "00b0" if selector == 8 else "2a0000078100"
        suffix = [query, "aa000001010400000000", "aa0000010200"]
        if selector == 8:
            suffix.append(query)
        expected = [frame for toggle in expected for frame in (toggle, *suffix)]
    assert [call.args[0].hex() for call in ctrl.write_command.await_args_list] == expected


@pytest.mark.parametrize("selector", (8, 9))
async def test_sonic_selectors_reach_the_bed_speaker(selector):
    ctrl = bed("0", selector)
    sent = []

    async def write(frame, *args, **kwargs):
        sent.append(frame.hex())
        if frame == bytes.fromhex("2a0000068100"):
            # The bed answers the sonic query: prompt sound muted.
            ctrl._notify(
                ctrl._generation, ctrl._link, bytes.fromhex("2a000006810b0080600000040000000000")
            )

    ctrl.write_command = write
    buttons = {spec.key: spec for spec in ctrl.controller_button_specs}
    numbers = {spec.key: spec for spec in ctrl.controller_number_specs}
    for key in ("previous_track", "play_pause", "next_track"):
        await buttons["symphony_" + key].press_fn(ctrl)
    assert buttons["symphony_reset_speaker"].enforce_confirmation
    assert set(numbers) == {"symphony_prompt_volume"}
    speaker = ctrl.controller_media_player_specs[0]
    assert speaker.set_volume_fn is not None
    await speaker.set_volume_fn(ctrl, 12)
    await numbers["symphony_prompt_volume"].set_fn(ctrl, 9)
    await numbers["symphony_prompt_volume"].set_fn(ctrl, 0)
    # The audio tab's back, play/pause and next keys and Reset Speaker; prompt volume
    # after reading the mute, unmuting it as the app's step up does; 0 mutes.
    assert sent == [
        "aa0000060a020005",
        "aa0000060a020007",
        "aa0000060a020006",
        "aa0000060402000c",
        "2a0000068100",
        "aa0000060d020009",
        "aa00000609020003",
        "2a0000068100",
        "aa0000060d020000",
        "aa00000609020002",
        "2a0000068100",
    ]
    assert ctrl._coordinator.controller_state.get(k.PROMPT_VOLUME) == 6


def test_other_selectors_have_no_speaker():
    ctrl = bed("0", 4)
    assert not any("track" in spec.key for spec in ctrl.controller_button_specs)
    assert not ctrl.controller_number_specs


async def test_a_sent_volume_shows_before_any_reply():
    ctrl = bed("0", 9)
    ctrl._sonic_state = state.Massage(False, 0, 0, 0, 0, False, 6, False)
    ctrl.write_command = AsyncMock()
    number = next(s for s in ctrl.controller_number_specs if s.key == "symphony_prompt_volume")
    await number.set_fn(ctrl, 11)
    # No reply arrives; the number shows what reached the bed.
    assert ctrl._coordinator.controller_state.get(number.state_key) == 11


async def test_prompt_volume_after_mute_unmutes_before_the_reply_arrives():
    ctrl = bed("0", 9)
    ctrl._sonic_state = state.Massage(False, 0, 0, 0, 0, False, 6, False)
    ctrl.write_command = AsyncMock()
    number = next(s for s in ctrl.controller_number_specs if s.key == "symphony_prompt_volume")
    # No sonic reply arrives between the two settings.
    await number.set_fn(ctrl, 0)
    await number.set_fn(ctrl, 3)
    assert [call.args[0].hex() for call in ctrl.write_command.await_args_list] == [
        "aa0000060d020000",
        "aa00000609020002",
        "2a0000068100",
        "aa0000060d020003",
        "aa00000609020003",
        "2a0000068100",
    ]


async def test_skipped_unmute_keeps_the_prompt_muted():
    from custom_components.adjustable_bed import command_scheduler as scheduler
    from tests.test_shown_state import _running_command

    ctrl = bed("0", 9)
    ctrl._sonic_state = state.Massage(False, 0, 0, 0, 0, False, 0, True)
    command = _running_command(asyncio.Event())
    token = scheduler._CURRENT_COMMAND_CONTEXT.set(command)

    async def write(frame, *args, **kwargs):
        if frame == app.speaker_setting(app.PROMPT_UNMUTE):
            scheduler.note_frame_skipped()  # STOP held it back
        else:
            scheduler.note_frame_written(command.cancel_event)

    ctrl.write_command = write
    number = next(s for s in ctrl.controller_number_specs if s.key == "symphony_prompt_volume")
    try:
        await number.set_fn(ctrl, 6)
    finally:
        scheduler._CURRENT_COMMAND_CONTEXT.reset(token)
    # The next setting still unmutes.
    assert ctrl._sonic_state.prompt_muted


@pytest.mark.parametrize(
    ("product", "selector", "action", "frames"),
    [
        # Premier 500E: "both stronger" starts receiver type 4, "all on" with STOP the others.
        ("3", 4, "on", [keeson.frame(0xC00, header=0xE6, order="little", side=0)]),
        ("3", 4, "off", [app.encode_word("P1", app.WORDS["massage_off"])]),
        ("3", 2, "on", [app.encode_word("P3", app.WORDS["massage_on"]), app.encode_word("P3", 0)]),
        ("3", 2, "off", [app.encode_word("P3", app.WORDS["massage_off"])]),
        # ES500's button ends with STOP both ways.
        ("5", 4, "on", [app.encode_word("P1", app.WORDS["massage_on"]), app.encode_word("P1", 0)]),
        ("5", 4, "off", [app.encode_word("P1", app.WORDS["massage_off"]), app.encode_word("P1", 0)]),
    ],
)
async def test_the_massage_button_starts_and_ends_as_its_page_does(product, selector, action, frames):
    ctrl = bed(product, selector)
    ctrl.query_state = AsyncMock()
    ctrl.write_command = AsyncMock()
    with virtual_clock():
        await ctrl.massage_action(action)
    assert [call.args[0] for call in ctrl.write_command.await_args_list] == frames


async def test_turning_on_a_running_premier_massage_does_not_make_it_stronger():
    ctrl = bed("3", 4)
    ctrl.query_state = AsyncMock()
    ctrl.write_command = AsyncMock()
    ctrl._coordinator.controller_state["symphony_massage_running"] = True
    await ctrl.massage_action("on")
    ctrl.write_command.assert_not_awaited()


async def test_a_cut_off_massage_key_still_gets_its_stop():
    ctrl = bed("5", 4)
    stop = app.encode_word("P1", 0)

    async def write(frame, *_args, **_kwargs):
        sent.append(frame)
        if frame != stop:
            raise BleakError("The write failed after it reached the bed")

    sent = []
    ctrl.write_command = write
    with virtual_clock(), pytest.raises(BleakError):
        await ctrl.massage_action("on")
    assert sent[-1] == stop
