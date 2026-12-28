"""Genesis Control 4.2 for iPhone against the keys of its accepted report."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_classic import page_app
from custom_components.adjustable_bed.beds.richmat_classic.controller import STATE
from custom_components.adjustable_bed.beds.richmat_classic.discovery import matching_apps
from custom_components.adjustable_bed.beds.richmat_classic.page_app import SAVES, PageAppController
from custom_components.adjustable_bed.beds.richmat_classic.resource_protocol import Request
from custom_components.adjustable_bed.beds.richmat_classic.transport import select_first
from custom_components.adjustable_bed.card import CardSection
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.const import CONF_RICHMAT_CLASSIC_THIRD_SERVICE
from custom_components.adjustable_bed.profiles import richmat_genesis as data
from custom_components.adjustable_bed.profiles import richmat_page_apps as profile
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import published
from tests.test_richmat_classic import instant as instant
from tests.test_richmat_classic import packets
from tests.test_richmat_classic_transport import Service, Services, channel, route
from tests.test_richmat_family_flow import answer, fields, setup_flow
from tests.test_richmat_page_apps import end, frame, frozen, make, reached

APP = profile.APPS["genesis"]
PRESS = {1: "hold", 2: "tap", 3: "long"}
RESETS = {0x03, 0x62, 0xCB}
SERIAL = "0000ffe5-0000-1000-8000-00805f9b34fb"
SERIAL_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"


def report(layout: str) -> dict:
    return frozen()["genesis"][layout]


def numbered(*services) -> Services:
    """A receiver's table, with the handles the bed gives its services."""
    handle = 1
    for service in services:
        service.handle = handle
        for characteristic in service.characteristics:
            handle += 2
            characteristic.handle = handle
        handle += 10
    return Services(services)


def connect(ctrl: PageAppController, coord, *, one_byte: bool = False) -> None:
    """The link the app would use on this receiver."""
    service = (
        Service(SERIAL, [channel(SERIAL_WRITE, "write"), channel("notify", "notify")])
        if one_byte
        else route(0)
    )
    coord.client.services = numbered(service)
    ctrl._session = ctrl._bed_transport(coord.client)


def bed(layout: str, *, one_byte: bool = False) -> tuple[PageAppController, object]:
    ctrl, coord = make("genesis", layout)
    connect(ctrl, coord, one_byte=one_byte)
    return ctrl, coord


def buttons(ctrl: PageAppController) -> dict[str, object]:
    return {spec.name: spec for spec in ctrl.controller_button_specs}


# ------------------------------------------------------------------- remotes


def test_every_remote_has_the_reports_keys_alarms_and_tabs():
    assert set(APP.layouts) == set(frozen()["genesis"])
    for layout in APP.layouts:
        ctrl, _ = make("genesis", layout)
        ours = sorted(
            (
                PRESS[c.status],
                # What a tap of a lock key does is unknown.
                "" if c.short in (None, "D9") else c.short,
                "" if c.short_old in (None, c.short) else c.short_old,
                (c.long or "") if c.status == 3 or c.mem_special or c.select_special else "",
                ctrl._names[c.node],
            )
            for c in ctrl._controls
            # Hold mode's own Save keys are the long presses of the others.
            if c.node in ctrl._names and not (c.hold_affected and c.view_id.endswith("Long"))
        )
        assert ours == sorted(map(tuple, report(layout)["keys"])), layout
        assert {f"{code:02X}" for code in ctrl._alarm_actions().values()} == set(
            report(layout)["alarms"]
        ), layout
        assert len(ctrl._model.modes) == report(layout)["tabs"], layout
        assert APP.always_framed(layout) == report(layout)["framed"], layout


def distinct() -> list[str]:
    """One remote for each set of keys."""
    rows = {}
    for layout in APP.layouts:
        page = report(layout)
        rows.setdefault((str(page["keys"]), page["framed"], page["tabs"]), layout)
    return list(rows.values())


@pytest.mark.parametrize("one_byte", [False, True])
@pytest.mark.parametrize("part", range(4))
async def test_every_key_of_every_remote_is_sent_by_an_entity(instant, one_byte, part):
    for layout in distinct()[part::4]:
        page = report(layout)
        ctrl, coord = bed(layout, one_byte=one_byte)
        wire = "RAW" if one_byte and not page["framed"] else "FRAMED"
        assert ctrl._session.wire == wire
        sent = await reached(ctrl, coord)
        want = set()
        for _press, short, old, long, _name in page["keys"]:
            codes = [(short, old or short), (long, page.get("old_long", {}).get(long, long))]
            for code, bare in codes:
                if not code or wire == "RAW" and int(code, 16) in data.FRAMED_ONLY.get(layout, ()):
                    continue
                if code == "92":
                    want.add("6e01009201")
                else:
                    want.add(bare.lower() if wire == "RAW" else frame(code))
        runs = [run for group in sent.values() for run in group]
        if wire == "RAW" and layout == "BERM":
            # This box is woken before every key.
            assert {run[0] for run in runs} == {"6d"}
            runs = [run[1:] for run in runs]
        assert {run[0] for run in runs} == want, (layout, {run[0] for run in runs} ^ want)
        for run in runs:
            assert run[-1] == end(wire), (layout, run)


def test_nothing_that_saves_resets_or_locks_hides_behind_another_name():
    for layout in distinct():
        ctrl, _ = bed(layout)
        for spec in ctrl.controller_button_specs:
            key = spec.key.removeprefix("richmat_classic_")
            if not key[0].isdigit():
                continue
            control = ctrl._button(int(key.split("_")[0]))
            long = key.endswith("_long") and not ctrl._long_only(control)
            code = int(control.long, 16) if long else ctrl._key_code(control)
            asks = code in SAVES or code in RESETS or code == 0x84 or spec.name == "Program"
            assert spec.enforce_confirmation == asks, (layout, spec.name)
            assert (code in SAVES) == spec.name.startswith("Save "), (layout, spec.name)
            assert (code in RESETS) == (spec.name == "Factory reset"), (layout, spec.name)
            assert (code == 0x84) == (spec.name == "Lock"), (layout, spec.name)
        assert ctrl.memory_programming_requires_confirmation


@pytest.mark.parametrize(
    ("layout", "names", "absent"),
    [
        # Its foot massage picture sends the reset code.
        ("VVRM", {"Factory reset": 0x62, "Head massage intensity up": 0x4C}, "Foot massage"),
        ("O0RM", {"Factory reset": 0x03}, ""),
        ("UZRM", {"Factory reset": 0x62, "Movie": 0x2E}, "Child lock"),
        ("EQRM", {"Factory reset": 0xCB}, ""),
        # U0RM's reset key sends only the end code.
        ("U0RM", {"Yoga": 0x59}, "Factory reset"),
        # Keys that show one thing and send another.
        ("THRM", {"Head and foot up": 0x29, "Program": 0x45}, "Flat"),
        ("Y7RM", {}, "Flat"),
        ("W7RM", {"Flat": 0x31}, "Memory 4"),
        ("M9RM", {"Memory 1": 0x2E, "Save memory 1": 0x2B}, "Zero gravity"),
        ("UQRM", {"Memory 1": 0x2E}, "Memory 2"),
        ("YPRM", {"Zero gravity": 0x45, "Save memory 3": 0x2D}, "Memory 3"),
        ("KHRM", {"Foot up": 0x26, "Head and foot down": 0x2A}, ""),
        # Other parts than the codes usually move.
        ("T1RM", {"Pillow up": 0x24, "Back up": 0x26, "Thigh up": 0x3F, "Lower leg up": 0x41}, ""),
        ("BERM", {"Back up": 0x3F, "Pillow up": 0x44}, ""),
        ("CJRM", {"Roll left side up": 0x3F, "Roll right side down": 0x42}, "Tilt"),
        ("ZR80", {"Tilt foot end up": 0x5B, "Tilt head end up": 0x5C}, ""),
        ("ABRM", {"Lumbar up": 0x3F}, "Pillow"),
        ("C6RM", {"Right head up": 0x24, "Head up": 0x3F}, ""),
        ("V3RM", {"Head up": 0x34, "Foot down": 0x41, "Memory 1": 0x2E}, "Massage"),
        ("GVRM", {"Head up": 0x31, "Foot up": 0x33, "Foot massage on/off": 0x36, "TV": 0x42}, ""),
        ("0000", {"Head up": 0xDC, "Head down": 0xDD}, ""),
        # Chairs.
        ("KYRM", {"Foot up": 0x26, "Foot down": 0x27}, "Thigh"),
        ("ONRM", {"Head massage on/off": 0x4C, "Foot massage on/off": 0x4E}, "Head massage int"),
        ("THRM", {"Head massage on/off": 0x4C, "Foot massage on/off": 0x4E}, "Foot massage int"),
        ("OVRM", {"Recline chair": 0x24, "Chair upright": 0x25}, "Back"),
        ("APRN", {"Backrest up": 0x24, "Footrest up": 0x26, "Chair upright": 0x21}, "Head"),
        # Fans, and the slider with four stops.
        ("D9RM", {"Fan timer off": 0x8B, "Fan timer 2 hours": 0x5F, "Head fan": 0x4C}, "Massage"),
        ("J2RM", {"Fan off": 0x5E, "Fan timer 5 hours": 0x61}, "Massage"),
    ],
)
async def test_keys_are_named_after_what_they_do(instant, layout, names, absent):
    ctrl, coord = bed(layout)
    specs = buttons(ctrl)
    for name, code in names.items():
        coord.client.write_gatt_char.reset_mock()
        await (specs[name].confirmed_press_fn or specs[name].press_fn)(ctrl)
        assert packets(coord)[0] == frame(code), name
    assert not absent or not [name for name in specs if name.startswith(absent)]


def test_no_key_called_off_shares_its_frame_with_a_timer():
    shared = 0
    for layout in APP.layouts:
        labels = [name for _, code, _, _, name in report(layout)["keys"] if code == "5F"]
        if any(name.startswith("Massage timer 1") for name in labels) and len(labels) > 1:
            shared += 1
            assert not {"Massage off", "Massage on/off", "Fan off"} & set(labels), layout
    assert shared > 80


def test_a_page_of_another_remote_keeps_its_own_code():
    for code, page in data.COPIES.items():
        assert report(code)["keys"] == report(page)["keys"]
        ctrl, _ = make("genesis", code)
        assert ctrl.layout == code
    assert not APP.always_framed("200I") and APP.always_framed("208A")


# ---------------------------------------------------------------- connection


async def started(layout: str, *, one_byte: bool = False):
    ctrl, coord = make("genesis", layout)
    connect(ctrl, coord, one_byte=one_byte)
    ctrl._session = None
    with virtual_clock():
        await ctrl.start_notify()
    return ctrl, coord


@pytest.mark.parametrize(
    ("layout", "one_byte", "alarm"),
    [("A8RM", False, False), ("A8RM", True, False), ("Y6RM", True, True)],
)
async def test_connecting_asks_what_the_bed_has_and_sends_no_start_frame(layout, one_byte, alarm):
    ctrl, coord = await started(layout, one_byte=one_byte)
    questions = ["6e08010178"] if alarm else []
    assert packets(coord) == [*questions, "6e0a000179", "6e1a000088", "6e2100008f"]
    assert ctrl._session.wire == ("RAW" if one_byte else "FRAMED")


def test_the_keys_go_to_the_last_writable_characteristic_of_the_first_service():
    first = Service(
        "custom",
        [channel("a", "write"), channel("b", "write"), channel("c", "write-without-response"),
         channel("d", "notify")],
    )
    hidden = Service("00001801-0000-1000-8000-00805f9b34fb", [channel("changed", "indicate")])
    client = SimpleNamespace(services=numbered(hidden, first, route(0)))
    # Bleak can list a cached table in any order.
    client.services.reverse()
    first.characteristics.reverse()
    link = select_first(client, always_framed=False)
    assert (link.write.uuid, link.notify.uuid, link.wire, link.response) == ("b", "d", "RAW", True)
    assert select_first(client, always_framed=True).wire == "FRAMED"
    for index in (0, 1):
        # The two known characteristics.
        client = SimpleNamespace(services=numbered(route(index)))
        assert select_first(client, always_framed=False).wire == "FRAMED"
    # W4 takes the bare code here; the maker's other apps frame it.
    client = SimpleNamespace(services=numbered(route(3)))
    assert select_first(client, always_framed=False).wire == "RAW"


@pytest.mark.parametrize(
    ("layout", "after", "write", "wire"),
    [
        # The known services come first, whatever stands between, and keep the app's framing.
        ("A8RM", [0], 0, "FRAMED"), ("A8RM", ["serial", 1], 1, "FRAMED"),
        ("A8RM", [2], 2, "RAW"), ("A8RM", [3], 3, "RAW"), ("GLRM", [3], 3, "FRAMED"),
        ("KTRM", [2], 2, "FRAMED"), ("A8RM", ["serial"], "serial", "RAW"), ("GLRM", ["serial"], "serial", "FRAMED"),
    ],
)
def test_a_first_service_that_takes_no_commands_is_passed_over(layout, after, write, wire):
    def serial() -> Service:
        return Service(SERIAL, [channel(SERIAL_WRITE, "write-without-response")])

    ctrl, coord = make("genesis", layout)
    info = Service("0000180a-0000-1000-8000-00805f9b34fb", [channel("model", "read")])
    coord.client.services = numbered(
        info, *(serial() if index == "serial" else route(index) for index in after)
    )
    link = ctrl._bed_transport(coord.client)
    expected = SERIAL_WRITE if write == "serial" else route(write).characteristics[0].uuid
    assert (link.write.uuid, link.wire) == (expected, wire)
    coord.client.services = numbered(info)
    with pytest.raises(ValueError, match="No service"):
        ctrl._bed_transport(coord.client)


@pytest.mark.parametrize("layout", sorted(data.ONE_BYTE_HELD))
async def test_keys_a_one_byte_box_wants_held_are_held_there(instant, layout):
    held = set(report(layout)["one_byte_held"])
    for one_byte in (True, False):
        ctrl, coord = bed(layout, one_byte=one_byte)
        coord.entry.data["motor_pulse_count"] = 3
        found = set()
        for control in ctrl._drawn:
            if not control.one_byte_hold:
                continue
            old = control.short_old or control.short
            found.add(f"{control.short} {old}")
            coord.client.write_gatt_char.reset_mock()
            await ctrl.execute_action(control.node)
            sent = [value for value in packets(coord) if value != "6d"]
            code = old.lower() if one_byte else frame(control.short)
            assert len(sent) > 3 if one_byte else len(sent) == 2
            assert set(sent[:-1]) == {code} and sent[-1] == end("RAW" if one_byte else "FRAMED")
            spec = next(
                (s for s in ctrl.controller_button_specs
                 if s.key == f"richmat_classic_{control.node}"), None,
            )
            # The light and the timers have an entity of their own.
            if spec is not None and not spec.enforce_confirmation:
                assert (spec.hold is not None) == one_byte, spec.name
        assert found == held


@pytest.mark.parametrize("one_byte", [False, True])
@pytest.mark.parametrize(
    "layout",
    ["0000", "6BRM", "A2RM", "A3RM", "BERM", "GMRM", "GVRM", "MMRM", "ONRM", "R2RM", "THRM",
     "TWRM", "TZRM", "V3RM"],
)
def test_a_remote_with_codes_of_its_own_has_its_keys_in_the_right_place(layout, one_byte):
    """By what the report says each key is, not by the code it sends."""
    ctrl, _ = bed(layout, one_byte=one_byte)
    for spec in ctrl.controller_button_specs:
        if not spec.key.removeprefix("richmat_classic_").removesuffix("_long").isdigit():
            continue
        name = spec.name
        if name.startswith("Save "):
            section = CardSection.MEMORY if name[-1].isdigit() else CardSection.PRESETS
        elif "assage" in name:
            section = CardSection.MASSAGE
        elif name.startswith("Memory ") and name[7:].isdigit():
            section = CardSection.MEMORY
        elif name == "Program":
            section = CardSection.UTILITY
        elif name.endswith((" up", " down")):
            section = CardSection.MOTORS
            assert spec.hold is not None and spec.entity_registry_enabled_default, name
        elif name == "Light":
            section = CardSection.LIGHTING
        else:
            assert name in {
                "Flat", "TV", "Lounge", "Zero gravity", "Position 1", "Position 2", "Position 3",
                "Memory A", "Memory B",
            }, name
            section = CardSection.PRESETS
        assert spec.card is not None and spec.card.section is section, (name, spec.card)


def timed(coord, clock) -> list[tuple[int, str]]:
    """Each write, with the virtual milliseconds since the phase began."""
    at: list[tuple[int, str]] = []

    async def write(_char, packet, response):
        at.append((round((clock.now - clock.origin) * 1000), packet.hex()))

    coord.client.write_gatt_char.side_effect = write
    return at


async def test_a_held_key_repeats_every_100_ms_and_a_tap_ends_after_100():
    ctrl, coord = bed("A8RM")
    ctrl._worker.set_interval(ctrl._tick_ms("TWRM0001", "FRAMED"))
    with virtual_clock() as clock:
        at = timed(coord, clock)
        up = next(c.node for c in ctrl._controls if c.short == "24")
        await ctrl.execute_action(up, hold_ms=300)
        assert [when for when, sent in at if sent == frame(0x24)][:3] == [0, 100, 200]
        assert at[-1][1] == end() and at[-1][0] - at[-2][0] <= 100
        at.clear()
        clock.begin_phase()
        await ctrl.execute_action(next(c.node for c in ctrl._controls if c.short == "31"))
        assert at == [(0, frame(0x31)), (100, end())]


@pytest.mark.parametrize("one_byte", [False, True])
async def test_the_lumbar_memory_key_asks_and_ends_with_its_own_frame(instant, one_byte):
    ctrl, coord = bed("AERM", one_byte=one_byte)
    save = buttons(ctrl)["Save lumbar memory"]
    with pytest.raises(ServiceValidationError):
        await save.press_fn(ctrl)
    assert packets(coord) == [] and save.hold is None
    await save.confirmed_press_fn(ctrl)
    assert packets(coord) == ["6e01009201", "6e01009200", end("RAW" if one_byte else "FRAMED")]


async def test_a_mem_or_set_key_is_a_save_button_for_each_position(instant):
    for layout, name, recall, save in (
        ("E3RM", "memory 4", 0xB2, 0xB3), ("KZRM", "memory 3", 0x30, 0x2D),
        ("JERM", "zero gravity", 0x45, 0x66), ("T1RM", "memory 2", 0x2F, 0x2C),
        ("HCRM", "position P", 0x2E, 0x2B),
    ):
        ctrl, coord = bed(layout)
        specs = buttons(ctrl)
        with pytest.raises(ServiceValidationError):
            await specs[f"Save {name}"].press_fn(ctrl)
        assert packets(coord) == [], layout
        await specs[f"Save {name}"].confirmed_press_fn(ctrl)
        assert packets(coord) == [frame(save), end()], layout
        coord.client.write_gatt_char.reset_mock()
        await specs[name[0].upper() + name[1:]].press_fn(ctrl)
        assert packets(coord)[0] == frame(recall), layout
    # The app's MEM key does nothing for TV and zero gravity here.
    assert not {"Save TV", "Save zero gravity"} & set(buttons(bed("KZRM")[0]))


async def test_a_one_byte_bed_never_gets_a_key_that_means_something_else(instant):
    for layout, name in (("ILRM", "Massage timer 30 minutes"), ("U3RM", "Save head and lumbar")):
        framed, _ = bed(layout)
        assert framed.controller_button_available(buttons(framed)[name].key), layout
        ctrl, coord = bed(layout, one_byte=True)
        spec = buttons(ctrl)[name]
        assert not ctrl.controller_button_available(spec.key)
        with pytest.raises(ServiceValidationError):
            await (spec.confirmed_press_fn or spec.press_fn)(ctrl)
        assert packets(coord) == []
    # A3RM's 20 minute key sends the 30 minute code there.
    assert bed("A3RM")[0].massage_timer_options == [10, 20, 30]
    assert bed("A3RM", one_byte=True)[0].massage_timer_options == [10, 30]
    # MMRM has a light of its own on both connections.
    assert bed("MMRM", one_byte=True)[0].supports_lights


async def test_i1rms_light_key_is_a_light_that_turns_on_and_off(instant):
    ctrl, coord = bed("I1RM")
    assert ctrl.supports_discrete_light_control
    await ctrl.lights_on()
    await ctrl.lights_off()
    assert packets(coord) == [frame(0x3C), end(), frame(0x75), end()]


@pytest.mark.parametrize(
    ("layout", "all_off", "tap"),
    [("A8RM", True, 0x24), ("GVRM", False, 0x31), ("V3RM", False, 0x34), ("0000", False, 0xDC)],
)
def test_stop_uses_a_key_of_the_remotes_own_table(layout, all_off, tap):
    keys = bed(layout)[0].stop_keys
    assert (keys.all_off, keys.tap) == (all_off, tap)


# ------------------------------------------------------------------ settings


async def test_the_light_and_aroma_settings(instant):
    ctrl, coord = bed("A8RM")
    ctrl._receive.light_capable = ctrl._receive.aroma_capable = True
    (spec,) = [s for s in ctrl.controller_number_specs if "lamp_timeout" in s.key]
    assert (spec.native_max_value, spec.native_step) == (900, 1)
    await spec.set_fn(ctrl, 0)
    await spec.set_fn(ctrl, 900)
    await ctrl.set_light_color((255, 0, 128))
    await ctrl.execute_request(Request("aroma", aroma_times=(10, 20, 3)))
    assert packets(coord) == [
        "6e0bffff77", "6e0b038400", "6e0cffff786e0d0080fb", "6e1b000a93", "6e1c00149e", "6e1d00038e",
    ]
    with pytest.raises(ServiceValidationError):
        await ctrl.execute_request(Request("lamp_timeout", seconds=901))
    for request in (Request("massage_timer", progress=2), Request("massage_popup", popup="15")):
        # Those are the older apps' slider and page, without an end code.
        with pytest.raises(ServiceValidationError):
            await bed("D1RM")[0].execute_request(request)


async def test_an_alarm_takes_a_position_or_a_massage_and_two_frames_50_ms_apart():
    ctrl, coord = bed("Y6RM")
    capability = ctrl.alarm_capability
    assert set(capability.wake_actions) == {"zero_g", "anti_snore", "memory_1", "memory_2"}
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=45, weekdays=(), wake_action="anti_snore", massage=False,
        massage_zone=None, reference_time=datetime(2026, 1, 1, 6, 0),
    )
    with virtual_clock() as clock:
        at = timed(coord, clock)
        await ctrl.configure_alarm(alarm)
    assert at[1][0] - at[0][0] == 50 and at[1][1] == "6e060046ba"
    assert make("genesis", "ABRM")[0].alarm_capability is None


async def test_a_failed_end_frame_still_lets_the_lumbar_key_go(instant):
    ctrl, coord = bed("AERM")

    async def write(_char, packet, response):
        if packet.hex() == "6e01009200":
            raise BleakError("busy")

    coord.client.write_gatt_char.side_effect = write
    with pytest.raises(BleakError):
        await buttons(ctrl)["Save lumbar memory"].confirmed_press_fn(ctrl)
    assert packets(coord) == ["6e01009201", "6e01009200", end()]


async def test_a_receiver_that_only_groups_gets_no_questions_and_no_keys():
    def grouping() -> Service:
        return Service(
            "0000ffe0-0000-1000-8000-00805f9b34fb",
            [channel("0000ffe1-0000-1000-8000-00805f9b34fb", "notify"),
             channel("0000ffe2-0000-1000-8000-00805f9b34fb", "write")],
        )

    ctrl, coord = make("genesis", "A8RM")
    coord.client.services = numbered(grouping())
    with virtual_clock():
        await ctrl.start_notify()
    assert packets(coord) == [] and ctrl._group_only
    assert ctrl.controller_button_specs == () and not ctrl.supports_stop_all
    with pytest.raises(ServiceValidationError):
        await ctrl.execute_action(1)
    ctrl.validate_group_request()
    assert packets(coord) == []
    # Beside a command service it is passed over, also when it comes first.
    coord.client.services = numbered(grouping(), route(0))
    assert ctrl._bed_transport(coord.client).write.uuid == route(0).characteristics[0].uuid


def notify(ctrl: PageAppController, *values: str) -> None:
    for value in values:
        ctrl._notification(ctrl._session, None, bytearray.fromhex(value))


async def test_the_component_check_waits_for_the_bed_and_reads_its_results(instant):
    ctrl, coord = bed("A8RM")
    specs = buttons(ctrl)
    start, stop = specs["Start component check"], specs["Stop component check"]
    assert not start.entity_registry_enabled_default and start.enforce_confirmation
    assert not ctrl.controller_button_available(start.key)
    with pytest.raises(ServiceValidationError):
        await start.confirmed_press_fn(ctrl)
    # Head and foot motors, massage, light and USB, split over two notifications.
    notify(ctrl, "6e210002", "020101ff")
    assert ctrl.controller_button_available(start.key)
    with pytest.raises(ServiceValidationError):
        await start.press_fn(ctrl)
    await start.confirmed_press_fn(ctrl)
    assert packets(coord) == ["6e22010192"]
    notify(ctrl, "6e222401b5", "6e224c02de", "6e227600", "06", "6e22aa0101")
    state = {}
    for call in coord.handle_controller_state_updates.call_args_list:
        state |= published(*call.args)
    assert state[page_app.SELF_TEST] == "running"
    assert state[page_app.SELF_TEST_PARTS] == {
        "head_motor": "good", "head_massage": "warning", "usb": "fault",
    }
    coord.client.write_gatt_char.reset_mock()
    await stop.press_fn(ctrl)
    assert packets(coord) == ["6e22ff0190"]
    # Stop ends a running check too.
    await start.confirmed_press_fn(ctrl)
    coord.client.write_gatt_char.reset_mock()
    await ctrl.stop_all()
    assert "6e22ff0190" in packets(coord)
    # The next connection still has the buttons, so a released link does not hide them.
    ctrl.on_disconnect()
    after, coord = bed("A8RM")
    after.restore_persisted_app_state(ctrl.persisted_app_state)
    assert after.controller_button_available(start.key)
    await buttons(after)["Start component check"].confirmed_press_fn(after)
    assert packets(coord) == ["6e22010192"]
    with pytest.raises(ValueError, match="saved app selection"):
        after.restore_persisted_app_state({"offers": ["bath"]})


def shown(coord) -> object:
    return [
        update.value
        for call in coord.handle_controller_state_updates.call_args_list
        for update in call.args
        if update.key == page_app.SELF_TEST
    ][-1]


async def test_stop_ends_a_component_check_after_the_link_was_lost(instant):
    ctrl, coord = bed("A8RM")
    notify(ctrl, "6e21000202010195")
    await ctrl.run_self_test(start=True)
    assert shown(coord) == "running"
    ctrl.on_disconnect()
    assert shown(coord) is None
    # A new link has a new controller.
    after, coord = bed("A8RM")
    after.restore_persisted_app_state(ctrl.persisted_app_state)
    notify(after, "6e21000202010195")
    assert shown(coord) == "running"
    # A stop frame that fails leaves the check running, and the next Stop sends it again.
    coord.client.write_gatt_char.side_effect = BleakError("lost")
    with pytest.raises(BleakError):
        await after.stop_all()
    assert after.persisted_app_state["self_test_running"] is True
    coord.client.write_gatt_char.side_effect = None
    coord.client.write_gatt_char.reset_mock()
    await after.stop_all()
    assert "6e22ff0190" in packets(coord) and shown(coord) == "stopped"
    assert "self_test_running" not in after.persisted_app_state


async def test_stop_ends_a_check_whose_start_frame_failed(instant):
    ctrl, coord = bed("A8RM")
    notify(ctrl, "6e21000202010195")
    # The link drops during the write: the bed may have the frame.
    coord.client.write_gatt_char.side_effect = BleakError("lost")
    with pytest.raises(BleakError):
        await ctrl.run_self_test(start=True)
    assert shown(coord) == "running" and ctrl.persisted_app_state["self_test_running"] is True
    ctrl.on_disconnect()
    after, coord = bed("A8RM")
    after.restore_persisted_app_state(ctrl.persisted_app_state)
    await after.stop_all()
    assert "6e22ff0190" in packets(coord) and shown(coord) == "stopped"


async def test_a_stop_frame_that_was_held_back_leaves_the_check_running(instant):
    ctrl, coord = bed("A8RM")
    notify(ctrl, "6e21000202010195")

    def command() -> CommandContext:
        return CommandContext(
            scheduler_token=object(), cancel_event=coord.cancel_command, admitted_stop_epoch=0,
            intent_id="check", kind=CommandKind.COMMAND, group_id=None,
            resources=frozenset({"configuration"}),
        )

    token = _CURRENT_COMMAND_CONTEXT.set(command())
    try:
        await ctrl.run_self_test(start=True)
        coord.cancel_command.set()
        await ctrl.run_self_test(start=False)
        assert packets(coord) == ["6e22010192"] and shown(coord) == "running"
        coord.cancel_command.clear()
        await ctrl.run_self_test(start=False)
        assert packets(coord) == ["6e22010192", "6e22ff0190"] and shown(coord) == "stopped"
        # And a start that never went out leaves none.
        coord.cancel_command.set()
        await ctrl.run_self_test(start=True)
        assert shown(coord) == "stopped"
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)


async def test_a_colour_light_has_the_key_of_the_apps_colour_page(instant):
    ctrl, coord = bed("A8RM")
    toggle = buttons(ctrl)["Colour light on/off"]
    assert not ctrl.controller_button_available(toggle.key)
    with pytest.raises(ServiceValidationError):
        await toggle.press_fn(ctrl)
    notify(ctrl, "6e0e00037f")
    assert ctrl.controller_button_available(toggle.key)
    await toggle.press_fn(ctrl)
    assert packets(coord) == [frame(0x75), end()]
    # These remotes have it on their light key.
    assert "Colour light on/off" not in {*buttons(bed("HERM")[0]), *buttons(bed("GKRM")[0])}


def test_a_bed_can_answer_the_light_question_by_repeating_it():
    ctrl, coord = bed("A8RM")
    assert not ctrl._receive.light_capable
    notify(ctrl, "6e0a000179")
    assert ctrl._receive.light_capable
    # On the next connection it was offered before, but the entities still have to hear it.
    after, coord = bed("A8RM")
    after.restore_persisted_app_state(ctrl.persisted_app_state)
    notify(after, "6e0a000179")
    states = [
        update.value
        for call in coord.handle_controller_state_updates.call_args_list
        for update in call.args
        if update.key == STATE
    ]
    assert states[-1]["light_available"] is True


# --------------------------------------------------------------------- setup


@pytest.mark.parametrize(
    ("name", "layout"),
    [
        ("CFRM0001", "CFRM"), ("208A-22", "208A"), ("FC20", "FC20"), ("brrm1", "BRRM"),
        ("MPE_HJ001234", "ZRA2"), ("MPE_HJ012", "ZRA2"), ("MPE_HJ099", None),
        # The app asks for the code, or shows a menu.
        ("QRRM0001", None), ("Cool Touch", None), ("209A05", None), ("ZRS10001", None),
        # Pages that close the app, factory pages, desks and hoops.
        ("JKRM0001", None), ("RMCS0001", None), ("TEST0001", None), ("FWRM0001", None),
        ("X3RM0001", None), ("BSRM0001", None), ("DQRM0001", None),
    ],
)
def test_the_first_four_letters_of_the_name_pick_the_remote(name, layout):
    assert APP.layout_for_name(name) == layout
    asks = name.upper().startswith(data.ASKS)
    assert APP.scan_matches(name) == (layout is not None or asks)


async def test_setup_asks_the_remote_and_not_for_the_third_service(hass):
    for app, asked in (("genesis", False), ("ohkawa", True)):
        flow = setup_flow(hass, "A8RM0001")
        result, _ = await answer(flow, app)
        advanced = fields(result).get("advanced")
        names = {str(key) for key in fields(result)}
        if advanced is not None:
            schema = result["data_schema"].schema[advanced].schema.schema
            names |= {str(key) for key in schema}
        assert "product_type" in names
        assert (CONF_RICHMAT_CLASSIC_THIRD_SERVICE in names) == asked, app


def test_russian_opens_the_russian_page():
    assert APP.layout_for_name("OTRM0001") == "OTRM"
    assert APP.layout_for_name("OTRM0001", russian=True) == "O0RM"


def test_the_app_is_suggested_by_name_except_for_names_anything_can_have():
    assert "genesis" in matching_apps("A8RM0001") and matching_apps("GLRM0001") == ("genesis",)
    for name in ("0000-1234", "COOL AIR", "209ABC"):
        assert APP.scan_matches(name) and matching_apps(name) == ()
