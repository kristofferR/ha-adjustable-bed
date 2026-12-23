"""Instant Comfort and Personal Comfort 1.6 on the Air-Pedic choice."""

import asyncio

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed.codec import air_pedic as wire
from custom_components.adjustable_bed.codec import comfort_air
from custom_components.adjustable_bed.profiles.air_pedic import PROFILES, base_frame
from tests import comfort_air_vectors as vectors
from tests.test_air_pedic import clock as clock
from tests.test_air_pedic import receiver

OPS = {
    "ports": wire.PORTS,
    "pressure": wire.PRESSURE,
    "reserve": wire.RESERVE,
    "stop": wire.STOP,
}


@pytest.mark.parametrize("app", ["IC", "PC"])
def test_vectors(app):
    for route, action, level, uuid, frame in getattr(vectors, f"{app}_BASE"):
        assert base_frame(PROFILES[route], action, level) == (uuid, bytes.fromhex(frame))
        if route == "rev_lumbar" and not action.startswith("lumbar_"):
            assert base_frame(PROFILES["rev"], action, level) == (uuid, bytes.fromhex(frame))
    for ports, request, side, target, current, frame in getattr(vectors, f"{app}_ANM"):
        if target is None:
            actual = comfort_air.anm(ports, OPS[request], side)
        else:
            actual = comfort_air.anm_target(
                ports, side, wire.Pressure(*target), wire.Pressure(current or 0, None)
            )
        assert actual.hex() == frame
    targets = [
        wire.ras_target(side, wire.Pressure(frame[1], frame[0]))
        for side, (_, data) in zip(wire.SIDES, getattr(vectors, f"{app}_RAS"), strict=False)
        for frame in (bytes.fromhex(data),)
    ]
    assert [(uuid, data.hex()) for uuid, data in (*targets, wire.ras_stop())] == list(
        getattr(vectors, f"{app}_RAS")
    )


@pytest.mark.parametrize(
    ("name", "variant", "accepted"),
    [
        ("Reverie-1", "rev", True),
        ("RPLC-7", "rev_lumbar", True),
        ("REV-9", "instant_base_pillow", True),
        ("reverie", "instant_base", True),
        ("REV-9", "reverie", False),
        ("ANM-1", "comfort_anm", True),
        ("ras-1", "comfort_ras", True),
        ("ras-1", "comfort_anm", False),
        ("ANM-1", "instant_base", False),
        ("Reverie-1", "comfort_ras", False),
    ],
)
def test_receiver_names(name, variant, accepted):
    assert PROFILES[variant].accepts(name) is accepted


class Pump:
    """An ANM pump as the frozen reports describe it."""

    def __init__(self, ctrl, ports, levels=(20, 25, 30, 35)):
        self.ctrl, self.ports, self.levels = ctrl, ports, levels
        self.sent = []
        self.answers = {}

    async def write(self, _char, packet, **_kwargs):
        op = packet[2]
        self.sent.append((asyncio.get_running_loop().time(), packet.hex()))
        code = self.answers.get(op, op)
        if code is not None:
            body = bytes([0x55, self.ports, code, *self.levels, packet[7], 0, 0xAA])
            self.ctrl.receive(wire.ANM_NOTIFY, body)

    def frames(self, *ops):
        return [frame for _, frame in self.sent if bytes.fromhex(frame)[2] in ops]


async def pump(hass, ports, **kwargs):
    ctrl, c = await receiver(hass, "comfort_anm")
    device = Pump(ctrl, ports, **kwargs)
    c.client.write_gatt_char.side_effect = device.write
    await ctrl.start_notify()
    return ctrl, c, device


def number(ctrl, key):
    return next(spec for spec in ctrl.controller_number_specs if spec.key == key)


@pytest.mark.parametrize("ports", [0, 2])
async def test_two_port_pump_names_sides_as_the_app_does(hass, clock, ports):
    ctrl, c, device = await pump(hass, ports)
    assert device.sent[0][1] == "5502920000000003ecaa"
    # Reply bytes 4 and 5 are the right and the left side.
    assert c.controller_state["air_pedic_right_middle"] == 25
    assert c.controller_state["air_pedic_left_middle"] == 30
    assert [spec.key for spec in ctrl.controller_number_specs] == [
        "air_pedic_right_middle",
        "air_pedic_left_middle",
    ]
    device.answers = {1: 0x85, 2: 0x85}
    await number(ctrl, "air_pedic_left_middle").set_fn(ctrl, 20)
    await number(ctrl, "air_pedic_right_middle").set_fn(ctrl, 30)
    assert device.frames(1, 2) == ["550202141400000384aa", "5502011e1e00000296aa"]


async def test_four_port_pump_gets_both_zones(hass, clock):
    ctrl, c, device = await pump(hass, 4)
    assert (
        c.controller_state["air_pedic_right_middle"],
        c.controller_state["air_pedic_right_ends"],
    ) == (20, 25)
    assert (
        c.controller_state["air_pedic_left_middle"],
        c.controller_state["air_pedic_left_ends"],
    ) == (30, 35)
    device.answers = {3: 0x85}
    # The app loses the middle target here and sends the ends in both bytes.
    await ctrl.set_display_pressures("left", 40, 25)
    await number(ctrl, "air_pedic_left_middle").set_fn(ctrl, 25)
    assert device.frames(3) == [
        comfort_air.anm(4, 3, "left", wire.Pressure(40, 25)).hex(),
        comfort_air.anm(4, 3, "left", wire.Pressure(25, 35)).hex(),
    ]
    assert bytes.fromhex(device.frames(3)[0])[3:5] == bytes([40, 25])


async def test_untouched_zone_is_kept_within_the_accepted_range(hass, clock):
    ctrl, _, device = await pump(hass, 4, levels=(20, 25, 30, 3))
    device.answers = {3: 0x85}
    await ctrl.set_display_pressures("left", 40, None)
    assert bytes.fromhex(device.frames(3)[0])[3:5] == bytes([40, 10])


async def test_direction_uses_a_reading_from_this_connection(hass, clock):
    ctrl, c, device = await pump(hass, 2)
    # The app forgets the pressure with the link and then inflates a deflate.
    ctrl.on_disconnect()
    assert not ctrl.values
    ctrl, c, device = await pump(hass, 2)
    device.levels = (0, 40, 40, 0)
    device.answers = {2: 0x85}
    await ctrl.set_display_pressures("left", 35, None)
    assert device.frames(0x83, 0x69, 1, 2)[-5:-2] == [
        "5502830000000003ddaa",
        "5502690000000003c3aa",
        comfort_air.anm(2, 2, "left", wire.Pressure(35, None)).hex(),
    ]


STOPS = ["55020400000000035eaa"] * 4


async def test_cancelled_reservation_is_stopped(hass, clock):
    ctrl, c, device = await pump(hass, 2)
    device.answers = {wire.RESERVE: None}
    task = asyncio.create_task(ctrl.set_display_pressures("left", 20, None))
    await asyncio.sleep(1)
    c.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert device.frames(1, 2) == []
    assert device.frames(wire.STOP) == STOPS


@pytest.mark.parametrize("reading", ["before", "after"])
@pytest.mark.parametrize("cancel", [False, True])
async def test_change_that_cannot_read_the_pump_is_stopped(hass, clock, reading, cancel):
    ctrl, c, device = await pump(hass, 2)
    before = len(device.sent)
    device.answers = {2: 0x85}
    blocked = False

    async def write(char, packet, **kwargs):
        nonlocal blocked
        changed = any(bytes.fromhex(frame)[2] == 2 for _, frame in device.sent[before:])
        silent = packet[2] == wire.PRESSURE and changed == (reading == "after") and not blocked
        if silent:
            blocked = True
            device.sent.append((0, packet.hex()))
            if cancel:
                c.cancel_command.set()
            return
        await device.write(char, packet, **kwargs)

    c.client.write_gatt_char.side_effect = write
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await ctrl.set_display_pressures("left", 20, None)
    assert device.frames(wire.STOP) == STOPS


async def test_refused_target_sends_nothing(hass, clock):
    ctrl, _, device = await pump(hass, 2)
    before = len(device.sent)
    for middle, ends in ((9, None), (20, 20)):
        with pytest.raises(ServiceValidationError):
            await ctrl.set_display_pressures("left", middle, ends)
    assert len(device.sent) == before


async def test_busy_pump_is_stopped_after_the_reply_limit(hass, clock):
    ctrl, _, device = await pump(hass, 2)
    device.answers = {wire.RESERVE: 0x88}
    with pytest.raises(TimeoutError):
        await ctrl.set_display_pressures("left", 20, None)
    assert device.frames(1, 2) == []
    assert device.frames(wire.STOP) == STOPS
    assert ctrl.requires_connection_reset


async def test_time_limit_stops_once_and_never_starts_again(hass, clock):
    ctrl, _, device = await pump(hass, 2)
    device.answers = {2: 0x99}
    with pytest.raises(TimeoutError):
        await ctrl.set_display_pressures("left", 20, None)
    times = {bytes.fromhex(frame)[2]: at for at, frame in device.sent}
    assert times[wire.STOP] - times[2] == pytest.approx(90)
    # The app leaves the change queued, so its next poll reserves the side again.
    device.answers = {}
    await asyncio.sleep(30)
    await ctrl.async_refresh_diagnostics()
    assert device.frames(wire.RESERVE, 1, 2) == ["5502690000000003c3aa", "550202141400000384aa"]
    assert device.frames(wire.STOP) == STOPS[:1]


async def test_ras_sides_and_kept_ends(hass, clock):
    ctrl, c = await receiver(hass, "comfort_ras")
    left, right, status = (wire.ras_read(side) for side in ("left", "right", None))
    values = {left: bytes([5, 30, 5]), right: bytes([40, 45, 40])}
    states = [bytes(2), bytes(2), bytes([4, 0]), bytes(2)]

    async def read(char, **_kwargs):
        return states.pop(0) if char.uuid == status else values[char.uuid]

    c.client.read_gatt_char.side_effect = read
    await ctrl.start_notify()
    assert c.controller_state["air_pedic_left_middle"] == 30
    assert c.controller_state["air_pedic_right_middle"] == 45
    record = c.handle_controller_state_updates.side_effect
    seen = []

    def publish(*updates):
        record(*updates)
        seen.append(set(c.controller_state.values()))

    c.handle_controller_state_updates.side_effect = publish
    await number(ctrl, "air_pedic_left_middle").set_fn(ctrl, 20)
    char, packet = c.client.write_gatt_char.await_args.args
    assert (char.uuid, packet) == wire.ras_target("left", wire.Pressure(20, 10))
    assert any("left_lumbar_deflating" in states for states in seen)


async def test_ras_malformed_reading_is_stopped(hass, clock):
    ctrl, c = await receiver(hass, "comfort_ras")
    short = False

    async def read(char, **_kwargs):
        if char.uuid == wire.ras_read(None):
            return bytes(2)
        return bytes([40, 30] if short else [40, 30, 40])

    c.client.read_gatt_char.side_effect = read
    await ctrl.start_notify()
    short = True
    with pytest.raises(HomeAssistantError):
        await ctrl.set_display_pressures("left", 20, None)
    sent = [(x.args[0].uuid, x.args[1]) for x in c.client.write_gatt_char.await_args_list]
    assert sent == [wire.ras_stop()] * 4


@pytest.mark.parametrize(
    ("variant", "setting"), [("instant_base", "010a0000"), ("instant_base_pillow", "010a0100")]
)
async def test_instant_comfort_base(hass, clock, variant, setting):
    ctrl, c = await receiver(hass, variant)
    pillow = variant.endswith("pillow")
    await ctrl.start_notify()

    def sent():
        calls = [
            (x.args[0].uuid[4:8], x.args[1].hex()) for x in c.client.write_gatt_char.await_args_list
        ]
        c.client.write_gatt_char.reset_mock()
        return calls

    assert sent() == [("1020", "00"), ("1022", "00")]
    covers = {spec.key: spec for spec in ctrl.motor_control_specs}
    assert list(covers) == ["back", "legs", *(["pillow"] if pillow else [])]
    await covers["back"].open_fn(ctrl)
    assert sent() == [("1021", "01"), ("1021", "00")]
    if pillow:
        await covers["pillow"].close_fn(ctrl)
        assert sent() == [("1020", "02"), ("1020", "00")]
        await ctrl.stop_all()
        assert sent() == [("1021", "00"), ("1022", "00"), ("1020", "00")]
    buttons = {spec.key: spec for spec in ctrl.controller_button_specs}
    assert "air_pedic_wake" not in buttons
    setup = buttons["instant_comfort_pillow_setup"]
    assert setup.requires_confirmation and setup.enforce_confirmation and setup.config
    await setup.press_fn(ctrl)
    assert sent() == [("10e0", setting)]
    with pytest.raises(ServiceValidationError):
        await ctrl.program_memory(1)
    assert sent() == []
    await ctrl.program_memory_confirmed(4)
    assert sent() == [("10d0", "87")]
