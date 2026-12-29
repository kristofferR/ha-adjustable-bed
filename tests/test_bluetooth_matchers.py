"""The manifest's Bluetooth matchers are generated from the declared discovery hints."""

from __future__ import annotations

import json
import re
from itertools import count
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from homeassistant.components.bluetooth.match import IntegrationMatcher

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.discovery_hints import (
    HINTS_BY_FAMILY,
    _compact_names,
    first_pass,
    manifest_matchers,
)
from custom_components.adjustable_bed.discovery_hints._hints import (
    Case,
    Hint,
    ManufacturerHint,
    NameHint,
    ServiceDataHint,
    ServiceHint,
)
from custom_components.adjustable_bed.discovery_hints.aireloom_adapt import MattressService
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles.richmat_mh_apps import SURFACE_IDS
from scripts import generate_bluetooth_matchers as generator

MANIFEST = Path(__file__).parents[1] / "custom_components" / "adjustable_bed" / "manifest.json"
HINTS = [(family, hint) for family, hints in HINTS_BY_FAMILY.items() for hint in hints]
_addresses = count()


def _manifest_matchers() -> list[dict]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["bluetooth"]


def _key(matcher: dict) -> str:
    return json.dumps(matcher, sort_keys=True)


def _info(name: str = "", service_uuids: tuple[str, ...] = (), manufacturer_data=None) -> MagicMock:
    info = MagicMock()
    info.name = name
    # The gate remembers matched addresses, so every advertisement gets its own.
    info.address = f"AA:BB:CC:{next(_addresses):06X}"
    info.connectable = True
    info.service_uuids = list(service_uuids)
    info.service_data = {}
    info.manufacturer_data = manufacturer_data or {}
    return info


def _gate() -> IntegrationMatcher:
    gate = IntegrationMatcher([{"domain": DOMAIN, **matcher} for matcher in _manifest_matchers()])
    gate.async_setup()
    return gate


def _accepted(hint: NameHint, name: str) -> str:
    """The name padded to a length the hint accepts, for apps that require a fixed length."""
    padded = (name + "x" * count for count in range(20))
    return next((candidate for candidate in padded if hint.matches_name(candidate)), name)


def _advertisements(hint: Hint) -> list[MagicMock]:
    """Advertisements that each carry exactly one of the hint's signals."""
    match hint:
        case MattressService():
            return []  # Masked UUIDs can only be recognized in the device picker.
        case ServiceHint():
            return [_info(service_uuids=(hint.uuid,))]
        case ServiceDataHint():
            info = _info()
            info.service_data = {hint.uuid: b"\x00"}
            return [info]
        case ManufacturerHint():
            return [_info(manufacturer_data={hint.company_id: hint.data_start + b"\x00"})]
        case NameHint():
            # TOO_BROAD patterns are first-pass only and have no matcher.
            infos = [
                _info(name=_accepted(hint, re.sub(r"\[([a-z])[A-Z]\]", r"\1", str(m["local_name"])).replace("*", "x")))
                for m in hint.matchers()
            ]
            if hint.packet_name_only:
                for info in infos:
                    name = info.name.encode()
                    info.raw = bytes((len(name) + 1, 0x09)) + name
            if hint.device_name_only:
                for info in infos:
                    info.device.name = info.name
            return infos
    raise AssertionError(hint)


def test_manifest_matchers_equal_the_declared_hints() -> None:
    """The manifest holds exactly the hints' matchers, apart from order."""
    generated = {_key(matcher) for matcher in manifest_matchers()}
    manifest = {_key(matcher) for matcher in _manifest_matchers()}
    assert generated - manifest == set(), "declared but not in the manifest"
    assert manifest - generated == set(), "in the manifest but not declared"
    assert len(_manifest_matchers()) == len(manifest), "the manifest repeats a matcher"


def test_manifest_is_current() -> None:
    assert generator.main(["--check"]) == 0, (
        "Run `uv run --no-sync python scripts/generate_bluetooth_matchers.py` and commit"
    )


def test_simmons_blue_gate_admits_mixed_case_without_other_evidence() -> None:
    gate = _gate()
    mixed = _info(name="sMaRtBeD Blue")
    unrelated = _info(name="sMaRtBlender")
    assert DOMAIN in gate.match_domains(mixed)
    assert first_pass(mixed).name(const.BED_TYPE_SIMMONS_BLUE)
    assert DOMAIN not in gate.match_domains(unrelated)
    assert not first_pass(unrelated).name(const.BED_TYPE_SIMMONS_BLUE)


@pytest.mark.parametrize(
    ("name", "service"),
    [
        ("oKiN-BLE001", const.KEESON_BASE_SERVICE_UUID),
        ("sMaRtBeD001", const.NORDIC_UART_SERVICE_UUID),
    ],
)
def test_meisemobell_mixed_case_names_offer_an_app_on_a_recognized_bed(name, service):
    info = _info(name=name, service_uuids=(service.upper(),))
    assert first_pass(info).name(const.BED_TYPE_MEISEMOBELL)
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type not in (None, const.BED_TYPE_MEISEMOBELL)
    assert const.BED_TYPE_MEISEMOBELL in (detected.ambiguous_types or ())
    assert not first_pass(_info(name=f" {name}")).name(const.BED_TYPE_MEISEMOBELL)


def test_meisemobell_broad_prefix_does_not_start_discovery() -> None:
    info = _info(name="Okinawa")
    assert DOMAIN not in _gate().match_domains(info)
    assert first_pass(info).name(const.BED_TYPE_MEISEMOBELL)
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type != const.BED_TYPE_MEISEMOBELL
    assert const.BED_TYPE_MEISEMOBELL not in (detected.ambiguous_types or ())


@pytest.mark.parametrize("name", ("iflex", "IFLEX", "iFlex-123", "iFLeXany suffix"))
def test_ifit_discovery_admits_the_prefix_without_advertisement_filters(name: str) -> None:
    info = _info(name=name)
    info.device.name = name
    assert DOMAIN in _gate().match_domains(info)
    assert first_pass(info).name(const.BED_TYPE_IFIT)


@pytest.mark.parametrize("name", (None, "", " iflex-123", "bed-iflex", "iFle"))
def test_ifit_hint_uses_the_device_name_from_its_first_character(name: str | None) -> None:
    info = _info(name="iFlex-123")
    info.device.name = name
    assert not first_pass(info).name(const.BED_TYPE_IFIT)
    result = detect_bed_type_detailed(info)
    assert const.BED_TYPE_IFIT not in (result.bed_type, *(result.ambiguous_types or ()))


def test_ifit_uses_device_name_even_when_the_packet_name_differs() -> None:
    info = _info(name="Other device", manufacturer_data={0x1234: b"\xff"})
    info.device.name = "IFLEX-123"
    info.service_data = {"deadbeef-0000-1000-8000-00805f9b34fb": b"\xff"}
    assert first_pass(info).name(const.BED_TYPE_IFIT)
    result = detect_bed_type_detailed(info)
    assert result.bed_type == const.BED_TYPE_IFIT
    assert result.confidence == 0.3


def test_ifit_is_offered_beside_the_existing_shared_receiver() -> None:
    info = _info(name="IFLEX-123")
    info.device.name = info.name
    result = detect_new_bed(info)
    assert result.bed_type == const.BED_TYPE_OKIN_NORDIC
    assert const.BED_TYPE_IFIT in (result.ambiguous_types or ())
    assert result.confidence < 0.7
    assert recommend_profile({const.CONF_BED_TYPE: const.BED_TYPE_IFIT}, info, {}) is None


@pytest.mark.parametrize(
    ("local_name", "expected"),
    [("Remote L&P sleeper", True), ("Remote L&Psleeper", False),
     ("Remote COOL 123", True), ("Remote cool 123", False), (None, False)],
)
def test_purely_sleep_uses_the_case_sensitive_packet_name(local_name, expected):
    info = _info("Cached COOL receiver")
    packet_name = (local_name or "").encode()
    info.raw = bytes((len(packet_name) + 1, 0x09)) + packet_name if packet_name else b""
    assert bool(first_pass(info).name(const.BED_TYPE_PURELY_SLEEP)) is expected
    result = detect_bed_type_detailed(info)
    candidates = (result.bed_type, *(result.ambiguous_types or ()))
    assert (const.BED_TYPE_PURELY_SLEEP in candidates) is expected


def test_purely_sleep_is_offered_alongside_a_known_richmat_transport():
    name = b"QRRM1234"
    info = _info(name.decode(), service_uuids=(const.RICHMAT_WILINKE_SERVICE_UUIDS[2],))
    info.raw = bytes((len(name) + 1, 0x09)) + name
    result = detect_bed_type_detailed(info)
    assert result.bed_type == const.BED_TYPE_RICHMAT
    assert const.BED_TYPE_PURELY_SLEEP in (result.ambiguous_types or ())


def test_cheers_mattress_discovery_requires_more_than_a_numeric_prefix() -> None:
    gate = _gate()
    assert DOMAIN not in gate.match_domains(_info(name="0123"))
    assert DOMAIN not in gate.match_domains(_info(name="012"))
    for name in ("E104-BT01", "mW-ZnC021"):
        assert DOMAIN in gate.match_domains(_info(name=name))


def test_compact_names_preserve_connection_requirements() -> None:
    rows = [
        {"local_name": "ABCM*"},
        {"local_name": "ABC[mM]*"},
        {"local_name": "ABCN*"},
        {"local_name": "ABCn*", "connectable": False},
        {"local_name": "ABCP*", "connectable": True},
        {"local_name": "ABCQZ*"},
    ]
    compact = _compact_names(rows)
    assert len(compact) == 4
    assert {key for m in compact for key in _literal_keys(m)} == {
        key for m in rows for key in _literal_keys(m)
    }


def test_compact_model_numbers_keep_the_index_and_suffix() -> None:
    names = ("LS-2[mM]*", "LS-3[mM]*", "LS-4[lL]*", "LS2[Mm]*", "LS3[Mm]*")
    compact = _compact_names({"local_name": name} for name in names)
    assert {row["local_name"] for row in compact} == {
        "LS-[23][mM]*", "LS-4[lL]*", "LS2[Mm]*", "LS3[Mm]*",
    }


def _literal_keys(matcher: dict) -> set[str]:
    """Expand compacted classes without changing suffixes or other matcher fields."""
    name = matcher.get("local_name", "")
    if match := (
        re.fullmatch(r"(.{3})\[([A-Za-z0-9]+)\](\*)", name)
        or re.fullmatch(r"(.{3,})\[([0-9]+)\](.*\*)", name)
    ):
        return {_key({**matcher, "local_name": f"{match[1]}{letter}{match[3]}"}) for letter in match[2]}
    return {_key(matcher)}


def test_every_manifest_matcher_maps_to_a_declared_hint() -> None:
    declared = {key for _, hint in HINTS for m in hint.matchers() for key in _literal_keys(m)}
    assert {key for m in _manifest_matchers() for key in _literal_keys(m)} <= declared


@pytest.mark.parametrize(
    ("family", "hint"), HINTS, ids=[f"{family}-{index}" for index, (family, _) in enumerate(HINTS)]
)
def test_every_hint_is_reachable_through_a_matcher(family: str, hint: Hint) -> None:
    """Home Assistant's gate admits each hint's signal, and the first pass sees it."""
    gate = _gate()
    for info in _advertisements(hint):
        assert DOMAIN in gate.match_domains(info), (family, info.name)
        assert hint in first_pass(info).hints, (family, info.name)


def test_hints_lead_to_known_bed_types() -> None:
    known = {
        value
        for name, value in vars(const).items()
        if name.startswith("BED_TYPE_") and isinstance(value, str)
    }
    assert {
        family: sorted(hint.bed_types - known) for family, hint in HINTS if hint.bed_types - known
    } == {}


def test_name_hints_spell_only_case_variants() -> None:
    """Spellings exist for the case-sensitive gate; they never widen a pattern."""
    for family, hint in HINTS:
        if isinstance(hint, NameHint):
            folded = {pattern.lower() + "*" for pattern in hint.patterns}
            assert {
                re.sub(r"\[([a-z])[A-Z]\]", r"\1", glob).lower() for glob in hint.globs
            } == folded, family


def test_anywhere_names_match_after_the_start_but_the_gate_needs_a_prefix() -> None:
    """GM Control's scan accepts a keyword anywhere, case-sensitively."""
    assert first_pass(_info(name="X6BRM123")).name(const.BED_TYPE_GMMOTOR)
    assert not first_pass(_info(name="x6brm123")).name(const.BED_TYPE_GMMOTOR)
    assert first_pass(_info(name="6BRM123")).name(const.BED_TYPE_GMMOTOR)


def test_matcher_count_stays_bounded() -> None:
    """Only an opted-in prefix expands, using HA's three literal characters."""
    for family, hint in HINTS:
        if isinstance(hint, NameHint):
            bound = 8 if hint.case is Case.IGNORE_CASE else 2
            assert len(hint.matchers()) <= bound * len(hint.patterns), family
    assert len(manifest_matchers()) <= 3000


@pytest.mark.parametrize(
    "name",
    [
        "Firmware Update", "WarmTouch 12", "Wormhole", "Warmup4ie", "Terminal",
        "Sleep Sound", "SleepPhones", "sTaRlInK", "warmup", "firmware",
    ],
)
def test_unrelated_names_do_not_reach_discovery(name: str) -> None:
    """Apps that read a name in any case still admit only the spellings beds advertise."""
    assert DOMAIN not in _gate().match_domains(_info(name=name))
    assert first_pass(_info(name=name)).hints == ()


@pytest.mark.parametrize(
    "name",
    [
        "TEST-ESP32", "TESTER", "SLEEPACE", "SLEEP SOUND", "1520X", "1320 printer",
        "Active Watch", "LW-LED-01",
    ],
)
def test_too_broad_app_prefixes_do_not_start_discovery(name: str) -> None:
    """These apps stay selectable by hand; their prefixes alone never offer a bed."""
    assert DOMAIN not in _gate().match_domains(_info(name=name))


def test_standard_ble_services_never_enter_manifest_or_hints() -> None:
    """Standard SIG services like Device Information 0x180A never wake bed discovery."""
    matchers = _manifest_matchers()
    assert {"service_uuid": "0000180a-0000-1000-8000-00805f9b34fb"} not in matchers
    assert {"manufacturer_id": 1643} not in matchers
    with pytest.raises(ValueError, match="standard Bluetooth service"):
        ServiceHint(uuid="0000180a-0000-1000-8000-00805f9b34fb", bed_types=frozenset({"intellibed"}))


@pytest.mark.parametrize(
    "name",
    ["STARLINK-ROUTER", "Starkey", "COOLMASTER", "FIRMWARE", "TERMINAL", "WARMUP", "HARMONY"],
)
def test_broad_upper_case_names_are_only_candidates(name: str) -> None:
    """A word that merely starts like a bed code is offered, if at all, as uncertain."""
    info = _info(name=name)
    assert DOMAIN in _gate().match_domains(info)
    assert detect_bed_type_detailed(info).confidence < 0.7


@pytest.mark.parametrize("name", ["QRRM157052", "6BRM-bed", "MFRM Base", "ZR10"])
def test_a_full_richmat_code_is_confident(name: str) -> None:
    result = detect_bed_type_detailed(_info(name=name))
    assert result.bed_type == const.BED_TYPE_RICHMAT
    assert result.confidence >= 0.7


def test_richmat_fixed_name_is_discovered() -> None:
    info = _info(name="Sleep Function 2.0")
    assert DOMAIN in _gate().match_domains(info)
    assert detect_bed_type_detailed(info).bed_type == const.BED_TYPE_RICHMAT


@pytest.mark.parametrize("model", sorted(model for model in SURFACE_IDS if len(model) == 4))
def test_nisco_and_mlily_supreme_models_are_discovered_as_advertised(model: str) -> None:
    """The app reads its four-character model ID in any case; beds advertise it in upper case."""
    info = _info(name=f"{model.upper()}0001")
    assert DOMAIN in _gate().match_domains(info)
    assert detect_bed_type_detailed(info).bed_type is not None


@pytest.mark.parametrize(
    "uuid",
    [
        "00001800-0000-1000-8000-00805f9b34fb",
        "00001801-0000-1000-8000-00805f9b34fb",
        "0000180a-0000-1000-8000-00805f9b34fb",
        "0000180f-0000-1000-8000-00805f9b34fb",
    ],
)
def test_standard_sig_services_rejected_in_service_hints(uuid: str) -> None:
    """Standard SIG services (GAP, GATT, DIS, BAS) must never enter hints or manifest matchers."""
    assert {"service_uuid": uuid} not in _manifest_matchers()
    with pytest.raises(ValueError, match="standard Bluetooth service"):
        ServiceHint(uuid=uuid, bed_types=frozenset({"keeson"}))


def test_no_double_wildcard_local_name_matchers() -> None:
    """Manifest local_name patterns must not contain redundant double wildcards."""
    bad = [
        matcher
        for matcher in _manifest_matchers()
        if isinstance(matcher.get("local_name"), str) and "**" in matcher["local_name"]
    ]
    assert not bad, f"Manifest contains double-wildcard local_name matchers: {bad}"


@pytest.mark.parametrize("prefix", ["active", "lw-"])
def test_too_broad_checked_before_case_expansion(prefix: str) -> None:
    """Broad prefixes must stay suppressed even with Case.IGNORE_CASE expansion."""
    hint = NameHint(patterns=(prefix,), case=Case.IGNORE_CASE, bed_types=frozenset({"keeson"}))
    assert hint.matchers() == ()


def test_explicit_app_hints_reference_supported_bed_types() -> None:
    """Every entry in _EXPLICIT_APP_HINTS must correspond to a supported bed type."""
    from custom_components.adjustable_bed.config_flow import _EXPLICIT_APP_HINTS

    supported = set(const.SUPPORTED_BED_TYPES)
    unknown = sorted(set(_EXPLICIT_APP_HINTS) - supported)
    assert not unknown, f"_EXPLICIT_APP_HINTS contains unknown bed types: {unknown}"
