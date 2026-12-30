"""What the diagnostics download and the support bundle may publish.

Users attach both files to public GitHub issues.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.storage import Store
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import async_remove_entry
from custom_components.adjustable_bed.app_state_store import (
    jensen_memory_store_key,
    pairlink_sdk_store_key,
)
from custom_components.adjustable_bed.beds.jensen.controller import JensenController
from custom_components.adjustable_bed.beds.reverie.pairlink_protocol import (
    PAIRLINK_LOW_POWER_NOTIFY_UUID,
    PAIRLINK_LOW_POWER_SERVICE_UUID,
    PAIRLINK_LOW_POWER_WRITE_UUID,
    PAIRLINK_NOTIFY_UUID,
)
from custom_components.adjustable_bed.ble_diagnostics import (
    BLEDiagnosticRunner,
    CharacteristicInfo,
    DiagnosticReport,
)
from custom_components.adjustable_bed.codec import jmc
from custom_components.adjustable_bed.const import (
    BED_TYPE_JENSEN,
    CONF_BED_TYPE,
    DOMAIN,
    KEESON_JSON_NOTIFY_CHAR_UUID,
)
from custom_components.adjustable_bed.redaction import (
    redact_bundle,
    redact_data,
    redact_pairlink_frames,
)
from custom_components.adjustable_bed.services import (
    SERVICE_GENERATE_SUPPORT_BUNDLE,
    async_register_services,
)
from custom_components.adjustable_bed.support_bundle import (
    MAX_SAVED_BUNDLES,
    generate_support_bundle,
    save_support_bundle,
)
from custom_components.adjustable_bed.support_logs import async_setup_support_logs

TARGET = "AA:BB:CC:DD:EE:FF"


@pytest.mark.parametrize("redact", (redact_data, redact_bundle))
def test_both_files_follow_one_address_policy(redact) -> None:
    """Every address keeps only its prefix (PRIV-8)."""
    data = {
        "address": TARGET,
        "log": "seen aa_bb_cc_dd_ee_ff next to 11-22-33-44-55-66",
        TARGET: "keyed by address",
        "title": "Kris",
        "origin_title": "Kris",
        "ble_device_name": "Kris bed",
        "fsm_relax_memory_names": {"1": "Reading"},
    }

    redacted = redact(data)

    assert redacted["address"] == "AA:BB:CC:**:**:**"
    assert redacted["log"] == "seen AA_BB_CC_**_**_** next to 11-22-33-**-**-**"
    assert "AA:BB:CC:**:**:**" in redacted
    dumped = json.dumps(redacted)
    assert "DD:EE:FF" not in dumped
    for typed in ("Kris", "Reading"):
        assert typed not in dumped


def test_health_readings_keep_only_their_type() -> None:
    """Vital signs and presence keep the key, never the value (PRIV-2)."""
    state = {
        "left_heart_rate": 61,
        "breathingRate": 14.5,
        "bed_presence": True,
        "inbedDuration": 420,
        "sleep_report": {"score": 80},
        "medeli_lace_snore_minutes": 7,
        "snore_minutes_by_hour": ((0, 7, 8), (1,)),
        "recent_movement_samples": (True, False),
        "mline_motion_window": (False, True),
        # Settings that only look similar stay readable.
        "anti_snore": 2,
        "rgb_breathe": True,
        "motion_bed_variant": "hub",
    }

    assert redact_bundle({"protocol_state": state})["protocol_state"] == {
        "left_heart_rate": "<int>",
        "breathingRate": "<float>",
        "bed_presence": "<bool>",
        "inbedDuration": "<int>",
        "sleep_report": "<dict>",
        "medeli_lace_snore_minutes": "<int>",
        "snore_minutes_by_hour": "<tuple>",
        "recent_movement_samples": "<tuple>",
        "mline_motion_window": "<tuple>",
        "anti_snore": 2,
        "rgb_breathe": True,
        "motion_bed_variant": "hub",
    }


def _capture(address: str) -> DiagnosticReport:
    return DiagnosticReport(
        metadata={},
        device={"address": address},
        advertisement=None,
        advertisements_by_source=[],
        detection={},
        gatt_services=[],
        gatt_summary={},
        device_information={},
        notifications=[],
        notification_summary={},
        adapter_details={},
        connection_history={},
        connection_attempt_details=[],
        command_trace=[],
        errors=[],
    )


async def test_bundle_logs_leave_out_other_devices_and_typed_names(hass: HomeAssistant) -> None:
    """Lines about other people's devices are withheld, typed names starred (PRIV-3, PRIV-8)."""
    for title in ("Kris", "Kris side", "Connection"):
        MockConfigEntry(domain=DOMAIN, title=title, data={CONF_ADDRESS: TARGET}).add_to_hass(hass)
    logs = async_setup_support_logs(hass)
    logger = logging.getLogger("homeassistant.components.bluetooth.manager")
    with logs.capture_debug():
        logger.debug("%s: connecting", TARGET)
        logger.debug("11:22:33:44:55:66 (Anna's watch) switching scanner")
        logging.getLogger("custom_components.adjustable_bed.coordinator").info("Kris side moved")
    with (
        patch.object(
            BLEDiagnosticRunner, "run_diagnostics", new=AsyncMock(return_value=_capture(TARGET))
        ),
        patch(
            "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
            return_value=[],
        ),
    ):
        report = await generate_support_bundle(
            hass, address=TARGET, capture_duration=0, include_logs=True
        )

    messages = [log["message"] for log in report["recent_logs"]]
    assert "AA:BB:CC:**:**:**: connecting" in messages
    assert "Anna" not in json.dumps(report)
    assert "********* moved" in messages
    # Typed names are starred in log lines only, never in the report's structure.
    assert "connection" in report
    assert report["metadata"]["withheld_log_entries"] == 1


async def test_support_bundle_action_is_admin_only(
    hass: HomeAssistant, hass_read_only_user
) -> None:
    """A capture of any address, downloadable by anyone, needs an admin (PRIV-4)."""
    await async_register_services(hass)

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GENERATE_SUPPORT_BUNDLE,
            {"target_address": TARGET},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )


def test_saving_a_bundle_keeps_only_the_newest(hass: HomeAssistant, tmp_path: Path) -> None:
    """Old bundles do not pile up in the config folder and every backup (PRIV-9)."""
    hass.config.config_dir = str(tmp_path)
    old = [tmp_path / f"adjustable_bed_support_bundle_aabbcc_2026010{i}_120000.json" for i in range(6)]
    for age, path in enumerate(reversed(old), start=1):
        path.write_text("{}")
        os.utime(path, (1_000_000 - age, 1_000_000 - age))
    unrelated = tmp_path / "configuration.yaml"
    unrelated.write_text("")

    saved = save_support_bundle(hass, {}, TARGET)

    kept = sorted(path.name for path in tmp_path.glob("adjustable_bed_support_*.json"))
    assert len(kept) == MAX_SAVED_BUNDLES
    assert saved.name in kept
    assert old[0].name not in kept
    assert unrelated.exists()


async def test_removing_a_bed_deletes_its_stored_files(hass: HomeAssistant) -> None:
    """Per-bed files do not outlive the bed (PRIV-9)."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_ADDRESS: TARGET, CONF_BED_TYPE: BED_TYPE_JENSEN}
    )
    entry.add_to_hass(hass)
    memory = Store(hass, 1, jensen_memory_store_key(TARGET))
    pairlink = Store(hass, 1, pairlink_sdk_store_key(entry.entry_id))
    await memory.async_save({"1": [10, 20]})
    await pairlink.async_save({"pl_finger_print": {}})

    await async_remove_entry(hass, entry)

    assert not Path(memory.path).exists()
    assert not Path(pairlink.path).exists()


async def test_reading_the_command_characteristic_back_redacts_a_pin(hass: HomeAssistant) -> None:
    """A characteristic read never shows a frame the command trace hides."""
    coordinator = MagicMock()
    coordinator.address = TARGET
    coordinator.controller = JensenController(coordinator, pin="8264")
    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0, coordinator=coordinator)
    runner._client = MagicMock()
    char_info = CharacteristicInfo(uuid=jmc.CHAR_UUID, handle=3, properties=["read", "write"])

    with (
        patch.object(runner, "_ensure_connected", new=AsyncMock(return_value=True)),
        patch.object(
            runner, "_read_gatt_char", new=AsyncMock(return_value=bytearray(jmc.pin("8264")))
        ),
    ):
        await runner._read_characteristic(MagicMock(), char_info, runner._client)

    assert char_info.read_result is not None
    assert char_info.read_result["hex"] == "**REDACTED**"


async def test_capture_hides_a_credential_message_in_either_mode(hass: HomeAssistant) -> None:
    """A Wi-Fi provisioning message keeps its size, never its contents."""
    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    message = b'{"ssid":"home","pswd":"secret-password"}'

    await runner._handle_notification("0000b004-0000-1000-8000-00805f9b34fb", message)

    # A cut-off Dawn House indication can hold the rest of the password.
    await runner._handle_notification(KEESON_JSON_NOTIFY_CHAR_UUID, b'ord-123"}')

    assert [captured.data_hex for captured in runner._notifications] == ["**REDACTED**"] * 2
    assert b"secret".hex() not in str(runner._notification_payloads)
    assert b"ord-123".hex() not in str(runner._notification_payloads)


@pytest.mark.parametrize(
    ("bed_type", "low_power_profile"),
    ((None, False), ("reverie_pairlink", False), (None, True)),
)
def test_pairlink_frames_never_reach_the_bundle(
    bed_type: str | None, low_power_profile: bool
) -> None:
    """A captured Pairlink frame would let anyone recover the bed's password."""
    frame = "0119" + "ab" * 16
    characteristics = [{"uuid": PAIRLINK_LOW_POWER_NOTIFY_UUID}, {"uuid": PAIRLINK_LOW_POWER_WRITE_UUID}]
    report = {
        "integration": {"bed_type": bed_type},
        "gatt_services": [
            {"uuid": PAIRLINK_LOW_POWER_SERVICE_UUID, "characteristics": characteristics}
        ]
        if low_power_profile
        else [],
        "notifications": [
            {"characteristic": PAIRLINK_NOTIFY_UUID, "data_hex": frame},
            {"characteristic": PAIRLINK_LOW_POWER_NOTIFY_UUID, "data_hex": frame},
        ],
    }

    redact_pairlink_frames(report)

    hidden = [n["data_hex"] == "**REDACTED**" for n in report["notifications"]]
    # The low-power characteristic's generic UUID is hidden only on a Pairlink bed,
    # or in a capture by address of a device with the whole low-power profile.
    assert hidden == [True, bed_type == "reverie_pairlink" or low_power_profile]


def test_saving_two_bundles_in_one_second_keeps_both(hass: HomeAssistant, tmp_path: Path) -> None:
    """Beds sharing a manufacturer prefix never overwrite each other's bundle."""
    hass.config.config_dir = str(tmp_path)

    first = save_support_bundle(hass, {"bed": 1}, TARGET)
    second = save_support_bundle(hass, {"bed": 2}, "AA:BB:CC:00:00:01")

    assert first != second
    assert json.loads(first.read_text()) == {"bed": 1}


async def test_masking_names_leaves_the_shared_log_buffer_intact(hass: HomeAssistant) -> None:
    """A bundle never rewrites the records a later bundle reads (PRIV-8)."""
    MockConfigEntry(domain=DOMAIN, title="Kris side", data={CONF_ADDRESS: TARGET}).add_to_hass(hass)
    logs = async_setup_support_logs(hass)
    logging.getLogger("custom_components.adjustable_bed.coordinator").warning("Kris side moved")
    with (
        patch.object(
            BLEDiagnosticRunner, "run_diagnostics", new=AsyncMock(return_value=_capture(TARGET))
        ),
        patch(
            "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
            return_value=[],
        ),
    ):
        await generate_support_bundle(hass, address=TARGET, capture_duration=0, include_logs=True)

    assert any(entry["message"] == "Kris side moved" for entry in logs.snapshot())


def test_octo_pin_enrollment_packet_is_redacted_in_command_trace() -> None:
    """Enrolling a 4-digit Octo PIN never writes plaintext PIN bytes to traces."""
    from custom_components.adjustable_bed.beds.octo.controller import (
        OCTO_SYSTEM_PIN_SET,
        OctoController,
    )

    controller = OctoController(MagicMock())
    packet = controller._build_packet([0x20, OCTO_SYSTEM_PIN_SET], [1, 2, 3, 4])

    payload = controller._format_command_trace_payload(packet)

    assert payload is not None
    assert payload["hex"] == "**REDACTED**"


def test_softide_protocol_diagnostics_omits_raw_vital_rates() -> None:
    """Softide protocol_diagnostics reports presence booleans, never raw HR/BR tuples."""
    from custom_components.adjustable_bed.beds.sleep_assistant.softide import SoftideController
    from custom_components.adjustable_bed.profiles.softide import selected

    coordinator = MagicMock()
    coordinator.address = TARGET
    controller = SoftideController(coordinator, selected({}))
    controller._state.last_moon = (64, 15)
    controller._state.last_relax = (58, 12)

    diag = controller.protocol_diagnostics

    assert diag["has_moon_rates"] is True
    assert diag["has_relax_rates"] is True
    assert "last_moon_rates" not in diag
    assert "last_relax_rates" not in diag


async def test_raw_address_capture_redacts_mline_physiological_frames_and_continuations(
    hass: HomeAssistant,
) -> None:
    """Raw-address support captures hide M Line, meise.motion, and DoubleSleep live/history frames."""
    from custom_components.adjustable_bed.codec import mline as mline_codec

    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    live = bytes.fromhex("a61003420e06")
    legacy_live = bytes.fromhex("a611064b0e060102")
    binary_live = bytes.fromhex("ea000007020a4b0e060001500f060002")
    binary_history = bytes.fromhex("2a000007840002001f8b080000000000")
    json_header = bytes([0, 0, 1, 0, 0, 0, 0, 17, 3, 89, 68, 89, 0, 0])
    json_live = json_header + json.dumps(
        {"cmd": "q_realtime", "val": {"L": [0, -3, 75, 14, 0, 0, 5], "R": [1, 1, 90, 19, 0, 0, 9]}},
        separators=(",", ":"),
    ).encode()
    p3_history_chunk = bytes([0, 0, 2, 0, 0, 0, 0, 17, 3, 89, 68, 89, 0, 0, 0x1F, 0x8B, 0x08])
    history = bytes.fromhex("a6300102030405060708090a")
    split_head = bytes.fromhex("a6fe16") + bytes(range(17))
    split_tail = bytes.fromhex("420e060102")
    settings_frame = bytes.fromhex("a50b010203040506")
    non_private_json = json_header + b'{"cmd":"q_time","val":{}}'

    nordic_private = (
        live,
        legacy_live,
        binary_live,
        binary_history,
        json_live,
        p3_history_chunk,
        split_head,
        split_tail,
    )
    for frame in nordic_private:
        await runner._handle_notification(mline_codec.NORDIC_NOTIFY, frame)
    await runner._handle_notification(mline_codec.FFE_NOTIFY, history)
    await runner._handle_notification(mline_codec.NORDIC_NOTIFY, settings_frame)
    await runner._handle_notification(mline_codec.NORDIC_NOTIFY, non_private_json)

    assert [captured.data_hex for captured in runner._notifications] == [
        *["**REDACTED**"] * (len(nordic_private) + 1),
        settings_frame.hex(),
        non_private_json.hex(),
    ]
    assert list(runner._notification_payloads[mline_codec.NORDIC_NOTIFY]) == [
        *(bytes(len(frame)) for frame in nordic_private),
        settings_frame,
        non_private_json,
    ]
    assert list(runner._notification_payloads[mline_codec.FFE_NOTIFY]) == [bytes(len(history))]


async def test_capture_hides_snore_reports_on_property_selected_channels(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A raw capture can bypass the controller and split a report anywhere."""
    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    channel = "00001234-0000-1000-8000-00805f9b34fb"
    report = bytes.fromhex("585a00170200000300230001000881020000000000f100")
    motors = bytes.fromhex("585a00100200000300040001000103d0")
    with caplog.at_level(logging.DEBUG, logger="custom_components.adjustable_bed.ble_diagnostics"):
        await runner._handle_notification(channel, motors + report[:1])
        await runner._handle_notification(channel, report[1:16])
        await runner._handle_notification(channel, report[16:])
        await runner._handle_notification(channel, motors)
    assert [entry.data_hex for entry in runner._notifications][-3:] == [
        "**REDACTED**",
        "**REDACTED**",
        motors.hex(),
    ]
    assert list(runner._notification_payloads[channel])[-3:] == [bytes(15), bytes(7), motors]
    assert report[1:16].hex() not in caplog.text
    assert report[16:].hex() not in caplog.text

    # A readable notifier may also expose its last reply.
    runner._client = MagicMock()
    runner._client.read_gatt_char = AsyncMock(return_value=bytearray(report))
    info = CharacteristicInfo(uuid=channel, handle=3, properties=["read", "notify"])
    await runner._read_characteristic(MagicMock(), info, runner._client)
    assert info.read_result == {"hex": "**REDACTED**", "length": len(report), "ascii_preview": None}


@pytest.mark.parametrize("name_source", ["packet", "platform", "selected"])
async def test_snore_capture_starting_mid_report(hass: HomeAssistant, name_source: str) -> None:
    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    if name_source == "packet":
        snapshot = MagicMock(raw=b"\x07\x09MDL-2M")
        runner._advertisement_snapshots = [(snapshot, True)]
    elif name_source == "platform":
        snapshot = MagicMock(raw=b"")
        snapshot.device.name = "LS-3M"
        runner._advertisement_snapshots = [(snapshot, True)]
    else:
        runner._selected_ble_device = MagicMock()
        runner._selected_ble_device.name = "LS 3M"
    fragment = bytes.fromhex("81020000000000f100")
    runner._client = MagicMock()
    runner._client.read_gatt_char = AsyncMock(return_value=bytearray(fragment))
    info = CharacteristicInfo(uuid="1234", handle=3, properties=["read", "notify"])
    await runner._read_characteristic(MagicMock(), info, runner._client)
    assert info.read_result["hex"] == "**REDACTED**"
    await runner._handle_notification("1234", fragment)
    assert runner._notifications[0].data_hex == "**REDACTED**"
    assert list(runner._notification_payloads["1234"]) == [bytes(len(fragment))]


async def test_shared_name_only_exposes_public_heka_replies(hass: HomeAssistant) -> None:
    from custom_components.adjustable_bed.profiles import heka

    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    runner._selected_ble_device = MagicMock()
    runner._selected_ble_device.name = "ai-Thinker"
    version = bytes.fromhex("a5a50d300705")
    initialized = bytes.fromhex("a5a51701")
    fragment = bytes.fromhex("008101000000000008")
    runner._client = MagicMock()
    target = MagicMock(service_uuid=heka.SERVICE)
    info = CharacteristicInfo(uuid=heka.IO, handle=3, properties=["read", "notify"])
    for data, expected in ((version, version.hex()), (fragment, "**REDACTED**")):
        runner._client.read_gatt_char = AsyncMock(return_value=bytearray(data))
        await runner._read_characteristic(target, info, runner._client)
        assert info.read_result["hex"] == expected

    # No exception without a known service, or for bytes inside a report.
    report = bytes.fromhex("585a001502000003002300010006")
    await runner._handle_notification(heka.IO, version)
    for data in (version, initialized, version + fragment, fragment, report, version):
        await runner._handle_notification(heka.IO, data, service_uuid=heka.SERVICE)
    captured = [event.data_hex for event in runner._notifications]
    assert captured[:3] == ["**REDACTED**", version.hex(), initialized.hex()]
    assert captured[3:] == ["**REDACTED**"] * 4
    assert list(runner._notification_payloads[heka.IO])[-1] == bytes(len(version))


async def test_capture_hides_shus_reports_with_sleepers_rates(hass: HomeAssistant) -> None:
    """SHUS state reports carry both sleepers' heart and breathing rates."""
    from custom_components.adjustable_bed.codec import shus

    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    # A report split across two notifications: the rates sit in the second.
    await runner._handle_notification(shus.NOTIFY_UUID, bytes.fromhex("bb 12 31 01 03 14 1e 19"))
    await runner._handle_notification(shus.NOTIFY_UUID, bytes.fromhex("23 13 1d 00 3e 0e 00 00 00 ff"))

    assert [captured.data_hex for captured in runner._notifications] == ["**REDACTED**"] * 2
    assert list(runner._notification_payloads[shus.NOTIFY_UUID]) == [bytes(8), bytes(10)]


async def test_capture_hides_yzm_sleep_readback_without_an_entry(hass: HomeAssistant) -> None:
    """The shared SHUS and P1 status channel can also expose rates during GATT enumeration."""
    from custom_components.adjustable_bed.codec import yzm_p1

    runner = BLEDiagnosticRunner(hass, TARGET, capture_duration=0)
    report = bytearray.fromhex("bb 12 31 01 00 14 1e 00 00 23 13 00 48 0f 01 00 01")
    runner._client = MagicMock()
    runner._client.read_gatt_char = AsyncMock(return_value=report)
    info = CharacteristicInfo(uuid=yzm_p1.NOTIFY, handle=3, properties=["read", "notify"])
    await runner._read_characteristic(MagicMock(), info, runner._client)
    assert info.read_result == {"hex": "**REDACTED**", "length": len(report), "ascii_preview": None}
