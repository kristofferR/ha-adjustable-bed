"""Tests for bed type detection logic."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.adjustable_bed.const import (
    BED_TYPE_BEDTECH,
    BED_TYPE_COOLBASE,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_JENSEN,
    BED_TYPE_JIECANG,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_LANGJUE,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LIMOSS,
    BED_TYPE_LINAK,
    BED_TYPE_LUNA,
    BED_TYPE_MALOUF_LEGACY_OKIN,
    BED_TYPE_MALOUF_NEW_OKIN,
    BED_TYPE_MOTOSLEEP,
    BED_TYPE_OCTO,
    BED_TYPE_OKIN_7BYTE,
    BED_TYPE_OKIN_64BIT,
    BED_TYPE_OKIN_CB35,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_HANDLE,
    BED_TYPE_OKIN_NORDIC,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_REMACRO,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_PAIRLINK,
    BED_TYPE_RICHMAT,
    BED_TYPE_SERTA_MP_REMOTE,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_NUMBER_MCR,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPSTAR,
    BED_TYPE_SLEEPYS_BOX15,
    BED_TYPE_SLEEPYS_BOX24,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SMARTBED,
    BED_TYPE_SOLACE,
    BED_TYPE_STAR_ELEVATE,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_STARCODE_M5X5,
    BED_TYPE_SUTA,
    BED_TYPE_SVANE,
    BED_TYPE_TIMOTION_AHF,
    BED_TYPE_VIBRADORM,
    BEDTECH_MANUFACTURER_ID,
    BEDTECH_SERVICE_UUID,
    COMFORT_MOTION_LIERDA3_SERVICE_UUID,
    DEVICE_INFO_SERVICE_UUID,
    DEWERTOKIN_RF_GATEWAY_DEVICE_NAME_CHAR_UUID,
    DEWERTOKIN_RF_GATEWAY_SERVICE_UUID,
    DEWERTOKIN_SERVICE_UUID,
    JENSEN_SERVICE_UUID,
    KAIDI_DISCOVERY_SERVICE_UUID,
    KAIDI_MESH_SERVICE_UUID,
    KEESON_BASE_SERVICE_UUID,
    KEESON_FALLBACK_GATT_PAIRS,
    KEESON_JSON_SERVICE_UUID,
    KEESON_VARIANT_ERGOMOTION,
    KEESON_VARIANT_OKIN,
    LEGGETT_GEN2_SERVICE_UUID,
    LIMOSS_SERVICE_UUID,
    LINAK_CONTROL_SERVICE_UUID,
    MALOUF_LEGACY_OKIN_WRITE_CHAR_UUID,
    MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID,
    MALOUF_NEW_OKIN_WRITE_CHAR_UUID,
    MANUFACTURER_ID_DEWERTOKIN,
    MANUFACTURER_ID_OKIN,
    MANUFACTURER_ID_VIBRADORM,
    NORDIC_DFU_SERVICE_UUID,
    NORDIC_UART_SERVICE_UUID,
    OCTO_STAR2_SERVICE_UUID,
    OKIMAT_SERVICE_UUID,
    OKIMAT_WRITE_CHAR_UUID,
    OKIN_ORE_SERVICE_UUID,
    OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
    OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
    REMACRO_SERVICE_UUID,
    REVERIE_NIGHTSTAND_SERVICE_UUID,
    REVERIE_PAIRLINK_SERVICE_UUID,
    REVERIE_SERVICE_UUID,
    RICHMAT_NORDIC_SERVICE_UUID,
    RICHMAT_WILINKE_SERVICE_UUIDS,
    RICHMAT_WILINKE_W4_SERVICE_UUID,
    RICHMAT_WILINKE_W5_SERVICE_UUID,
    SLEEP_NUMBER_MCR_SERVICE_UUID,
    SLEEP_NUMBER_SERVICE_UUID,
    SOLACE_SERVICE_UUID,
    SUTA_SERVICE_UUID,
    SVANE_HEAD_SERVICE_UUID,
    TIMOTION_AHF_SERVICE_UUID,
    VIBRADORM_SECONDARY_SERVICE_UUID,
    VIBRADORM_SERVICE_UUID,
)
from custom_components.adjustable_bed.detection import (
    BED_TYPE_DISPLAY_NAMES,
    detect_bed_type,
    detect_bed_type_detailed,
    detect_bed_type_from_gatt_services,
    detect_new_bed,
    detect_richmat_remote_from_name,
    refine_dewertokin_star_protocol_from_name,
    refine_malouf_protocol_from_gatt,
    refine_nordic_uart_protocol_from_device_info,
    refine_okin_shared_uuid_protocol_from_gatt,
    refine_qrrm_protocol_from_device_info,
)
from custom_components.adjustable_bed.profiles.langjue import SERVICE as LANGJUE_SERVICE


def _make_service_info(
    name: str = "Test Device",
    address: str = "AA:BB:CC:DD:EE:FF",
    service_uuids: list[str] | None = None,
    manufacturer_data: dict[int, bytes] | None = None,
) -> MagicMock:
    """Create a mock BluetoothServiceInfoBleak."""
    service_info = MagicMock()
    service_info.name = name
    service_info.device.name = name
    service_info.address = address
    service_info.service_uuids = service_uuids or []
    service_info.manufacturer_data = manufacturer_data or {}
    service_info.rssi = -60
    return service_info


@pytest.mark.parametrize(("name", "candidate"), [
    ("KSBT123456789", True),
    ("KSBT12345678", False),
    ("ksbt123456789", False),
    ("KSBT_DfuTarg", False),
])
def test_ergosportive_fresh_device_name(name, candidate):
    result = detect_bed_type_detailed(_make_service_info(name=name))
    assert ("name:ergosportive_app_candidate" in result.signals) is candidate
    if candidate:
        assert (
            result.bed_type == "ergosportive"
            or "ergosportive" in (result.ambiguous_types or [])
        )
    result = detect_bed_type_detailed(_make_service_info(
        name=name, service_uuids=[LINAK_CONTROL_SERVICE_UUID],
    ))
    assert result.bed_type == BED_TYPE_LINAK
    assert ("ergosportive" in (result.ambiguous_types or [])) is candidate


class TestDetectBedTypeByServiceUUID:
    """Test detection by unique service UUIDs."""

    def test_detect_linak_by_uuid(self):
        """Test Linak detection by control service UUID."""
        service_info = _make_service_info(
            name="Linak Bed",
            service_uuids=[LINAK_CONTROL_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_LINAK

    def test_detect_jensen_by_uuid(self):
        """Test Jensen detection by unique service UUID."""
        service_info = _make_service_info(
            name="JMC400",
            service_uuids=[JENSEN_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_JENSEN

    def test_detect_keeson_json_by_uuid(self):
        """Test Keeson JSON/A00A detection by unique service UUID."""
        service_info = _make_service_info(
            name="Juna Sleep Bed",
            service_uuids=[KEESON_JSON_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KEESON
        assert result.confidence == 1.0
        assert "uuid:keeson_json" in result.signals

    def test_detect_sleep_number_by_uuid(self):
        """Sleep Number should detect from its unique Fuzion service UUID."""
        service_info = _make_service_info(
            name="Smart bed 0074E7",
            service_uuids=[SLEEP_NUMBER_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SLEEP_NUMBER
        assert result.confidence == 1.0
        assert "uuid:sleep_number" in result.signals

    def test_sleep_number_has_human_display_name(self):
        """Sleep Number should appear with a readable label in selectors."""
        assert BED_TYPE_DISPLAY_NAMES[BED_TYPE_SLEEP_NUMBER] == (
            "Sleep Number Fuzion (Climate 360, FlexFit)"
        )

    def test_detect_sleep_number_mcr_by_uuid(self):
        """Older Sleep Number BAM/MCR beds should detect from their UART service UUID."""
        service_info = _make_service_info(
            name="64:DB:A0:07:DD:02",
            service_uuids=[SLEEP_NUMBER_MCR_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SLEEP_NUMBER_MCR
        assert result.confidence == 1.0
        assert "uuid:sleep_number_mcr" in result.signals

    def test_sleep_number_mcr_has_human_display_name(self):
        """Older Sleep Number BAM/MCR beds should appear with a readable label."""
        assert (
            BED_TYPE_DISPLAY_NAMES[BED_TYPE_SLEEP_NUMBER_MCR]
            == "Sleep Number older base (i8, 360 FlexFit 2)"
        )

    def test_kaidi_manufacturer_data_alone_is_not_sufficient(self):
        """A bare PairLink payload with no Kaidi name/UUID/OUI must not detect as Kaidi.

        The 0xFFFF/0xC0FF blob is the generic PairLink mesh SDK transport that
        non-bed products also emit (issue #417).
        """
        service_info = _make_service_info(
            name="Unknown",
            service_uuids=[],
            manufacturer_data={
                0xFFFF: bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type != BED_TYPE_KAIDI

    def test_kaidi_esphome_led_controller_is_not_a_bed(self):
        """Regression for #417: an ESPHome ESP32-C6 LED controller was misdetected.

        Its PairLink-format payload is structurally valid (even the OEM app's
        scan validation accepts it), so only corroborating Kaidi signals may
        promote it to a detection.
        """
        service_info = _make_service_info(
            name="EC:C5:7F:6A:67:11",
            address="EC:C5:7F:6A:67:11",
            service_uuids=[],
            manufacturer_data={0xFFFF: bytes.fromhex("c0ff011e27000082020211676a7fc5ec")},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None

    def test_detect_kaidi_by_manufacturer_data_with_mouselet_name(self):
        """A Mouselet-named device with a PairLink payload detects as Kaidi."""
        service_info = _make_service_info(
            name="Mouselet",
            service_uuids=[],
            manufacturer_data={
                0xFFFF: bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KAIDI
        assert result.confidence == 0.9
        assert "manufacturer_payload:kaidi_type_2" in result.signals
        assert "name:kaidi" in result.signals

    def test_detect_kaidi_by_manufacturer_data_with_kaidi_oui(self):
        """A device with a known Kaidi MAC OUI and a PairLink payload detects as Kaidi."""
        service_info = _make_service_info(
            name="Unknown",
            address="F0:AC:D7:12:34:56",
            service_uuids=[],
            manufacturer_data={
                0xFFFF: bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KAIDI
        assert result.confidence == 0.9
        assert "mac:kaidi_oui" in result.signals

    def test_detect_kaidi_with_ffc0_uuid(self):
        """Test Kaidi detection with FFC0 UUID gives higher confidence."""
        service_info = _make_service_info(
            name="Mouselet",
            service_uuids=[KAIDI_DISCOVERY_SERVICE_UUID],
            manufacturer_data={
                0xFFFF: bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KAIDI
        assert result.confidence == 0.95
        assert "uuid:kaidi" in result.signals
        assert "name:kaidi" in result.signals

    def test_detect_kaidi_with_mesh_uuid(self):
        """Test Kaidi detection with mesh service UUID gives higher confidence."""
        service_info = _make_service_info(
            name="Unknown",
            service_uuids=[KAIDI_MESH_SERVICE_UUID],
            manufacturer_data={
                0xFFFF: bytes.fromhex("c0ff0278563412ffeeddccbbaa0000810100a004030201")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KAIDI
        assert result.confidence == 0.95
        assert "uuid:kaidi" in result.signals

    def test_detect_kaidi_mouselet_not_excluded_by_generic_mouse_filter(self):
        """Valid Kaidi manufacturer data should bypass the generic mouse exclusion."""
        service_info = _make_service_info(
            name="Mouselet",
            service_uuids=[],
            manufacturer_data={
                0xFFFF: bytes.fromhex("c0ff025e270000e55d547fc5ec0200882004a101000000")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KAIDI
        assert not any(signal == "excluded:mouse" for signal in result.signals)

    def test_detect_vibradorm_by_uuid(self):
        """Test Vibradorm detection by unique service UUID."""
        service_info = _make_service_info(
            name="VMAT123",
            service_uuids=[VIBRADORM_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_VIBRADORM

    def test_detect_vibradorm_by_secondary_uuid(self):
        """Test Vibradorm detection by secondary VMAT service UUID."""
        service_info = _make_service_info(
            name="VMAT533",
            service_uuids=[VIBRADORM_SECONDARY_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_VIBRADORM

    def test_detect_svane_by_uuid(self):
        """Test Svane detection by head service UUID."""
        service_info = _make_service_info(
            name="Svane Bed",
            service_uuids=[SVANE_HEAD_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SVANE

    def test_detect_remacro_by_uuid(self):
        """Test Remacro detection by unique service UUID."""
        service_info = _make_service_info(
            name="CheersSleep",
            service_uuids=[REMACRO_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_REMACRO

    def test_detect_malouf_new_okin_by_uuid(self):
        """Test Malouf NEW_OKIN detection by advertised UUID."""
        service_info = _make_service_info(
            name="Malouf Bed",
            service_uuids=[MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_MALOUF_NEW_OKIN

    def test_detect_lucid_l600_btcb_as_malouf_legacy(self):
        """Lucid L600 OKIN-BLE/BTCB beacons use the FFE5 Malouf protocol."""
        service_info = _make_service_info(
            name="OKIN-BLE00017786",
            service_uuids=[MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID],
            manufacturer_data={3: b"BTCB.03"},
        )

        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_MALOUF_LEGACY_OKIN
        assert result.confidence == 0.9
        assert "name:okin_ble" in result.signals
        assert "manufacturer_payload:btcb" in result.signals
        assert result.ambiguous_types == [BED_TYPE_MALOUF_NEW_OKIN, "resident", "jobs", "rize_remedy_ii", "berun", "mline"]

    def test_lucid_l600_retail_model_does_not_collapse_protocols(self):
        """Two confirmed L600 signatures must continue to select different framing."""
        legacy = _make_service_info(
            name="OKIN-BLE00017786",
            service_uuids=[MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID],
            manufacturer_data={3: b"BTCB.03"},
        )
        cb24 = _make_service_info(
            name="Smartbed237004683",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
            manufacturer_data={MANUFACTURER_ID_OKIN: b"DOT\x00\x02"},
        )

        assert detect_bed_type(legacy) == BED_TYPE_MALOUF_LEGACY_OKIN
        # The SmartBed app's CB24 profile keeps this framing.
        assert detect_bed_type(cb24) == BED_TYPE_SMARTBED

    def test_detect_leggett_gen2_by_uuid(self):
        """Test Leggett Gen2 detection by unique service UUID."""
        service_info = _make_service_info(
            name="Leggett Bed",
            service_uuids=[LEGGETT_GEN2_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_LEGGETT_GEN2

    def test_detect_leggett_gen2_by_manufacturer_data(self):
        """LP Comfort Connect advertises no UUID, only mfr data (company 0x092D,
        'XP'/'CP' payload prefix) — detect it from that (issue #385)."""
        # Real-device payload from the support bundle: "XP" + 05 00 00 00.
        service_info = _make_service_info(
            name="Smart Bed 22D8",
            service_uuids=[],
            manufacturer_data={0x092D: bytes.fromhex("585005000000")},
        )
        assert detect_bed_type(service_info) == BED_TYPE_LEGGETT_GEN2

        # "CP" prefix is also accepted.
        cp = _make_service_info(name="Smart Bed", manufacturer_data={0x092D: b"CP\x00\x00"})
        assert detect_bed_type(cp) == BED_TYPE_LEGGETT_GEN2

        # The app selects the profile from the four final bytes of its first
        # manufacturer value, before considering the shared Okin service.
        first = _make_service_info(
            name="LP BED", service_uuids=["62741523-52f9-8864-b1ab-3b3a8d65950b"],
            manufacturer_data={0x04C: bytes.fromhex("5850aabb1a270000"), 0x092D: b"ZZ"},
        )
        assert detect_bed_type(first) == BED_TYPE_LEGGETT_GEN2

        chair = _make_service_info(name="Lift chair", manufacturer_data={0x092D: bytes.fromhex("43502e270000")})
        assert detect_bed_type(chair) != BED_TYPE_LEGGETT_GEN2

        # Same company id but an unrelated payload must NOT match.
        other = _make_service_info(name="Smart Bed", manufacturer_data={0x092D: b"ZZ\x00\x00"})
        assert detect_bed_type(other) != BED_TYPE_LEGGETT_GEN2

    def test_detect_reverie_nightstand_by_uuid(self):
        """Test Reverie Nightstand detection by unique service UUID."""
        service_info = _make_service_info(
            name="Reverie Nightstand",
            service_uuids=[REVERIE_NIGHTSTAND_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_REVERIE_NIGHTSTAND

    def test_detect_reverie_by_uuid(self):
        """Test Reverie detection by service UUID."""
        service_info = _make_service_info(
            name="Reverie Bed",
            service_uuids=[REVERIE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_REVERIE

    def test_detect_reverie_pairlink_by_uuid_and_display_name(self):
        """Pairlink app devices are findable by their dedicated service UUID."""
        service_info = _make_service_info(
            name="R510L",
            service_uuids=[REVERIE_PAIRLINK_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_REVERIE_PAIRLINK
        assert result.confidence == 1.0
        assert "uuid:reverie_pairlink" in result.signals
        assert (
            BED_TYPE_DISPLAY_NAMES[BED_TYPE_REVERIE_PAIRLINK]
            == "Reverie Pairlink (R510L / Harmoniq)"
        )

    @pytest.mark.parametrize("company_id", [0xFFFF, 0x05B9])
    @pytest.mark.parametrize(
        ("product", "bed_type"),
        [
            (144, BED_TYPE_REVERIE_PAIRLINK),
            (145, BED_TYPE_REVERIE_PAIRLINK),
            (143, BED_TYPE_KAIDI),
        ],
    )
    def test_shared_mesh_record_is_told_apart_by_its_product(self, product, bed_type, company_id):
        """Kaidi and Reverie share the service and record. Only Reverie's app admits 144 and 145."""
        service_info = _make_service_info(
            name="",
            service_uuids=[REVERIE_PAIRLINK_SERVICE_UUID],
            manufacturer_data={
                company_id: b"\xc0\xff\x01" + bytes(4) + bytes((product, 0, 0)) + bytes(6)
            },
        )
        assert detect_bed_type(service_info) == bed_type

    def test_detect_octo_star2_by_uuid(self):
        """Test Octo Star2 detection by unique service UUID."""
        service_info = _make_service_info(
            name="Star2 Bed",
            service_uuids=[OCTO_STAR2_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OCTO

    def test_detect_okin_cb35_by_star35_name_and_nordic_uart(self):
        """Star35/Nordic identifies a CB35 candidate alongside the explicit app."""
        service_info = _make_service_info(
            name="Star352201011800",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_CB35
        assert result.confidence == 0.65
        assert "uuid:nordic_uart" in result.signals
        assert "star_digits:35" in result.signals
        assert result.ambiguous_types == ["sealy_posturematic", BED_TYPE_STARCODE_ABM5_4]

    def test_detect_sleepys_box25_by_star25_name_and_nordic_uart(self):
        """Star25/Nordic identifies a BOX25 candidate alongside the explicit app."""
        service_info = _make_service_info(
            name="Star254202079996",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SLEEPYS_BOX25
        assert result.confidence == 0.65
        assert "uuid:nordic_uart" in result.signals
        assert "star_digits:25" in result.signals
        assert result.ambiguous_types == [BED_TYPE_SLEEP_SPA, "sealy_posturematic", BED_TYPE_STARCODE_ABM5_4]

    def test_detect_star_elevate_by_name_and_nordic_uart(self):
        """ELEVATE is one route for both apps, including AdjustableM5X5 lifts."""
        service_info = _make_service_info(
            name="ELEVATE-01",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_STAR_ELEVATE
        assert result.confidence == 0.95
        assert not result.ambiguous_types
        assert result.signals == ["name:star_elevate", "uuid:nordic_uart"]

    @pytest.mark.parametrize("service_uuids", [[], [NORDIC_UART_SERVICE_UUID]])
    @pytest.mark.parametrize(
        ("name", "legacy_type", "other_app"),
        [
            ("STAR252201123456", BED_TYPE_SLEEPYS_BOX25, BED_TYPE_STARCODE_ABM5_4),
            ("STAR254205123456", BED_TYPE_SLEEPYS_BOX25, BED_TYPE_STARCODE_ABM5_4),
            ("STAR255402123456", BED_TYPE_SLEEPYS_BOX25, BED_TYPE_STARCODE_ABM5_4),
        ],
    )
    def test_starcode_exact_names_require_app_choice(
        self, name, legacy_type, other_app, service_uuids
    ):
        """Name or shared UART transport does not identify the owning app."""
        result = detect_bed_type_detailed(
            _make_service_info(name=name, service_uuids=service_uuids)
        )
        assert result.bed_type == legacy_type
        assert result.confidence == 0.65
        assert result.ambiguous_types == [
            BED_TYPE_STARCODE_M5X5,
            BED_TYPE_STARCODE_M1X12,
            BED_TYPE_SLEEP_SPA,
            "sealy_posturematic",
        ] + ([other_app] if other_app else [])
        assert result.signals == [
            "name:starcode_bedding_app_choices",
            "name:sealy_posturematic_app_candidate",
        ] + (["name:starcode_abm5_4_app_candidate"] if other_app else [])

    @pytest.mark.parametrize("name", ["FLX_AUDIO", "FLX_RUSH"])
    def test_flexsteel_names_select_flexsteel_on_shared_nordic_uart(self, name: str):
        """Use the Flexsteel name before generic Nordic UART choices."""
        service_info = _make_service_info(
            name=name,
            service_uuids=[NORDIC_UART_SERVICE_UUID],
        )
        service_info.advertisement.local_name = name
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == "flexsteel_pulse"

    def test_detect_sleepstar_as_distinct_sleep_monitor_protocol(self):
        """SLEEPSTAR must not be conflated with either direct StarCode family."""
        service_info = _make_service_info(
            name="SLEEPSTAR",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
            manufacturer_data={0xB2: b"\x00\x00\x00\x00\x00\x00\x88"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SLEEPSTAR
        assert result.confidence == 0.98
        assert result.signals == [
            "name:sleepstar",
            "sleepstar_subtype:single",
            "uuid:nordic_uart",
            "manufacturer_id:178",
            "name:mline_app_candidate",
        ]

    def test_sleepbt_remains_rejected(self):
        """SleepSpa ships SLEEPBT library classes but the app rejects them."""
        service_info = _make_service_info(
            name="SLEEPBT",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
            manufacturer_data={0xB2: b"\x00\x00\x00\x00\x00\x00\x88"},
        )
        assert detect_bed_type(service_info) is None

    def test_runtime_refinement_keeps_star25_on_box25(self):
        """A Star25 name remains BOX25 even though Device Info may say STAR (#413)."""
        assert (
            refine_dewertokin_star_protocol_from_name(
                BED_TYPE_SLEEPYS_BOX25,
                "Star252201053516",
            )
            == BED_TYPE_SLEEPYS_BOX25
        )

    def test_runtime_refinement_repairs_stale_star25_cb35_entry(self):
        """A config entry poisoned by the former 2A29 override recovers to BOX25."""
        assert (
            refine_dewertokin_star_protocol_from_name(
                BED_TYPE_OKIN_CB35,
                "Star252201154718",
            )
            == BED_TYPE_SLEEPYS_BOX25
        )

    def test_runtime_refinement_repairs_star35_box25_entry(self):
        """The name-based correction works in both directions."""
        assert (
            refine_dewertokin_star_protocol_from_name(
                BED_TYPE_SLEEPYS_BOX25,
                "Star352201011800",
            )
            == BED_TYPE_OKIN_CB35
        )

    def test_runtime_refinement_does_not_guess_from_ambiguous_star_name(self):
        """Unknown Star digits preserve the user's selected protocol."""
        assert (
            refine_dewertokin_star_protocol_from_name(
                BED_TYPE_SLEEPYS_BOX25,
                "Star991234567890",
            )
            == BED_TYPE_SLEEPYS_BOX25
        )

    def test_detect_star_unknown_digits_is_ambiguous(self):
        """Star with unknown digits plus Nordic UART should be ambiguous."""
        service_info = _make_service_info(
            name="Star991234567890",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_CB35
        assert result.confidence == 0.65
        assert result.ambiguous_types == [
            BED_TYPE_SLEEPYS_BOX25,
            "sealy_posturematic",
            BED_TYPE_STARCODE_ABM5_4,
        ]

    def test_detect_suta_by_fff0_uuid_and_name(self):
        """Test SUTA detection by FFF0 UUID + SUTA name pattern."""
        service_info = _make_service_info(
            name="SUTA-B803",
            service_uuids=[SUTA_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SUTA
        assert result.confidence == 0.9
        assert "uuid:suta_fff0" in result.signals

    def test_detect_jiecang_by_lierda3_uuid(self):
        """The Lierda3 FE60 service picks the legacy Jiecang route."""
        service_info = _make_service_info(
            name="DreaMOTION",
            service_uuids=[COMFORT_MOTION_LIERDA3_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_JIECANG

    def test_detect_limoss_by_ffe0_uuid_and_name(self):
        """Test Limoss detection by FFE0 UUID + Limoss name pattern."""
        service_info = _make_service_info(
            name="LIMOSS Remote",
            service_uuids=[LIMOSS_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_LIMOSS
        assert result.confidence == 0.9


class TestDetectBedTypeByNamePattern:
    """Test detection by device name patterns."""

    def test_detect_jensen_by_name_jmc(self):
        """Test Jensen detection by JMC prefix."""
        service_info = _make_service_info(name="jmc400")
        assert detect_bed_type(service_info) == BED_TYPE_JENSEN

    def test_detect_jensen_by_app_name_fragment(self):
        """The app accepts JMC400 anywhere in the name."""
        service_info = _make_service_info(name="Bedroom JMC400")
        assert detect_bed_type(service_info) == BED_TYPE_JENSEN

    def test_detect_jensen_by_name_jmc_uppercase(self):
        """Test Jensen detection by JMC prefix (uppercase)."""
        service_info = _make_service_info(name="JMC300")
        assert detect_bed_type(service_info) == BED_TYPE_JENSEN

    def test_detect_vibradorm_by_name_vmat(self):
        """Test Vibradorm detection by VMAT prefix."""
        service_info = _make_service_info(name="VMAT1234")
        assert detect_bed_type(service_info) == BED_TYPE_VIBRADORM

    def test_detect_vibradorm_by_name_vmat_lowercase(self):
        """Test Vibradorm detection by vmat prefix (lowercase)."""
        service_info = _make_service_info(name="vmat5678")
        assert detect_bed_type(service_info) == BED_TYPE_VIBRADORM

    def test_detect_svane_by_name(self):
        """Test Svane detection by 'Svane Bed' name pattern."""
        service_info = _make_service_info(name="Svane Bed Living Room")
        assert detect_bed_type(service_info) == BED_TYPE_SVANE

    def test_detect_jensen_linon_by_name(self):
        """Jensen Adjustable Sleep's LinOn beds use the LinonPI bed type."""
        service_info = _make_service_info(name="Jensen Bed")
        assert detect_bed_type(service_info) == BED_TYPE_SVANE

    def test_detect_motosleep_by_name_hhc(self):
        """Test MotoSleep detection by HHC prefix."""
        service_info = _make_service_info(name="hhc1234")
        assert detect_bed_type(service_info) == BED_TYPE_MOTOSLEEP

    def test_detect_motosleep_by_name_hhc_uppercase(self):
        """Test MotoSleep detection by HHC prefix (uppercase)."""
        service_info = _make_service_info(name="HHC5678ABCD")
        assert detect_bed_type(service_info) == BED_TYPE_MOTOSLEEP

    def test_detect_motosleep_by_contained_hhc(self):
        """Both OEM apps retain sufficiently long names containing HHC."""
        service_info = _make_service_info(name="XXHHC000150000")
        assert detect_bed_type(service_info) == BED_TYPE_MOTOSLEEP

    @pytest.mark.parametrize("prefix", ["MOTOB", "MOTOS"])
    def test_detect_binary_motosleep_by_exact_model_name(self, prefix: str):
        """Exact 14-character MOTO bed names select the bed integration."""
        service_info = _make_service_info(name=prefix + "0044DQNX0")
        assert len(service_info.name) == 14
        assert detect_bed_type(service_info) == BED_TYPE_MOTOSLEEP

    @pytest.mark.parametrize("name", [
        "MOTOB00A4DQNX0",
        "MOTOB00B4DQNX0",
        "MOTOB00T4DQNX0",
        "MOTOB0044DQNX01234",
    ])
    def test_motosleep_discovers_mapped_pages_and_names_with_suffix(self, name: str) -> None:
        assert detect_bed_type(_make_service_info(name=name)) == BED_TYPE_MOTOSLEEP

    @pytest.mark.parametrize(
        "name",
        [
            "MOTOAMP",
            "AUDIO",
            "MOTOB004DQNX",
        ],
    )
    def test_motosleep_discovery_rejects_audio_and_incomplete_names(self, name: str):
        """Amplifier/audio and malformed MOTO names are not bed controllers."""
        service_info = _make_service_info(name=name)
        assert detect_bed_type(service_info) is None

    @pytest.mark.parametrize(
        ("name", "service_uuids"),
        [
            ("OKIN-Receiver", []),
            ("OKIN - Receiver", []),
            ("OKIN - Receiver", [DEVICE_INFO_SERVICE_UUID]),
        ],
    )
    def test_detect_okin_receiver_before_pairing(self, name: str, service_uuids: list[str]):
        """OKIN receiver modules can require pairing before bed service UUIDs are visible."""
        service_info = _make_service_info(name=name, service_uuids=service_uuids)
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_OKIN_UUID
        assert result.confidence == 0.6
        assert "name:okin_receiver" in result.signals
        assert result.requires_characteristic_check is True

    def test_okin_receiver_with_okin_manufacturer_data_uses_cb24_fallback(self):
        """OKIN manufacturer ID should win over the receiver-name shortcut."""
        service_info = _make_service_info(
            name="OKIN - Receiver",
            service_uuids=[],
            manufacturer_data={MANUFACTURER_ID_OKIN: b"\x01\x02\x03"},
        )
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_SMARTBED
        assert result.confidence == 0.7
        assert result.manufacturer_id == MANUFACTURER_ID_OKIN
        assert f"manufacturer_id:{MANUFACTURER_ID_OKIN}" in result.signals

    def test_detect_star_name_only_is_ambiguous(self):
        """Star* without Nordic UART should remain a low-confidence ambiguous match."""
        service_info = _make_service_info(name="Star352201011800")
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_CB35
        assert result.confidence == 0.3
        assert result.ambiguous_types == [
            BED_TYPE_SLEEPYS_BOX25,
            BED_TYPE_OCTO,
            "sealy_posturematic",
            BED_TYPE_STARCODE_ABM5_4,
        ]

    def test_detect_star_short_name_is_ambiguous(self):
        """Short Star name (no digits to parse) should be ambiguous."""
        service_info = _make_service_info(
            name="Star",
            service_uuids=[NORDIC_UART_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_CB35
        assert result.confidence == 0.65
        assert result.ambiguous_types == [
            BED_TYPE_SLEEPYS_BOX25,
            "sealy_posturematic",
            BED_TYPE_STARCODE_ABM5_4,
        ]

    def test_detect_timotion_ahf_by_name(self):
        """Test TiMOTION AHF detection by AHF prefix."""
        service_info = _make_service_info(
            name="AHF-1234",
            service_uuids=[TIMOTION_AHF_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_TIMOTION_AHF
        assert result.confidence == 0.9

    def test_detect_suta_by_name_without_uuid(self):
        """Test SUTA fallback detection by name when UUID is missing."""
        service_info = _make_service_info(name="SUTA-B207", service_uuids=[])
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SUTA
        assert result.confidence == 0.9

    def test_skip_suta_accessory_subtypes(self):
        """Drawer-only routes remain outside direct BED detection."""
        service_info = _make_service_info(
            name="SUTA-DRAWER",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None
        assert "name:suta_accessory" in result.signals

    @pytest.mark.parametrize("name", ["Ergomotion Bed", "Ergo Smart Base", "Serta-i490350"])
    def test_detect_ergomotion_by_name(self, name):
        """An Ergomotion name, or a Serta-branded Serta-i one, picks Keeson's Ergomotion route."""
        result = detect_bed_type_detailed(_make_service_info(name=name))
        assert (result.bed_type, result.variant) == (BED_TYPE_KEESON, KEESON_VARIANT_ERGOMOTION)

    def test_detect_keeson_by_name_base_i4(self):
        """Test Keeson detection by base-i4 prefix."""
        service_info = _make_service_info(name="base-i4.00002574")
        assert detect_bed_type(service_info) == BED_TYPE_KEESON

    def test_timotion_smart_move_desk_is_not_a_bed(self):
        """Smart Move+ desks advertise Nordic UART; the shared UUID must not make them Richmat."""
        service_info = _make_service_info(
            name="stand UP-1234",
            service_uuids=["6e400001-b5a3-f393-e0a9-e50e24dcca9e"],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None
        assert result.signals == ["excluded:stand up-"]

    def test_detect_coolbase_by_name_base_i5(self):
        """Test Cool Base detection by base-i5 prefix.

        Cool Base is a Keeson BaseI5 variant with additional fan control.
        """
        service_info = _make_service_info(name="base-i5.00000682")
        assert detect_bed_type(service_info) == BED_TYPE_COOLBASE

    def test_detect_coolbase_by_base_i5_substring(self):
        """The Cool Base app's scan filter is a substring test, not a prefix."""
        service_info = _make_service_info(name="CB base-i5.00000682")
        assert detect_bed_type(service_info) == BED_TYPE_COOLBASE

    def test_detect_keeson_by_name_ksbt(self):
        """Test Keeson detection by KSBT prefix."""
        service_info = _make_service_info(name="KSBT03C000015046")
        assert detect_bed_type(service_info) == BED_TYPE_KEESON

    def test_detect_adjustable_lite_ksbt01c_name_with_nordic_uart(self):
        """Adjustable Lite's KSBT01C remote is Keeson, not a probable Richmat."""
        service_info = _make_service_info(
            name="KSBT01C000015046",
            service_uuids=["6e400001-b5a3-f393-e0a9-e50e24dcca9e"],
        )
        assert detect_bed_type(service_info) == BED_TYPE_KEESON

    def test_mid_name_ksbt_identity_keeps_legacy_detection(self):
        """Upgrade safety: only KSBT-prefixed names are detected as Keeson by name."""
        service_info = _make_service_info(name="Bed KSBT03C000015046")
        assert detect_bed_type(service_info) != BED_TYPE_KEESON

    def test_detect_keeson_by_name_ore(self):
        """Test Keeson detection by ORE- prefix (ORE-named beds; Auto uses the Base profile)."""
        service_info = _make_service_info(name="ORE-ac2170000d")
        assert detect_bed_type(service_info) == BED_TYPE_KEESON

    def test_detect_keeson_sino_by_okin_ble_name_and_fallback_uuid(self):
        """Test BetterLiving-style OKIN-BLE names resolve to Keeson (Sino path)."""
        fallback_service_uuid = KEESON_FALLBACK_GATT_PAIRS[0][0]
        service_info = _make_service_info(
            name="OKIN-BLE00000",
            service_uuids=[fallback_service_uuid],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KEESON
        assert result.confidence == 0.9

    def test_detect_serta_by_name(self):
        """Test Serta detection by name pattern."""
        service_info = _make_service_info(name="Serta Motion Perfect")
        assert detect_bed_type(service_info) == BED_TYPE_SERTA_MP_REMOTE

    def test_detect_serta_by_motion_perfect(self):
        """Test Serta detection by 'motion perfect' in name."""
        service_info = _make_service_info(name="Motion Perfect III")
        assert detect_bed_type(service_info) == BED_TYPE_SERTA_MP_REMOTE

    def test_detect_linak_by_name_pattern(self):
        """Test Linak detection by 'Bed XXXX' name pattern."""
        service_info = _make_service_info(name="Bed 1696")
        assert detect_bed_type(service_info) == BED_TYPE_LINAK

    def test_detect_mattressfirm_by_iflex_name(self):
        """Test Mattress Firm detection by iFlex name."""
        service_info = _make_service_info(name="iFlex Base")
        assert detect_bed_type(service_info) == BED_TYPE_OKIN_NORDIC

    def test_detect_richmat_by_name_qrrm(self):
        """Test Richmat detection by QRRM name pattern."""
        service_info = _make_service_info(name="QRRM157052")
        assert detect_bed_type(service_info) == BED_TYPE_RICHMAT

    def test_detect_richmat_by_name_sleep_function(self):
        """Test Richmat detection by Sleep Function 2.0 name."""
        service_info = _make_service_info(name="Sleep Function 2.0")
        assert detect_bed_type(service_info) == BED_TYPE_RICHMAT

    @pytest.mark.parametrize(
        "name",
        ["Firmware Update", "WarmTouch 12", "Wormhole", "Warmup4ie", "Terminal", "Norman's iPhone"],
    )
    @pytest.mark.parametrize("manufacturer_data", [{}, {89: b"\x00"}], ids=["alone", "nordic"])
    def test_words_shaped_like_richmat_codes_are_not_beds(self, name, manufacturer_data):
        """Richmat codes are read as beds advertise them, in upper case."""
        info = _make_service_info(name=name, manufacturer_data=manufacturer_data)
        assert detect_bed_type_detailed(info).bed_type is None

    def test_detect_limoss_by_name_pattern(self):
        """Test Limoss detection by name pattern without UUID."""
        service_info = _make_service_info(name="Stawett Remote")
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_LIMOSS
        assert result.confidence == 0.3


class TestDetectBedTypeByManufacturerData:
    """Test detection by manufacturer data."""

    def test_detect_dewertokin_by_manufacturer_id(self):
        """Test DewertOkin detection by Company ID 1643."""
        service_info = _make_service_info(
            name="Unknown Device",
            manufacturer_data={MANUFACTURER_ID_DEWERTOKIN: b"\x01\x02\x03"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_HANDLE
        assert result.confidence == 0.95
        assert BED_TYPE_FURNIMOVE in result.ambiguous_types
        assert result.manufacturer_id == MANUFACTURER_ID_DEWERTOKIN

    def test_detect_vibradorm_by_manufacturer_id(self):
        """Test Vibradorm detection by Company ID 944."""
        service_info = _make_service_info(
            name="Unknown Device",
            manufacturer_data={MANUFACTURER_ID_VIBRADORM: b"\x04\x05\x06"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_VIBRADORM
        assert result.confidence == 0.95
        assert result.manufacturer_id == MANUFACTURER_ID_VIBRADORM

    def test_detect_smartbed_by_manufacturer_id(self):
        """Test OKIN CB24 detection by Company ID 89 (SmartBed by Okin).

        GitHub issue #185: Amada bed with SmartBed by Okin app advertises
        manufacturer ID 89 but no service UUIDs, so detection must use
        manufacturer data instead. Uses CB24 protocol over Nordic UART.

        Note: Manufacturer ID 89 detection is a FALLBACK (checked last) to
        allow UUID-based detection to take priority for other OKIN devices.
        """
        service_info = _make_service_info(
            name="Smartbed209008942",
            manufacturer_data={MANUFACTURER_ID_OKIN: b"\x01\x02\x03"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SMARTBED
        assert result.confidence == 0.7  # Lower confidence as fallback
        assert result.manufacturer_id == MANUFACTURER_ID_OKIN
        assert detect_new_bed(service_info).bed_type == BED_TYPE_SMARTBED

    def test_catalogued_langjue_leads_new_setup_without_claiming_the_receiver(self):
        service_info = _make_service_info(
            name="Smartbed5515000031", manufacturer_data={MANUFACTURER_ID_OKIN: b"\x00"},
        )
        result = detect_new_bed(service_info)
        assert result.bed_type == BED_TYPE_LANGJUE
        assert result.confidence < 0.7
        assert BED_TYPE_SMARTBED in (result.ambiguous_types or ())
        assert detect_bed_type_detailed(service_info).bed_type == BED_TYPE_SMARTBED

    def test_bare_manufacturer_id_89_without_okin_name_is_not_a_bed(self):
        """Manufacturer ID 89 alone (no OKIN/SmartBed name) must not match CB24.

        Regression test for #366: the "ABXM2" device advertises only manufacturer
        ID 89 (Nordic Semiconductor's generic company ID 0x0059) with no service
        UUIDs and a non-OKIN name, and was wrongly auto-detected as a SmartBed bed.
        """
        service_info = _make_service_info(
            name="ABXM2",
            manufacturer_data={MANUFACTURER_ID_OKIN: bytes.fromhex("0800864100650400000270f90300")},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None

    def test_detect_smartbed_nordic_uart_plus_manufacturer_id(self):
        """Test CB24 detection when device has both Nordic UART UUID and OKIN mfr ID.

        GitHub issue #309: Lucid L600 ("Smartbed237004683") advertises Nordic
        UART service UUID AND OKIN manufacturer ID 89. Without this fix, the
        Nordic UART check returns Richmat before the CB24 fallback is reached.
        """
        service_info = _make_service_info(
            name="Smartbed237004683",
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],
            manufacturer_data={MANUFACTURER_ID_OKIN: b"DOT\x00\x02"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SMARTBED
        assert result.confidence == 0.7
        assert result.manufacturer_id == MANUFACTURER_ID_OKIN
        assert BED_TYPE_RICHMAT in result.ambiguous_types

    def test_detect_smartbed428_ab010204_as_malouf_new_okin(self):
        """Smartbed428 Malouf S755 / CB.24.42.28 uses Malouf New Okin packets.

        GitHub issue #393: this device advertises only Nordic UART plus OKIN
        manufacturer data, so the generic CB24 fallback must not claim it.
        """
        service_info = _make_service_info(
            name="Smartbed428000193",
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],
            manufacturer_data={MANUFACTURER_ID_OKIN: bytes.fromhex("4142010204")},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_MALOUF_NEW_OKIN
        assert result.confidence == 0.85
        assert result.manufacturer_id == MANUFACTURER_ID_OKIN
        assert "name:smartbed428" in result.signals
        assert "manufacturer_payload:ab0102" in result.signals
        # Explicit app hints leave the proven Malouf route and confidence intact.
        assert result.ambiguous_types == ["eshine_okin", "resident", "simmons_blue", "amada", "berun", "mline"]

    def test_cb24_ab_payload_still_detects_cb24(self):
        """Known CB24AB advertisements must keep the CB24 detection path."""
        service_info = _make_service_info(
            name="Smartbed209008942",
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],
            manufacturer_data={MANUFACTURER_ID_OKIN: b"AB\x08\x01\x02"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_SMARTBED
        assert result.confidence == 0.7
        assert result.manufacturer_id == MANUFACTURER_ID_OKIN
        assert BED_TYPE_RICHMAT in result.ambiguous_types

    def test_nordic_uart_without_okin_mfr_still_detects_richmat(self):
        """Ensure Nordic UART without OKIN manufacturer ID still returns Richmat."""
        service_info = _make_service_info(
            name="SomeDevice",
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert result.confidence == 0.5

    def test_nora_con_nordic_uart_detects_okin_64bit(self):
        """NORA_CON Mattress Firm controllers should not default to Richmat Nordic."""
        service_info = _make_service_info(
            name="NORA_CON",
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_OKIN_64BIT
        assert result.confidence == 0.85
        assert "name:nora_con" in result.signals
        assert "uuid:nordic_uart" in result.signals


# Connected GATT from the issue #555 support bundle: two OKIMAT 4 IPS drives
# (Device Information model "OKIMAT 4 IPS") paired with FurniMove.
ISSUE_555_OKIMAT_GATT = [
    SimpleNamespace(uuid=uuid, characteristics=[SimpleNamespace(uuid=char) for char in chars])
    for uuid, chars in (
        ("00001800-0000-1000-8000-00805f9b34fb", ("00002a00-0000-1000-8000-00805f9b34fb",)),
        (
            "62741523-52f9-8864-b1ab-3b3a8d65950b",
            (
                "00001720-0000-1000-8000-00805f9b34fb",
                "62741625-52f9-8864-b1ab-3b3a8d65950b",
                "62741525-52f9-8864-b1ab-3b3a8d65950b",
                "00001721-0000-1000-8000-00805f9b34fb",
            ),
        ),
        ("0000180a-0000-1000-8000-00805f9b34fb", ("00002a24-0000-1000-8000-00805f9b34fb",)),
        (
            "90311623-25fa-3346-12ef-3cfb7a2556ac",
            (
                "00001820-0000-1000-8000-00805f9b34fb",
                "00001821-0000-1000-8000-00805f9b34fb",
                "90311725-25fa-3346-12ef-3cfb7a2556ac",
                "90311625-25fa-3346-12ef-3cfb7a2556ac",
            ),
        ),
        (
            "00001530-1212-efde-1523-785feabcd123",
            (
                "00001532-1212-efde-1523-785feabcd123",
                "00001531-1212-efde-1523-785feabcd123",
                "00001534-1212-efde-1523-785feabcd123",
            ),
        ),
    )
]


class TestOkinUUIDDisambiguation:
    """Test disambiguation of beds sharing OKIN service UUID (62741523)."""

    def test_okin_uuid_with_nectar_name(self):
        """Test Nectar detection with OKIN UUID + 'nectar' in name."""
        service_info = _make_service_info(
            name="Nectar Bed",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OKIN_7BYTE

    def test_okin_uuid_with_sleepys_name(self):
        """Test Sleepy's BOX24 detection with OKIN UUID + sleepy in name."""
        service_info = _make_service_info(
            name="Sleepy's Elite",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SLEEPYS_BOX24

    def test_okin_uuid_with_mfrm_name(self):
        """Test Sleepy's BOX24 detection with OKIN UUID + MFRM in name."""
        service_info = _make_service_info(
            name="MFRM Base",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SLEEPYS_BOX24

    def test_okin_uuid_with_leggett_name(self):
        """Test Leggett Okin detection with OKIN UUID + 'leggett' in name."""
        service_info = _make_service_info(
            name="Leggett & Platt",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_LEGGETT_OKIN

    def test_okin_uuid_with_lp_control_name(self):
        """LP Control receivers use the Leggett 6-byte Okin protocol."""
        service_info = _make_service_info(
            name="LP BED CONTROL",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_LEGGETT_OKIN
        assert result.confidence == 0.9
        assert "name:leggett" in result.signals

    def test_okin_uuid_with_okimat_name(self):
        """Test Okimat detection with OKIN UUID + 'okimat' in name."""
        service_info = _make_service_info(
            name="Okimat Bed",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OKIN_UUID

    def test_okin_uuid_with_okin_rf_name(self):
        """Test Okimat detection with OKIN UUID + 'OKIN RF' in name."""
        service_info = _make_service_info(
            name="OKIN RF TOPLINE",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OKIN_UUID

    def test_okin_uuid_with_smartbed_name(self):
        """Test Okimat detection with OKIN UUID + 'Smartbed' in name."""
        service_info = _make_service_info(
            name="Smartbed 2.0",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OKIN_UUID

    @pytest.mark.parametrize("name", ["OKIN-Receiver", "OKIN - Receiver"])
    def test_okin_uuid_with_receiver_name_is_ambiguous(self, name: str):
        """Receiver names should not become high-confidence Okimat after pairing."""
        service_info = _make_service_info(
            name=name,
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_OKIN_UUID
        assert result.confidence == 0.6
        assert result.requires_characteristic_check is True
        assert "uuid:okin" in result.signals
        assert "name:okin_receiver" in result.signals
        assert BED_TYPE_OKIN_CST in result.ambiguous_types

    def test_okin_uuid_with_generic_okin_prefix_is_ambiguous(self):
        """Generic OKIN-* names should not be hard-forced to Okimat."""
        service_info = _make_service_info(
            name="OKIN-441954",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_UUID
        assert result.confidence == 0.6
        assert result.requires_characteristic_check is True
        assert "name:okin_generic" in result.signals
        assert BED_TYPE_OKIN_7BYTE in result.ambiguous_types
        assert BED_TYPE_OKIN_RF_ECO_BT in result.ambiguous_types

    def test_okin_generic_name_without_advertised_uuid_offers_resident(self):
        """Resident admits an OKIN platform name without an advertised UUID."""
        service_info = _make_service_info(
            name="OKIN-050226",
            service_uuids=[],
        )
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == "resident"
        assert result.confidence == 0.3

    def test_dewertokin_rf_gateway_advertised_uuid_is_detected(self):
        """RF-Gateway advertisements should create DewertOkin discovery flows."""
        service_info = _make_service_info(
            name="Schrank",
            service_uuids=[DEWERTOKIN_RF_GATEWAY_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)

        assert result.bed_type == BED_TYPE_OKIN_HANDLE
        assert result.confidence == 0.9
        assert BED_TYPE_FURNIMOVE in result.ambiguous_types
        assert "uuid:dewertokin_rf_gateway" in result.signals

    def test_langjue_service_settles_a_catalogued_smartbed_name(self):
        """A connected #1504 receiver is no longer reported as SmartBed."""
        gatt_services = [SimpleNamespace(uuid=LANGJUE_SERVICE.upper(), characteristics=[])]

        result = detect_bed_type_from_gatt_services(gatt_services, "Smartbed5515000031")
        assert result.bed_type == BED_TYPE_LANGJUE
        assert result.ambiguous_types == [BED_TYPE_LUNA]
        # Neither signal is enough alone: Luna shares the service, SmartBed the name.
        assert detect_bed_type_from_gatt_services(gatt_services, "Smartbed").bed_type is None
        assert detect_bed_type_from_gatt_services([], "Smartbed5515000031").bed_type is None

    def test_dewertokin_rf_gateway_gatt_signature_is_detected(self):
        """Connected RF-Gateway services should identify DewertOkin."""
        gatt_services = [
            SimpleNamespace(
                uuid=DEWERTOKIN_RF_GATEWAY_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=DEWERTOKIN_RF_GATEWAY_DEVICE_NAME_CHAR_UUID),
                ],
            ),
        ]

        result = detect_bed_type_from_gatt_services(gatt_services)

        assert result.bed_type == BED_TYPE_OKIN_HANDLE
        assert result.confidence == 0.9
        assert "gatt_char:dewertokin_rf_gateway_name" in result.signals

    def test_okin_rf_eco_bt_gatt_signature_is_detected(self):
        """Connected GATT services should identify the OKIN RF ECO BT profile."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        result = detect_bed_type_from_gatt_services(gatt_services)

        assert result.bed_type == BED_TYPE_OKIN_RF_ECO_BT
        assert result.confidence == 0.6
        assert "furnimove" in result.ambiguous_types
        assert "gatt_char:okin_smart_remote_css_write" in result.signals

    def test_okin_cst_dual_stack_gatt_signature_wins_over_rf_eco_bt(self):
        """Newer OKIN full-bed controllers can expose CSS plus Nordic DFU."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        result = detect_bed_type_from_gatt_services(gatt_services)

        assert result.bed_type == BED_TYPE_OKIN_CST
        assert result.confidence == 0.8
        assert "gatt_service:nordic_dfu" in result.signals
        assert BED_TYPE_OKIN_RF_ECO_BT in result.ambiguous_types

    def test_shared_okin_gatt_refinement_keeps_leggett_okin_despite_cst_hint(self):
        """CSS plus DFU is not CST proof, so a saved Leggett Okin entry is kept."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_LEGGETT_OKIN, gatt_services)
            == BED_TYPE_LEGGETT_OKIN
        )

    def test_lp_control_identity_overrides_dual_stack_cst_guess(self):
        """LP BED receivers use 6-byte commands despite exposing CSS and DFU."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        detection = detect_bed_type_from_gatt_services(
            gatt_services,
            device_name="LP BED CONTROL",
        )
        assert detection.bed_type == BED_TYPE_LEGGETT_OKIN
        assert detection.confidence == 0.95
        assert "name:leggett_okin" in detection.signals

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_CST,
                gatt_services,
                device_name="LP BED CONTROL",
            )
            == BED_TYPE_LEGGETT_OKIN
        )

    @pytest.mark.parametrize("device_name", ["Leggett Bed", "L&P Bed"])
    def test_legacy_leggett_name_does_not_override_cst_gatt(
        self,
        device_name: str,
    ):
        """Only LP Control's proven LP BED prefix can override CST GATT."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            detect_bed_type_from_gatt_services(
                gatt_services,
                device_name=device_name,
            ).bed_type
            == BED_TYPE_OKIN_CST
        )

    def test_shared_okin_gatt_refinement_keeps_leggett_okin(self):
        """A Leggett OKIN entry is not moved to CST by CSS plus DFU."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_LEGGETT_OKIN, gatt_services)
            == BED_TYPE_LEGGETT_OKIN
        )

    def test_shared_okin_gatt_refinement_ignores_the_automatic_leggett_setup(self):
        """The automatic Leggett & Platt setup finds Gen2 or MlRM, never an OKIN profile."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_LEGGETT_PLATT, gatt_services)
            == BED_TYPE_LEGGETT_PLATT
        )

    @pytest.mark.parametrize("ble_model", ["OKIMAT 4 IPS", None])
    @pytest.mark.parametrize("bed_type", [BED_TYPE_OKIN_UUID])
    def test_issue_555_okimat_gatt_never_selects_cst(self, bed_type: str, ble_model: str | None):
        """CSS plus DFU kept moving a FurniMove OKIMAT bed to CST, even unread (#555)."""
        assert detect_bed_type_from_gatt_services(ISSUE_555_OKIMAT_GATT, "Milou").bed_type == (
            BED_TYPE_OKIN_CST
        )
        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                bed_type, ISSUE_555_OKIMAT_GATT, "auto", ble_model, "Milou"
            )
            == bed_type
        )

    def test_issue_555_persisted_cst_waits_for_the_repair(self):
        """An entry already saved as CST changes only through the user's repair choice."""
        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_CST, ISSUE_555_OKIMAT_GATT, "auto", "OKIMAT 4 IPS", "Milou"
            )
            == BED_TYPE_OKIN_CST
        )

    def test_shared_okin_gatt_refinement_keeps_canonical_7byte(self):
        """A saved OKIN 7-byte entry is not moved to CST by CSS plus DFU."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_OKIN_7BYTE, gatt_services)
            == BED_TYPE_OKIN_7BYTE
        )

    def test_shared_okin_gatt_refinement_corrects_okimat_to_rf_eco_bt(self):
        """Connected CSS without DFU identifies the RF ECO BT profile."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_OKIN_UUID, gatt_services)
            == BED_TYPE_OKIN_RF_ECO_BT
        )

    def test_shared_okin_gatt_refinement_keeps_okimat_bed_with_okimat_model(self):
        """A full OKIMAT bed (#406) shares the RF ECO BT CSS signature.

        The Device Info model ``OKIMAT 4 IPS/M`` proves it is a multi-motor bed,
        so it must keep its profile instead of being downgraded to the single
        actuator stair profile (issue #406).
        """
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_UUID,
                gatt_services,
                ble_model="OKIMAT 4 IPS/M",
            )
            == BED_TYPE_OKIN_UUID
        )
        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_UUID,
                gatt_services,
                ble_model="OKIMAT 4 IPS/M",
            )
            == BED_TYPE_OKIN_UUID
        )

    def test_shared_okin_gatt_refinement_recovers_persisted_rf_eco_bt_okimat_bed(self):
        """An entry already saved as RF ECO BT recovers when the model is OKIMAT.

        Installations that connected with the old logic persisted the bed type as
        ``okin_rf_eco_bt``; on upgrade the OKIMAT model must promote them back to
        a multi-motor profile instead of staying stuck on the stair profile (#406),
        whether or not the shared GATT inventory also includes Nordic DFU.
        """
        base_gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        for include_dfu in (False, True):
            gatt_services = [
                *base_gatt_services,
                *(
                    [SimpleNamespace(uuid=NORDIC_DFU_SERVICE_UUID, characteristics=[])]
                    if include_dfu
                    else []
                ),
            ]
            assert (
                refine_okin_shared_uuid_protocol_from_gatt(
                    BED_TYPE_OKIN_RF_ECO_BT,
                    gatt_services,
                    ble_model="OKIMAT 4 IPS/M",
                )
                == BED_TYPE_OKIN_UUID
            )

    def test_shared_okin_gatt_refinement_promotes_incompatible_profile_for_okimat_model(self):
        """An incompatible shared-UUID guess is promoted when the model is OKIMAT.

        Nectar / OKIN 7-byte / Leggett OKIN drive different frame formats, so an
        OKIMAT bed saved as one of them must be promoted to okin_uuid rather than
        left on the wrong controller (#406).
        """
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        for stale_type in (BED_TYPE_OKIN_7BYTE, BED_TYPE_LEGGETT_OKIN):
            assert (
                refine_okin_shared_uuid_protocol_from_gatt(
                    stale_type,
                    gatt_services,
                    ble_model="OKIMAT 4 IPS/M",
                )
                == BED_TYPE_OKIN_UUID
            )

    def test_shared_okin_gatt_refinement_keeps_cst_for_okimat_model(self):
        """An explicit OKIN CST entry is preserved even with an OKIMAT model."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_CST,
                gatt_services,
                ble_model="OKIMAT 4 IPS/M",
            )
            == BED_TYPE_OKIN_CST
        )

    def test_shared_okin_gatt_refinement_preserves_rf_eco_bt_with_dfu(self):
        """The #344 stair keeps its configured profile despite CST-like GATT."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        for ble_model in ("MEGAMAT MBZ", None):
            assert (
                refine_okin_shared_uuid_protocol_from_gatt(
                    BED_TYPE_OKIN_RF_ECO_BT,
                    gatt_services,
                    ble_model=ble_model,
                )
                == BED_TYPE_OKIN_RF_ECO_BT
            )

    def test_shared_okin_gatt_refinement_recovers_persisted_cst_stair(self):
        """The #344 stair model repairs an entry previously persisted as CST."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_CST,
                gatt_services,
                ble_model="MEGAMAT MBZ",
            )
            == BED_TYPE_OKIN_RF_ECO_BT
        )

    @pytest.mark.parametrize(
        ("bed_type", "protocol_variant", "ble_model", "expected_bed_type"),
        [
            (BED_TYPE_OKIN_UUID, "82620", "RF eco BT", BED_TYPE_OKIN_UUID),
            (BED_TYPE_OKIN_UUID, "auto", "RF eco BT", BED_TYPE_OKIN_UUID),
            (BED_TYPE_OKIN_UUID, "82620", "MEGAMAT MBZ", BED_TYPE_OKIN_RF_ECO_BT),
        ],
    )
    def test_shared_okin_gatt_refinement_respects_explicit_bed_remote(
        self,
        bed_type: str,
        protocol_variant: str,
        ble_model: str,
        expected_bed_type: str,
    ):
        """A selected bed remote beats generic RF ECO identity, but not the stair model."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                bed_type,
                gatt_services,
                protocol_variant=protocol_variant,
                ble_model=ble_model,
            )
            == expected_bed_type
        )

    def test_shared_okin_gatt_refinement_downgrades_non_okimat_model_to_rf_eco_bt(self):
        """The ELDA stair (#344, ``MEGAMAT MBZ``) keeps the RF ECO BT downgrade."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(
                BED_TYPE_OKIN_UUID,
                gatt_services,
                ble_model="MEGAMAT MBZ",
            )
            == BED_TYPE_OKIN_RF_ECO_BT
        )

    def test_shared_okin_gatt_refinement_preserves_explicit_cst_without_dfu(self):
        """A manually selected CST entry should not require DFU to remain CST."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_OKIN_CST, gatt_services)
            == BED_TYPE_OKIN_CST
        )

    def test_shared_okin_gatt_refinement_leaves_unrelated_types_unchanged(self):
        """The OKIN correction is scoped away from other shared UUID families."""
        gatt_services = [
            SimpleNamespace(
                uuid=OKIMAT_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIMAT_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID),
                ],
            ),
            SimpleNamespace(
                uuid=NORDIC_DFU_SERVICE_UUID,
                characteristics=[],
            ),
        ]

        assert (
            refine_okin_shared_uuid_protocol_from_gatt(BED_TYPE_KEESON, gatt_services)
            == BED_TYPE_KEESON
        )

    def test_nordic_uart_device_info_refinement_corrects_richmat_to_okin_64bit(self):
        """A saved Richmat entry should use OKIN 64-bit when Device Info proves NORA."""
        assert (
            refine_nordic_uart_protocol_from_device_info(
                BED_TYPE_RICHMAT,
                "NORA_CON",
                "IDT",
                "NORACON",
            )
            == BED_TYPE_OKIN_64BIT
        )

    def test_nordic_uart_device_info_refinement_accepts_noracon_model(self):
        """The model number alone is enough when Device Info reports NORACON."""
        assert (
            refine_nordic_uart_protocol_from_device_info(
                BED_TYPE_OKIN_NORDIC,
                "Unknown Nordic",
                None,
                "NORACON",
            )
            == BED_TYPE_OKIN_64BIT
        )

    def test_nordic_uart_device_info_refinement_corrects_canonical_okin_nordic(self):
        """A saved canonical OKIN Nordic entry should still be Device Info-refinable."""
        assert (
            refine_nordic_uart_protocol_from_device_info(
                BED_TYPE_OKIN_NORDIC,
                "NORA_CON",
                "IDT",
                "NORACON",
            )
            == BED_TYPE_OKIN_64BIT
        )

    def test_nordic_uart_device_info_refinement_leaves_generic_richmat_unchanged(self):
        """Generic Nordic UART devices must keep the existing low-confidence fallback."""
        assert (
            refine_nordic_uart_protocol_from_device_info(
                BED_TYPE_RICHMAT,
                "Unknown Nordic",
                "Unknown",
                "Unknown",
            )
            == BED_TYPE_RICHMAT
        )

    def test_qrrm_device_info_refinement_corrects_bt3000_to_bedtech(self) -> None:
        """The issue #410 BT3000 model must use BedTech five-byte commands."""
        assert (
            refine_qrrm_protocol_from_device_info(
                BED_TYPE_RICHMAT,
                "QRRM157738",
                "WLT825X_H35",
            )
            == BED_TYPE_BEDTECH
        )

    def test_qrrm_device_info_refinement_keeps_casper_hjc27_as_richmat(self) -> None:
        """The issue #300 Casper model must retain Richmat RGB commands."""
        assert (
            refine_qrrm_protocol_from_device_info(
                BED_TYPE_BEDTECH,
                "QRRM105550",
                "WLT825X_H35_S",
            )
            == BED_TYPE_RICHMAT
        )

    def test_qrrm_device_info_refinement_leaves_unknown_model_unchanged(self) -> None:
        """Do not extrapolate a protocol for unverified QRRM model strings."""
        assert (
            refine_qrrm_protocol_from_device_info(
                BED_TYPE_RICHMAT,
                "QRRM999999",
                "WLT999X_UNKNOWN",
            )
            == BED_TYPE_RICHMAT
        )

    def test_malouf_new_refines_to_legacy_when_gatt_has_ffe9_only(self):
        """A saved Malouf Nordic entry should use FFE5 when connected GATT proves it."""
        gatt_services = [
            SimpleNamespace(
                uuid=KEESON_BASE_SERVICE_UUID,
                characteristics=[SimpleNamespace(uuid=MALOUF_LEGACY_OKIN_WRITE_CHAR_UUID)],
            )
        ]

        assert (
            refine_malouf_protocol_from_gatt(BED_TYPE_MALOUF_NEW_OKIN, gatt_services)
            == BED_TYPE_MALOUF_LEGACY_OKIN
        )

    def test_malouf_legacy_refines_to_new_when_gatt_has_nordic_write_only(self):
        """The Malouf family correction should work in both protocol directions."""
        gatt_services = [
            SimpleNamespace(
                uuid=NORDIC_UART_SERVICE_UUID,
                characteristics=[SimpleNamespace(uuid=MALOUF_NEW_OKIN_WRITE_CHAR_UUID)],
            )
        ]

        assert (
            refine_malouf_protocol_from_gatt(BED_TYPE_MALOUF_LEGACY_OKIN, gatt_services)
            == BED_TYPE_MALOUF_NEW_OKIN
        )

    def test_malouf_gatt_refinement_leaves_non_malouf_types_unchanged(self):
        """GATT refinement is scoped to Malouf/Lucid entries because FFE5 is shared."""
        gatt_services = [
            SimpleNamespace(
                uuid=KEESON_BASE_SERVICE_UUID,
                characteristics=[SimpleNamespace(uuid=MALOUF_LEGACY_OKIN_WRITE_CHAR_UUID)],
            )
        ]

        assert refine_malouf_protocol_from_gatt(BED_TYPE_KEESON, gatt_services) == BED_TYPE_KEESON

    def test_okin_uuid_defaults_to_okimat(self):
        """Test OKIN UUID defaults to Okimat with low confidence for unknown name."""
        service_info = _make_service_info(
            name="Unknown Base",
            service_uuids=[OKIMAT_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OKIN_UUID
        assert result.confidence == 0.5
        assert result.requires_characteristic_check is True
        assert BED_TYPE_OKIN_7BYTE in result.ambiguous_types
        assert BED_TYPE_OKIN_RF_ECO_BT in result.ambiguous_types


class TestFFE5UUIDDisambiguation:
    """Test disambiguation of beds sharing FFE5 service UUID."""

    def test_ffe5_with_serta_name(self):
        """Test Serta detection with FFE5 UUID + 'serta' in name."""
        service_info = _make_service_info(
            name="Serta Motion",
            service_uuids=[KEESON_BASE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SERTA_MP_REMOTE

    def test_ffe5_with_malouf_name(self):
        """Test Malouf LEGACY_OKIN detection with FFE5 UUID + 'malouf' in name."""
        service_info = _make_service_info(
            name="Malouf Base",
            service_uuids=[KEESON_BASE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_MALOUF_LEGACY_OKIN

    def test_ffe5_with_sleepys_name(self):
        """Test Sleepy's BOX15 detection with FFE5 UUID + sleepy in name."""
        service_info = _make_service_info(
            name="Sleepy's Premium",
            service_uuids=[KEESON_BASE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SLEEPYS_BOX15

    def test_ffe5_with_okin_name(self):
        """Test OKIN FFE detection with FFE5 UUID + 'okin' in name."""
        service_info = _make_service_info(
            name="OKIN 15 Series",
            service_uuids=[KEESON_BASE_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert (result.bed_type, result.variant) == (BED_TYPE_KEESON, KEESON_VARIANT_OKIN)

    def test_ffe5_with_cb_prefix(self):
        """Test OKIN FFE detection with FFE5 UUID + 'CB-' prefix."""
        service_info = _make_service_info(
            name="CB-1234",
            service_uuids=[KEESON_BASE_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert (result.bed_type, result.variant) == (BED_TYPE_KEESON, KEESON_VARIANT_OKIN)

    def test_ffe5_defaults_to_keeson(self):
        """Test FFE5 UUID defaults to Keeson for unknown name."""
        service_info = _make_service_info(
            name="Unknown Base",
            service_uuids=[KEESON_BASE_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_KEESON
        assert result.variant is None
        assert result.confidence == 0.5


class TestFFE0UUIDDisambiguation:
    """Test disambiguation of beds sharing FFE0 service UUID (Octo/Solace/MotoSleep)."""

    def test_ffe0_with_solace_name(self):
        """An unproven marketing-name guess no longer overrides shared FFE0."""
        service_info = _make_service_info(
            name="Solace Smart Bed",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OCTO

    def test_ffe0_with_qms_prefix(self):
        """Test Solace detection with FFE0 UUID + QMS- prefix."""
        service_info = _make_service_info(
            name="QMS-IQ",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SOLACE

    def test_ffe0_with_s4_prefix(self):
        """Test Solace detection with FFE0 UUID + S4- prefix."""
        service_info = _make_service_info(
            name="S4-Y-192-461000AD",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SOLACE

    def test_ffe0_with_legacy_solace_pattern(self):
        """Unverified S-series names no longer route to the union controller."""
        service_info = _make_service_info(
            name="S2-Y-192-461000AD",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OCTO

    def test_ffe0_with_sealymf_name(self):
        """Test Solace detection with FFE0 UUID + SealyMF in name."""
        service_info = _make_service_info(
            name="SealyMF Base",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SOLACE

    def test_ffe0_defaults_to_octo(self):
        """Test FFE0 UUID defaults to Octo for unknown name."""
        service_info = _make_service_info(
            name="Unknown Base",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OCTO
        assert result.confidence == 0.5

    @pytest.mark.parametrize(
        "name", ["QMS-IQ", "QMS2", "QMS-MQ", "My QMS2 Base", "SealyMF Base"]
    )
    def test_accepted_names_do_not_require_advertised_ffe0(self, name: str):
        """Accepted apps select these names before dynamically finding FFE1."""
        service_info = _make_service_info(name=name, service_uuids=[])
        assert detect_bed_type(service_info) == BED_TYPE_SOLACE

    def test_exact_s4_y_legacy_name_does_not_require_advertised_ffe0(self):
        """Retain the exact hardware-confirmed S4-Y naming route."""
        service_info = _make_service_info(
            name="S4-Y-192-461000AD",
            service_uuids=[],
        )
        assert detect_bed_type(service_info) == BED_TYPE_SOLACE

    def test_interior_app_name_requires_explicit_profile_selection(self):
        """Accepted interior names are candidates, not automatic app selection."""
        from custom_components.adjustable_bed.const import BED_TYPE_MOTION_BED

        service_info = _make_service_info(name="Bedroom QMS2 Base", service_uuids=[])
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_MOTION_BED
        assert result.confidence < 0.7
        assert BED_TYPE_SOLACE in result.ambiguous_types
        assert "name:sealy_motion_flex_app_candidate" in result.signals

    def test_broad_s_series_no_longer_routes_to_solace(self):
        """The pending Motion Bed APK cannot justify broad S-series matching."""
        service_info = _make_service_info(
            name="S3-X-100-ABC",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_OCTO

    def test_unaccepted_qms_name_no_longer_routes_to_solace(self):
        """A shared QMS name offers an app choice without changing automatic routing."""
        service_info = _make_service_info(
            name="QMS-I16",
            service_uuids=[SOLACE_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_OCTO
        assert BED_TYPE_SOLACE in result.ambiguous_types
        assert "name:sealy_motion_flex_app_candidate" in result.signals


class TestOctoNamePatterns:
    """Test Octo detection by name patterns (from blenames.json)."""

    @pytest.mark.parametrize(
        "name",
        [
            "rtv123",
            "RTV456",
            "rc2",
            "RC2",
            "mc2-base",
            "MC1",
            "l2m001",
            "cli123",
            "octoiq",
            "OCTOIQ",
            "octobrick2",
            "rc3",
            "bmb100",
            "bms200",
            "bm3300",
            "MM3",
            "mm4-0001",
            "da1458x",
            "DA1458X001",
        ],
    )
    def test_detect_octo_by_name_pattern(self, name: str):
        """Test Octo detection by various name patterns from blenames.json."""
        service_info = _make_service_info(name=name)
        assert detect_bed_type(service_info) == BED_TYPE_OCTO


class TestFEE9UUIDDisambiguation:
    """Test disambiguation of beds sharing FEE9 service UUID (Richmat WiLinke / BedTech)."""

    def test_fee9_with_bedtech_name(self):
        """Test BedTech detection with FEE9 UUID + 'bedtech' in name."""
        service_info = _make_service_info(
            name="BedTech Comfort",
            service_uuids=[BEDTECH_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_BEDTECH

    def test_fee9_with_bedtech_model_name_is_ambiguous(self):
        """Test FEE9 + BT model name defaults to Richmat with ambiguity."""
        service_info = _make_service_info(
            name="BT6500",
            service_uuids=[BEDTECH_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert result.confidence == 0.5
        # Instant Comfort runs on this service too, so the chooser offers it.
        assert result.ambiguous_types == [BED_TYPE_BEDTECH, "instant_comfort", "saatva"]

    def test_fee9_with_richmat_remote_name_prefers_richmat(self):
        """Test FEE9 + Richmat remote code name uses high-confidence Richmat."""
        service_info = _make_service_info(
            name="QRRM141291",
            service_uuids=[BEDTECH_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert result.confidence == 0.9
        assert result.detected_remote == "qrrm"

    def test_fee9_qrrm_with_bedtech_manufacturer_prefers_bedtech(self):
        """BedTech's manufacturer field disambiguates QRRM from Casper RGB beds."""
        service_info = _make_service_info(
            name="QRRM157738",
            service_uuids=[BEDTECH_SERVICE_UUID],
            manufacturer_data={BEDTECH_MANUFACTURER_ID: bytes.fromhex("54307651")},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_BEDTECH
        assert result.confidence == 0.95
        assert result.manufacturer_id == BEDTECH_MANUFACTURER_ID
        assert f"manufacturer_id:{BEDTECH_MANUFACTURER_ID}" in result.signals

    def test_fee9_with_mlrm_name(self):
        """Test Leggett WiLinke detection with FEE9 UUID + MlRM prefix."""
        service_info = _make_service_info(
            name="MlRM157052",
            service_uuids=[RICHMAT_WILINKE_SERVICE_UUIDS[1]],  # FEE9
        )
        assert detect_bed_type(service_info) == BED_TYPE_LEGGETT_WILINKE

    def test_fee9_defaults_to_richmat_with_ambiguity(self):
        """Test FEE9 UUID defaults to Richmat with ambiguity flag."""
        service_info = _make_service_info(
            name="Unknown WiLinke",
            service_uuids=[RICHMAT_WILINKE_SERVICE_UUIDS[1]],  # FEE9
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert result.confidence == 0.5
        assert result.requires_characteristic_check is True


class TestW5WiLinkeNameGuard:
    """W5 (E0FF) uses a shared Telink base, so it needs a Richmat name (issue #382)."""

    def test_w5_uuid_without_richmat_name_is_not_a_bed(self):
        """A non-bed device advertising only the W5 UUID must not detect as Richmat.

        Regression for #382: a "Nokia-*" headset advertised the W5 custom-base
        UUID and was misidentified as a Richmat bed at 80% confidence.
        """
        service_info = _make_service_info(
            name="Nokia-E4-F1",
            address="E0:1F:2B:7A:E4:F1",
            service_uuids=[RICHMAT_WILINKE_W5_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type != BED_TYPE_RICHMAT
        assert "uuid:wilinke" not in result.signals

    def test_w5_uuid_with_richmat_name_still_detects(self):
        """A genuine W5 bed with a Richmat name pattern still detects as Richmat."""
        service_info = _make_service_info(
            name="QRRM141291",
            service_uuids=[RICHMAT_WILINKE_W5_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert "uuid:wilinke" in result.signals

    def test_w5_uuid_with_dhn_name_still_detects(self):
        """Germany Motions DHN-* names corroborate a W5 advertisement."""
        service_info = _make_service_info(
            name="DHN-1234",
            service_uuids=[RICHMAT_WILINKE_W5_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_RICHMAT

    def test_w5_uuid_excluded_from_manifest_discovery(self):
        """W5 must not be a passive bluetooth discovery matcher (avoids false flows)."""
        import json
        from pathlib import Path

        manifest_path = (
            Path(__file__).parents[1] / "custom_components" / "adjustable_bed" / "manifest.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        service_uuids = {entry.get("service_uuid", "").lower() for entry in manifest["bluetooth"]}
        assert RICHMAT_WILINKE_W5_SERVICE_UUID.lower() not in service_uuids


class TestW4WiLinkeNameGuard:
    """W4 (FFF0) is a generic short UUID, so it needs a Richmat name (issue #418)."""

    def test_w4_uuid_without_richmat_name_is_not_a_bed(self):
        """A non-bed device advertising only the generic FFF0 UUID must not detect as Richmat.

        Regression for #418: a "NO_DVR-*" camera system advertised FFF0 and was
        misidentified as a Richmat bed at 80% confidence.
        """
        service_info = _make_service_info(
            name="NO_DVR-FTD4-8",
            address="50:E4:78:14:28:EE",
            service_uuids=[RICHMAT_WILINKE_W4_SERVICE_UUID],
            manufacturer_data={
                0x3035: bytes.fromhex("453437383134323845455f4652433334335253503838445f30")
            },
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type != BED_TYPE_RICHMAT
        assert "uuid:wilinke" not in result.signals

    def test_w4_uuid_fixd_obd_tool_is_not_a_bed(self):
        """A FIXD car OBD scanner advertising FFF0 must not detect as Richmat (issue #415)."""
        service_info = _make_service_info(
            name="FIXD",
            address="66:1B:11:72:F5:8C",
            service_uuids=[RICHMAT_WILINKE_W4_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type != BED_TYPE_RICHMAT
        assert "uuid:wilinke" not in result.signals

    def test_w4_uuid_with_dhn_name_still_detects(self):
        """A genuine Germany Motions DHN-* bed still detects as Richmat (issue #163)."""
        service_info = _make_service_info(
            name="DHN-FC9E27",
            service_uuids=[RICHMAT_WILINKE_W4_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert result.confidence == 0.8
        assert "uuid:wilinke" in result.signals

    def test_w4_uuid_with_richmat_remote_code_name_still_detects(self):
        """A Richmat remote-code name corroborates a W4 advertisement."""
        service_info = _make_service_info(
            name="QRRM141291",
            service_uuids=[RICHMAT_WILINKE_W4_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert "uuid:wilinke" in result.signals

    def test_w4_uuid_kept_in_manifest_discovery(self):
        """FFF0 must stay a passive discovery matcher (unlike W5).

        SUTA and the Keeson Sino fallback also discover via FFF0; non-bed
        FFF0 devices abort silently now that detection is name-guarded.
        """
        import json
        from pathlib import Path

        manifest_path = (
            Path(__file__).parents[1] / "custom_components" / "adjustable_bed" / "manifest.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        service_uuids = {entry.get("service_uuid", "").lower() for entry in manifest["bluetooth"]}
        assert RICHMAT_WILINKE_W4_SERVICE_UUID.lower() in service_uuids


class TestNordicUARTDisambiguation:
    """Test disambiguation of beds sharing Nordic UART service UUID."""

    def test_nordic_uart_defaults_to_richmat(self):
        """Test Nordic UART UUID defaults to Richmat with ambiguity."""
        service_info = _make_service_info(
            name="Unknown Nordic",
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_RICHMAT
        assert result.confidence == 0.5
        assert result.requires_characteristic_check is True


class TestExcludedDevicePatterns:
    """Test that non-bed devices are correctly excluded.

    These devices use generic BLE UUIDs (FFE0, FFE5, Nordic UART) that
    are also used by legitimate beds, causing false positive discovery.
    See: https://github.com/kristofferR/ha-adjustable-bed/issues/187
    """

    def test_apple_tv_is_not_detected_as_okin_ore(self):
        """The Apple TV from #577 advertises the generic SDP server UUID."""
        service_info = _make_service_info(
            name="Bedroom TV (1019)",
            address="34:FD:6A:04:C6:9A",
            service_uuids=[
                "00000000-deca-fade-deca-deafdecacafe",
                "00001000-0000-1000-8000-00805f9b34fb",
                "0000110a-0000-1000-8000-00805f9b34fb",
                "0000110c-0000-1000-8000-00805f9b34fb",
                "0000110e-0000-1000-8000-00805f9b34fb",
                "00001200-0000-1000-8000-00805f9b34fb",
                "00001801-0000-1000-8000-00805f9b34fb",
                "02030302-1d19-415f-86f2-22a2106a0a77",
                "1ff31936-572e-4b36-a2bf-b2409b1aa6f4",
            ],
            manufacturer_data={0x004C: bytes.fromhex("10050114fd180f")},
        )

        result = detect_bed_type_detailed(service_info)

        assert result.bed_type is None
        assert result.confidence == 0.0
        assert "uuid:okin_ore" not in result.signals

    def test_sdp_server_uuid_alone_does_not_identify_a_bed(self):
        """Reject the shared UUID independently of Apple names or payloads."""
        service_info = _make_service_info(service_uuids=[OKIN_ORE_SERVICE_UUID])

        assert detect_bed_type(service_info) is None

    def test_sdp_server_uuid_does_not_override_a_bed_service(self):
        """Generic SDP metadata must not take priority over a bed's own UUID."""
        service_info = _make_service_info(
            service_uuids=[OKIN_ORE_SERVICE_UUID, JENSEN_SERVICE_UUID],
        )

        assert detect_bed_type(service_info) == BED_TYPE_JENSEN

    def test_jura_bluefrog_is_not_detected_as_dewertokin(self):
        """The TT214H coffee-machine dongle shares DewertOkin's UUID (#450)."""
        service_info = _make_service_info(
            name="TT214H BlueFrog",
            address="CC:2D:04:34:E9:4A",
            service_uuids=[
                DEWERTOKIN_SERVICE_UUID,
                "00001623-0000-1000-8000-00805f9b34fb",
            ],
        )

        result = detect_bed_type_detailed(service_info)

        assert result.bed_type is None
        assert result.confidence == 0.0
        assert result.signals == ["excluded:jura_bluefrog"]

    @pytest.mark.parametrize(
        "name",
        [
            # Mobility devices
            "scooter123",
            "Ninebot S",
            "Segway Mini",
            "eBike Controller",
            "E-Bike Plus",
            "EScooter Pro",
            "E-Scooter Mini",
            "Skateboard Electric",
            "Hoverboard Kids",
            # Scales and health monitors (issue #187)
            "Wyze Scale",
            "Wyze Scale S",
            "Withings Body+",
            "RENPHO Smart Scale",
            "eufy Smart Scale",
            "FitIndex Scale",
            "Greater Goods Scale",
            "Etekcity Scale",
            "Arboleaf Scale",
            "Weight Gurus",
            "My Scale Pro",
            # Wearables and fitness trackers (issue #187)
            "Fitbit Charge 5",
            "Garmin Forerunner",
            "Amazfit Band 7",
            "Xiaomi Mi Band",
            "Mi Band 8",
            "MiBand 7",
            "Huawei Band 8",
            "Polar H10",
            "Suunto 9",
            "COROS PACE 2",
            "WHOOP 4.0",
            "Smart Watch Pro",
            "Fitness Tracker X",
            "Activity Band",
            # Health monitors
            "Blood Pressure Monitor",
            "Pulse Ox Sensor",
            "Heart Rate Monitor",
            "Glucose Monitor",
            "Fingertip Oximeter",
            "Digital Thermometer",
            # Other common BLE devices
            "Sony Headphones",
            "AirPods Pro",
            "Wireless Earbuds",
            "Bluetooth Speaker",
            "Logitech Keyboard",
            "MX Mouse",
            "Xbox Controller",
            "PS5 Gamepad",
            "Tile Pro",
            "AirTag Wallet",
            "SmartTag Plus",
            "iBeacon",
        ],
    )
    def test_excluded_devices(self, name: str):
        """Test that non-bed devices with generic UUIDs are excluded."""
        service_info = _make_service_info(
            name=name,
            service_uuids=[SOLACE_SERVICE_UUID],  # Generic FFE0 UUID
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None
        assert "excluded:" in result.signals[0]

    @pytest.mark.parametrize(
        "name",
        [
            # Scales with FFE5 UUID (Keeson/Malouf/Serta)
            "Wyze Scale X",
            "Smart Scale WiFi",
            # Wearables with Nordic UART
            "Band 8 Pro",
            "Watch SE",
        ],
    )
    def test_excluded_devices_ffe5_uuid(self, name: str):
        """Test exclusion works with FFE5 UUID (used by Keeson, Malouf, etc.)."""
        service_info = _make_service_info(
            name=name,
            service_uuids=[KEESON_BASE_SERVICE_UUID],  # FFE5 UUID
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None
        assert "excluded:" in result.signals[0]

    @pytest.mark.parametrize(
        "name",
        [
            # Devices with Nordic UART UUID
            "Polar Heart Rate",
            "Garmin Watch 2",
        ],
    )
    def test_excluded_devices_nordic_uart(self, name: str):
        """Test exclusion works with Nordic UART UUID."""
        service_info = _make_service_info(
            name=name,
            service_uuids=[RICHMAT_NORDIC_SERVICE_UUID],  # Nordic UART
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None
        assert "excluded:" in result.signals[0]

    def test_exclusion_skipped_for_unique_uuid_linak(self):
        """Test that exclusion is skipped when device has unique Linak UUID.

        A hypothetical "Linak Controller" bed should be detected as Linak,
        not excluded by the "controller" pattern.
        """
        service_info = _make_service_info(
            name="Linak Controller",
            service_uuids=[LINAK_CONTROL_SERVICE_UUID],  # Unique Linak UUID
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type == BED_TYPE_LINAK
        assert result.confidence == 1.0
        assert "excluded:" not in str(result.signals)

    @pytest.mark.parametrize("uuid", [JENSEN_SERVICE_UUID, SVANE_HEAD_SERVICE_UUID])
    def test_short_shared_uuid_does_not_shield_an_excluded_name(self, uuid: str):
        """Any module can advertise a short UUID, so the non-bed names still apply."""
        result = detect_bed_type_detailed(
            _make_service_info(name="Fitness Watch", service_uuids=[uuid])
        )
        assert result.bed_type is None
        assert "excluded:watch" in result.signals

    def test_exclusion_applied_with_no_uuids(self):
        """Test that exclusion is applied when device has no UUIDs."""
        service_info = _make_service_info(
            name="Wyze Scale",
            service_uuids=[],  # No UUIDs
        )
        result = detect_bed_type_detailed(service_info)
        assert result.bed_type is None
        # Either "wyze" or "scale" pattern can match first
        assert any("excluded:" in s for s in result.signals)


def _short(uuid: str) -> str:
    return f"0000{uuid}-0000-1000-8000-00805f9b34fb"


_SHARED_SERVICES = [
    _short("ffe0"),
    NORDIC_UART_SERVICE_UUID,
    _short("ffe5"),
    _short("fee9"),
    _short("fe60"),
    _short("ff12"),
    _short("1234"),
    _short("a00a"),
    OCTO_STAR2_SERVICE_UUID,
    _short("abcb"),
    "01000001-0000-1000-8000-00805f9b34fb",
    OKIMAT_SERVICE_UUID,
]


class TestSharedServiceOnly:
    """A shared service alone never identifies a new bed (audit DET-2, DET-3)."""

    @pytest.mark.parametrize("uuid", _SHARED_SERVICES)
    @pytest.mark.parametrize("name", ["", "AA:BB:CC:DD:EE:FF"])
    def test_without_a_name_it_is_not_offered(self, uuid: str, name: str):
        """Home Assistant names an unnamed device by its address."""
        info = _make_service_info(name=name, service_uuids=[uuid, _short("180f")])
        assert detect_new_bed(info).bed_type is None

    @pytest.mark.parametrize("uuid", _SHARED_SERVICES)
    def test_with_an_unknown_name_it_is_only_a_candidate(self, uuid: str):
        """The chooser then says the device may not be a bed."""
        result = detect_new_bed(_make_service_info(name="HMSoft", service_uuids=[uuid]))
        assert result.bed_type is not None
        assert result.confidence < 0.7

    @pytest.mark.parametrize(
        ("name", "service_uuids"),
        [
            ("Body Scale", [SOLACE_SERVICE_UUID, _short("180f")]),
            ("Body Scale", [SOLACE_SERVICE_UUID, _short("180a")]),
            ("Smart Watch", [NORDIC_UART_SERVICE_UUID, _short("180d")]),
            ("Mouse", [NORDIC_UART_SERVICE_UUID, _short("1812")]),
            ("Fitness Tracker", [NORDIC_UART_SERVICE_UUID, _short("180a")]),
        ],
    )
    def test_standard_services_do_not_lift_the_non_bed_names(self, name, service_uuids):
        """Battery, Device Information, Heart Rate and HID are what these devices add."""
        result = detect_new_bed(_make_service_info(name=name, service_uuids=service_uuids))
        assert result.bed_type is None
        assert any(signal.startswith("excluded:") for signal in result.signals)

    @pytest.mark.parametrize(
        ("name", "service_uuids", "manufacturer_data", "expected", "confident"),
        [
            # 4.4.2 offered these beds; they still are, as before.
            ("OKIN-346311", [_short("180a"), OKIMAT_SERVICE_UUID], {}, BED_TYPE_OKIN_UUID, False),  # 160
            ("DHN-FC9E27", [RICHMAT_WILINKE_W4_SERVICE_UUID], {}, BED_TYPE_RICHMAT, True),  # 163
            (
                "Smartbed428000193",
                [NORDIC_UART_SERVICE_UUID],
                {89: bytes.fromhex("4142010204")},
                BED_TYPE_MALOUF_NEW_OKIN,
                True,
            ),  # 393
            ("JMC400", [_short("1234")], {}, BED_TYPE_JENSEN, True),
            ("Jensen Bed", [SVANE_HEAD_SERVICE_UUID], {}, BED_TYPE_SVANE, True),
            # Another bed's receiver advertised AA5C: still offered, as a candidate (#510).
            ("DA1458X", [OCTO_STAR2_SERVICE_UUID], {}, BED_TYPE_OCTO, False),
        ],
    )
    def test_reported_beds_are_still_offered(
        self, name, service_uuids, manufacturer_data, expected, confident
    ):
        result = detect_new_bed(
            _make_service_info(
                name=name, service_uuids=service_uuids, manufacturer_data=manufacturer_data
            )
        )
        assert result.bed_type == expected
        assert (result.confidence >= 0.7) is confident


class TestCasperSensorNames:
    """RM- and HJ- names never outrank a bed's service or the exclusions (DET-4)."""

    def test_a_bed_service_wins(self):
        info = _make_service_info(name="RM-Bed", service_uuids=[LINAK_CONTROL_SERVICE_UUID])
        assert detect_bed_type_detailed(info).bed_type == BED_TYPE_LINAK
        info = _make_service_info(name="HJ-Bed", service_uuids=[DEWERTOKIN_SERVICE_UUID])
        assert detect_bed_type_detailed(info).bed_type == BED_TYPE_OKIN_HANDLE

    def test_the_non_bed_names_still_apply(self):
        assert detect_bed_type_detailed(_make_service_info(name="RM-1 speaker")).bed_type is None

    def test_a_shared_name_lets_the_user_choose(self):
        result = detect_bed_type_detailed(_make_service_info(name="RM-1000"))
        assert result.bed_type == "casper_sleep_mm"
        assert result.confidence < 0.7
        assert "richmat_app_sleep" in (result.ambiguous_types or ())


class TestUnknownDevices:
    """Test handling of unknown/unrecognized devices."""

    def test_unknown_device_no_uuids(self):
        """Test unknown device with no service UUIDs."""
        service_info = _make_service_info(
            name="Random Device",
            service_uuids=[],
        )
        assert detect_bed_type(service_info) is None

    def test_unknown_device_generic_uuid(self):
        """Test unknown device with generic BLE UUID."""
        service_info = _make_service_info(
            name="Random Device",
            service_uuids=["00001800-0000-1000-8000-00805f9b34fb"],  # Generic Access
        )
        assert detect_bed_type(service_info) is None

    def test_unknown_device_no_name(self):
        """Test device with no name but valid UUID still detected."""
        service_info = _make_service_info(
            name=None,
            service_uuids=[LINAK_CONTROL_SERVICE_UUID],
        )
        assert detect_bed_type(service_info) == BED_TYPE_LINAK


class TestDetectionConfidenceScores:
    """Test confidence scores in detection results."""

    def test_unique_uuid_high_confidence(self):
        """Test unique UUIDs return confidence of 1.0."""
        service_info = _make_service_info(
            name="Linak Bed",
            service_uuids=[LINAK_CONTROL_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert result.confidence == 1.0

    def test_manufacturer_data_high_confidence(self):
        """DewertOkin keeps its confident route; FurniMove stays an explicit app candidate."""
        service_info = _make_service_info(
            name="Unknown",
            manufacturer_data={MANUFACTURER_ID_DEWERTOKIN: b"\x01"},
        )
        result = detect_bed_type_detailed(service_info)
        assert result.confidence == 0.95
        assert BED_TYPE_FURNIMOVE in result.ambiguous_types

    def test_name_pattern_medium_confidence(self):
        """Test name pattern detection returns confidence of 0.9."""
        service_info = _make_service_info(name="JMC400")
        result = detect_bed_type_detailed(service_info)
        assert result.confidence == 0.9

    def test_ambiguous_uuid_low_confidence(self):
        """Test ambiguous UUIDs return confidence of 0.5."""
        service_info = _make_service_info(
            name="Unknown",
            service_uuids=[KEESON_BASE_SERVICE_UUID],  # FFE5 - ambiguous
        )
        result = detect_bed_type_detailed(service_info)
        assert result.confidence == 0.5


class TestRichmatRemoteDetection:
    """Test Richmat remote code detection from device name."""

    @pytest.mark.parametrize(
        "name,expected",
        [
            ("QRRM157052", "qrrm"),
            ("V1RM123456", "v1rm"),
            ("BURM654321", "burm"),
            ("ZR10000001", "zr10"),
            ("ZR60000002", "zr60"),
            ("X1RM789012", "x1rm"),
            ("A0RN123456", "a0rn"),  # R + N suffix
        ],
    )
    def test_extract_richmat_remote_code(self, name: str, expected: str):
        """Test extraction of remote codes from device names."""
        assert detect_richmat_remote_from_name(name) == expected

    def test_sleep_function_maps_to_i7rm(self):
        """Test 'Sleep Function' name maps to i7rm remote code."""
        assert detect_richmat_remote_from_name("Sleep Function 2.0") == "i7rm"

    def test_no_remote_code_returns_none(self):
        """Test non-Richmat names return None."""
        assert detect_richmat_remote_from_name("Random Device") is None
        assert detect_richmat_remote_from_name("") is None
        assert detect_richmat_remote_from_name(None) is None


class TestCaseInsensitivity:
    """Test that detection is case-insensitive."""

    def test_uuid_lowercase(self):
        """Test UUIDs work in lowercase."""
        service_info = _make_service_info(
            name="Test",
            service_uuids=[LINAK_CONTROL_SERVICE_UUID.lower()],
        )
        assert detect_bed_type(service_info) == BED_TYPE_LINAK

    def test_uuid_uppercase(self):
        """Test UUIDs work in uppercase."""
        service_info = _make_service_info(
            name="Test",
            service_uuids=[LINAK_CONTROL_SERVICE_UUID.upper()],
        )
        assert detect_bed_type(service_info) == BED_TYPE_LINAK

    def test_name_pattern_mixed_case(self):
        """Test name patterns work in mixed case."""
        service_info = _make_service_info(name="JmC400")
        assert detect_bed_type(service_info) == BED_TYPE_JENSEN


class TestDetectionSignals:
    """Test detection signals in result."""

    def test_uuid_signal(self):
        """Test UUID detection includes signal."""
        service_info = _make_service_info(
            name="Test",
            service_uuids=[LINAK_CONTROL_SERVICE_UUID],
        )
        result = detect_bed_type_detailed(service_info)
        assert "uuid:linak" in result.signals

    def test_name_signal(self):
        """Test name detection includes signal."""
        service_info = _make_service_info(name="JMC400")
        result = detect_bed_type_detailed(service_info)
        assert "name:jensen" in result.signals

    def test_manufacturer_signal(self):
        """Test manufacturer data detection includes signal."""
        service_info = _make_service_info(
            name="Test",
            manufacturer_data={MANUFACTURER_ID_DEWERTOKIN: b"\x01"},
        )
        result = detect_bed_type_detailed(service_info)
        assert f"manufacturer_id:{MANUFACTURER_ID_DEWERTOKIN}" in result.signals


@pytest.mark.parametrize("name", ("Headboard126123", "Headboard265456"))
def test_a_new_headboard_is_offered_smartbed_and_a_configured_bed_is_not_asked(name):
    from custom_components.adjustable_bed.const import NORDIC_UART_SERVICE_UUID
    from custom_components.adjustable_bed.detection import detect_new_bed
    from custom_components.adjustable_bed.profile_recommendations import recommend_profile

    info = _make_service_info(name=name, service_uuids=[NORDIC_UART_SERVICE_UUID])
    assert detect_new_bed(info).bed_type == BED_TYPE_SMARTBED
    # A bed already set up is reviewed without the headboard rule.
    assert detect_bed_type_detailed(info).bed_type != BED_TYPE_SMARTBED
    recommendation = recommend_profile({"bed_type": "richmat"}, info, {})
    assert recommendation is None or BED_TYPE_SMARTBED not in (
        recommendation.suggested,
        *recommendation.choices,
    )
    assert (
        recommend_profile({"bed_type": BED_TYPE_SMARTBED, "protocol_variant": name[:12].lower()}, info, {})
        is None
    )
