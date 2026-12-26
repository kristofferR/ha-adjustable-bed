"""riposa remote 1.5 (16): its frozen vectors, setup, entities and stops."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.vibradorm.app import async_prepare_vibradorm_app_pairing
from custom_components.adjustable_bed.beds.vibradorm.riposa import RiposaController
from custom_components.adjustable_bed.beds.vibradorm.vmat_setup import async_close_vmat_setup
from custom_components.adjustable_bed.bluetooth_transport import ConnectionPath, TransportClass
from custom_components.adjustable_bed.bond_verification import (
    BondEvidence,
    BondEvidenceKind,
    BondOwner,
    BondVerificationStatus,
)
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec import vibradorm as codec
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _vibradorm_app_data,
    _vibradorm_app_errors,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.profiles.vibradorm import (
    RIPOSA_RECALL_MS,
    RIPOSA_REMOTES,
    VMAT_QUERY_STAGES,
)
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.test_malouf_app_entities import configure_entity_runtime
from tests.test_vibradorm_vmat import frames, make_vmat
from tests.test_vmat_company_fallback import _advertisement

VECTORS = {
    v["id"]: v
    for v in json.loads((Path(__file__).parent / "fixtures/riposa-vectors.json").read_text())["vectors"]
}
ADDRESS = "11:22:33:44:55:66"


def riposa_data(remote: str) -> dict[str, object]:
    """The entry data normal setup saves for one of the app's remotes."""
    data = _vibradorm_app_data(
        {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM_APP},
        {const.CONF_VIBRADORM_APP_PROFILE: "riposa"},
    )
    data = _vibradorm_app_data(data, {const.CONF_VIBRADORM_VMAT_REMOTE: remote})
    assert _vibradorm_app_errors(data) == {}
    return data


async def make_riposa(hass, remote: str = "2") -> RiposaController:
    coordinator = make_vmat()._coordinator
    coordinator.hass = hass
    coordinator.entry.data = riposa_data(remote)
    controller = await create_controller(
        coordinator, const.BED_TYPE_VIBRADORM_APP, "auto", coordinator.client
    )
    assert type(controller) is RiposaController
    return controller


class Bed:
    """Records each write with its virtual time and answers the sync request."""

    def __init__(self, controller: RiposaController, clock: FakeClock, reply: str | None) -> None:
        self.sent: list[str] = []
        self.controller, self.clock, self.reply = controller, clock, reply
        controller.client.write_gatt_char.side_effect = self.write

    async def write(self, char, packet, *, response) -> None:
        kind = "WR" if response else "NR"
        self.sent.append(f"{round(self.clock.now * 1000)}:{char.uuid[4:8]}:{kind}:{packet.hex()}")
        if packet[1:] == b"\x3d\x3f" and self.reply is not None:
            self.controller._notification(
                SimpleNamespace(uuid=codec.RESPONSE_CHAR_UUID), bytearray.fromhex(self.reply)
            )

    @property
    def packets(self) -> list[str]:
        return [row.rsplit(":", 1)[1] for row in self.sent]


async def drive(hass, *steps, remote="2", toggle=0, reply=None, level=0) -> Bed:
    """Run controller calls, each starting no earlier than its given millisecond."""
    controller = await make_riposa(hass, remote)
    controller._session.toggle = toggle
    controller._floor_level = level
    clock = FakeClock()
    bed = Bed(controller, clock, reply)
    with virtual_time(clock):
        for at_ms, method, *args in steps:
            await asyncio.sleep(max(0, at_ms / 1000 - clock.now))
            await getattr(controller, method)(*args)
    return bed


def expected(name: str) -> str:
    return VECTORS[name]["expected"]


MOTORS = ("all_up", "all_down", "back_up", "back_down", "head_up", "head_down",
          "legs_up", "legs_down", "feet_up", "feet_down")


@pytest.mark.parametrize("toggle", [0, 1])
@pytest.mark.parametrize("remote", RIPOSA_REMOTES)
@pytest.mark.parametrize("control", MOTORS)
async def test_every_motor_key(hass, remote, control, toggle) -> None:
    if remote == "1" and control.startswith("feet"):
        with pytest.raises(ValueError):
            await drive(hass, (0, "hold_control", control, 100), remote=remote)
        return
    bed = await drive(
        hass, (0, "hold_control", control, 100), remote=remote, toggle=toggle * codec.TOGGLE
    )
    assert bed.packets[-1] == expected("P1-stop")
    assert set(bed.packets[:-1]) == {expected(f"P1-{control.replace('_', '-')}-t{toggle}")}


@pytest.mark.parametrize("remote", RIPOSA_REMOTES)
@pytest.mark.parametrize(
    ("slot", "press"),
    [*((slot, ("preset_memory", slot)) for slot in range(1, 5)),
     (5, ("preset_anti_snore",)), (6, ("preset_zero_g",))],
)
async def test_a_recall_press_holds_the_key_then_stops(hass, remote, slot, press) -> None:
    bed = await drive(hass, (0, *press), remote=remote)
    held = expected(f"P1-recall-{slot}")
    assert set(bed.packets[:-1]) == {held}
    assert len(bed.packets) - 1 in (RIPOSA_RECALL_MS // 100, RIPOSA_RECALL_MS // 100 + 1)
    assert bed.packets[-1] == "00ff"


async def test_hold_timing_release_and_next_toggle(hass) -> None:
    bed = await drive(
        hass, (0, "hold_control", "back_up", 250), (550, "hold_control", "back_down", 101)
    )
    assert " ".join(bed.sent) == expected("P1-hold")


async def test_a_release_waits_the_gap_after_the_key(hass) -> None:
    controller = await make_riposa(hass)
    clock = FakeClock()
    bed = Bed(controller, clock, None)
    with virtual_time(clock):
        hold = asyncio.create_task(controller.hold_control("all_up", 1000))
        await asyncio.sleep(0.04)
        controller._coordinator.cancel_command.set()
        with pytest.raises(asyncio.CancelledError):
            await hold
    assert " ".join(bed.sent) == expected("P1-tap")


@pytest.mark.parametrize("remote", RIPOSA_REMOTES)
@pytest.mark.parametrize(
    ("name", "slot", "toggle"),
    [*((f"P1-save-{slot}", slot, 0) for slot in range(1, 5)), ("P1-save-1-toggle", 1, codec.TOGGLE)],
)
async def test_confirmed_save(hass, remote, name, slot, toggle) -> None:
    bed = await drive(hass, (0, "program_memory_confirmed", slot), remote=remote, toggle=toggle)
    assert " ".join(bed.sent) == expected(name)


async def test_only_the_four_memories_can_be_saved(hass) -> None:
    controller = await make_riposa(hass)
    for slot in (0, 5, 6):
        with pytest.raises(ValueError):
            await controller.program_memory_confirmed(slot)
    with pytest.raises(ServiceValidationError):
        await controller.program_memory(1)
    assert not frames(controller)


@pytest.mark.parametrize("remote", RIPOSA_REMOTES)
@pytest.mark.parametrize("name", ["on", "off", "on-short", "off-short"])
async def test_sync_follows_the_status_answer(hass, remote, name) -> None:
    reply = VECTORS[f"P1-sync-{name}"]["inputs"]["reply"]
    # The status request takes one toggle phase and the held key the next.
    bed = await drive(
        hass, (0, "hold_control", "sync", 250), remote=remote, toggle=codec.TOGGLE, reply=reply
    )
    held = expected(f"P1-sync-{name}")
    assert bed.packets == ["803d3f", held, held, "00ff"]


@pytest.mark.parametrize("reply", [None, *VECTORS["P1-sync-ignored"]["inputs"]["replies"]])
async def test_sync_without_an_answer_only_asks_and_stops(hass, reply) -> None:
    bed = await drive(hass, (0, "hold_control", "sync", 1000), reply=reply)
    assert bed.packets == [expected("P1-status"), "00ff"]


@pytest.mark.parametrize("level", range(9))
async def test_light_levels(hass, level) -> None:
    # The light button flips the toggle bit once more before it builds its frame.
    step = (0, "set_light_level", level) if level else (0, "lights_off")
    bed = await drive(hass, step, toggle=0 if level else codec.TOGGLE)
    assert bed.packets == [expected(f"P1-light-{level}")]


async def test_light_sequences_and_timer(hass) -> None:
    levels = await drive(hass, *((500 * i, "set_light_level", i + 1) for i in range(3)))
    assert " ".join(levels.sent) == expected("P1-light-levels")
    toggles = await drive(hass, *((500 * i, "lights_toggle") for i in range(3)))
    assert " ".join(toggles.sent) == expected("P1-light-toggle")
    first = await drive(hass, (0, "lights_toggle"), level=6)
    assert " ".join(first.sent) == expected("P1-light-first-session")
    timer = await drive(hass, (0, "set_light_timer", "30 min"), (0, "set_light_level", 6))
    assert timer.packets == [expected("P1-light-timer")]


async def test_the_first_remote_has_no_light(hass) -> None:
    controller = await make_riposa(hass, "1")
    assert not controller.supports_lights and controller.light_timer_options == []
    with pytest.raises(ValueError):
        await controller.set_light_level(1)
    assert not frames(controller)


@pytest.mark.usefixtures("instant_vmat_settle")
@pytest.mark.parametrize("remote", RIPOSA_REMOTES)
async def test_setup_requests_in_order_then_disconnect_request(hass, remote) -> None:
    controller = await make_riposa(hass, remote)
    client = controller.client
    seen: dict[str, str] = {}

    async def answer(char, packet, **_kwargs) -> None:
        for _field, request, prefix, _timeout in VMAT_QUERY_STAGES:
            if packet == request:
                client.start_notify.call_args.args[1](char, bytearray(prefix + b"\x07"))

    client.write_gatt_char.side_effect = answer
    await async_prepare_vibradorm_app_pairing(
        client, "riposa", RIPOSA_REMOTES[remote].control_type, remote=remote,
        deadline=asyncio.get_running_loop().time() + 5, metadata_progress=seen.update,
    )
    await async_close_vmat_setup(client)
    assert frames(controller) == [
        *(expected(f"P1-setup-{index}") for index in range(1, 8)), expected("P1-disconnect")
    ]
    assert seen["xmc_status"] == seen["opmode"] == "7" and seen["variant"] == "\x07"


@pytest.mark.parametrize("name", [name for name in VECTORS if name.startswith("P1-scan")])
def test_discovery_uses_only_the_manufacturer_record(name) -> None:
    """Home Assistant never sees the flags field, so it cannot refuse what the app would."""
    record = bytes.fromhex(VECTORS[name]["inputs"]["manufacturer_ad"])
    info = _advertisement({int.from_bytes(record[:2], "little"): record[2:]})
    found = detect_new_bed(info).bed_type
    assert found == (None if "foreign" in name else const.BED_TYPE_VIBRADORM)
    if record[:2] == b"\xff\xff":
        # A bed that is already set up is reviewed exactly as before.
        assert detect_bed_type_detailed(info).bed_type is None
        assert detect_new_bed(info).confidence < 0.8


@pytest.mark.parametrize("payload", ["babe80", "baff8080", ""])
def test_a_partial_marker_is_not_a_bed(payload) -> None:
    assert detect_new_bed(_advertisement({0xFFFF: bytes.fromhex(payload)})).bed_type is None


async def test_setup_asks_for_one_of_two_remotes(hass) -> None:
    flow = AdjustableBedConfigFlow()
    flow.context = {}
    flow.hass = hass
    flow._manual_data = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM_APP}
    result = await flow.async_step_vibradorm({"choice": "riposa"})
    assert {marker.schema for marker in result["data_schema"].schema} == {
        const.CONF_VIBRADORM_VMAT_REMOTE
    }
    with patch.object(flow, "async_step_manual_pairing", new=AsyncMock()) as pairing:
        await flow.async_step_profile_questions({const.CONF_VIBRADORM_VMAT_REMOTE: "2"})
    pairing.assert_awaited_once()
    assert flow._manual_data[const.CONF_MOTOR_COUNT] == 4
    assert flow._manual_data[const.CONF_VIBRADORM_FLOOR_DEFAULT] == 6
    profile = setup_profile_for(riposa_data("1"))
    assert profile is not None and profile.title is not None
    assert profile.title(riposa_data("1")) == "riposa remote: First remote picture (3 motors, no light)"


@pytest.mark.parametrize(("remote", "light"), [("1", False), ("2", True)])
async def test_entities_per_remote(hass, remote, light) -> None:
    from custom_components.adjustable_bed.cover import _cover_entities_for
    from custom_components.adjustable_bed.light import _light_entities_for
    from custom_components.adjustable_bed.number import _number_entities_for
    from custom_components.adjustable_bed.select import _select_entities_for

    controller = await make_riposa(hass, remote)
    runtime = configure_entity_runtime(hass, controller, const.BED_TYPE_VIBRADORM_APP)
    covers = {entity.translation_key for entity in _cover_entities_for(hass, runtime)}
    assert covers == {"head", "back", "legs", *(("feet",) if light else ())}
    buttons = {entity.translation_key for entity in _button_entities_for(hass, runtime)}
    assert buttons == {
        *(f"preset_memory_{slot}" for slot in range(1, 5)),
        *(f"program_memory_{slot}" for slot in range(1, 5)),
        "preset_anti_snore", "preset_zero_g", "all_motors_up", "all_motors_down",
        "vibradorm_app_sync", "vibradorm_app_refresh_info", "stop", "connect", "disconnect",
    }
    assert {e.translation_key for e in _light_entities_for(hass, runtime)} == (
        {"under_bed_lights"} if light else set()
    )
    assert bool(_number_entities_for(hass, runtime)) is light
    assert bool(_select_entities_for(hass, runtime)) is light


async def test_save_button_asks_first(hass) -> None:
    controller = await make_riposa(hass)
    controller._next_write_at = 0
    runtime = configure_entity_runtime(hass, controller, const.BED_TYPE_VIBRADORM_APP)
    button = next(
        entity for entity in _button_entities_for(hass, runtime)
        if entity.translation_key == "program_memory_2"
    )
    with pytest.raises(ServiceValidationError):
        await button.async_press()
    spec = button._current_spec()
    assert spec.requires_confirmation and spec.enforce_confirmation
    assert not frames(controller)
    await spec.press_fn(controller)
    assert frames(controller) == ["000d", "800d", "000d", "800d", "000f", *["00ff"] * 4]


async def test_a_failed_write_still_stops_the_motor(hass) -> None:
    controller = await make_riposa(hass)
    controller.client.write_gatt_char.side_effect = [BleakError("write failed"), None]
    with pytest.raises(BleakError):
        await controller.hold_control("back_up", 1000)
    assert frames(controller) == ["000b", "00ff"]


@pytest.mark.parametrize("ended_by", ["stop", "task"])
async def test_a_hold_ended_mid_write_lets_the_write_finish_then_stops(hass, ended_by) -> None:
    controller = await make_riposa(hass)
    writing, finish, order = asyncio.Event(), asyncio.Event(), []

    async def write(_char, packet, **_kwargs) -> None:
        if packet == b"\x00\x0b":
            writing.set()
            await finish.wait()
        order.append(packet.hex())

    controller.client.write_gatt_char.side_effect = write
    hold = asyncio.create_task(controller.hold_control("back_up", 5000))
    await writing.wait()
    if ended_by == "stop":
        controller._coordinator.cancel_command.set()
    else:
        hold.cancel()
    await asyncio.sleep(0)
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await hold
    assert order == ["000b", "00ff"]


async def test_a_stop_never_moves_to_a_new_link(hass) -> None:
    controller = await make_riposa(hass)
    first, second = controller.client, make_vmat().client

    async def reconnect(*_args, **_kwargs) -> None:
        first.is_connected = False
        controller._coordinator.client = second

    first.write_gatt_char.side_effect = reconnect
    with pytest.raises(ConnectionError):
        await controller.hold_control("back_up", 1000)
    second.write_gatt_char.assert_not_awaited()


@pytest.mark.usefixtures("instant_vmat_settle")
@pytest.mark.parametrize("accepted", [True, False])
async def test_first_bond_closes_setup_and_a_refusal_raises_the_pairing_repair(hass, accepted) -> None:
    source = "AA:BB:CC:DD:EE:FF"
    path = ConnectionPath(source, transport=TransportClass.LOCAL, adapter="hci0")
    entry = MockConfigEntry(domain=const.DOMAIN, data=riposa_data("2"))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._connection_path = path
    client = make_vmat().client
    coordinator._client = client
    client.pair = AsyncMock()

    async def answer(char, packet, **_kwargs) -> None:
        for _field, request, prefix, _timeout in VMAT_QUERY_STAGES:
            if packet == request:
                client.start_notify.call_args.args[1](char, bytearray(prefix + b"A"))

    async def disconnect() -> None:
        client.is_connected = False

    client.write_gatt_char.side_effect = answer
    client.disconnect = AsyncMock(side_effect=disconnect)

    def evidence(status: BondVerificationStatus, **extra) -> BondEvidence:
        return BondEvidence(status, BondOwner.from_path(path), "native", "now", **extra)

    unknown = evidence(BondVerificationStatus.INCONCLUSIVE)
    native = BondEvidenceKind.NATIVE_OS_STATE
    result = (
        evidence(BondVerificationStatus.NATIVE_OS_STATE, kind=native) if accepted
        else evidence(BondVerificationStatus.NATIVE_ABSENT, kind=native, error="native_bond_not_stored")
    )
    with (
        patch("custom_components.adjustable_bed.coordinator_bonds.async_verify_native_bond",
              new=AsyncMock(side_effect=[unknown, result])),
        patch.object(coordinator, "_async_raise_pairing_issue", new=AsyncMock()) as issue,
    ):
        assert await coordinator._async_pair_on_live_link(
            {}, onboarding_deadline=asyncio.get_running_loop().time() + 20
        ) is accepted
    assert issue.await_count == (0 if accepted else 1)
    client.pair.assert_awaited_once()
    client.disconnect.assert_awaited_once()
    assert client.write_gatt_char.call_args.args[1].hex() == expected("P1-disconnect")
    assert bool(entry.data.get(const.CONF_BLE_BOND_ESTABLISHED)) is accepted
