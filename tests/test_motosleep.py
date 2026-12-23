"""Tests for MotoSleep, Power Bob, and binary MOTO model routing."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.adjustable_bed.beds.motosleep import MotoSleepController
from custom_components.adjustable_bed.button import _combined_motor_buttons_for
from custom_components.adjustable_bed.codec.motomotion import ascii_command, binary_command
from custom_components.adjustable_bed.const import BED_TYPE_MOTOSLEEP, MOTOSLEEP_CHAR_UUID
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.cover import _build_cover_description
from custom_components.adjustable_bed.detection import _is_motosleep_local_name
from custom_components.adjustable_bed.profiles.motosleep import (
    MotoSleepTransport,
    resolve_motosleep_profile,
)
from tests import test_bedgear as bedgear

runtime = bedgear.runtime


def _moto_name(page: str, *, feature: str = "Q", led: str = "D") -> str:
    """Build an exact-length name accepted by MotoPageModel."""
    return f"MOTOB00{page}4{led}{feature}NX0"


@pytest.mark.parametrize(
    ("name", "profile_id"),
    [
        ("HHC0000015CDEF", "power_bob_a15"),
        ("HHC0000035CDEF", "power_bob_d345"),
        ("HHC0000040CDEF", "power_bob_four"),
        ("HHC0000095CDEF", "power_bob_wr1140"),
        ("HHC0000000CDEF", "power_bob_zero"),
        ("HHC0000010CDEF", "power_bob_one"),
        ("HHC0000020CDEF", "power_bob_two"),
        ("HHC0000030CDEF", "power_bob_three"),
        ("HHC0000050CDEF", "power_bob_five"),
        ("HHC0000060CDEF", "power_bob_six"),
        ("HHC0000070CDEF", "power_bob_seven"),
        ("HHC0000080CDEF", "power_bob_eight"),
        ("HHC0000090CDEF", "power_bob_nine"),
        ("HHC00000D0CDEF", "power_bob_six_zg"),
        ("HHC0000065CDEF", "power_bob_three"),
        ("HHC0000075CDEF", "power_bob_three"),
    ],
)
def test_power_bob_selector_matrix(name: str, profile_id: str) -> None:
    """Every root selector from Power Bob 2.0.3 resolves independently."""
    assert len(name) == 14
    assert resolve_motosleep_profile(name).profile_id == profile_id
    assert resolve_motosleep_profile(name.lower()).profile_id == profile_id


def test_issue_445_name_routes_pq_to_lumbar() -> None:
    """The reported A15 name uses P/Q, not p/q, for manual lumbar."""
    profile = resolve_motosleep_profile("HHC0069815CDEF")

    assert profile.profile_id == "power_bob_a15"
    assert profile.transport is MotoSleepTransport.POWER_BOB_ASCII
    assert profile.motors["lumbar"] == ("P", "Q")
    assert "auxiliary" not in profile.motors


async def test_issue_468_short_panel_eight_keeps_home_preset() -> None:
    """The reported short HHC PanelEight bed retains its working Home action."""
    controller, client = _controller("HHC0120182CDEH")

    assert controller.profile.profile_id == "power_bob_eight"
    assert controller.supports_preset_flat is True

    await controller.preset_flat()

    client.write_gatt_char.assert_awaited_once_with(MOTOSLEEP_CHAR_UUID, b"$O", response=False)


@pytest.mark.parametrize(
    ("name", "profile_id"),
    [
        pytest.param("HHC0120182CDEH", "power_bob_eight", id="issue_470_panel_eight"),
        pytest.param("HHC0005772CDEF", "power_bob_seven", id="issue_973_panel_seven"),
        pytest.param("HHC4197815CDEF", "power_bob_a15", id="panel_a15_cb18b"),
    ],
)
async def test_reported_short_panels_keep_toggle_only_light(name: str, profile_id: str) -> None:
    """The reported beds use their root light toggle, not generic RGB."""
    controller, client = _controller(name)

    assert controller.profile.profile_id == profile_id
    assert controller.profile.light_toggle == "A"
    assert controller.profile.rgb_light is False
    assert controller.supports_lights is True
    assert controller.supports_light_toggle_control is True
    assert controller.supports_light_color_control is False
    assert controller.supports_discrete_light_control is False

    await controller.lights_toggle()

    client.write_gatt_char.assert_awaited_once_with(MOTOSLEEP_CHAR_UUID, b"$A", response=False)


def test_power_bob_accepts_exact_length_name_containing_hhc() -> None:
    """Power Bob filters for a case-sensitive HHC substring, not a prefix."""
    profile = resolve_motosleep_profile("XXHHC000150000")

    assert len("XXHHC000150000") == 14
    assert profile.profile_id == "power_bob_a15"


@pytest.mark.parametrize("name", ["HHC5070345CDEF", "MOTOB0044DQNX0"])
def test_a_name_padded_with_empty_bytes_is_the_same_bed(name: str) -> None:
    assert resolve_motosleep_profile(f"{name}\0\0") == resolve_motosleep_profile(name)
    assert _is_motosleep_local_name(f"{name}\0\0".lower())


def test_unknown_model_gets_the_apps_default_panel() -> None:
    profile = resolve_motosleep_profile("XXHHC000X00000")

    assert profile.profile_id == "motosleep_hhc_one"
    assert set(profile.motors) == {"back", "neck", "legs"}


def test_power_bob_capabilities_are_not_universal() -> None:
    """PanelFive has one motor and Home, without lumbar, memory or lights."""
    profile = resolve_motosleep_profile("HHC0000050CDEF")

    assert profile.motors == {"back": ("K", "L")}
    assert profile.presets == {"flat": "O"}
    assert not profile.memory_recall
    assert profile.light_toggle is None


@pytest.mark.parametrize("name", ["HHC0000010CDEF", "HHC0000050CDEF"])
def test_power_bob_minimal_panels_keep_orthogonal_rgb_settings(name: str) -> None:
    """Mood/Night PanelRGB routing is independent of the root motor panel."""
    profile = resolve_motosleep_profile(name)
    controller, _client = _controller(name)

    assert profile.profile_id in {"power_bob_one", "power_bob_five"}
    assert profile.rgb_light is True
    assert profile.light_toggle is None
    assert controller.supports_light_color_control is True
    assert controller.supports_light_toggle_control is False


async def test_motosleep_shows_its_color_wheel_for_a_d_and_waits_longer(monkeypatch) -> None:
    """MotoSleep 5.1.7 `panel_rgb.dart`: the wheel is there for D, with 100 ms steps."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep", sleep)
    for name, step in (("HHC00000G0DDEF", 0.1), ("HHC0000000CDEF", 0.02)):
        controller, _client = _controller(name)
        assert controller.supports_light_color_control is True
        waits.clear()
        await controller.set_light_color((255, 0, 0))
        assert set(waits) == {step}


@pytest.mark.parametrize(("page", "rgb"), [("C", True), ("D", False)])
def test_power_bob_light_page_keeps_the_remote_toggle(page: str, rgb: bool) -> None:
    """Index 10 D selects Night (timer only), anything else Mood (colour).

    Either page sits beside the panel's own $A button, so the toggle stays.
    """
    from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button

    controller, _client = _controller(f"HHC0000000{page}DEF")
    toggle = next(d for d in BUTTON_DESCRIPTIONS if d.key == "toggle_light")

    assert controller.profile.profile_id == "power_bob_zero"
    assert controller.profile.rgb_light is rgb
    assert controller.supports_light_color_control is rgb
    assert controller.profile.motion_timer is True
    assert controller.profile.light_toggle == "A"
    assert _should_add_button(toggle, controller, False) is True


K, M, P, LOW = ("K", "L"), ("M", "N"), ("P", "Q"), ("p", "q")
BACK, LEGS = {"back": ("back", K)}, {"legs": ("legs", M)}


@pytest.mark.parametrize(
    ("name", "motors", "spare"),
    [
        # Names from owners' reports.
        ("HHC0069815CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", P)}, ()),
        ("HHC0069835CDEF", {**BACK, **LEGS, "auxiliary": ("neck", P)}, ()),
        ("HHC5070345CDEF", {**BACK, **LEGS, "auxiliary": ("lumbar", P)}, ()),
        ("HHC3611243CDEF", {**BACK, **LEGS, "auxiliary_2": ("neck", P)}, ("auxiliary_1",)),
        ("HHC2920282CDEF", {**BACK, **LEGS}, ()),
        ("HHC0005772CDEF", {**BACK, **LEGS}, ()),
        # The other models with a third or fourth motor.
        ("HHC0000000CDEF", {**BACK, **LEGS, "lumbar": ("head_feet", LOW), "tilt": ("tilt", P)}, ()),
        ("HHC0000011CDEF", BACK, ()),
        ("HHC0000016CDEF", {**BACK, **LEGS, "tilt": ("tilt", P)}, ()),
        ("HHC0000023CDEF", {**BACK, **LEGS, "auxiliary_2": ("neck", P)}, ("auxiliary_1",)),
        ("HHC0000025CDEF", {**BACK, **LEGS, "auxiliary_2": ("lumbar", P)}, ("auxiliary_1",)),
        ("HHC0000034CDEF", {**BACK, **LEGS, "neck": ("neck", P), "lumbar": ("lumbar", LOW)}, ()),
        ("HHC0000036CDEF", {**BACK, **LEGS, "tilt": ("tilt", P)}, ()),
        ("HHC0000041CDEF", BACK, ("legs", "auxiliary_1", "auxiliary_2")),
        ("HHC0000042CDEF", {**BACK, **LEGS}, ("auxiliary_1", "auxiliary_2")),
        (
            "HHC0000044CDEF",
            {**BACK, **LEGS, "auxiliary_1": ("lumbar", LOW), "auxiliary_2": ("neck", P)},
            (),
        ),
        ("HHC0000046CDEF", {**BACK, **LEGS, "auxiliary_2": ("tilt", P)}, ("auxiliary_1",)),
        (
            "HHC0000055CDEF",
            {**BACK, **LEGS, "auxiliary_1": ("tilt", LOW), "auxiliary_2": ("neck", P)},
            (),
        ),
        ("HHC0000065CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", P)}, ()),
        ("HHC0000075CDEF", {**BACK, **LEGS, "neck": ("neck", P), "lumbar": ("lumbar", LOW)}, ()),
        ("HHC0000085CDEF", {**BACK, **LEGS, "auxiliary": ("tilt", P)}, ()),
        ("HHC0000095CDEF", {**BACK, **LEGS, "auxiliary": ("tilt", P)}, ("lumbar",)),
        ("HHC0000096CDEF", {**BACK, **LEGS}, ("lumbar", "auxiliary")),
        (
            "HHC0000097CDEF",
            {**BACK, **LEGS, "auxiliary": ("neck", P), "lumbar": ("lumbar", LOW)},
            (),
        ),
        ("HHC0000098CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", LOW)}, ("auxiliary",)),
        ("HHC00000C0CDEF", {**BACK, **LEGS, "auxiliary": ("neck", P)}, ()),
        ("HHC00000G0CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", LOW)}, ()),
        ("HHC00000H0CDEF", {**BACK, **LEGS, "tilt": ("tilt", LOW)}, ()),
        ("HHC00000I0CDEF", BACK, ()),
        ("HHC00000J0CDEF", {}, ()),
        # "H" as character 13 puts the third motor of these panels on the other keys.
        ("HHC0000015CDEH", {**BACK, **LEGS, "lumbar": ("lumbar", LOW)}, ()),
        ("HHC0000035CDEH", {**BACK, **LEGS, "auxiliary": ("neck", LOW)}, ()),
        ("HHC0000045CDHF", {**BACK, **LEGS, "auxiliary": ("lumbar", LOW)}, ()),
        # Wrapped keys move the same motors.
        ("HHC0000043CMEF", {**BACK, **LEGS, "auxiliary_2": ("neck", P)}, ("auxiliary_1",)),
    ],
)
def test_each_model_has_the_motors_its_app_draws(name, motors, spare) -> None:
    """Released motors keep their key and get the app's name. One that the app does
    not draw on this model stays too, off for new setups."""
    controller, _client = _controller(name)
    profile = controller.profile

    assert {key: (profile.motor_labels[key], pair) for key, pair in profile.motors.items()} == motors
    descriptions = [_build_cover_description(spec) for spec in controller.motor_control_specs]
    assert {(d.key, d.translation_key, d.entity_registry_enabled_default) for d in descriptions} == {
        *((key, label, True) for key, (label, _pair) in motors.items()),
        *((key, key, False) for key in spare),
    }


@pytest.mark.parametrize("name", ["HHC0000043CDEF", "HHC0000043CMEF", "HHC00000G0CDEF", "HHC00000J0CEEF"])
def test_every_hhc_model_keeps_power_bobs_settings(name: str) -> None:
    controller, _client = _controller(name)

    assert controller.supports_light_color_control and controller.supports_light_level_control
    assert [spec.key for spec in controller.controller_number_specs] == [
        "power_bob_motion_sensor_timer"
    ]
    assert controller.supports_clock_sync is (name[11] == "E")


@pytest.mark.parametrize(
    ("models", "labels", "enabled"),
    [
        (("35", "35"), {"back", "legs", "neck"}, {"back", "legs", "neck"}),
        # Neck on one side and Lumbar on the other keep the released neutral name.
        (("35", "45"), {"back", "legs", "auxiliary"}, {"back", "legs", "auxiliary"}),
        # Only model 43 draws the second pair, whichever side comes first.
        (("43", "41"), {"back", "legs", "auxiliary_1", "auxiliary_2"}, {"back"}),
        (("41", "43"), {"back", "legs", "auxiliary_1", "auxiliary_2"}, {"back"}),
    ],
)
def test_pair_buttons_of_two_different_models(models, labels, enabled) -> None:
    sides = [
        SimpleNamespace(
            controller_side=None, capability_controller=_controller(f"HHC00000{model}CDEF")[0]
        )
        for model in models
    ]
    buttons = _combined_motor_buttons_for(MagicMock(pair_id="pair", device_info={}), sides)
    up = [b for b in buttons if b._attr_unique_id.endswith("_up_both")]

    assert {b._attr_translation_key.removesuffix("_up") for b in up} == labels
    assert {
        b._attr_translation_key.removesuffix("_up")
        for b in up
        if b._attr_entity_registry_enabled_default
    } == enabled


def test_the_letter_h_hides_massage_on_model_36() -> None:
    names = ("HHC0000036CDEF", "HHC0000036CDHF", "HHC0000036CDEH")
    full, no_foot, none = map(resolve_motosleep_profile, names)

    assert set(full.massage) == {"head_toggle", "foot_toggle", "off"}
    assert set(no_foot.massage) == {"head_toggle", "off"}
    assert not none.massage
    assert full.presets == no_foot.presets == none.presets
    assert full.memory_save == no_foot.memory_save == none.memory_save


def test_panel_j_has_no_stop_and_the_swing_page_has_one_memory() -> None:
    assert resolve_motosleep_profile("HHC00000J0CDEF").stop is None
    swing = resolve_motosleep_profile(_moto_name("8"))
    assert (swing.memory_recall, swing.memory_save) == ((0x800C,), (0x811D,))


@pytest.mark.parametrize(
    ("name", "timer", "red"),
    [
        ("HHC0000000CDEF", [b"$z", b"$#003190003000008R\r"], [b"$z", b"$#003150012000004R\r"]),
        ("HHC00000G0CDEF", [b"$z", b"$#003190003000008R\r"], [b"$z", b"$#003150012000004R\r"]),
        ("HHC00000G0BDEF", [b"$z", b"$#003190003000008R\r"], [b"$z", b"$#003150012000004R\r"]),
        ("HHC0000000CMEF", [b"$#003190003000008R\r"], [b"$#003150012000004R\r"]),
    ],
)
async def test_settings_frames_follow_the_name(name, timer, red) -> None:
    """Both apps put the register first. MotoSleep's writer drops $z for wrapped names."""
    controller, client = _controller(name)
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await controller.set_motion_timer(30)
        assert [c.args[1] for c in client.write_gatt_char.await_args_list] == timer
        client.write_gatt_char.reset_mock()
        await controller.set_light_color((255, 0, 0))
        assert [c.args[1] for c in client.write_gatt_char.await_args_list][: len(red)] == red


@pytest.mark.parametrize(
    ("properties", "report"),
    [
        ({"ffe1": ["write", "notify"]}, "ffe1"),  # The bed of issue #445.
        ({"ffe1": ["write"], "ffe2": ["notify"]}, "ffe2"),
        ({"ffe1": []}, "ffe1"),
    ],
)
def test_reports_come_from_the_channel_that_can_notify(properties, report) -> None:
    controller, client = _controller("HHC0069815CDEF")
    chars = [MagicMock(uuid=uuid, properties=props) for uuid, props in properties.items()]
    client.services = [MagicMock(uuid="ffe0", characteristics=chars)]
    characteristic = controller._report_characteristic()
    assert characteristic is not None and characteristic.uuid == report


@pytest.mark.parametrize(
    ("name", "profile_id"),
    [
        ("HHC00000F0CDEF", "motosleep_hhc_f"),
        ("HHC00000G0CDEF", "motosleep_hhc_g"),
        ("HHC00000H0CDEF", "motosleep_hhc_h"),
        ("HHC00000E0CDEF", "motosleep_hhc_e"),
        ("HHC0000035CMEF", "motosleep_hhc_d345"),
        ("HHC0000050CDEI", "power_bob_five_new"),
        ("HHC0000060CDEI", "power_bob_six_new"),
        ("HHC0000080CDEI", "power_bob_eight"),
    ],
)
def test_motosleep_only_models_and_options(name: str, profile_id: str) -> None:
    assert resolve_motosleep_profile(name).profile_id == profile_id
    assert resolve_motosleep_profile(name.lower()).profile_id == profile_id


async def test_character_11_selects_the_wrapped_frames() -> None:
    """The app wraps every key when it is an M."""
    controller, client = _controller("HHC0000015CMEF")
    await controller.preset_flat()
    client.write_gatt_char.assert_awaited_once_with(
        MOTOSLEEP_CHAR_UUID, b"$#$OR\r", response=True
    )


def test_panel_e_can_save_the_anti_snore_position() -> None:
    assert resolve_motosleep_profile("HHC00000E0CDEF").auxiliary_action == "W"


@pytest.mark.parametrize(
    ("page", "profile_id"),
    [
        ("0", "motosleep_moto_wrs23ms"),
        ("1", "motosleep_moto_wrs14dmm"),
        ("2", "motosleep_moto_wrs18ms"),
        ("3", "motosleep_moto_wrs14ms"),
        ("4", "motosleep_moto_wrs20ms"),
        ("5", "motosleep_moto_wrs16ms"),
        ("6", "motosleep_moto_wrc30mms"),
        ("7", "motosleep_moto_wrs27ms"),
        ("8", "motosleep_moto_wrs20ms_swing"),
        ("9", "motosleep_moto_wr219"),
    ],
)
def test_binary_moto_selector_matrix(page: str, profile_id: str) -> None:
    """All ten binary bed pages resolve from local-name index 7."""
    name = _moto_name(page)

    assert len(name) == 14
    assert resolve_motosleep_profile(name).profile_id == profile_id


@pytest.mark.parametrize(
    ("page", "expected_motors"),
    [
        (
            "0",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "head": (0x0020, 0x0010),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("1", {"back": (0x0020, 0x0010), "legs": (0x0200, 0x0100), "head": (0x0002, 0x0001)}),
        (
            "2",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("3", {"back": (0x0002, 0x0001), "legs": (0x0200, 0x0100), "feet": (0x0008, 0x0004)}),
        (
            "4",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "head": (0x0020, 0x0010),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("5", {"back": (0x0002, 0x0001), "legs": (0x0200, 0x0100), "feet": (0x0008, 0x0004)}),
        (
            "6",
            {
                "neck": (0x0020, 0x0010),
                "back": (0x0002, 0x0001),
                "lumbar": (0x0080, 0x0040),
                "legs": (0x0008, 0x0004),
            },
        ),
        ("7", {"back": (0x000A, 0x0005), "legs": (0x00A0, 0x0050), "lumbar": (0x0200, 0x0100)}),
        (
            "8",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "head": (0x0020, 0x0010),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("9", {"back": (0x000A, 0x0005), "lumbar": (0x0200, 0x0100), "legs": (0x00A0, 0x0050)}),
    ],
)
def test_binary_moto_motor_matrix(page: str, expected_motors: dict[str, tuple[int, int]]) -> None:
    """Every binary page exposes only its app-rendered actuator matrix."""
    assert resolve_motosleep_profile(_moto_name(page)).motors == expected_motors


def test_binary_moto_unknown_name_is_conservative() -> None:
    """MOTO-like audio/amplifier names do not inherit bed controls."""
    profile = resolve_motosleep_profile("MOTOAMP")

    assert profile.profile_id == "motosleep_moto_unknown"
    assert not profile.motors
    assert profile.stop is None


def test_binary_moto_unknown_page_is_conservative() -> None:
    """A regex-shaped name with an unknown page cannot crash profile routing."""
    profile = resolve_motosleep_profile(_moto_name("X"))

    assert profile.profile_id == "motosleep_moto_unknown"
    assert profile.transport is MotoSleepTransport.MOTO_BINARY
    assert not profile.motors
    assert profile.stop is None


def test_lowercase_moto_name_routes_to_the_exact_binary_profile() -> None:
    """Case-insensitive detection and profile routing select the same model."""
    profile = resolve_motosleep_profile(_moto_name("4").lower())

    assert profile.profile_id == "motosleep_moto_wrs20ms"
    assert profile.transport is MotoSleepTransport.MOTO_BINARY
    assert profile.motors["lumbar"] == (0x0080, 0x0040)
    assert profile.stop == ((0x0000, 0), 5, 100)


@pytest.mark.parametrize(
    ("command", "data", "expected"),
    [
        (0x0000, 0, "24230000000000410d"),
        (0x0002, 0, "24230002000002410d"),
        (0x8009, 0, "24238009000089410d"),
        (0x9088, 1, "24239088000119410d"),
    ],
)
def test_binary_frame_matches_clean_room_vectors(command: int, data: int, expected: str) -> None:
    """Binary framing and XOR match the frozen MotoSleep APK vectors."""
    assert binary_command(command, data).hex() == expected


def test_numeric_frame_order_differs_between_apps() -> None:
    """Power Bob and MotoSleep place selector/value fields in opposite order."""
    assert ascii_command(319, 128) == b"$#003190012800000R\r"
    assert ascii_command(128, 319) == b"$#001280031900000R\r"
    assert ascii_command(15) == b"$#000150000000004R\r"


def _controller(name: str) -> tuple[MotoSleepController, MagicMock]:
    client = MagicMock()
    client.is_connected = True
    client.services = []
    client.write_gatt_char = AsyncMock()
    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.client = client
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 1
    coordinator.record_command_trace = MagicMock()
    return MotoSleepController(coordinator, device_name=name), client


async def test_issue_445_manual_lumbar_writes_raw_p_uppercase() -> None:
    """A15 manual lumbar uses the Power Bob no-response P command, then the app's stop."""
    controller, client = _controller("HHC0069815CDEF")

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await controller.move_lumbar_up()

    assert sleep.await_args_list[0] == call(0.1)
    assert client.write_gatt_char.await_args_list == [
        call(MOTOSLEEP_CHAR_UUID, frame, response=False) for frame in (b"$P", *[b"$b"] * 5)
    ]


async def test_factory_passes_device_name_into_profile_routing(hass) -> None:
    """Controller creation retains the advertised name used by both APK routers."""
    coordinator = MagicMock(hass=hass)
    controller = await create_controller(
        coordinator,
        BED_TYPE_MOTOSLEEP,
        protocol_variant=None,
        client=None,
        device_name="HHC0069815CDEF",
    )

    assert isinstance(controller, MotoSleepController)
    assert controller.profile.profile_id == "power_bob_a15"


async def test_current_hhc_wraps_short_actions_and_stops_five_times() -> None:
    """MotoSleep HHC writes wrapped actions and the recovered release schedule."""
    controller, client = _controller("HHC00000G0CMEF")

    await controller.move_lumbar_up()

    calls = client.write_gatt_char.await_args_list
    assert calls[0].args[1] == b"$#$pR\r"
    assert [call.args[1] for call in calls[1:]] == [b"$#$bR\r"] * 5
    assert all(call.kwargs["response"] is True for call in calls)


async def test_panel_e_auxiliary_action_writes_exact_frame() -> None:
    """The neutral PanelE action follows its model's exact raw transport."""
    controller, client = _controller("HHC00000E0CDEF")

    await controller.auxiliary_action()

    client.write_gatt_char.assert_awaited_once_with(MOTOSLEEP_CHAR_UUID, b"$W", response=True)


def test_control_characteristic_prefers_ffe1_and_falls_back_to_fff1() -> None:
    """The controller follows both APKs' discovered write-role precedence."""
    controller, client = _controller("HHC00000G0CDEF")
    fff1 = MagicMock(uuid="0000fff1-0000-1000-8000-00805f9b34fb")
    client.services = [MagicMock(characteristics=[fff1])]
    assert controller.control_characteristic_uuid == fff1.uuid

    ffe1 = MagicMock(uuid="0000ffe1-0000-1000-8000-00805f9b34fb")
    client.services = [MagicMock(characteristics=[fff1, ffe1])]
    assert controller.control_characteristic_uuid == ffe1.uuid


async def test_power_bob_presets_and_memory_are_single_raw_no_response_writes() -> None:
    """Power Bob action buttons use their exact raw one-shot transport."""
    controller, client = _controller("HHC0069815CDEF")

    await controller.preset_flat()
    await controller.preset_memory(2)
    await controller.program_memory(1)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$O",
        b"$V",
        b"$Z",
    ]
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)


async def test_hhc_massage_uses_only_profile_proven_controls() -> None:
    """HHC massage capabilities and bytes come from the selected panel."""
    controller, client = _controller("HHC00000F0CMEF")

    assert controller.auto_enable_massage is True
    assert controller.supports_head_massage_toggle_control is True
    assert controller.supports_head_massage_intensity_step_control is False
    await controller.massage_head_toggle()
    await controller.massage_off()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$#$CR\r",
        b"$#$DR\r",
    ]


async def test_hhc_zero_profile_uses_separate_massage_intensity_actions() -> None:
    """PanelZero retains its extended head and foot massage command family."""
    controller, client = _controller("HHC0000000CDEF")

    assert controller.supports_head_massage_intensity_step_control is True
    assert controller.supports_foot_massage_intensity_step_control is True
    await controller.massage_head_up()
    await controller.massage_foot_down()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$G",
        b"$F",
    ]


async def test_hhc_zero_profile_routes_zone_on_off_actions_as_toggles() -> None:
    """PanelZero J/I actions retain their APK-proven on-off semantics."""
    controller, client = _controller("HHC0000000CDEF")

    assert controller.profile.massage["head_toggle"] == "J"
    assert controller.profile.massage["foot_toggle"] == "I"
    assert controller.supports_head_massage_toggle_control is True
    assert controller.supports_foot_massage_toggle_control is True
    await controller.massage_head_toggle()
    await controller.massage_foot_toggle()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$J",
        b"$I",
    ]


async def test_power_bob_rgb_matches_clean_room_channel_vectors() -> None:
    """Power Bob writes $z before each selector-before-value channel, 20 ms apart."""
    # Panel D345: A15 is toggle-only since its reported single-colour light.
    controller, client = _controller("HHC0069835CDEF")

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await controller.set_light_color((255, 128, 0))

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$z",
        b"$#003150012000004R\r",
        b"$z",
        b"$#003160006000002R\r",
        b"$z",
        b"$#003170000000005R\r",
    ]
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
    assert sleep.await_args_list == [call(0.02)] * 5


async def test_rgb_off_uses_absolute_zero_channels() -> None:
    """RGB profiles expose idempotent off instead of the unrelated $A toggle."""
    controller, client = _controller("HHC0000050BMEI")

    assert controller.supports_discrete_light_control is True
    assert controller.supports_explicit_light_on_control is False
    await controller.lights_off()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        ascii_command(selector, 0) for selector in (315, 316, 317)
    ]


async def test_hhc_sync_uses_distinct_enable_and_disable_opcodes() -> None:
    """Current MainPanel bind state maps to the two proven numeric frames."""
    controller, client = _controller("HHC00000G0CMEF")

    assert controller.supports_synchro is True
    await controller.set_synchro(True)
    await controller.set_synchro(False)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$#000120000000003R\r",
        b"$#000150000000004R\r",
    ]


async def test_binary_preset_and_memory_frames_are_model_specific() -> None:
    """Normal MOTO pages use binary preset recall and save commands."""
    controller, client = _controller(_moto_name("4"))

    await controller.preset_tv()
    await controller.preset_memory(1)
    await controller.program_memory(2)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        binary_command(0x800A),
        binary_command(0x800C),
        binary_command(0x811E),
    ]


async def test_binary_standard_release_uses_five_zero_stop_frames() -> None:
    """Normal MOTO movement uses the standard five-write release helper."""
    controller, client = _controller(_moto_name("4"))

    await controller.move_back_up()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list[1:]] == [
        binary_command(0x0000, 0)
    ] * 5


async def test_binary_wr219_uses_second_stop_vector() -> None:
    """WR219 movement ends with six 0x9088/data=1 STOP frames."""
    controller, client = _controller(_moto_name("9"))

    await controller.move_back_up()

    calls = client.write_gatt_char.await_args_list
    assert calls[0].args[1] == binary_command(0x000A)
    assert [call.args[1] for call in calls[1:]] == [binary_command(0x9088, 1)] * 6


def test_swing_is_only_exposed_by_swing_models() -> None:
    """Binary swing commands are model-specific bed functions, not audio."""
    swing = _controller(_moto_name("8"))[0]
    wr219 = _controller(_moto_name("9"))[0]
    normal = _controller(_moto_name("4"))[0]

    assert swing.supports_preset_swing is True
    assert swing.profile.swing == 0x8014
    assert wr219.profile.swing == 0x9089
    assert normal.supports_preset_swing is False


async def test_power_bob_motion_sensor_timer_matches_app_vectors() -> None:
    """The timer writes $z, then register 319 with whole seconds 50 ms later."""
    controller, client = _controller("HHC0005772CDEF")

    (spec,) = controller.controller_number_specs
    assert (spec.native_min_value, spec.native_max_value, spec.native_step) == (0, 540, 1)
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await controller.set_motion_timer(30)
        await controller.set_motion_timer(0)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$z",
        b"$#003190003000008R\r",
        b"$z",
        b"$#003190000000011R\r",
    ]
    assert sleep.await_args_list == [call(0.05), call(0.05)]
    assert resolve_motosleep_profile("MOTOB0044DQNX0").motion_timer is False


async def test_power_bob_brightness_scales_the_mood_light_channels(runtime) -> None:
    """Brightness scales each channel, like the app's slider, across a reconnect."""
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight

    hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    light.async_get_last_state = AsyncMock(return_value=None)
    await light.async_added_to_hass()
    co.client.write_gatt_char.reset_mock()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await light.async_turn_on(rgb_color=(255, 128, 0), brightness=128)
        # A reconnect builds a new controller; the colour comes from published state.
        co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
        await light.async_turn_on(brightness=64)
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_light_level(0))

    channels = [w for w in bedgear.writes(co) if w != b"$z"]
    assert channels == [
        ascii_command(315, 60),
        ascii_command(316, 30),
        ascii_command(317, 0),
        ascii_command(315, 30),
        ascii_command(316, 15),
        ascii_command(317, 0),
        ascii_command(315, 0),
        ascii_command(316, 0),
        ascii_command(317, 0),
    ]
    assert light.is_on is False
    assert light.rgb_color == (255, 128, 0)


async def test_power_bob_motion_timer_cut_off_after_prefix_keeps_the_last_value(runtime) -> None:
    """Only `$z` reached the bed, so the bed keeps, and shows, its last timer."""
    from custom_components.adjustable_bed.beds.motosleep import MOTION_TIMER

    _hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_motion_timer(60))
    co.client.write_gatt_char.reset_mock()

    async def cancel(_seconds: float) -> None:
        co.cancel_command.set()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep", cancel):
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_motion_timer(30))

    assert bedgear.writes(co) == [b"$z"]
    assert co.controller_state[MOTION_TIMER] == 60


async def test_power_bob_light_power_follows_what_reached_the_channels(runtime) -> None:
    """A dim turn-on stays lit; a cut-off turn-off leaves power unknown."""
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight
    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON

    hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    light.async_get_last_state = AsyncMock(return_value=None)
    await light.async_added_to_hass()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await light.async_turn_on(rgb_color=(255, 128, 0), brightness=1)
        assert [w for w in bedgear.writes(co) if w != b"$z"] == [
            ascii_command(315, 1),
            ascii_command(316, 0),
            ascii_command(317, 0),
        ]
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert light.is_on is True

        await light.async_turn_on(rgb_color=(255, 0, 0), brightness=255)
        assert light.is_on is True
        co.client.write_gatt_char.reset_mock()

        async def cut_off(_char, _data, **_kwargs) -> None:
            if co.client.write_gatt_char.await_count == 2:
                co.cancel_command.set()

        co.client.write_gatt_char.side_effect = cut_off
        await light.async_turn_off()

    assert bedgear.writes(co) == [b"$z", ascii_command(315, 0)]
    assert light.is_on is None


def _report(count: int, values: dict[int, str]) -> bytes:
    tokens = ["00000"] * count
    for index, value in values.items():
        tokens[index] = value
    return " ".join(tokens).encode()


def test_power_bob_status_framing_follows_the_app() -> None:
    """A `$` latches; a later notification ends the report at its CR, never the same one."""
    from custom_components.adjustable_bed.beds.motosleep import _StatusReceiver

    receiver = _StatusReceiver()
    assert receiver.feed(b"noise $12 34") is None
    assert receiver.feed(b" 56\r$78") == "12 34 56"
    assert receiver.feed(b" 90\r") == "78 90"
    assert _StatusReceiver().feed(b"$12 34\r") is None


async def test_power_bob_report_fills_in_only_unknown_state(runtime) -> None:
    """A report sets what Home Assistant does not know; later reports leave it."""
    from types import SimpleNamespace

    from custom_components.adjustable_bed.beds.motosleep import (
        ALARM_STRENGTH,
        ALARM_TIME,
        MOTION_TIMER,
    )
    from custom_components.adjustable_bed.state_keys import (
        LIGHT_LEVEL,
        UNDER_BED_LIGHTS_ON,
        UNDER_BED_LIGHTS_RGB,
    )

    _hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    char = SimpleNamespace(uuid=MOTOSLEEP_CHAR_UUID)
    values = {8: "06", 9: "30", 11: "00002", 28: "00060", 29: "00030", 54: "00600"}
    bed._on_notification(char, bytearray(b"$" + _report(75, values)))
    bed._on_notification(char, bytearray(b"\r"))

    assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 126, 0)
    assert co.controller_state[LIGHT_LEVEL] == 127
    assert co.controller_state[MOTION_TIMER] == 540
    assert co.controller_state[ALARM_TIME] == "06:30"
    assert co.controller_state[ALARM_STRENGTH] == 2

    bed._on_notification(char, bytearray(b"$" + _report(39, {18: "00120", 30: "00010"})))
    bed._on_notification(char, bytearray(b"\r"))
    assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 126, 0)
    assert co.controller_state[MOTION_TIMER] == 540


async def test_power_bob_black_report_fills_each_unknown_value(runtime) -> None:
    """A dark report fills each unknown value on its own; an invalid alarm time stays unknown."""
    from types import SimpleNamespace

    from custom_components.adjustable_bed.beds.motosleep import ALARM_TIME
    from custom_components.adjustable_bed.state_keys import (
        LIGHT_LEVEL,
        UNDER_BED_LIGHTS_ON,
        UNDER_BED_LIGHTS_RGB,
    )

    _hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    bed.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(True))
    char = SimpleNamespace(uuid=MOTOSLEEP_CHAR_UUID)
    bed._on_notification(char, bytearray(b"$" + _report(75, {8: "", 9: "30"})))
    bed._on_notification(char, bytearray(b"\r"))

    assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert co.controller_state[LIGHT_LEVEL] == 0
    assert co.controller_state.get(UNDER_BED_LIGHTS_RGB) is None
    assert co.controller_state.get(ALARM_TIME) is None


async def test_power_bob_sets_the_clock_after_connecting(runtime) -> None:
    """Names with E at index 11 write `$z` and the local time 500 ms after connecting."""
    from datetime import datetime
    from types import SimpleNamespace

    hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    co.client.write_gatt_char.reset_mock()
    session = SimpleNamespace(hass=hass, is_current=lambda: True)

    with (
        patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep,
        patch(
            "custom_components.adjustable_bed.beds.motosleep.dt_util.now",
            return_value=datetime(2026, 1, 1, 7, 5, 9),
        ),
    ):
        await bed._startup(session)

    assert bedgear.writes(co) == [b"$z", b"$#759110000011A\r"]
    assert sleep.await_args_list == [call(0.5)]
    assert MotoSleepController(co, device_name="HHC0000000CDEF").supports_clock_sync is False

    # The app subscribes to FFE1 under FFE0 and sets the clock only once it finds it.
    co.client.start_notify.reset_mock()
    await bed.start_notify()
    report = co.client.services[0].characteristics[0]
    co.client.start_notify.assert_awaited_once_with(report, bed._on_notification)
    co.client.services = []
    co.client.write_gatt_char.reset_mock()
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await bed._startup(session)
    assert bedgear.writes(co) == []


async def test_power_bob_alarm_matches_app_vectors(runtime) -> None:
    """The alarm writes `$z`, then HHMM00 and the strength code 50 ms later."""
    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.beds.motosleep import ALARM_STRENGTH, ALARM_TIME

    _hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    co.client.write_gatt_char.reset_mock()
    now = dt_util.now()
    on = AlarmRequest(enabled=True, hour=6, minute=30, massage_intensity=2, reference_time=now)
    off = AlarmRequest(enabled=False, reference_time=now, time_provided=False)

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await co.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(on))
        await co.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(off))
        bed.forward_controller_state_updates(ALARM_TIME(None))
        await co.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(off))

    assert bedgear.writes(co) == [
        b"$z",
        b"$#063000021900015R\r",
        b"$z",
        b"$#063000001700003R\r",
        b"$z",
        b"$#000000001700006R\r",
    ]
    assert sleep.await_args_list == [call(0.05)] * 3
    assert co.controller_state[ALARM_STRENGTH] == 0
    assert [spec.key for spec in bed.controller_state_sensor_specs] == [
        "power_bob_alarm",
        "power_bob_alarm_strength",
    ]
    assert MotoSleepController(co, device_name="HHC0000000CDEF").alarm_capability is None


async def test_power_bob_restored_light_keeps_colour_and_brightness(runtime) -> None:
    """After a restart, changing brightness keeps the restored colour, and vice versa."""
    from homeassistant.core import State

    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight

    hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    restored = State("light.bed", "on", {"rgb_color": (255, 0, 0), "brightness": 128})
    light.async_get_last_state = AsyncMock(return_value=restored)
    await light.async_added_to_hass()
    co.client.write_gatt_char.reset_mock()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await light.async_turn_on(brightness=64)
        await light.async_turn_on(rgb_color=(0, 255, 0))

    assert [w for w in bedgear.writes(co) if w != b"$z"] == [
        ascii_command(315, 30),
        ascii_command(316, 0),
        ascii_command(317, 0),
        ascii_command(315, 0),
        ascii_command(316, 30),
        ascii_command(317, 0),
    ]
