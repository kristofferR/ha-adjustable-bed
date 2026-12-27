"""Static bed traits: the defaults a new entry and the coordinator start from."""

from __future__ import annotations

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import (
    _KINDS,
    _VARIANT_KINDS,
    DeviceKind,
    bed_traits,
    default_connection_mode,
    reads_positions,
    store_read_positions,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_BEDJET_POWERLAYER,
    BED_TYPE_DOUBLESLEEP,
    BED_TYPE_GOODVIBE,
    BED_TYPE_JALON,
    BED_TYPE_JENSEN,
    BED_TYPE_KEESON,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LINAK,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_PMT,
    BED_TYPE_QPLUS_APP,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_SERTA_MP_REMOTE,
    BED_TYPE_STARCODE_ABM5_4,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_ALWAYS,
    CONNECTION_MODE_IDLE,
    CONNECTION_MODE_RELEASE,
    DOMAIN,
    KEESON_VARIANT_DYNASTY_BASES,
    KEESON_VARIANT_ERGOMOTION,
    KEESON_VARIANT_OKIN,
    STARCODE_APP_CONNECTION_TIMEOUT_SECONDS,
    SUPPORTED_BED_TYPES,
    VARIANT_AUTO,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.validators import is_valid_variant_for_bed_type


def disconnect_after_command_default_enabled(bed_type: str, variant: str | None = None) -> bool:
    return default_connection_mode(bed_type, variant) == CONNECTION_MODE_RELEASE


@pytest.mark.parametrize(
    ("bed_type", "variant", "kind"),
    [
        (BED_TYPE_LINAK, None, DeviceKind.BED),
        ("smart_comfort_synergy", None, DeviceKind.SEAT),
        (BED_TYPE_PMT, None, DeviceKind.SEAT),
        (BED_TYPE_KEESON, "okin_seating", DeviceKind.SEAT),
        (BED_TYPE_KEESON, KEESON_VARIANT_OKIN, DeviceKind.BED),
        ("okin_remote_bts", "seating-3", DeviceKind.SEAT),
        ("richmat_app", "FWRM", DeviceKind.DESK),
        ("richmat_app", VARIANT_AUTO, DeviceKind.BED),
        (BED_TYPE_OKIN_RF_ECO_BT, None, DeviceKind.LIFT),
        ("intex", None, DeviceKind.MATTRESS),
        ("myisense_pump", None, DeviceKind.MATTRESS),
        ("ahb_mybed_pump", None, DeviceKind.MATTRESS),
        ("ahb_mybed", None, DeviceKind.BED),
        ("myisense", None, DeviceKind.BED),
        ("smartlife", "iobed_remote", DeviceKind.MATTRESS),
        ("smartlife", "iobed", DeviceKind.MATTRESS),
        ("air_pedic", "ras", DeviceKind.MATTRESS),
        ("air_pedic", "comfort_anm", DeviceKind.MATTRESS),
        ("air_pedic", "comfort_ras", DeviceKind.MATTRESS),
        ("air_pedic", "instant_base", DeviceKind.BED),
        ("air_pedic", "rev", DeviceKind.BED),
        ("kingsdown", "pump", DeviceKind.MATTRESS),
        ("kingsdown", "epitome", DeviceKind.BED),
        ("mianchong_sleep", "air_mattress", DeviceKind.MATTRESS),
        ("mianchong_sleep", "bed_base", DeviceKind.BED),
        ("heka", "al_secondary", DeviceKind.MATTRESS),
        ("heka", "ai", DeviceKind.MATTRESS),
        ("heka", "l5", DeviceKind.BED),
        ("richmat_thomas", "model_waist", DeviceKind.MATTRESS),
        ("taly", "airbag-a6", DeviceKind.MATTRESS),
        ("taly", "mono-v1", DeviceKind.MATTRESS),
        ("taly", "hub-a6", DeviceKind.BED),
        ("mpe_v2", "h122", DeviceKind.MATTRESS),
        ("ar_connect", "headboard", DeviceKind.HEADBOARD),
        ("smartbed", "headboard126", DeviceKind.BED),
        ("smartbed", "headboard265", DeviceKind.BED),
        ("cheers_smart_bed", "storage_101", DeviceKind.BED),
        ("cheers_smart_bed", "five_star", DeviceKind.BED),
        (BED_TYPE_DOUBLESLEEP, "p3", DeviceKind.SENSOR),
        ("casper_sleep_mm", None, DeviceKind.SENSOR),
        (BED_TYPE_GOODVIBE, "sleep_rm", DeviceKind.SENSOR),
        (BED_TYPE_GOODVIBE, VARIANT_AUTO, DeviceKind.BED),
        ("hush_remote", None, DeviceKind.REMOTE),
    ],
)
def test_kind_follows_the_bed_type_and_its_variant(
    bed_type: str, variant: str | None, kind: DeviceKind
) -> None:
    """A variant's kind overrides its bed type's; everything unlisted is a bed (#1671)."""
    assert bed_traits(bed_type, variant).kind is kind


@pytest.mark.parametrize("bed_type", ["okin_remote_bts", "okin_uuid"])
def test_numbered_okin_handsets_distinguish_seats_from_beds(bed_type: str) -> None:
    for handset in ("84562", "84563", "84564", "84582"):
        assert bed_traits(bed_type, handset).kind is DeviceKind.SEAT
    assert bed_traits(bed_type, "84173").kind is DeviceKind.BED


def test_kind_is_added_to_the_variant_traits() -> None:
    """A separate sleep receiver is a sensor and still holds its link."""
    traits = bed_traits("richmat_nisco", "sleep")
    assert traits.kind is DeviceKind.SENSOR
    assert traits.persistent_connection


def test_kind_tables_name_real_bed_types_and_variants() -> None:
    """A misspelled key would silently leave its product a bed."""
    assert set(_KINDS) <= set(SUPPORTED_BED_TYPES)
    unknown = [
        key for key in _VARIANT_KINDS
        if key[0] not in SUPPORTED_BED_TYPES or not is_valid_variant_for_bed_type(*key)
    ]
    assert not unknown


@pytest.mark.parametrize("variant", [VARIANT_AUTO, "both", "side_a", "side_b"])
def test_qplus_reports_positions(variant: str) -> None:
    """The pulse-table feedback enabled in #239 reaches setup and entities."""
    assert bed_traits(BED_TYPE_QPLUS_APP, variant).position_feedback


@pytest.mark.parametrize(
    ("bed_type", "variant"),
    [
        (BED_TYPE_DOUBLESLEEP, "p1"),
        (BED_TYPE_OKIN_RF_ECO_BT, None),
        ("richmat_sleep_receiver", "wsilver2"),
    ],
)
def test_persistent_beds_keep_the_link_by_default(bed_type: str, variant: str | None) -> None:
    """A controller that holds its link must not default to disconnecting."""
    traits = bed_traits(bed_type, variant)
    assert traits.persistent_connection
    assert default_connection_mode(bed_type, variant) == CONNECTION_MODE_ALWAYS


@pytest.mark.parametrize(
    ("bed_type", "variant"),
    [(BED_TYPE_LEGGETT_GEN2, None), (BED_TYPE_LEGGETT_PLATT, VARIANT_AUTO)],
)
def test_lp_comfort_connect_stays_connected_for_a_while_by_default(
    bed_type: str, variant: str | None
) -> None:
    """LP Comfort Connect is no longer held open for good (owner decision, #385)."""
    assert not bed_traits(bed_type, variant).persistent_connection
    assert default_connection_mode(bed_type, variant) == CONNECTION_MODE_IDLE


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({CONF_BED_TYPE: BED_TYPE_LINAK}, True),
        ({CONF_BED_TYPE: BED_TYPE_LINAK, CONF_DISABLE_ANGLE_SENSING: True}, False),
        ({CONF_BED_TYPE: BED_TYPE_JALON}, False),
        # A saved choice wins, as for a Keeson auto route that resolved to Ergomotion.
        ({CONF_BED_TYPE: BED_TYPE_KEESON, CONF_DISABLE_ANGLE_SENSING: False}, True),
        (
            {CONF_BED_TYPE: BED_TYPE_KEESON, CONF_PROTOCOL_VARIANT: KEESON_VARIANT_ERGOMOTION},
            True,
        ),
    ],
)
def test_reads_positions_defaults_to_the_route(data: dict, expected: bool) -> None:
    assert reads_positions(data) is expected


@pytest.mark.parametrize(
    ("bed_type", "read", "stored"),
    [
        (BED_TYPE_LINAK, True, None),
        (BED_TYPE_LINAK, False, True),
        (BED_TYPE_JALON, False, None),
        (BED_TYPE_JALON, True, False),
    ],
)
def test_read_positions_is_stored_only_where_it_differs(
    bed_type: str, read: bool, stored: bool | None
) -> None:
    data: dict[str, object] = {CONF_BED_TYPE: bed_type, CONF_DISABLE_ANGLE_SENSING: not read}
    store_read_positions(data)
    assert data.get(CONF_DISABLE_ANGLE_SENSING) is stored


@pytest.mark.parametrize(
    ("variant", "feedback", "percent", "scoped"),
    [
        (VARIANT_AUTO, False, True, True),
        (KEESON_VARIANT_ERGOMOTION, True, True, True),
        (KEESON_VARIANT_OKIN, False, True, False),
        (KEESON_VARIANT_DYNASTY_BASES, False, False, False),
    ],
)
def test_keeson_traits_follow_the_variant(
    variant: str, feedback: bool, percent: bool, scoped: bool
) -> None:
    traits = bed_traits(BED_TYPE_KEESON, variant)
    assert traits.position_feedback is feedback
    assert traits.percentage_positions is percent
    assert traits.connection_scoped_state is scoped


@pytest.mark.parametrize("model", ["3E", "R650"])
def test_every_reverie_model_has_position_traits(model: str) -> None:
    """The app's home screen shows the head and foot position, also where it has no slider."""
    traits = bed_traits(BED_TYPE_REVERIE_NIGHTSTAND, model)
    assert traits.position_feedback and traits.angle_sensors and traits.percentage_positions


@pytest.mark.parametrize(("profile", "expected"), [("sleep_rm", False), ("selector-0001", True)])
def test_goodvibe_sleep_sensors_keep_the_link(profile: str, expected: bool) -> None:
    assert disconnect_after_command_default_enabled(BED_TYPE_GOODVIBE, profile) is expected


@pytest.mark.parametrize(
    ("bed_type", "expected"),
    [(BED_TYPE_LINAK, True), (BED_TYPE_JENSEN, False), (BED_TYPE_JALON, False)],
)
async def test_runtime_default_matches_the_setup_default(
    hass: HomeAssistant, bed_type: str, expected: bool
) -> None:
    """An entry that never stored the option uses the bed type's default."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_NAME: "Bed", CONF_BED_TYPE: bed_type},
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)

    coordinator = AdjustableBedCoordinator(hass, entry)

    assert coordinator._disconnect_after_command is expected
    assert disconnect_after_command_default_enabled(bed_type) is expected


@pytest.mark.parametrize("bed_type", [BED_TYPE_DOUBLESLEEP, BED_TYPE_OKIN_RF_ECO_BT])
async def test_persistent_beds_hold_the_link_before_first_connect(
    hass: HomeAssistant, bed_type: str
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_NAME: "Bed", CONF_BED_TYPE: bed_type},
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)

    coordinator = AdjustableBedCoordinator(hass, entry)

    assert coordinator._controller is None
    assert coordinator._uses_persistent_connection()


async def test_starcode_app_connect_timeout_overrides_the_profile(hass: HomeAssistant) -> None:
    """The StarCode app's own connect timeout replaces the connection profile's."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            CONF_NAME: "Bed",
            CONF_BED_TYPE: BED_TYPE_STARCODE_ABM5_4,
        },
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)

    coordinator = AdjustableBedCoordinator(hass, entry)

    assert coordinator._connection_timeout == STARCODE_APP_CONNECTION_TIMEOUT_SECONDS
    assert bed_traits(BED_TYPE_LINAK).connection_timeout is None


@pytest.mark.parametrize(
    ("bed_type", "expected"),
    [
        (BED_TYPE_QPLUS_APP, {"back": 60.0, "head": 68.0, "legs": 32.0, "feet": 45.0}),
        (BED_TYPE_SERTA_MP_REMOTE, {"back": 60.0, "head": 68.0, "legs": 45.0, "feet": 45.0}),
        (BED_TYPE_REVERIE, {"back": 60.0, "head": 60.0, "legs": 45.0, "feet": 45.0}),
        (BED_TYPE_BEDJET_POWERLAYER, {"back": 73.0, "head": 73.0, "legs": 47.0, "feet": 47.0}),
        (BED_TYPE_LINAK, {"back": 68.0, "head": 68.0, "legs": 45.0, "feet": 45.0}),
    ],
)
async def test_max_angles_come_from_the_bed_before_connecting(
    hass: HomeAssistant, bed_type: str, expected: dict[str, float]
) -> None:
    """Set-position validation uses the frame's travel, and the configured default otherwise."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_NAME: "Bed", CONF_BED_TYPE: bed_type},
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)

    coordinator = AdjustableBedCoordinator(hass, entry)

    assert coordinator.controller is None
    assert {axis: coordinator.get_max_angle(axis) for axis in expected} == expected
