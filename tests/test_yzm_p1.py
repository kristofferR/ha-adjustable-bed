"""Frozen bytes sent by the YZM P1 Home Assistant entities and actions."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import bluetooth
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from voluptuous import Invalid

from custom_components.adjustable_bed.alarm import WEEKDAYS
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from scripts.wire_snapshot import FakeServices

DOMAIN = "adjustable_bed"
SERVICE = "00003000-0606-0505-0404-030302020101"
WRITE = "00003001-0606-0505-0404-030302020101"
NOTIFY = "00003002-0606-0505-0404-030302020101"
ADDRESS = "AA:BB:CC:DD:EE:FF"
VECTORS = json.loads((Path(__file__).parent / "fixtures" / "yzm_p1_vectors.json").read_text())
GATT = {
    "services": {SERVICE: [WRITE, NOTIFY]},
    "properties": {WRITE: ["write"], NOTIFY: ["notify"]},
}

LIFT_SCOPE = {
    15: "all", 13: "left", 14: "right", 7: "head", 11: "foot",
    5: "left_head", 9: "left_foot", 6: "right_head", 10: "right_foot",
}
FIRM_SCOPE = {
    0x33: "all", 0x31: "left", 0x32: "right", 0x23: "head_foot", 0x13: "waist",
    0x21: "left_head_foot", 0x22: "right_head_foot", 0x11: "left_waist", 0x12: "right_waist",
}


def lift_status(levels=(3, 6, 9, 12), mode=0, cisleep=False):
    lh, lf, rh, rf = levels
    air_fill = (0, 0, 0) if cisleep else (6, 5, 10)
    return bytes((0xBB, 0x14, 0x31, 5, lh, rh, lf, rf, mode, *air_fill, 0, 0, 6, 42, 65, 0, 0))


def general_status(settings, current=(0, 0)):
    return bytes((0xBB, 0x12, 0x31, 1, 0, *settings[:2], 0, 0, *current, 0, 72, 15, 1, 0, 1))


def waist_status(settings):
    return bytes((0xBB, 0x0D, 0x31, 6, *settings[2:], 0, 0, 16, 32, 0, 0))


class Home:
    def __init__(self, hass, client, entry):
        self.hass = hass
        self.client = client
        self.entry = entry
        self.coordinator = entry_runtime(hass, entry.entry_id)
        registry = er.async_get(hass)
        self.entities = {
            (row.domain, row.unique_id.split(f"{entry.unique_id}_", 1)[-1].removeprefix(f"controller_{row.domain}_")):
                row.entity_id
            for row in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        self.device = device.id

    def push(self, *frames):
        char, callback = self.client.start_notify.await_args.args
        for frame in frames:
            callback(char, bytearray(frame))

    @property
    def writes(self):
        return [call.args[1].hex().upper() for call in self.client.write_gatt_char.await_args_list]

    def settle_targets(self):
        """Deliver target feedback before replaying an independent captured case."""
        if not self.writes:
            return
        frame = bytes.fromhex(self.writes[-1])
        if frame[:3] == bytes.fromhex("AA0AC7"):
            self.push(lift_status(frame[3:7], cisleep=self.entry.data["bed_type"] == "cisleep"))
        elif frame[:3] == bytes.fromhex("AA08C5"):
            self.push(general_status(frame[3:7]), waist_status(frame[3:7]))

    async def call(self, domain, service, **values):
        self.client.write_gatt_char.reset_mock()
        await self.hass.services.async_call(domain, service, values, blocking=True)
        return self.writes

    async def action(self, service, **values):
        return await self.call(DOMAIN, service, device_id=self.device, **values)

    async def number(self, key, value):
        return await self.call("number", "set_value", entity_id=self.entities["number", key], value=value)

    async def button(self, name):
        return await self.call("button", "press", entity_id=self.entities["button", name])

    async def switch(self, name, enabled):
        return await self.call("switch", "turn_on" if enabled else "turn_off", entity_id=self.entities["switch", name])

    async def select(self, name, option):
        return await self.call("select", "select_option", entity_id=self.entities["select", name], option=option)


@pytest.fixture
async def launch(
    hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations,
    mock_async_ble_device_from_address,
):
    async def setup(app, layout, name="YZM_02", *, address=ADDRESS, supported=True, gatt=GATT, write_uuid=WRITE, enabled_entities=(), **options):
        client = mock_bleak_client
        client.services = FakeServices(gatt)
        client.name = name
        mock_async_ble_device_from_address.return_value.name = name

        async def write(char, data, *, response):
            assert response and char.uuid == write_uuid and data

        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()
        client.write_gatt_char = AsyncMock(side_effect=write)
        data = {
            "address": address, "ble_device_name": name, "bed_type": app, "name": name,
            "protocol_variant": layout, "connection_mode": "always", **options,
        }
        profile = setup_profile_for(data)
        assert profile is not None
        entry = MockConfigEntry(domain=DOMAIN, title=name, unique_id=address,
                                data={**data, **profile.settled(data)})
        entry.add_to_hass(hass)
        for platform, key in enabled_entities:
            er.async_get(hass).async_get_or_create(
                platform, DOMAIN, f"{address}_{key}", config_entry=entry, disabled_by=None,
            )
        assert await hass.config_entries.async_setup(entry.entry_id) is supported
        if not supported:
            assert client.write_gatt_char.await_count == 0
            return None
        await hass.async_block_till_done()
        coordinator = entry_runtime(hass, entry.entry_id)
        assert await coordinator.async_connect()
        await hass.async_block_till_done()
        return Home(hass, client, entry)
    return setup


@pytest.mark.parametrize(("name", "services", "expected"), [
    ("YZM_02", [SERVICE], {"mindcloud", "cisleep"}),
    ("yzm_03-other", [SERVICE], {"mindcloud", "cisleep"}),
    ("YZM", [SERVICE], {"mindcloud", "cisleep"}),
    ("LF", [SERVICE], {"mindcloud"}),
    ("YZM-32", [SERVICE], set()),
    ("YZT_03", [SERVICE], set()),
    ("CL_03", [SERVICE], set()),
    ("YZM_02", [], set()),
    ("Random", [SERVICE], set()),
])
def test_discovery_choices(mock_bluetooth_service_info, name, services, expected):
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = name
    info.service_uuids = info.advertisement.service_uuids = services
    existing = detect_bed_type_detailed(info)
    assert not {"mindcloud", "cisleep"}.intersection([existing.bed_type, *(existing.ambiguous_types or [])])
    found = detect_new_bed(info)
    assert {"mindcloud", "cisleep"}.intersection([found.bed_type, *(found.ambiguous_types or [])]) == expected


@pytest.mark.parametrize(("app", "layout", "expected"), [
    ("mindcloud", "mirrored", "AA0AC70706070614141412"),
    ("mindcloud", "shared_foot", "AA0AC70706090614141412"),
    ("mindcloud", "split", "AA0AC70706090614141412"),
    ("cisleep", "mirrored", "AA0AC7070607061412"),
    ("cisleep", "shared_foot", "AA0AC7070609061412"),
    ("cisleep", "split", "AA0AC70706090C1412"),
])
async def test_layout_sliders_preserve_other_axes(launch, app, layout, expected):
    home = await launch(app, layout)
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 7)
    assert home.writes == []
    home.push(lift_status(cisleep=app == "cisleep"))
    assert await home.number("yzm_lift_0", 7) == [expected]
    if layout == "split" and app == "mindcloud":
        assert ("number", "yzm_lift_3") not in home.entities
        assert ("button", "yzm_right_foot_up") not in home.entities
        assert await home.number("yzm_lift_1", 19) == ["AA0AC70713091314141412"]
        assert await home.action("yzm_p1_lift", action="set", scope="right_foot", level=14) == [
            "AA0AC70713090E1412"
        ]
    assert not home.coordinator.controller.supports_single_address_pairing


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_heat_levels(launch, profile):
    home = await launch(profile, "split", **({"yzm_head_limit": "29"} if profile == "mindcloud" else {}))
    suffix = "1D12" if profile == "mindcloud" else ""
    for level in range(6):
        assert await home.number("yzm_heat", level) == [f"AA05C4{level:02X}{suffix}"]
    for value, wire_level in ((3.75, 3), (0, 0), (1, 1)):
        assert await home.action("yzm_p1_heat", level=value) == [f"AA05C4{wire_level:02X}{suffix}"]




async def test_cisleep_pregnancy_seed_and_child_gate(launch):
    home = await launch("cisleep", "split")
    for mode, enabled, expected in ((8, True, "09"), (9, False, "08"), (0, True, "01"), (1, False, "00")):
        home.push(lift_status(mode=mode, cisleep=True))
        assert await home.switch("yzm_anti_snore", enabled) == [f"AA0AD8{expected}000000000000"]
        home.push(lift_status(mode=int(expected), cisleep=True))
    home.push(lift_status(mode=4, cisleep=True))
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 7)
    assert home.writes == []
    assert await home.switch("yzm_child", False) == ["AA0AD800000000000000"]
    home.push(lift_status(cisleep=True))
    assert await home.switch("yzm_child", True) == ["AA0AD804000000000000"]
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 7)
    assert home.writes == []
    home.push(lift_status(mode=0, cisleep=True))
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 7)
    home.push(lift_status(mode=4, cisleep=True))
    home.push(lift_status(mode=0, cisleep=True))
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 7)
    assert await home.switch("yzm_child", False) == ["AA0AD800000000000000"]
    home.push(lift_status(mode=0, cisleep=True))
    home.push(lift_status(mode=15, cisleep=True))
    with pytest.raises(ServiceValidationError):
        await home.switch("yzm_anti_snore", True)
    with pytest.raises(ServiceValidationError, match="current bed status"):
        await home.action("yzm_p1_lift", action="set", scope="left_head", level=7)
    assert home.writes == []


async def test_mindcloud_mode_select(launch):
    home = await launch("mindcloud", "mirrored", "LF")
    for option, code in (("off", 0), ("anti_snore", 1), ("pregnancy", 4),
                         ("pregnancy_child", 8), ("pregnancy_child_anti_snore", 9)):
        home.push(lift_status())
        assert await home.select("yzm_mode", option) == [f"AA0AD8{code:02X}0000000000001412"]
        home.push(lift_status(mode=code))


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_wake_and_air_fill(launch, profile):
    home = await launch(profile, "split")
    if profile == "mindcloud":
        assert await home.action("set_alarm", time="06:35:00", enabled=True,
                                 weekdays=["monday", "friday", "sunday"]) == ["AA08D106235103001412"]
        assert await home.action("yzm_p1_air_fill", hour=6, minute=5,
                                 weekdays=["tuesday", "thursday"]) == ["AA07C806050A00001412"]
    else:
        days = [WEEKDAYS[index] for index in (0, 2, 4, 6)]
        assert await home.action("set_alarm", time="06:42:00", enabled=True, weekdays=days) == ["AA08D1062A551400"]
        assert await home.action("set_alarm", time="06:42:00", enabled=False) == ["AA08D1062A001400"]
        with pytest.raises(ServiceValidationError):
            await home.action("yzm_p1_air_fill", hour=6, minute=5, weekdays=["tuesday"])


async def test_mindcloud_voice_dispatch_frozen_vectors(launch):
    home = await launch("mindcloud", "split")
    for row in VECTORS["mindcloud"]:
        if row["builder"] != "voice":
            continue
        data = row["inputs"]
        action, flags = data["action"], data["flags"]
        home.push(lift_status(data.get("lift_state", (4, 7, 12, 15))), general_status(data.get(
            "firmness_state", (24, 40, 55, 91))), waist_status(data.get("firmness_state", (24, 40, 55, 91))))
        level = data.get("amount", 0)
        if action in (8, 10):
            frames = await home.number("yzm_heat", int(level) if action == 10 else int(not flags & 128))
        elif action in (3, 4, 5):
            frames = await home.action("yzm_p1_firmness", action=("increase", "decrease", "set")[action - 3],
                                       scope=FIRM_SCOPE[flags], level=level)
        else:
            verb = {0: "raise", 1: "lower", 2: "set", 12: "flat", 13: "sleep", 14: "get_up",
                    15: "relax", 16: "tv", 17: "reading"}[action]
            scope = LIFT_SCOPE[flags] if action <= 12 else {1: "left", 2: "right", 3: "all"}.get(flags & 3, "all")
            fields = {"level": level} if action < 3 else {}
            frames = await home.action("yzm_p1_lift", action=verb, scope=scope, **fields)
        assert frames == [row["expected_bytes"]], row["id"]
        home.settle_targets()


async def test_cisleep_voice_scopes_and_presets(launch):
    home = await launch("cisleep", "split")
    home.push(lift_status(cisleep=True))
    assert await home.action("yzm_p1_lift", action="flat", scope="all") == ["AA0AC7000000001412"]
    home.settle_targets()
    for row in VECTORS["cisleep"]:
        match row["builder"]:
            case "voice_flat":
                home.push(bytes.fromhex(row["inputs"]["packet"]))
                frames = await home.action("yzm_p1_lift", action="flat", scope=LIFT_SCOPE[row["inputs"]["flags"]])
            case "preset":
                home.push(lift_status(mode=row["inputs"]["bed_mode"], cisleep=True))
                preset = row["inputs"]["name"]
                if preset == "flat":
                    frames = await home.call("button", "press", entity_id=home.entities["button", "preset_flat"])
                else:
                    frames = await home.button(f"yzm_{preset}")
            case _:
                continue
        assert frames == [row["expected_bytes"]], row["id"]
        home.settle_targets()


@pytest.mark.parametrize(("layout", "name"), [("mirrored", "YZM"), ("shared_foot", "YZM_03"), ("split", "YZM_02")])
async def test_cisleep_scoped_actions_use_the_four_axis_voice_targets(launch, layout, name):
    home = await launch("cisleep", layout, name)
    # Closure literals, including the effective action from combined sync and TV utterances.
    for action, scope, level, frame in (
        ("raise", "head", 3, "AA0AC706060C0C1412"),
        ("lower", "foot", 1, "AA0AC70305090B1412"),
        ("raise", "foot", 1, "AA0AC70307090D1412"),
        ("raise", "left", 18, "AA0AC71414090C1412"),
        ("raise", "left_foot", 2.5, "AA0AC70308090C1412"),
        ("lower", "right_foot", 15, "AA0AC7030609001412"),
        ("lower", "all", 7, "AA0AC7000002051412"),
        ("set", "right", 20, "AA0AC7030614141412"),
        ("set", "right_head", 15.9, "AA0AC703060F0C1412"),
        ("set", "left_head", 1.75, "AA0AC70106090C1412"),
        ("sleep", "all", None, "AA0AC7000000001412"),
        ("get_up", "all", None, "AA0AC7110011001412"),
        ("relax", "all", None, "AA0AC70A0A0A0A1412"),
        ("tv", "left", None, "AA0AC70A00090C1412"),
        ("tv", "all", None, "AA0AC70A000A001412"),
        ("reading", "right", None, "AA0AC7030611061412"),
    ):
        # Reported pregnancy leaves the scoped preset targets unchanged.
        home.push(lift_status(mode=8, cisleep=True))
        fields = {"level": level} if level is not None else {}
        assert await home.action("yzm_p1_lift", action=action, scope=scope, **fields) == [frame]
        home.settle_targets()

    for action, scope, level, frame in (
        ("increase", "left", 8, "AA08C51914231E"),
        ("increase", "all", 100, "AA08C564646464"),
        ("decrease", "left_head_foot", 10, "AA08C50514191E"),
        ("set", "waist", 17.9, "AA08C50F141111"),
        ("set", "right_head_foot", 100, "AA08C50F64191E"),
        ("set", "right", 25, "AA08C50F191919"),
        ("set", "head_foot", 25, "AA08C51919191E"),
        ("set", "left_waist", 20, "AA08C50F14141E"),
        ("set", "right_waist", 18, "AA08C50F141912"),
    ):
        settings = (15, 20, 25, 30)
        home.push(general_status(settings), waist_status(settings))
        assert await home.action("yzm_p1_firmness", action=action, scope=scope, level=level) == [frame]
        home.settle_targets()


async def test_cisleep_ignores_04_and_reports_pregnancy_from_05(launch):
    home = await launch("cisleep", "split", enabled_entities=(("binary_sensor", "yzm_pregnancy"),))
    correct = bytes.fromhex("BB1431050309060C080000000000062A410000")
    conflicting = bytes.fromhex("BB1431040C0609030400000000000000000000")
    home.push(correct, conflicting)
    await home.hass.async_block_till_done()
    pregnancy = home.entities["binary_sensor", "yzm_pregnancy"]
    assert home.hass.states.get(pregnancy).state == "on"
    assert await home.action("yzm_p1_lift", action="tv", scope="left") == ["AA0AC70A00090C1412"]
    home.push(lift_status(mode=9, cisleep=True), conflicting)
    assert await home.switch("yzm_anti_snore", False) == ["AA0AD808000000000000"]
    home.push(lift_status(mode=8, cisleep=True))
    await home.hass.async_block_till_done()
    assert home.hass.states.get(pregnancy).state == "on"
    home.push(lift_status(cisleep=True))
    await home.hass.async_block_till_done()
    assert home.hass.states.get(pregnancy).state == "off"


async def test_cisleep_scoped_lift_normalizes_status_and_keeps_child_gate(launch):
    home = await launch("cisleep", "split")
    report = (25, 21, 22, 23)
    for action, scope, fields, frame in (
        ("lower", "left_head", {"level": 1}, "AA0AC7131414141412"),
        ("tv", "left", {}, "AA0AC70A0014141412"),
        ("reading", "right", {}, "AA0AC7141411061412"),
        ("flat", "left", {}, "AA0AC7000014001412"),
        ("flat", "right", {}, "AA0AC7140000001412"),
        ("set", "left_head", {"level": 4}, "AA0AC7041414141412"),
    ):
        home.push(lift_status(report, 8, cisleep=True))
        assert await home.action("yzm_p1_lift", action=action, scope=scope, **fields) == [frame]
        home.settle_targets()
    home.push(lift_status(report, 4, cisleep=True))
    with pytest.raises(ServiceValidationError, match="Child mode"):
        await home.action("yzm_p1_lift", action="reading", scope="right")
    assert not home.writes


async def test_cisleep_scoped_firmness_normalizes_requested_levels_and_rejects_malformed_orders(launch):
    home = await launch("cisleep", "split")
    settings = (17, 18, 19, 101)
    for action, level, frame in (
        ("increase", 1, "AA08C50F141464"),
        ("increase", 3, "AA08C514141464"),
        ("set", 17, "AA08C511141464"),
        ("decrease", 21.99, "AA08C500141464"),
    ):
        home.push(general_status(settings, (80, 90)), waist_status(settings))
        assert await home.action("yzm_p1_firmness", action=action, scope="left_head_foot", level=level) == [frame]
        home.settle_targets()
    for level in (22, 35):
        home.push(general_status(settings), waist_status(settings))
        with pytest.raises(ServiceValidationError, match="decrease is too large"):
            await home.action("yzm_p1_firmness", action="decrease", scope="all", level=level)
        assert not home.writes


async def test_cisleep_absolute_firmness_survives_a_stale_unselected_zone(launch):
    home = await launch("cisleep", "split")
    home.push(general_status((15, 20)), waist_status((15, 20, 25, 30)))
    assert await home.action("yzm_p1_firmness", action="set", scope="left_head_foot", level=17) == ["AA08C51114191E"]
    home.push(general_status((15, 20)))
    assert await home.action("yzm_p1_firmness", action="set", scope="right_head_foot", level=25) == ["AA08C51119191E"]
    home.push(general_status((17, 25)))
    assert await home.action("yzm_p1_firmness", action="set", scope="right_head_foot", level=30) == ["AA08C50F1E191E"]


@pytest.mark.parametrize(("profile", "minimum"), [("cisleep", 15), ("mindcloud", 20)])
async def test_scoped_actions_reject_conflicting_arguments_before_writing(launch, profile, minimum):
    home = await launch(profile, "split")
    home.push(lift_status(), general_status((17, 18)), waist_status((17, 18, 19, 30)))
    for fields in (
        {"action": "raise", "scope": "head"},
        {"action": "set", "scope": "right_foot", "level": 20.25},
        {"action": "flat", "scope": "all", "level": 7},
        {"action": "sleep", "scope": "left"},
        {"action": "reading", "scope": "head"},
    ):
        with pytest.raises(ServiceValidationError):
            await home.action("yzm_p1_lift", **fields)
        assert not home.writes
    with pytest.raises(ServiceValidationError, match=rf"at least {minimum}"):
        await home.action("yzm_p1_firmness", action="set", scope="all", level=minimum - 0.25)
    assert not home.writes
    for service, fields in (
        ("yzm_p1_lift", {"action": "raise", "scope": "head", "level": True}),
        ("yzm_p1_firmness", {"action": "set", "scope": "all", "level": "nan"}),
        ("yzm_p1_heat", {"level": 5.25}),
        ("yzm_p1_heat", {"level": "inf"}),
    ):
        with pytest.raises(Invalid):
            await home.action(service, **fields)
        assert not home.writes


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_fitting_triggers_from_fresh_measured_feedback(launch, profile):
    home = await launch(profile, "split")
    settings = (40, 40, 25, 40)
    home.push(general_status(settings, (95, 95)), waist_status(settings))
    run = asyncio.create_task(home.action("yzm_p1_fit", mattress_side="left", level=55, confirmed=True))

    async def wait_for_count(count):
        async with asyncio.timeout(2):
            while len(home.writes) < count:
                await asyncio.sleep(0.001)

    await wait_for_count(1)
    home.push(general_status(settings, (90, 100)))
    await asyncio.sleep(0)
    assert len(home.writes) == 1
    for count, measured in enumerate((95, 30, 70, 20), 2):
        home.push(general_status(settings, (measured, 0)))
        await wait_for_count(count)
    home.push(general_status(settings, (55, 0)))
    suffix = "1412" if profile == "mindcloud" else ""
    assert await run == [f"AA08C5{value}281928{suffix}" for value in ("6E", "14", "50", "1E", "37")]


@pytest.mark.parametrize(("layout", "sides"), [
    ("mirrored", ("",)), ("shared_foot", ("", "_right")), ("split", ("", "_right")),
])
async def test_mindcloud_presets_memory_and_arrow_reachability(launch, layout, sides):
    home = await launch("mindcloud", layout)
    for side in sides:
        right = side == "_right"
        head_index = 2 if right else 0
        for button, targets in (("tv", (20, 10)), ("relax", (10, 10)),
                                ("all_up", (10, 13) if right and layout == "split" else (10 if right else 4, 7)),
                                ("all_down", (8, 11) if right and layout == "split" else (8 if right else 2, 5))):
            home.push(lift_status())
            head, foot = targets
            lh = 3 if right else head
            rh = head if right or layout == "mirrored" else 9
            assert await home.button(f"yzm_{button}{side}") == [
                "AA0AC7" + bytes((lh, foot, rh, foot, 20, 20, 20, 18)).hex().upper()
            ]
            home.settle_targets()
        home.push(lift_status())
        save = home.entities["button", f"yzm_save_memory{side}"]
        assert await home.call(DOMAIN, "press_confirmed", entity_id=save, confirmed=True) == []
        home.push(lift_status((1, 2, 3, 4)))
        head, foot = ((9, 12) if layout == "split" else (9, 6)) if right else (3, 6)
        lh = 1 if right else head
        rh = head if right or layout == "mirrored" else 3
        assert await home.button(f"yzm_memory{side}") == [
            "AA0AC7" + bytes((lh, foot, rh, foot, 20, 20, 20, 18)).hex().upper()
        ]
        home.settle_targets()
        for axis in (("right_head",) if right else ("head", "foot")):
            home.push(lift_status())
            control = f"yzm_{axis}_up"
            frames = await home.button(control)
            assert len(frames) == 1 and frames[0].startswith("AA0AC7"), (axis, head_index)
            home.settle_targets()


async def test_reconnect_ignores_prior_notification_callbacks(launch):
    home = await launch("cisleep", "split")
    home.push(lift_status(cisleep=True))
    assert await home.number("yzm_lift_0", 7) == ["AA0AC70706090C1412"]
    old_char, old_callback = home.client.start_notify.await_args.args
    await home.coordinator.async_disconnect()
    home.client.is_connected = True
    assert await home.coordinator.async_connect()
    old_callback(old_char, bytearray(lift_status(cisleep=True)))
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_lift_0", 7)
    assert home.writes == []
    home.push(lift_status((4, 7, 8, 10), cisleep=True))
    assert await home.number("yzm_lift_0", 7) == ["AA0AC70707080A1412"]


async def test_mindcloud_hold_releases_without_a_stop_packet(launch):
    home = await launch("mindcloud", "mirrored")
    home.push(lift_status())
    run = asyncio.create_task(home.action("hold_control", control="head_up", duration=1.5))
    async with asyncio.timeout(2):
        while len(home.writes) < 2:
            await asyncio.sleep(0.005)
    before = home.writes[:]
    with pytest.raises(ServiceValidationError, match="can still move"):
        await home.hass.services.async_call(DOMAIN, "stop_all", {"device_id": home.device}, blocking=True)
    await asyncio.gather(run, return_exceptions=True)
    assert before == ["AA0AC70406040614141412", "AA0AC70506050614141412"]
    assert home.writes == before


@pytest.mark.parametrize(("profile", "name", "writer"), [
    ("mindcloud", "YZM-02", ["write"]),
    ("mindcloud", "YZT_03", ["write"]),
    ("cisleep", "LF", ["write"]),
    ("cisleep", "YZM_02", ["write-without-response"]),
    ("cisleep", "Generic", ["write"]),
])
async def test_protected_other_and_wrong_writer_routes_never_send(launch, profile, name, writer):
    await launch(profile, "split", name, supported=False, gatt={
        **GATT, "properties": {WRITE: writer, NOTIFY: ["notify"]},
    })


async def test_multi_receiver_target_cannot_send_partial_command(launch):
    from custom_components.adjustable_bed.pairing_candidates import active_pairing_candidates

    first = await launch("mindcloud", "split", "YZM_02")
    second = await launch("mindcloud", "split", "YZM_03", address="AA:BB:CC:DD:EE:01")
    assert not active_pairing_candidates(first.hass)
    with pytest.raises(ServiceValidationError):
        await first.call(
            DOMAIN, "yzm_p1_lift", device_id=[first.device, second.device], action="flat", scope="all",
        )
    assert first.writes == second.writes == []


async def test_cisleep_reports_wake_firmness_and_bed_sleep(launch):
    home = await launch("cisleep", "split", enabled_entities=(
        ("sensor", "yzm_wake_schedule"), ("sensor", "yzm_firmness_current_0"),
        ("sensor", "yzm_heart_left"), ("binary_sensor", "yzm_snore_left"),
    ))
    home.push(lift_status(cisleep=True), general_status((10, 20, 30, 40), (85, 40)))
    await home.hass.async_block_till_done()
    for platform, key, state in (
        ("sensor", "yzm_wake_schedule", "06:42"),
        ("sensor", "yzm_firmness_current_0", "85"),
        ("sensor", "yzm_heart_left", "72"),
        ("binary_sensor", "yzm_snore_left", "on"),
    ):
        assert home.hass.states.get(home.entities[platform, key]).state == state
    await home.coordinator.async_disconnect()
    await home.hass.async_block_till_done()
    assert home.hass.states.get(home.entities["sensor", "yzm_wake_schedule"]).state in ("unknown", "unavailable")


async def test_fitting_cancels_while_waiting_without_a_release_write(launch):
    home = await launch("cisleep", "split")
    home.push(general_status((10, 20, 30, 40)), waist_status((10, 20, 30, 40)))
    run = asyncio.create_task(home.action("yzm_p1_fit", mattress_side="right", level=55, confirmed=True))
    async with asyncio.timeout(2):
        while not home.writes:
            await asyncio.sleep(0.005)
    assert home.writes == ["AA08C50A6E1E28"]
    with pytest.raises(ServiceValidationError, match="can still move"):
        await home.hass.services.async_call(DOMAIN, "stop_all", {"device_id": home.device}, blocking=True)
    await asyncio.gather(run, return_exceptions=True)
    home.push(general_status((10, 20, 30, 40), (0, 100)))
    assert home.writes == ["AA08C50A6E1E28"]


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep", "yunzhimian", "ldfy"])
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_manual_setup_offers_app_and_layout(
    hass, monkeypatch, mock_bleak_client, mock_async_ble_device_from_address, profile,
):
    from homeassistant.config_entries import SOURCE_USER

    from custom_components.adjustable_bed import config_flow
    from tests.form_helpers import answer_app, form_fields, options_of

    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_, **_options: [])
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: False)
    mock_bleak_client.services = FakeServices(GATT)
    mock_async_ble_device_from_address.return_value.name = "DemoBed" if profile == "yunzhimian" else "YZM_02"
    manager = hass.config_entries.flow
    result = await manager.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await manager.async_configure(result["flow_id"], {"address": "manual"})
    result = await answer_app(hass, result, profile)
    result = await manager.async_configure(result["flow_id"], {"address": ADDRESS})
    assert result["step_id"] == "finish_settings", result
    fields = form_fields(result["data_schema"])
    layouts = {"mirrored", "shared_foot"} if profile == "ldfy" else {"mirrored", "shared_foot", "split"}
    selected = "shared_foot" if profile == "ldfy" else "split"
    assert set(options_of(fields["protocol_variant"])) == layouts
    assert ("yzm_head_limit" in fields) == ("yzm_foot_limit" in fields) == (profile == "mindcloud")
    answers = {"name": "YZM P1 bed", "connection_mode": "idle", "protocol_variant": selected}
    if profile == "mindcloud":
        answers.update(yzm_head_limit="28", yzm_foot_limit="17")
    result = await manager.async_configure(result["flow_id"], answers)
    assert result["type"] == "create_entry", result
    assert result["data"]["bed_type"] == profile
    assert result["data"]["protocol_variant"] == selected
    if profile == "mindcloud":
        assert result["data"]["yzm_head_limit"] == "28"
        assert result["data"]["yzm_foot_limit"] == "17"
    assert mock_bleak_client.write_gatt_char.await_count == 0


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_stale_status_preserves_acknowledged_sibling_targets(launch, profile):
    home = await launch(profile, "split")
    cisleep = profile == "cisleep"
    initial = (10, 20, 30, 40)
    home.push(general_status(initial), waist_status(initial), lift_status(cisleep=cisleep))
    suffix = "" if cisleep else "1412"

    assert await home.number("yzm_firmness_0", 35) == ["AA08C523141E28" + suffix]
    home.push(general_status(initial))
    assert await home.number("yzm_firmness_1", 45) == ["AA08C5232D1E28" + suffix]
    home.push(general_status((35, 45, 30, 40)))
    assert await home.number("yzm_firmness_2", 50) == ["AA08C5232D3228" + suffix]

    await home.number("yzm_lift_0", 7)
    home.push(lift_status(cisleep=cisleep))
    assert await home.number("yzm_lift_2", 10) == [
        "AA0AC707060A0C1412" if cisleep else "AA0AC707060A0614141412"
    ]


@pytest.mark.parametrize("mode", ["idle", "release"])
async def test_reconnect_waits_for_current_status_but_heat_is_independent(launch, mode):
    home = await launch("cisleep", "split", connection_mode=mode)
    await home.coordinator.async_disconnect()

    assert await home.number("yzm_heat", 2) == ["AA05C402"]
    await home.coordinator.async_disconnect()

    def on_subscribe(char, callback):
        asyncio.get_running_loop().call_later(
            0.1, callback, char, bytearray(lift_status(cisleep=True))
        )

    home.client.start_notify.side_effect = on_subscribe
    assert await home.number("yzm_lift_0", 7) == ["AA0AC70706090C1412"]


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_link_version_replaces_waist_controls_with_traction(
    launch, mock_async_ble_device_from_address, profile,
):
    home = await launch(profile, "split", "YZM_02", connection_mode="release")
    old = home.entities["number", "yzm_firmness_2"]
    assert ("switch", "yzm_traction_left") not in home.entities

    await home.coordinator.async_disconnect()
    home.client.name = mock_async_ble_device_from_address.return_value.name = "YZM_03"
    with pytest.raises(ServiceValidationError):
        await home.number("yzm_firmness_2", 60)
    assert not home.writes
    await home.hass.async_block_till_done()
    state = home.hass.states.get(old)
    assert state is None or state.state == "unavailable"

    current = Home(home.hass, home.client, home.entry)
    suffix = "1412" if profile == "mindcloud" else ""
    assert await current.switch("yzm_traction_left", True) == ["07061700001400" + suffix]


async def test_stop_interrupts_initial_status_wait(launch, monkeypatch):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    home = await launch("cisleep", "split")
    waiting = asyncio.Event()
    cancellable = controller.cancellable

    async def track_wait(operation, cancel):
        waiting.set()
        return await cancellable(operation, cancel)

    monkeypatch.setattr(controller, "cancellable", track_wait)
    motion = asyncio.create_task(home.number("yzm_lift_0", 7))
    async with asyncio.timeout(1):
        await waiting.wait()
        with pytest.raises(ServiceValidationError, match="can still move"):
            await home.action("stop_all")
        home.push(lift_status(cisleep=True))
        await asyncio.gather(motion, return_exceptions=True)
    assert home.writes == []


@pytest.mark.parametrize(("name", "expected"), [
    (None, set()),
    ("YZM_02", {"mindcloud", "cisleep"}),
    ("LF", {"mindcloud"}),
    ("YZM-02", set()),
])
def test_reconfigure_qualifies_shared_service_suggestions(
    hass, mock_bluetooth_service_info, monkeypatch, name, expected,
):
    from custom_components.adjustable_bed import fitting_apps

    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = name
    info.service_uuids = info.advertisement.service_uuids = [SERVICE]
    monkeypatch.setattr(fitting_apps.bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    choices = fitting_apps.fitting_app_choices(
        hass, {"bed_type": "diagnostic", "address": ADDRESS}, (SERVICE,)
    )
    assert {"mindcloud", "cisleep"}.intersection(choices) == expected


@pytest.mark.parametrize(("source", "app", "name", "gatt", "valid"), [
    ("user", "cisleep", "YZM_02", "no_response", False),
    ("user", "cisleep", "YZM-02", "yzm_p1", False),
    ("reconfigure", "cisleep", "YZM_02", "no_response", False),
    ("reconfigure", "cisleep", "YZM_02", "yzm_p1", True),
    ("user", "yunzhimian", "DemoBed", "yzm_p1", True),
    ("reconfigure", "yunzhimian", "YZM_02", "yzm_p1", False),
    ("user", "ldfy", "YZM_03", "yzm_p1", True),
    ("user", "ldfy", "ECBed-01", "ecbed", True),
    ("user", "ldfy", "OKIN-01", "okin_0", True),
    ("reconfigure", "ldfy", "OKIN-01", "okin_5", True),
    ("reconfigure", "ldfy", "OKIN-01", "ecbed", False),
    ("user", "ldfy", "LF-01", "yzm_p1", False),
])
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_setup_and_reconfigure_probe_the_yzm_receiver(
    hass, monkeypatch, mock_bleak_client, mock_async_ble_device_from_address,
    source, app, name, gatt, valid,
):
    from custom_components.adjustable_bed import config_flow
    from tests.form_helpers import answer_app, form_fields, options_of, past_fitting_apps
    from tests.test_config_flow import _advance_progress, _fresh_gate

    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_a, **_kw: [])
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: True)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock(return_value=(None, None)))
    probe = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", probe)
    layout = "shared_foot" if app == "ldfy" else "split"
    layouts = json.loads((Path(__file__).parent / "fixtures/wire_inputs/yzm_p1.json").read_text())["layouts"]
    if gatt == "no_response":
        layouts["yzm_p1"]["properties"][WRITE] = ["write-without-response"]
        gatt = "yzm_p1"
    mock_bleak_client.services = FakeServices(layouts[gatt])
    mock_async_ble_device_from_address.return_value.name = name
    manager = hass.config_entries.flow
    context = {"source": source}
    entry = None
    original = {}
    if source == "reconfigure":
        entry = MockConfigEntry(
            domain=DOMAIN, version=5, unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Bed", "bed_type": "linak"},
        )
        entry.add_to_hass(hass)
        original = dict(entry.data)
        context["entry_id"] = entry.entry_id

    evidence, device = _fresh_gate("local", -60)
    device.name, device.address = name, ADDRESS
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    result = await manager.async_init(DOMAIN, context=context)
    if source == "reconfigure":
        result = await past_fitting_apps(hass, result)
        result = await manager.async_configure(result["flow_id"], {"bed_type": app})
        assert result["step_id"] == "profile_questions", result
        result = await manager.async_configure(result["flow_id"], {"protocol_variant": layout})
    else:
        result = await manager.async_configure(result["flow_id"], {"address": "manual"})
        result = await answer_app(hass, result, app)
        result = await manager.async_configure(result["flow_id"], {"address": ADDRESS})
    if result["step_id"] == "finish_settings":
        result = await manager.async_configure(result["flow_id"], {
            "name": "Bed", "connection_mode": "idle", "protocol_variant": layout,
        })
    result = await _advance_progress(hass, result)

    if source == "reconfigure":
        assert result["step_id"] == ("migration_confirm" if valid else "migration_check_failed"), result
        assert entry is not None and entry.data == original
    else:
        assert result["step_id"] == "verify_connection", result
        fields = form_fields(result["data_schema"])
        if valid:
            assert "action" not in fields
        else:
            assert "finish" not in options_of(fields["action"])
    assert probe.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    manager.async_abort(result["flow_id"])


async def test_delayed_gatt_read_cannot_replace_newer_lift_notification(launch, mock_bleak_client):
    async def answer(char):
        if getattr(char, "uuid", char) != NOTIFY:
            return b""
        sender, callback = mock_bleak_client.start_notify.await_args.args
        callback(sender, bytearray(lift_status((3, 8, 9, 12), cisleep=True)))
        return lift_status((3, 1, 9, 12), cisleep=True)

    mock_bleak_client.read_gatt_char = AsyncMock(side_effect=answer)
    home = await launch("cisleep", "split", gatt={
        **GATT, "properties": {WRITE: ["write"], NOTIFY: ["notify", "read"]},
    })
    assert await home.number("yzm_lift_0", 7) == ["AA0AC70708090C1412"]


@pytest.mark.parametrize(("head_limit", "foot_limit", "expected"), [
    ("20", "18", "AA08D106230003001412"),
    ("26", "12", "AA08D106230003001A0C"),
])
async def test_mindcloud_alarm_off_retains_the_selected_time(launch, head_limit, foot_limit, expected):
    home = await launch("mindcloud", "mirrored", yzm_head_limit=head_limit, yzm_foot_limit=foot_limit)
    assert await home.action("set_alarm", enabled=False, time="06:35:00") == [expected]


async def test_mindcloud_air_fill_off_uses_zero_mask_at_the_selected_time(launch):
    home = await launch("mindcloud", "mirrored")
    arm = {"hour": 23, "minute": 45}
    assert await home.action("yzm_p1_air_fill", enabled=False, **arm) == ["AA07C8172D0000001412"]
    assert await home.action("yzm_p1_air_fill", weekdays=[], **arm) == ["AA07C8172D0000001412"]
    with pytest.raises(ServiceValidationError):
        await home.action("yzm_p1_air_fill", enabled=True, weekdays=[], **arm)
    assert not home.writes


async def test_mindcloud_air_fill_sensor_reads_the_receiver_schedule(launch):
    home = await launch("mindcloud", "split", enabled_entities=(("sensor", "yzm_air_fill_schedule"),))
    sensor = home.entities["sensor", "yzm_air_fill_schedule"]
    home.push(bytes.fromhex("BB1431050309060C0006050A0000062A410000"))
    await home.hass.async_block_till_done()
    assert home.hass.states.get(sensor).state == "06:05 (Tue, Thu)"
    assert await home.action("yzm_p1_air_fill", hour=23, minute=45, enabled=False) == ["AA07C8172D0000001412"]
    assert home.hass.states.get(sensor).state == "06:05 (Tue, Thu)"
    home.push(bytes.fromhex("BB1431050309060C00172D000000062A410000"))
    await home.hass.async_block_till_done()
    assert home.hass.states.get(sensor).state == "unknown"


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_target_reversal_keeps_the_new_value_through_a_matching_old_report(launch, profile):
    home = await launch(profile, "split")
    cisleep = profile == "cisleep"
    suffix = "1412" if cisleep else "14141412"
    home.push(lift_status((3, 6, 9, 6), cisleep=cisleep))
    await home.number("yzm_lift_0", 7)
    await home.number("yzm_lift_0", 3)
    # Zero movement while the new target is being confirmed is indistinguishable
    # from a duplicate report of the level before either command.
    home.push(lift_status((3, 6, 9, 6), cisleep=cisleep))
    home.push(lift_status((7, 6, 9, 6), cisleep=cisleep))
    assert await home.number("yzm_lift_2", 10) == ["AA0AC703060A06" + suffix]

    home.push(general_status((30, 40)), waist_status((30, 40, 50, 60)))
    await home.number("yzm_firmness_0", 75)
    await home.number("yzm_firmness_0", 30)
    home.push(general_status((30, 40)), general_status((75, 40)))
    assert await home.number("yzm_firmness_2", 65) == [
        "AA08C51E28413C" + ("" if cisleep else "1412")
    ]


async def test_expired_unconfirmed_lift_needs_a_status_before_sending(launch, monkeypatch):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "TARGET_CONFIRM_TIMEOUT", 0)
    home = await launch("cisleep", "split")
    home.push(lift_status(cisleep=True))
    await home.number("yzm_lift_0", 7)
    with pytest.raises(ServiceValidationError, match="current bed status"):
        await home.number("yzm_lift_2", 10)
    assert not home.writes
    home.push(lift_status((4, 6, 9, 12), cisleep=True))
    assert await home.number("yzm_lift_2", 10) == ["AA0AC704060A0C1412"]


async def test_unconfirmed_non_locking_mode_allows_retry_after_timeout_and_report(launch, monkeypatch):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "MODE_CONFIRM_TIMEOUT", 0.2)
    home = await launch("cisleep", "split")
    home.push(lift_status(cisleep=True))
    assert await home.switch("yzm_anti_snore", True) == ["AA0AD801000000000000"]
    home.push(lift_status(cisleep=True))
    with pytest.raises(ServiceValidationError, match="current bed status"):
        await home.number("yzm_lift_0", 7)
    await asyncio.sleep(0.22)
    with pytest.raises(ServiceValidationError, match="current bed status"):
        await home.switch("yzm_anti_snore", True)
    home.push(lift_status(cisleep=True))
    assert await home.switch("yzm_anti_snore", True) == ["AA0AD801000000000000"]


@pytest.mark.parametrize("rejected", [True, False])
async def test_child_disable_commits_matching_status_only_on_ack(launch, rejected):
    from bleak.exc import BleakError
    from homeassistant.exceptions import HomeAssistantError

    home = await launch("cisleep", "split")
    state = home.entities["switch", "yzm_child"]
    home.push(lift_status(cisleep=True))
    await home.switch("yzm_child", True)
    # An explicit disable can supersede a still-unconfirmed enable.
    entered = asyncio.Event()
    release = asyncio.Event()
    backend = home.client.write_gatt_char.side_effect

    async def disable(*_args, **_kwargs):
        entered.set()
        await release.wait()
        if rejected:
            raise BleakError("Rejected")

    home.client.write_gatt_char.side_effect = disable
    async with asyncio.timeout(1):
        task = asyncio.create_task(home.switch("yzm_child", False))
        await entered.wait()
        home.push(lift_status(cisleep=True))
        assert home.hass.states.get(state).state == "on"
        release.set()
        if rejected:
            with pytest.raises(HomeAssistantError):
                await task
        else:
            assert await task == ["AA0AD800000000000000"]
    home.client.write_gatt_char.side_effect = backend
    if rejected:
        with pytest.raises(ServiceValidationError, match="Child mode"):
            await home.number("yzm_lift_0", 7)
        assert not home.writes
        await home.switch("yzm_child", False)
        assert home.hass.states.get(state).state == "on"
        home.push(lift_status(cisleep=True))
    assert home.hass.states.get(state).state == "off"
    assert await home.number("yzm_lift_0", 7) == ["AA0AC70706090C1412"]


async def test_mindcloud_mode_four_restricts_lift(launch):
    home = await launch("mindcloud", "mirrored")
    home.push(lift_status())
    await home.select("yzm_mode", "pregnancy")
    home.push(lift_status(mode=4))
    home.push(lift_status(mode=0))
    with pytest.raises(ServiceValidationError, match="MindCloud restricts lift movement"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes
    backend = home.client.write_gatt_char.side_effect
    home.client.write_gatt_char.side_effect = TimeoutError("lost unlock response")
    with pytest.raises(TimeoutError):
        await home.select("yzm_mode", "anti_snore")
    home.client.write_gatt_char.side_effect = backend
    home.push(lift_status(mode=1))
    with pytest.raises(ServiceValidationError, match="MindCloud restricts lift movement"):
        await home.number("yzm_lift_0", 7)
    assert await home.select("yzm_mode", "anti_snore") == ["AA0AD8010000000000001412"]
    home.push(lift_status(mode=0))
    with pytest.raises(ServiceValidationError, match="MindCloud restricts lift movement"):
        await home.number("yzm_lift_0", 7)
    home.push(lift_status(mode=1))
    assert await home.number("yzm_lift_0", 7) == ["AA0AC70706070614141412"]


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_mode_four_without_gatt_ack_stays_locked_after_reconnecting(launch, profile):
    home = await launch(profile, "split")
    cisleep = profile == "cisleep"
    report = lift_status(cisleep=cisleep)
    home.push(report)
    backend = home.client.write_gatt_char.side_effect
    home.client.write_gatt_char.side_effect = TimeoutError("lost mode response")
    with pytest.raises(TimeoutError):
        if cisleep:
            await home.switch("yzm_child", True)
        else:
            await home.select("yzm_mode", "pregnancy")
    assert home.writes == ["AA0AD804000000000000" + ("" if cisleep else "1412")]
    home.client.write_gatt_char.side_effect = backend
    home.push(report)
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    await home.coordinator.async_disconnect()
    home.client.start_notify.side_effect = lambda char, callback: callback(char, bytearray(report))
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes
    writes = await (home.switch("yzm_child", False) if cisleep else home.select("yzm_mode", "off"))
    assert writes == ["AA0AD800000000000000" + ("" if cisleep else "1412")]
    home.push(report)
    assert await home.number("yzm_lift_0", 7) == [
        "AA0AC70706090C1412" if cisleep else "AA0AC70706090614141412"
    ]


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
@pytest.mark.parametrize("connection_mode", ["always", "idle", "release"])
@pytest.mark.parametrize("lost_response", [False, True])
async def test_mode_four_restriction_persists_across_multiple_reconnects(
    launch, profile, connection_mode, lost_response,
):
    home = await launch(profile, "split", connection_mode=connection_mode)
    cisleep = profile == "cisleep"
    suffix = "" if cisleep else "1412"
    expected_lift = "AA0AC70706090C1412" if cisleep else "AA0AC70706090614141412"
    report = lift_status(cisleep=cisleep)
    first = home.coordinator.controller
    assert first is not None

    async def set_lock(enabled: bool):
        if cisleep:
            return await home.switch("yzm_child", enabled)
        return await home.select("yzm_mode", "pregnancy" if enabled else "off")

    home.client.start_notify.side_effect = lambda char, callback: callback(char, bytearray(report))
    await home.coordinator.async_disconnect()

    backend = home.client.write_gatt_char.side_effect
    if lost_response:
        home.client.write_gatt_char.side_effect = TimeoutError("lost mode response")
        with pytest.raises(TimeoutError):
            await set_lock(True)
    else:
        assert await set_lock(True) == ["AA0AD804000000000000" + suffix]
    assert home.writes == ["AA0AD804000000000000" + suffix]
    second = home.coordinator.controller
    assert second is not None and second is not first
    home.client.write_gatt_char.side_effect = backend

    await home.coordinator.async_disconnect()
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes
    third = home.coordinator.controller
    assert third is not None and third is not second and third is not first

    # A lost unlock response must also remain locked across another reconnect.
    home.client.write_gatt_char.side_effect = TimeoutError("lost unlock response")
    with pytest.raises(TimeoutError):
        await set_lock(False)
    assert home.writes == ["AA0AD800000000000000" + suffix]
    home.client.write_gatt_char.side_effect = backend

    await home.coordinator.async_disconnect()
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes

    assert await set_lock(False) == ["AA0AD800000000000000" + suffix]
    home.push(report)
    assert await home.number("yzm_lift_0", 7) == [expected_lift]

    await home.coordinator.async_disconnect()
    assert await home.number("yzm_lift_0", 7) == [expected_lift]


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
@pytest.mark.parametrize("connection_mode", ["always", "idle", "release"])
async def test_cleared_mode_four_restriction_stays_cleared_after_later_reconnects(
    launch, profile, connection_mode,
):
    home = await launch(profile, "split", connection_mode=connection_mode)
    cisleep = profile == "cisleep"
    suffix = "" if cisleep else "1412"
    expected_lift = "AA0AC70706090C1412" if cisleep else "AA0AC70706090614141412"
    report = lift_status(cisleep=cisleep)
    first = home.coordinator.controller
    assert first is not None

    async def set_lock(enabled: bool):
        if cisleep:
            return await home.switch("yzm_child", enabled)
        return await home.select("yzm_mode", "pregnancy" if enabled else "off")

    home.push(report)
    backend = home.client.write_gatt_char.side_effect
    home.client.write_gatt_char.side_effect = TimeoutError("lost mode response")
    with pytest.raises(TimeoutError):
        await set_lock(True)
    assert home.writes == ["AA0AD804000000000000" + suffix]
    home.client.write_gatt_char.side_effect = backend

    home.client.start_notify.side_effect = lambda char, callback: callback(char, bytearray(report))
    await home.coordinator.async_disconnect()
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes
    second = home.coordinator.controller
    assert second is not None and second is not first

    assert await set_lock(False) == ["AA0AD800000000000000" + suffix]
    home.push(report)
    assert await home.number("yzm_lift_0", 7) == [expected_lift]

    await home.coordinator.async_disconnect()
    assert await home.number("yzm_lift_0", 7) == [expected_lift]
    third = home.coordinator.controller
    assert third is not None and third is not second and third is not first


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
async def test_uncertain_lift_write_needs_new_status_to_preserve_other_axis(launch, monkeypatch, profile):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "STATUS_TIMEOUT", 0.01)
    home = await launch(profile, "split")
    cisleep = profile == "cisleep"
    home.push(lift_status(cisleep=cisleep))
    # The lost response supersedes a still-unconfirmed edit on this axis.
    await home.number("yzm_lift_0", 5)
    backend = home.client.write_gatt_char.side_effect

    async def lost_response(*_args, **_kwargs):
        # A notification during the write is insufficient to recover a lost response.
        home.push(lift_status(cisleep=cisleep))
        raise TimeoutError("lost lift response")

    home.client.write_gatt_char.side_effect = lost_response
    with pytest.raises(TimeoutError):
        await home.number("yzm_lift_0", 18)
    assert home.writes[0].startswith("AA0AC712")
    home.client.write_gatt_char.side_effect = backend
    with pytest.raises(ServiceValidationError, match="current bed status"):
        await home.number("yzm_lift_2", 7)
    assert not home.writes
    home.push(lift_status((18, 6, 9, 12), cisleep=cisleep))
    assert await home.number("yzm_lift_2", 7) == [
        "AA0AC71206070C1412" if cisleep else "AA0AC71206070614141412"
    ]


async def test_uncertain_firmness_write_needs_both_status_reports(launch, monkeypatch):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "STATUS_TIMEOUT", 0.01)
    home = await launch("cisleep", "split")
    home.push(general_status((20, 30)), waist_status((20, 30, 40, 50)))
    await home.number("yzm_firmness_0", 50)
    await home.number("yzm_firmness_1", 35)
    backend = home.client.write_gatt_char.side_effect
    home.client.write_gatt_char.side_effect = TimeoutError("lost firmness response")
    with pytest.raises(TimeoutError):
        await home.number("yzm_firmness_0", 60)
    assert home.writes == ["AA08C53C232832"]
    home.client.write_gatt_char.side_effect = backend
    home.push(general_status((60, 30)))
    with pytest.raises(ServiceValidationError, match="current bed status"):
        await home.number("yzm_firmness_3", 25)
    assert not home.writes
    home.push(waist_status((60, 30, 40, 50)))
    # The other side's acknowledged target still takes precedence over its old report.
    assert await home.number("yzm_firmness_3", 25) == ["AA08C53C232819"]


@pytest.mark.parametrize("acknowledged", [True, False])
async def test_stop_after_lift_submission_settles_before_followup(launch, monkeypatch, acknowledged):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "STATUS_TIMEOUT", 0.01)
    home = await launch("cisleep", "split")
    home.push(lift_status(cisleep=True))
    entered, resume = asyncio.Event(), asyncio.Event()
    backend = home.client.write_gatt_char.side_effect

    async def write(*_args, **_kwargs):
        entered.set()
        await resume.wait()
        if not acknowledged:
            raise TimeoutError("lost lift response")

    home.client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        command = asyncio.create_task(home.number("yzm_lift_0", 18))
        await entered.wait()
        cancelled = home.coordinator.cancel_command
        stop = asyncio.create_task(home.hass.services.async_call(
            DOMAIN, "stop_all", {"device_id": home.device}, blocking=True,
        ))
        await cancelled.wait()
        assert not stop.done()
        resume.set()
        if acknowledged:
            await command
        else:
            with pytest.raises(TimeoutError):
                await command
        with pytest.raises(ServiceValidationError, match="can still move"):
            await stop
    assert home.writes == ["AA0AC71206090C1412"]
    home.client.write_gatt_char.side_effect = backend
    if not acknowledged:
        with pytest.raises(ServiceValidationError, match="current bed status"):
            await home.number("yzm_lift_2", 7)
        assert not home.writes
        home.push(lift_status((18, 6, 9, 12), cisleep=True))
    assert await home.number("yzm_lift_2", 7) == ["AA0AC71206070C1412"]


async def test_stop_during_memory_save_keeps_both_split_sides(launch, monkeypatch):
    from custom_components.adjustable_bed.app_state_store import _AppStateStorage

    home = await launch("mindcloud", "split")
    home.push(lift_status())
    entered, resume = asyncio.Event(), asyncio.Event()
    commits = []

    async def save(_storage, data):
        if not commits:
            entered.set()
            await resume.wait()
        commits.append(data["mindcloud:split"])

    async def confirmed_save(key):
        await home.call(DOMAIN, "press_confirmed", entity_id=home.entities["button", key], confirmed=True)

    monkeypatch.setattr(_AppStateStorage, "async_save_confirmed", save)
    async with asyncio.timeout(2):
        left = asyncio.create_task(confirmed_save("yzm_save_memory"))
        await entered.wait()
        cancelled = home.coordinator.cancel_command
        stop = asyncio.create_task(home.action("stop_all"))
        await cancelled.wait()
        resume.set()
        await left
        with pytest.raises(ServiceValidationError, match="can still move"):
            await stop
        await confirmed_save("yzm_save_memory_right")
    assert not home.writes
    assert commits == [{"left": (3, 6)}, {"left": (3, 6), "right": (9, 12)}]


@pytest.mark.parametrize(("profile", "write", "readback"), [
    ("cisleep", "AA08D10623201400", "06:35"),
    ("mindcloud", "AA08D106230203001412", "06:35 (Tue)"),
])
async def test_wake_status_uses_only_verified_readback(launch, profile, write, readback):
    home = await launch(profile, "split", enabled_entities=(("sensor", "yzm_wake_schedule"),))
    assert await home.action("set_alarm", time="06:35:00", enabled=True, weekdays=["tuesday"]) == [write]
    status = bytearray(lift_status(cisleep=profile == "cisleep"))
    status[14:17] = bytes.fromhex(write)[3:6]
    home.push(status)
    await home.hass.async_block_till_done()
    assert home.hass.states.get(home.entities["sensor", "yzm_wake_schedule"]).state == readback


def _patch_scanner_caches(
    info,
    monkeypatch,
    connectable_name,
    all_name,
    *,
    mfg=True,
    connectable_raw=b"",
    all_raw=b"",
    connectable_services=(SERVICE,),
    all_services=(SERVICE,),
):
    other = deepcopy(info)
    for is_connectable, record, name, raw, services in (
        (True, info, connectable_name, connectable_raw, list(connectable_services)),
        (False, other, all_name, all_raw, list(all_services)),
    ):
        record.connectable = is_connectable
        record.name = record.device.name = name
        record.address = record.device.address = ADDRESS
        record.service_uuids = record.advertisement.service_uuids = services
        record.advertisement.local_name = None
        record.advertisement.platform_data = ()
        record.manufacturer_data = {100: b"abcd"} if is_connectable and mfg else {}
        record.raw = raw
    monkeypatch.setattr(
        bluetooth,
        "async_last_service_info",
        lambda *_a, connectable=True, **_kw: info if connectable else other,
    )


@pytest.mark.parametrize("profile", ["mindcloud", "cisleep"])
@pytest.mark.parametrize("mfg", [False, True])
@pytest.mark.parametrize(("connectable_name", "all_name"), [(ADDRESS, "YZM_02"), ("YZM_02", ADDRESS)])
async def test_scanner_caches_runtime_actions_match_both_caches(
    launch, mock_bluetooth_service_info, monkeypatch, profile, mfg, connectable_name, all_name,
):
    _patch_scanner_caches(
        mock_bluetooth_service_info, monkeypatch, connectable_name, all_name, mfg=mfg,
    )
    home = await launch(profile, "split", ADDRESS)
    assert ("number", "yzm_firmness_2") in home.entities
    suffix = "1412" if profile == "mindcloud" else ""
    assert await home.number("yzm_heat", 3) == [f"AA05C403{suffix}"]
    home.push(lift_status(cisleep=profile == "cisleep"))
    assert await home.action("yzm_p1_lift", action="set", scope="left_head", level=7) == [
        "AA0AC70706090C1412"
    ]


@pytest.mark.parametrize(("profile", "connectable_name", "all_name", "connectable_raw", "all_raw"), [
    ("cisleep", "YZT_02", "YZM_02", b"", b""),
    ("cisleep", "YZM_02", "YZT_02", b"", b""),
    ("mindcloud", ADDRESS, "YZM_02", b"\x07\x09YZT_02", b""),
    ("mindcloud", "YZM_02", ADDRESS, b"", b"\x07\x09YZM-02"),
    ("cisleep", "YZM_02", "LF", b"", b""),
    ("mindcloud", ADDRESS, ADDRESS, b"", b""),
])
async def test_scanner_caches_veto_blocked_and_ignore_stale_saved_names(
    launch,
    mock_bluetooth_service_info,
    monkeypatch,
    profile,
    connectable_name,
    all_name,
    connectable_raw,
    all_raw,
):
    _patch_scanner_caches(
        mock_bluetooth_service_info,
        monkeypatch,
        connectable_name,
        all_name,
        mfg=True,
        connectable_raw=connectable_raw,
        all_raw=all_raw,
    )
    await launch(profile, "split", ADDRESS, supported=False, ble_device_name="YZM_02")


async def test_live_scanner_name_supersedes_stale_saved_version(
    launch, mock_bluetooth_service_info, monkeypatch,
):
    _patch_scanner_caches(
        mock_bluetooth_service_info, monkeypatch, ADDRESS, "YZM_03", mfg=True,
    )
    home = await launch("cisleep", "split", ADDRESS, ble_device_name="YZM_02")
    assert ("number", "yzm_firmness_2") not in home.entities
    assert await home.switch("yzm_traction_left", True) == ["07061700001400"]


@pytest.mark.parametrize("mfg", [False, True])
@pytest.mark.parametrize(
    ("connectable_name", "all_name", "connectable_raw", "all_raw", "expected"),
    [
        (ADDRESS, "YZM_02", b"", b"", {"mindcloud", "cisleep"}),
        ("YZM_02", ADDRESS, b"", b"", {"mindcloud", "cisleep"}),
        ("YZT_02", "YZM_02", b"", b"", set()),
        ("YZM_02", "YZT_02", b"", b"", set()),
        (ADDRESS, "YZM_02", b"\x07\x09YZT_02", b"", set()),
        ("YZM_02", ADDRESS, b"", b"\x07\x09YZM-02", set()),
        ("YZM_02", "LF", b"", b"", {"mindcloud"}),
        (ADDRESS, ADDRESS, b"", b"", set()),
    ],
)
def test_scanner_caches_fitting_app_suggestions(
    hass,
    mock_bluetooth_service_info,
    monkeypatch,
    mfg,
    connectable_name,
    all_name,
    connectable_raw,
    all_raw,
    expected,
):
    from custom_components.adjustable_bed.fitting_apps import fitting_app_choices

    _patch_scanner_caches(
        mock_bluetooth_service_info,
        monkeypatch,
        connectable_name,
        all_name,
        mfg=mfg,
        connectable_raw=connectable_raw,
        all_raw=all_raw,
    )
    choices = fitting_app_choices(
        hass,
        {"bed_type": "diagnostic", "address": ADDRESS, "ble_device_name": "YZM_02"},
        (SERVICE,),
    )
    assert {"mindcloud", "cisleep"}.intersection(choices) == expected


def test_fitting_app_suggestions_find_all_scanner_service_when_offline(
    hass, mock_bluetooth_service_info, monkeypatch,
):
    from custom_components.adjustable_bed.fitting_apps import fitting_app_choices

    _patch_scanner_caches(
        mock_bluetooth_service_info,
        monkeypatch,
        ADDRESS,
        "YZM_02",
        mfg=True,
        connectable_services=(),
        all_services=(SERVICE,),
    )
    choices = fitting_app_choices(hass, {"bed_type": "diagnostic", "address": ADDRESS})
    assert {"mindcloud", "cisleep"}.intersection(choices) == {"mindcloud", "cisleep"}


@pytest.mark.parametrize("source", ["user", "reconfigure"])
@pytest.mark.parametrize(
    ("app", "connectable_name", "all_name", "mfg", "connectable_raw", "all_raw", "valid"),
    [
        ("cisleep", ADDRESS, "YZM_02", True, b"", b"", True),
        ("mindcloud", "YZM_02", ADDRESS, False, b"", b"", True),
        ("cisleep", ADDRESS, "YZM_02", True, b"\x07\x09YZT_02", b"", False),
        ("cisleep", "YZM_02", "YZT_02", True, b"", b"", False),
        ("cisleep", "YZM_02", "LF", True, b"", b"", False),
        ("mindcloud", ADDRESS, ADDRESS, True, b"", b"", False),
        ("yunzhimian", ADDRESS, "DemoBed", False, b"", b"", True),
        ("yunzhimian", "DemoBed", "YZM_01", False, b"", b"", False),
        ("ldfy", "LF_01", "OKIN-01", False, b"", b"", False),
    ],
)
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_scanner_caches_setup_and_reconfigure_match_runtime(
    hass,
    monkeypatch,
    mock_bleak_client,
    mock_bluetooth_service_info,
    mock_async_ble_device_from_address,
    source,
    app,
    connectable_name,
    all_name,
    mfg,
    connectable_raw,
    all_raw,
    valid,
):
    from custom_components.adjustable_bed import config_flow
    from tests.form_helpers import answer_app, form_fields, options_of, past_fitting_apps
    from tests.test_config_flow import _advance_progress, _fresh_gate

    _patch_scanner_caches(
        mock_bluetooth_service_info,
        monkeypatch,
        connectable_name,
        all_name,
        mfg=mfg,
        connectable_raw=connectable_raw,
        all_raw=all_raw,
    )
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_a, **_kw: [])
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: True)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock(return_value=(None, None)))
    probe = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", probe)
    mock_bleak_client.services = FakeServices(GATT)
    mock_async_ble_device_from_address.return_value.name = ADDRESS
    evidence, device = _fresh_gate("local", -60)
    device.name, device.address = ADDRESS, ADDRESS
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)),
    )

    layout = "shared_foot" if app == "ldfy" else "split"
    manager = hass.config_entries.flow
    context = {"source": source}
    entry = None
    original = {}
    if source == "reconfigure":
        entry = MockConfigEntry(
            domain=DOMAIN,
            version=5,
            unique_id=ADDRESS,
            data={
                "address": ADDRESS,
                "name": "Bed",
                "bed_type": "linak",
                "ble_device_name": "YZM_02",
            },
        )
        entry.add_to_hass(hass)
        original = dict(entry.data)
        context["entry_id"] = entry.entry_id

    result = await manager.async_init(DOMAIN, context=context)
    if source == "reconfigure":
        result = await past_fitting_apps(hass, result)
        result = await manager.async_configure(result["flow_id"], {"bed_type": app})
        assert result["step_id"] == "profile_questions", result
        result = await manager.async_configure(result["flow_id"], {"protocol_variant": layout})
    else:
        result = await manager.async_configure(result["flow_id"], {"address": "manual"})
        result = await answer_app(hass, result, app)
        result = await manager.async_configure(result["flow_id"], {"address": ADDRESS})
        if result["step_id"] == "finish_settings":
            answers = {"name": "Bed", "connection_mode": "idle", "protocol_variant": layout}
            if app == "mindcloud":
                answers.update(yzm_head_limit="20", yzm_foot_limit="18")
            result = await manager.async_configure(result["flow_id"], answers)
    result = await _advance_progress(hass, result)

    if source == "reconfigure":
        assert result["step_id"] == ("migration_confirm" if valid else "migration_check_failed"), result
        assert entry is not None and entry.data == original
        manager.async_abort(result["flow_id"])
    elif valid:
        assert result["step_id"] == "verify_connection", result
        assert "action" not in form_fields(result["data_schema"])
        result = await manager.async_configure(result["flow_id"], {})
        assert result["type"] == "create_entry", result
        assert result["data"]["bed_type"] == app
    else:
        assert result["step_id"] == "verify_connection", result
        fields = form_fields(result["data_schema"])
        assert "finish" not in options_of(fields["action"])
        manager.async_abort(result["flow_id"])
    mock_bleak_client.write_gatt_char.assert_not_awaited()


def test_picker_labels_keep_isleep_separate_and_both_p1_apps_findable():
    from custom_components.adjustable_bed.detection import get_bed_type_options

    options = get_bed_type_options()
    for query, expected in (
        ("ISleep", {"isleep"}),
        ("CI Sleep", {"cisleep"}),
        ("MindCloud", {"mindcloud"}),
        ("智慧云", {"mindcloud"}),
    ):
        found = {option["value"] for option in options if query.lower() in option["label"].lower()}
        assert found == expected, query


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_mindcloud_advanced_limits_work_in_reconfigure_and_configure(
    hass, monkeypatch, mock_bleak_client, mock_bluetooth_service_info,
    mock_async_ble_device_from_address,
):
    from custom_components.adjustable_bed import config_flow
    from tests.form_helpers import past_fitting_apps
    from tests.test_config_flow import _advance_progress, _fresh_gate

    _patch_scanner_caches(mock_bluetooth_service_info, monkeypatch, ADDRESS, "YZM_02", mfg=True)
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_a, **_kw: [])
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: True)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock(return_value=(None, None)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=mock_bleak_client))
    mock_bleak_client.services = FakeServices(GATT)
    mock_async_ble_device_from_address.return_value.name = ADDRESS
    evidence, device = _fresh_gate("local", -60)
    device.name, device.address = ADDRESS, ADDRESS
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)),
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        version=5,
        unique_id=ADDRESS,
        data={"address": ADDRESS, "name": "Bed", "bed_type": "linak"},
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    result = await past_fitting_apps(hass, result)
    result = await manager.async_configure(result["flow_id"], {"bed_type": "mindcloud"})
    assert result["step_id"] == "profile_questions", result
    section = result["data_schema"].schema[
        next(marker for marker in result["data_schema"].schema if marker == "advanced")
    ]
    assert {"yzm_head_limit", "yzm_foot_limit"} <= {
        str(marker.schema) for marker in section.schema.schema
    }
    result = await manager.async_configure(
        result["flow_id"],
        {"protocol_variant": "split", "advanced": {"yzm_head_limit": "28", "yzm_foot_limit": "17"}},
    )
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "migration_confirm", result
    manager.async_abort(result["flow_id"])


@pytest.mark.parametrize(("profile", "unlock_target", "unrelated_mode", "matching_mode"), [
    ("cisleep", "off", 8, 0),
    ("mindcloud", "off", 1, 0),
    ("mindcloud", "anti_snore", 0, 1),
])
async def test_acknowledged_unlock_recovers_after_late_lock_report_and_matching_report(
    launch, monkeypatch, profile, unlock_target, unrelated_mode, matching_mode,
):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "MODE_CONFIRM_TIMEOUT", 0.05)
    cisleep = profile == "cisleep"
    home = await launch(profile, "split")
    home.push(lift_status(cisleep=cisleep))

    if cisleep:
        await home.switch("yzm_child", True)
    else:
        await home.select("yzm_mode", "pregnancy")
    home.push(lift_status(mode=4, cisleep=cisleep))

    if cisleep:
        await home.switch("yzm_child", False)
    else:
        await home.select("yzm_mode", unlock_target)

    # A mode-4 report arriving after the confirmation deadline clears awaiting_mode
    # but must keep the acknowledged unlock code until a matching report arrives.
    await asyncio.sleep(0.08)
    home.push(lift_status(mode=4, cisleep=cisleep))
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes

    # Unrelated non-matching feedback must not clear the lift restriction.
    home.push(lift_status(mode=unrelated_mode, cisleep=cisleep))
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes

    # A later matching report on the same connection clears inhibition.
    home.push(lift_status(mode=matching_mode, cisleep=cisleep))
    await home.hass.async_block_till_done()
    if cisleep:
        assert home.hass.states.get(home.entities["switch", "yzm_child"]).state == "off"
    else:
        assert home.hass.states.get(home.entities["select", "yzm_mode"]).state == unlock_target
    expected = "AA0AC70706090C1412" if cisleep else "AA0AC70706090614141412"
    assert await home.number("yzm_lift_0", 7) == [expected]


@pytest.mark.parametrize("profile", ["cisleep", "mindcloud"])
@pytest.mark.parametrize("event", [
    "newer_lock_acked",
    "newer_lock_lost",
    "failed_retry_unlock",
    "disconnect",
    "unacked_initial_unlock",
])
async def test_late_matching_report_never_overrides_newer_lock_failed_unlock_or_disconnect(
    launch, monkeypatch, profile, event,
):
    from custom_components.adjustable_bed.beds.yzm_p1 import controller

    monkeypatch.setattr(controller, "MODE_CONFIRM_TIMEOUT", 0.05)
    cisleep = profile == "cisleep"
    home = await launch(profile, "split")
    home.push(lift_status(cisleep=cisleep))

    async def lock():
        if cisleep:
            await home.switch("yzm_child", True)
        else:
            await home.select("yzm_mode", "pregnancy")

    async def unlock(target="off"):
        if cisleep:
            await home.switch("yzm_child", False)
        else:
            await home.select("yzm_mode", target)

    await lock()
    home.push(lift_status(mode=4, cisleep=cisleep))
    backend = home.client.write_gatt_char.side_effect

    if event == "unacked_initial_unlock":
        home.client.write_gatt_char.side_effect = TimeoutError("lost unlock response")
        with pytest.raises(TimeoutError):
            await unlock()
        home.client.write_gatt_char.side_effect = backend
        await asyncio.sleep(0.08)
        home.push(lift_status(mode=4, cisleep=cisleep))
    else:
        await unlock()
        await asyncio.sleep(0.08)
        home.push(lift_status(mode=4, cisleep=cisleep))
        if event == "newer_lock_acked":
            await lock()
        elif event == "newer_lock_lost":
            home.client.write_gatt_char.side_effect = TimeoutError("lost lock response")
            with pytest.raises(TimeoutError):
                await lock()
            home.client.write_gatt_char.side_effect = backend
        elif event == "failed_retry_unlock":
            home.client.write_gatt_char.side_effect = TimeoutError("lost retry unlock")
            with pytest.raises(TimeoutError):
                await unlock("anti_snore" if not cisleep else "off")
            home.client.write_gatt_char.side_effect = backend
        elif event == "disconnect":
            await home.coordinator.async_disconnect()
            home.client.is_connected = True
            assert await home.coordinator.async_connect()

    home.push(lift_status(mode=0, cisleep=cisleep))
    if not cisleep:
        home.push(lift_status(mode=1, cisleep=False))
    with pytest.raises(ServiceValidationError, match="Child mode|restricts lift"):
        await home.number("yzm_lift_0", 7)
    assert not home.writes


@pytest.mark.parametrize("profile", ["cisleep", "mindcloud"])
@pytest.mark.parametrize("unavailable_reason", ["not_advertising", "timeout"])
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_setup_keeps_yzm_p1_rejection_through_unavailable_retry_until_verified(
    hass,
    monkeypatch,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    profile,
    unavailable_reason,
):
    from homeassistant.data_entry_flow import InvalidData

    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.bluetooth_freshness import (
        AdvertisementEvidence,
        FreshnessStatus,
    )
    from tests.form_helpers import answer_app, form_fields, options_of
    from tests.test_config_flow import _advance_progress, _fresh_gate

    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_a, **_kw: [])
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: True)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock(return_value=(None, None)))

    bad_gatt = FakeServices({**GATT, "properties": {WRITE: ["write-without-response"], NOTIFY: ["notify"]}})
    good_gatt = FakeServices(GATT)
    evidence, device = _fresh_gate("local", -60)
    device.name, device.address = "YZM_02", ADDRESS
    missing = (AdvertisementEvidence(FreshnessStatus.MISSING), None)
    mock_async_ble_device_from_address.return_value.name = "YZM_02"

    gate_state = {"result": (evidence, device)}
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: gate_state["result"])
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement",
        AsyncMock(side_effect=lambda *_a, **_kw: gate_state["result"]),
    )

    connect_outcomes: list[BaseException | None] = [None]
    if unavailable_reason == "timeout":
        connect_outcomes.append(TimeoutError("probe timeout"))
    connect_outcomes.append(None)

    async def _probe(*_args, **_kwargs):
        outcome = connect_outcomes.pop(0)
        if outcome is not None:
            raise outcome
        mock_bleak_client.is_connected = True
        return mock_bleak_client

    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(side_effect=_probe))

    mock_bleak_client.services = bad_gatt
    manager = hass.config_entries.flow
    result = await manager.async_init(DOMAIN, context={"source": "user"})
    result = await manager.async_configure(result["flow_id"], {"address": "manual"})
    result = await answer_app(hass, result, profile)
    result = await manager.async_configure(result["flow_id"], {"address": ADDRESS})
    answers = {"name": "Bed", "connection_mode": "idle", "protocol_variant": "split"}
    if profile == "mindcloud":
        answers.update(yzm_head_limit="20", yzm_foot_limit="18")
    result = await manager.async_configure(result["flow_id"], answers)
    result = await _advance_progress(hass, result)

    # Attempt 1: receiver rejected -> Finish must not be offered.
    assert result["step_id"] == "verify_connection", result
    assert options_of(form_fields(result["data_schema"])["action"]) == ["retry", "change_app"]
    with pytest.raises(InvalidData):
        await manager.async_configure(result["flow_id"], {"action": "finish"})

    # Attempt 2: Retry while unavailable (not advertising or timeout) must preserve rejection.
    if unavailable_reason == "not_advertising":
        gate_state["result"] = missing
    result = await manager.async_configure(result["flow_id"], {"action": "retry"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection", result
    assert options_of(form_fields(result["data_schema"])["action"]) == ["retry", "change_app"]
    with pytest.raises(InvalidData):
        await manager.async_configure(result["flow_id"], {"action": "finish"})

    # Attempt 3: Retry against a valid P1 receiver clears rejection and allows saving.
    gate_state["result"] = (evidence, device)
    mock_bleak_client.services = good_gatt
    result = await manager.async_configure(result["flow_id"], {"action": "retry"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection", result
    assert "action" not in form_fields(result["data_schema"])
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry", result
    assert result["data"]["bed_type"] == profile
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_setup_change_app_keeps_yzm_p1_rejection_per_app_and_preserves_other_paths(
    hass, monkeypatch, mock_bleak_client, mock_async_ble_device_from_address,
):
    from homeassistant.data_entry_flow import InvalidData

    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.bluetooth_freshness import (
        AdvertisementEvidence,
        FreshnessStatus,
    )
    from tests.form_helpers import answer_app, form_fields, options_of, past_fitting_apps
    from tests.test_config_flow import _advance_progress, _fresh_gate

    scanner_available = True
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_a, **_kw: [])
    monkeypatch.setattr(
        config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: scanner_available,
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock(return_value=(None, None)))

    async def _connect(*_args, **_kwargs):
        mock_bleak_client.is_connected = True
        return mock_bleak_client

    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(side_effect=_connect))
    mock_bleak_client.services = FakeServices(GATT)

    evidence, device = _fresh_gate("local", -60)
    device.name, device.address = "LF", ADDRESS
    mock_async_ble_device_from_address.return_value.name = "LF"
    missing = (AdvertisementEvidence(FreshnessStatus.MISSING), None)
    gate_state = {"result": (evidence, device)}
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: gate_state["result"])
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement",
        AsyncMock(side_effect=lambda *_a, **_kw: gate_state["result"]),
    )

    manager = hass.config_entries.flow

    # 1. First-time not-advertising setup (no prior rejection) still offers Finish.
    gate_state["result"] = missing
    first = await manager.async_init(DOMAIN, context={"source": "user"})
    first = await manager.async_configure(first["flow_id"], {"address": "manual"})
    first = await answer_app(hass, first, "cisleep")
    first = await manager.async_configure(first["flow_id"], {"address": ADDRESS})
    first = await manager.async_configure(first["flow_id"], {
        "name": "Bed", "connection_mode": "idle", "protocol_variant": "split",
    })
    first = await _advance_progress(hass, first)
    assert first["step_id"] == "verify_connection", first
    assert options_of(form_fields(first["data_schema"])["action"]) == ["finish", "retry"]
    manager.async_abort(first["flow_id"])

    # 2. Reject CISleep on "LF" -> Change app -> lose scanner -> re-select CISleep still blocks Finish.
    gate_state["result"] = (evidence, device)
    flow = await manager.async_init(DOMAIN, context={"source": "user"})
    flow = await manager.async_configure(flow["flow_id"], {"address": "manual"})
    flow = await answer_app(hass, flow, "cisleep")
    flow = await manager.async_configure(flow["flow_id"], {"address": ADDRESS})
    flow = await manager.async_configure(flow["flow_id"], {
        "name": "Bed", "connection_mode": "idle", "protocol_variant": "split",
    })
    flow = await _advance_progress(hass, flow)
    assert flow["step_id"] == "verify_connection", flow
    assert options_of(form_fields(flow["data_schema"])["action"]) == ["retry", "change_app"]

    flow = await manager.async_configure(flow["flow_id"], {"action": "change_app"})
    scanner_available = False
    gate_state["result"] = missing
    flow = await answer_app(hass, flow, "cisleep")
    if flow["step_id"] == "manual":
        flow = await manager.async_configure(flow["flow_id"], {"address": ADDRESS})
    assert flow["step_id"] == "finish_settings", flow
    flow = await manager.async_configure(flow["flow_id"], {
        "name": "Bed", "connection_mode": "idle", "protocol_variant": "split",
    })
    assert flow["type"] != "create_entry", flow
    flow = await _advance_progress(hass, flow)
    assert flow["step_id"] == "verify_connection", flow
    assert options_of(form_fields(flow["data_schema"])["action"]) == ["retry", "change_app"]
    with pytest.raises(InvalidData):
        await manager.async_configure(flow["flow_id"], {"action": "finish"})

    # 3. Change app to an unrelated app (Linak) while not advertising stays unaffected.
    scanner_available = True
    flow = await manager.async_configure(flow["flow_id"], {"action": "change_app"})
    flow = await answer_app(hass, flow, "linak")
    if flow["step_id"] == "manual":
        flow = await manager.async_configure(flow["flow_id"], {"address": ADDRESS})
    assert flow["step_id"] == "finish_settings", flow
    flow = await manager.async_configure(flow["flow_id"], {"name": "Bed", "connection_mode": "idle"})
    flow = await _advance_progress(hass, flow)
    assert flow["step_id"] == "verify_connection", flow
    assert options_of(form_fields(flow["data_schema"])["action"]) == ["finish", "retry"]

    # 4. Rejecting CISleep on "LF" must not reject MindCloud (where "LF" is valid).
    manager.async_abort(flow["flow_id"])
    flow2 = await manager.async_init(DOMAIN, context={"source": "user"})
    gate_state["result"] = (evidence, device)
    flow2 = await manager.async_configure(flow2["flow_id"], {"address": "manual"})
    flow2 = await answer_app(hass, flow2, "cisleep")
    flow2 = await manager.async_configure(flow2["flow_id"], {"address": ADDRESS})
    flow2 = await manager.async_configure(flow2["flow_id"], {
        "name": "Bed", "connection_mode": "idle", "protocol_variant": "split",
    })
    flow2 = await _advance_progress(hass, flow2)
    assert options_of(form_fields(flow2["data_schema"])["action"]) == ["retry", "change_app"]
    flow2 = await manager.async_configure(flow2["flow_id"], {"action": "change_app"})
    flow2 = await answer_app(hass, flow2, "mindcloud")
    if flow2["step_id"] == "manual":
        flow2 = await manager.async_configure(flow2["flow_id"], {"address": ADDRESS})
    assert flow2["step_id"] == "finish_settings", flow2
    flow2 = await manager.async_configure(flow2["flow_id"], {
        "name": "Bed", "connection_mode": "idle", "protocol_variant": "split",
        "yzm_head_limit": "20", "yzm_foot_limit": "18",
    })
    flow2 = await _advance_progress(hass, flow2)
    assert flow2["step_id"] == "verify_connection", flow2
    assert "action" not in form_fields(flow2["data_schema"])
    flow2 = await manager.async_configure(flow2["flow_id"], {})
    assert flow2["type"] == "create_entry", flow2
    assert flow2["data"]["bed_type"] == "mindcloud"

    # 5. Reconfigure: rejected -> unavailable retry stays failed with translated reason -> valid recovers.
    entry = MockConfigEntry(
        domain=DOMAIN, version=5, unique_id="AA:BB:CC:DD:EE:09",
        data={"address": "AA:BB:CC:DD:EE:09", "name": "Bed", "bed_type": "linak"},
    )
    entry.add_to_hass(hass)
    device.name, device.address = "LF", "AA:BB:CC:DD:EE:09"
    mock_async_ble_device_from_address.return_value.name = "LF"
    gate_state["result"] = (evidence, device)
    rec = await manager.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    rec = await past_fitting_apps(hass, rec)
    rec = await manager.async_configure(rec["flow_id"], {"bed_type": "cisleep"})
    rec = await manager.async_configure(rec["flow_id"], {"protocol_variant": "split"})
    rec = await _advance_progress(hass, rec)
    assert rec["step_id"] == "migration_check_failed", rec

    gate_state["result"] = missing
    rec = await manager.async_configure(rec["flow_id"], {"action": "retry"})
    rec = await _advance_progress(hass, rec)
    assert rec["step_id"] == "migration_check_failed", rec
    assert rec["description_placeholders"]["detail"] != "not_advertising"
    assert "advertised" in rec["description_placeholders"]["detail"].lower()

    device.name = "YZM_02"
    mock_async_ble_device_from_address.return_value.name = "YZM_02"
    gate_state["result"] = (evidence, device)
    rec = await manager.async_configure(rec["flow_id"], {"action": "retry"})
    rec = await _advance_progress(hass, rec)
    assert rec["step_id"] == "migration_confirm", rec
    manager.async_abort(rec["flow_id"])
    mock_bleak_client.write_gatt_char.assert_not_awaited()
