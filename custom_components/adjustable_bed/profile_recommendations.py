"""Evidence-backed profile suggestions, independent of the one-time upgrade review.

Observe existing connections only. A rule identifies a possible improvement,
never permission to switch protocols. Decisions live with the physical address
so reloads, upgrades and pairing do not reset them.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from typing import TYPE_CHECKING, Any, Final, Literal

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.components.repairs.const import FlowType
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType, UnknownFlow
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import selector

from .app_state_store import app_state_store
from .const import (
    ADJUSTABLE_LUMBAR_VARIANT_STAR,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AMADA,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_AXIS,
    BED_TYPE_BEDFLEX,
    BED_TYPE_BEDTECH_BED_CONTROL,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_COMFORT_ENHANCEMENT3,
    BED_TYPE_COSYWORLD,
    BED_TYPE_DIAMOND_MATTRESS,
    BED_TYPE_DOCTOR_SLEEP,
    BED_TYPE_ENSO2,
    BED_TYPE_ERGOBED,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FAFACASA,
    BED_TYPE_GALAXY,
    BED_TYPE_GMMOTORS_302,
    BED_TYPE_GOODVIBE,
    BED_TYPE_HJBED,
    BED_TYPE_HOLLYWOOD_DREAMS,
    BED_TYPE_IFIT,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_JIECANG,
    BED_TYPE_KEESON,
    BED_TYPE_LACLOUD_PHARAOH,
    BED_TYPE_LIKIMIO,
    BED_TYPE_M_MOTION,
    BED_TYPE_MLILY,
    BED_TYPE_MLILY0,
    BED_TYPE_MLILY_CLASSIC,
    BED_TYPE_MLINE,
    BED_TYPE_MOODBASE,
    BED_TYPE_MPE_V2,
    BED_TYPE_MYSIDE,
    BED_TYPE_N32_MOTION_BED,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_OCTO,
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_OKIMIKI,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_PMT,
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_PURELY_SLEEP,
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_RESIDENT,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_REMOTE,
    BED_TYPE_RICHMAT,
    BED_TYPE_RICHMAT_APP,
    BED_TYPE_RICHMAT_APP_SLEEP,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    BED_TYPE_RICHMAT_EASY_REST,
    BED_TYPE_RICHMAT_THOMAS,
    BED_TYPE_RM_SMART_BED,
    BED_TYPE_RMBED,
    BED_TYPE_RONCO_MOTION,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_SIMMONS_BLUE,
    BED_TYPE_SIMMONS_PLUS,
    BED_TYPE_SKYE_NIGHTSTAND,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SOMOS,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_SUTA_KING_KOIL,
    BED_TYPE_SWISS_SENSE,
    BED_TYPE_TRUEMOTION,
    BED_TYPE_VIBRA_SONIC,
    BED_TYPE_VIBRASONIC,
    BED_TYPE_VISPRING,
    BED_TYPE_XPBASE,
    BED_TYPE_YAMADA,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_RICHMAT_REMOTE,
    DOMAIN,
    FOLDED_BED_TYPES,
    KEESON_VARIANT_ADJUSTABLE_LITE,
    KEESON_VARIANT_BASE,
    KEESON_VARIANT_ERGOMOTION,
    KEESON_VARIANT_JSON,
    KEESON_VARIANT_KSBT,
    KEESON_VARIANT_KSBT04C,
    KEESON_VARIANT_KSBT_CR,
    KEESON_VARIANT_OKIN,
    KEESON_VARIANT_SINO,
    NORDIC_UART_SERVICE_UUID,
    OCTO_VARIANT_STANDARD,
    OCTO_VARIANT_STAR2,
    ORTHO_APP_BED_TYPES,
    RETIRED_BED_TYPES,
    RICHMAT_REMOTE_APPS,
    RICHMAT_REMOTE_AUTO,
    RICHMAT_REMOTE_BT6500,
    RICHMAT_REMOTE_GGRM,
    RICHMAT_REMOTE_LP_QRRM,
    RICHMAT_REMOTES,
    SUPPORTED_BED_TYPES,
    VARIANT_AUTO,
    DetectionResult,
)
from .detection import (
    APP_VARIANT_CHOICES,
    RICHMAT_BLBM_APP_CANDIDATE,
    bed_type_choice,
    detect_bed_type_detailed,
    detect_richmat_remote_from_name,
    keeson_variant_from_device_name,
)
from .pairing import effective_child_data, get_child, is_paired
from .profile_decisions import (
    PROFILE_DECISIONS_SLOT,
    async_record_profile_decision,
    decision_timestamp,
    profile_selection,
)
from .profile_migration import managed_family, reconfigure_context
from .profile_review import (
    advertised_apps,
    async_clear_profile_review_issue,
    async_refresh_profile_review_issue,
    choice_label,
    covers_profile_review,
    kept_profile_choices,
    profile_review_mark,
    related_app_choices,
)
from .profiles import diamond_mattress, lacloud_pharaoh, relax_remote
from .validators import get_variants_for_bed_type

# These name hints ask the user which companion app they use. They are not
# competing receiver signatures for an already configured physical device.
_GMMOTOR_APP_HINTS: Final = frozenset(
    {"gmmotor", "gmmotor_sleep_mm", "gmmotor_sleep_sxb", BED_TYPE_GMMOTORS_302}
)
_APP_HINTS: Final = _GMMOTOR_APP_HINTS | {
    "ar_connect",
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_XPBASE,
    BED_TYPE_POSH_LAVISH,
    "softide",
    "ergosportive",
    "dynasty_base_a",
    "askona",
    "intellibed",
    BED_TYPE_IFIT,
    "smart_base",
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_BEDTECH_BED_CONTROL,
    BED_TYPE_RICHMAT_EASY_REST,
    BED_TYPE_VISPRING,
    "ai_bed",
    BED_TYPE_MPE_V2,
    BED_TYPE_PURELY_SLEEP,
    "air_pedic",
    "instant_comfort", "berun", BED_TYPE_SIMMONS_BLUE, "dorsal", BED_TYPE_ENSO2, BED_TYPE_MOODBASE,
    BED_TYPE_ERGOBED, BED_TYPE_HOLLYWOOD_DREAMS, BED_TYPE_TRUEMOTION, BED_TYPE_SUTA_KING_KOIL, BED_TYPE_AXIS, BED_TYPE_SLEEP_ASSIST_PRO, BED_TYPE_RONCO_MOTION,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_MLILY0, BED_TYPE_MLILY_CLASSIC, BED_TYPE_AMADA, BED_TYPE_MYSIDE, "muuegm", "silksnow", "motionflex", "awmotion",
    *ORTHO_APP_BED_TYPES,
}

if TYPE_CHECKING:
    from .coordinator import AdjustableBedCoordinator

ISSUE_PREFIX: Final = "profile_recommendation_"
_WATCHES: Final = f"{DOMAIN}_profile_recommendations"
_SLOT: Final = PROFILE_DECISIONS_SLOT
_REMOTE_PREFIX: Final = "richmat_remote:"
_TEMPUR_PROCESSOR_RULE: Final = "tempur_sleeptracker_processor"
# The companion processor profile is registered independently by PR #684.
_SLEEPTRACKER_PROFILE: Final = "sleeptracker"
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Recommendation:
    """A stable decision key and the user-facing explanation's translation key."""

    rule: str
    current: str
    suggested: str | None
    choices: tuple[str, ...] = ()
    translation_key: str = "lumbar_star254202_box25"
    # The ids this had while one of its routes was saved under an earlier name.
    earlier_rules: tuple[str, ...] = ()
    # The variant of ``suggested`` the advertisement names, which Reconfigure stages.
    suggested_variant: str | None = None


def _recommendation_label(choice: str) -> str:
    """Label app selector values and ordinary Configure protocol variants."""
    if choice.startswith(_REMOTE_PREFIX):
        return f"Richmat remote, {RICHMAT_REMOTES[choice.removeprefix(_REMOTE_PREFIX)]}"
    bed_type, separator, variant = choice.partition(":")
    if (bed_type, variant) in APP_VARIANT_CHOICES:
        return choice_label(choice)
    variants = get_variants_for_bed_type(bed_type) or {}
    if separator and variant in variants:
        return f"{choice_label(bed_type)}, {variants[variant]}"
    return choice_label(choice)


def _variant_review(
    bed_type: str, variant: str, observed: str, earlier_rules: tuple[str, ...] = ()
) -> Recommendation:
    """Offer existing variants without submitting a non-app selector value."""
    choices = tuple(
        choice
        for choice in (f"{bed_type}:{VARIANT_AUTO}", f"{bed_type}:{observed}")
        if choice != f"{bed_type}:{variant}"
    )
    identity = repr((bed_type, variant, choices)).encode()
    return Recommendation(
        f"profile_variant_{sha256(identity).hexdigest()[:20]}",
        f"{bed_type}:{variant}",
        None,
        choices,
        "profile_ambiguous",
        earlier_rules,
    )


def _folded_detection(detected: DetectionResult) -> tuple[str, ...]:
    """Return the bed type detection named for this advertisement before schema 5.14."""
    return tuple(
        folded
        for signal in detected.signals
        if (folded := _FOLDED_DETECTIONS.get(signal)) is not None
        and FOLDED_BED_TYPES[folded][0] == detected.bed_type
    )


def _keeson_observed_variant(name: str | None, detected: DetectionResult) -> str | None:
    """Resolve existing transport evidence in the detector's precedence order."""
    if "uuid:keeson_json" in detected.signals:
        return KEESON_VARIANT_JSON
    if "name:keeson_sino" in detected.signals:
        return KEESON_VARIANT_SINO
    return detected.variant or keeson_variant_from_device_name(name)


def _reported_recommendation(
    data: Mapping[str, object],
    info: bluetooth.BluetoothServiceInfoBleak | None,
    protocol_state: Mapping[str, object],
) -> Recommendation | None:
    """Match only the user-confirmed identity in #670, not every Star/BOX25 bed.

    Adjustable bed (Lumbar) 1.2.2 proves the current profile's table selection.
    #670 adds physical evidence for numbered memory on the suggested profile.
    See docs/design/profile-recommendations.md for the limits of that evidence.
    """
    if (
        data.get(CONF_BED_TYPE) != BED_TYPE_ADJUSTABLE_LUMBAR
        or data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO)
        not in (None, VARIANT_AUTO, ADJUSTABLE_LUMBAR_VARIANT_STAR)
        or info is None
        or re.fullmatch(r"Star254202[0-9]{6}", info.name or "", re.IGNORECASE) is None
        or protocol_state.get("adjustable_lumbar_branch") != "star"
        or protocol_state.get("adjustable_lumbar_table") != "35_22_01"
        or protocol_state.get("adjustable_lumbar_manufacturer") != "53 54 41 52"
    ):
        return None
    detected = detect_bed_type_detailed(info)
    if (
        detected.bed_type != BED_TYPE_SLEEPYS_BOX25
        or detected.requires_characteristic_check
        or set(detected.ambiguous_types or ())
        - {BED_TYPE_STARCODE_ABM5_4, "sealy_posturematic"}
        - _GMMOTOR_APP_HINTS
        - {BED_TYPE_MOODBASE, BED_TYPE_TRUEMOTION, BED_TYPE_SLEEP_SPA}
    ):
        return None
    # This key changes only for materially different evidence, not releases,
    # RSSI, serial suffixes, display names or auto/explicit Star selection.
    return Recommendation(
        "lumbar_star254202_box25", BED_TYPE_ADJUSTABLE_LUMBAR, BED_TYPE_SLEEPYS_BOX25
    )


def recommend_profile(
    data: Mapping[str, object],
    info: bluetooth.BluetoothServiceInfoBleak | None,
    protocol_state: Mapping[str, object],
) -> Recommendation | None:
    """Assess any configured route using existing detection and app metadata.

    Detection confidence ranks known matches; it is not a probability of correct
    controls. Ambiguous routes therefore offer review without choosing a winner.
    """
    if info is None:
        return None
    if data.get("bed_type") == "roewa":
        return None
    if relax_remote.advertised(info.manufacturer_data) in relax_remote.MODELS.get(
        str(data.get("bed_type")), ()
    ):
        return None  # The bed still advertises a model of the app its owner chose.
    if (data.get("bed_type") == BED_TYPE_BETTERLIVING2
        and data.get("protocol_variant") in ("p1", "p2", "p3")
        and data.get("product_type") in ("2", "3")):
        # Shared receiver names/services cannot replace this explicit app choice.
        return None
    if (
        _SLEEPTRACKER_PROFILE in SUPPORTED_BED_TYPES
        and data.get(CONF_BED_TYPE) == BED_TYPE_KEESON
        and data.get(CONF_PROTOCOL_VARIANT) == KEESON_VARIANT_ADJUSTABLE_LITE
        and re.fullmatch(r"KSSF05C[0-9]{9}", info.name or "", re.IGNORECASE) is not None
        and NORDIC_UART_SERVICE_UUID in {uuid.lower() for uuid in info.service_uuids or ()}
    ):
        # #681 confirms this compatibility setup, not an app or endpoint identity
        # for every receiver with this name. Ask about the app and guide adding
        # its separate processor; never preselect JSON for the UART address.
        return Recommendation(
            _TEMPUR_PROCESSOR_RULE,
            bed_type_choice(BED_TYPE_KEESON, KEESON_VARIANT_ADJUSTABLE_LITE),
            None,
            (_SLEEPTRACKER_PROFILE,),
            _TEMPUR_PROCESSOR_RULE,
        )
    reported = _reported_recommendation(data, info, protocol_state)
    if reported is not None:
        return reported
    bed_type = data.get(CONF_BED_TYPE)
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if not isinstance(bed_type, str) or bed_type not in SUPPORTED_BED_TYPES:
        return None
    current = bed_type_choice(bed_type, variant if isinstance(variant, str) else None)
    if bed_type == "smartbed" and variant in ("standard", "cb", "headboard126", "headboard265"):
        # Chosen by hand: no advertisement tells these receivers from the Okin routes.
        return None
    if bed_type == BED_TYPE_BEDFLEX:
        # The app takes any name on a service many beds share, and nothing on them names the app.
        return None
    detected = detect_bed_type_detailed(info)
    if bed_type == BED_TYPE_VIBRA_SONIC and detected.bed_type == BED_TYPE_VIBRASONIC:
        # The same mattress can be explicitly selected in Beyond Sleep.
        return None
    if (
        bed_type in {BED_TYPE_SWISS_SENSE, BED_TYPE_OCTO_INTELLIGENT_HOME, BED_TYPE_PMT}
        and detected.bed_type == BED_TYPE_OCTO
    ):
        # The Star2 receiver these apps drive is detected as Octo.
        return None
    if bed_type == BED_TYPE_DIAMOND_MATTRESS and diamond_mattress.matches_name(info.name):
        # Many Richmat receivers share this name, and nothing on them names the app.
        return None
    if bed_type == BED_TYPE_LACLOUD_PHARAOH and lacloud_pharaoh.matches_name(info.name):
        # Many OKIN beds share this name, and nothing on them names the app.
        return None
    if bed_type == BED_TYPE_SIMMONS_PLUS and detected.bed_type == BED_TYPE_KEESON:
        # SIMMONS+ lists names that detection reads as generic Keeson.
        return None
    if (
        bed_type in {BED_TYPE_INNOVA_SLEEP, BED_TYPE_M_MOTION}
        and detected.bed_type == BED_TYPE_JIECANG
    ):
        # The app's receiver only shows the service it shares with Jiecang beds.
        return None
    if bed_type in (BED_TYPE_PURPLE_POWERBASE, BED_TYPE_SKYE_NIGHTSTAND) and (
        detected.bed_type in (BED_TYPE_REVERIE, BED_TYPE_REVERIE_NIGHTSTAND, BED_TYPE_REVERIE_REMOTE)
    ):
        # Both iPhone apps drive both Reverie modules, which detection names after Reverie's.
        return None
    if bed_type in _APP_HINTS and bed_type in (detected.ambiguous_types or ()):
        return None  # The user's explicit companion app resolves this shared identity.
    if bed_type == detected.bed_type == BED_TYPE_OCTO:
        # A shared receiver cannot question an explicitly selected OCTO app.
        detected.ambiguous_types = [
            choice for choice in detected.ambiguous_types or () if choice != BED_TYPE_COSYWORLD
        ] or None
    detected.ambiguous_types = [
        choice for choice in detected.ambiguous_types or () if choice not in _APP_HINTS
    ] or None
    if detected.bed_type not in SUPPORTED_BED_TYPES or detected.confidence < 0.6:
        return None
    assert detected.bed_type is not None
    if bed_type == detected.bed_type:
        keeson_variant = variant if isinstance(variant, str) else VARIANT_AUTO
        if (
            bed_type == BED_TYPE_KEESON
            and keeson_variant in (get_variants_for_bed_type(bed_type) or {})
            and current == bed_type
        ):
            observed = _keeson_observed_variant(info.name, detected)
            # Shared names cannot distinguish explicitly selected app layouts,
            # including apps configured through the protocol-variant selector.
            generic_variant = keeson_variant in (
                KEESON_VARIANT_BASE,
                KEESON_VARIANT_JSON,
                KEESON_VARIANT_KSBT,
                KEESON_VARIANT_KSBT_CR,
                KEESON_VARIANT_KSBT04C,
                KEESON_VARIANT_SINO,
            )
            if keeson_variant == VARIANT_AUTO:
                # Auto finds every observed route but these, which only the name shows.
                if observed in (KEESON_VARIANT_ERGOMOTION, KEESON_VARIANT_OKIN):
                    # Before schema 5.14 this suggested the folded bed type and its apps.
                    apps = advertised_apps(detected.signals)
                    kind = "profile_ambiguous" if apps else "profile_mismatch"
                    return _variant_review(
                        bed_type,
                        keeson_variant,
                        observed,
                        tuple(
                            _route_rule(kind, bed_type, variant, (folded, *apps))
                            for folded in _folded_detection(detected)
                        ),
                    )
            elif (
                observed is not None
                and observed != keeson_variant
                and (generic_variant or observed == KEESON_VARIANT_JSON)
            ):
                return _variant_review(bed_type, keeson_variant, observed)
        if (
            bed_type == BED_TYPE_OCTO
            and variant == OCTO_VARIANT_STANDARD
            and "uuid:octo_star2" in detected.signals
        ):
            return _variant_review(bed_type, OCTO_VARIANT_STANDARD, OCTO_VARIANT_STAR2)
    # A bare shared service is not enough to question a configured bed. Name,
    # manufacturer or a high-confidence dedicated signature must corroborate it.
    receiver_ambiguities = set(detected.ambiguous_types or ()) - {
        BED_TYPE_BEDTECH_BED_CONTROL,
        BED_TYPE_BEST_MATTRESS_POWER,
        BED_TYPE_RICHMAT_EASY_REST,
        BED_TYPE_MLILY, BED_TYPE_HJBED, BED_TYPE_GOODVIBE, BED_TYPE_GALAXY, *RICHMAT_REMOTE_APPS, "bobpowerbase",
        BED_TYPE_ESHINE_OKIN, BED_TYPE_RICHMAT_CLASSIC_APPS,
        BED_TYPE_RESIDENT, BED_TYPE_MLINE, BED_TYPE_YAMADA, BED_TYPE_COMFORT_ENHANCEMENT3, BED_TYPE_ORMATEK_SMARTBED,
        BED_TYPE_N32_MOTION_BED, BED_TYPE_BETTERLIVING2, BED_TYPE_OKIMIKI,
        "sven", "roewa", "kingkoil", "konfurt", BED_TYPE_SOMOS, BED_TYPE_LIKIMIO, "sleeptime", "sleeptone", "saatva", "flexx_motion", "dreamsense", "muuegm", "thrivesleep", "super_colchones",
        BED_TYPE_RICHMAT_APP, BED_TYPE_RICHMAT_APP_SLEEP,
    }
    if detected.bed_type != BED_TYPE_OCTO:
        # FFE0 offers an app choice, not competing evidence for another receiver.
        receiver_ambiguities.discard(BED_TYPE_COSYWORLD)
    if (detected.confidence < 0.9 or receiver_ambiguities) and not any(
        signal.startswith(("name:", "manufacturer", "mac:"))
        and signal not in (
            "name:best_mattress_power_app_candidate",
            "name:mlily_app_candidate", "name:hjbed_app_candidate", "name:goodvibe_app_candidate", "name:galaxy_app_candidate",
            *(f"name:{app}_app_candidate" for app in RICHMAT_REMOTE_APPS),
            "name:bobpowerbase_app_candidate", "name:flexx_motion_app_candidate", "name:dreamsense_app_candidate", "name:likimio_app_candidate", "name:muuegm_app_candidate", "name:super_colchones_app_candidate", "name:thrivesleep_app_candidate",
            "name:nordic_ergo_app_candidate", "name:xpbase_app_candidate", "name:gmmotors_302_app_candidate",
            "name:eshine_okin_app_candidate", "name:richmat_classic_app_candidate",
            RICHMAT_BLBM_APP_CANDIDATE,
            "name:sleeptime_app_candidate", "hint:sleeptone_app_candidate", "name:resident_app_candidate", "name:mline_app_candidate", "name:yamada_app_candidate",
            "name:n32_app_candidate", "name:betterliving2_app_candidate", "name:okimiki_app_candidate",
            "name:richmat_app_candidate", "name:richmat_sleep_candidate", "name:simmons_blue_app_candidate",
            "name:dorsal_app_candidate", "name:enso2_app_candidate", "name:moodbase_app_candidate",
        )
        for signal in detected.signals
    ):
        return None
    matches = {detected.bed_type, *(detected.ambiguous_types or ())}
    observed_variant = variant if bed_type == detected.bed_type else VARIANT_AUTO
    if detected.bed_type == BED_TYPE_KEESON and observed_variant in (None, "", VARIANT_AUTO):
        observed_variant = (
            _keeson_observed_variant(info.name, detected) or KEESON_VARIANT_BASE
        )
    apps = [
        *related_app_choices(detected.bed_type, observed_variant),
        *advertised_apps(detected.signals),
    ]
    # Shared receiver names cannot identify which of these apps the user chose.
    receiver_apps = set(apps) - {
        BED_TYPE_DOCTOR_SLEEP,
        BED_TYPE_RICHMAT_THOMAS,
        BED_TYPE_POSH_LAVISH,
        BED_TYPE_RMBED,
        BED_TYPE_RM_SMART_BED,
        BED_TYPE_FAFACASA,
    }
    if current in apps or (current != bed_type and bed_type in matches):
        # An explicitly selected app already resolves this generic identity.
        return None
    if bed_type in matches and bed_type != detected.bed_type:
        return None  # Detection explicitly accepts the selected alternative.
    # App-name hints offer an opt-in choice, not a competing receiver signature.
    # Keep an already selected app above; assess other profiles by receiver evidence.
    matches = {detected.bed_type, *receiver_ambiguities}
    remote_choices: set[str] = set()
    if (
        bed_type == detected.bed_type == BED_TYPE_RICHMAT
        and detect_richmat_remote_from_name(info.name) == "qrrm"
        and str(data.get(CONF_RICHMAT_REMOTE) or RICHMAT_REMOTE_AUTO).lower()
        in {RICHMAT_REMOTE_AUTO, "qrrm"}
    ):
        # QRRM identifies no layout. #194, #504 and #695 confirm these existing
        # surfaces on QRRM receivers; ask the user to compare physical controls.
        remote_choices = {
            f"{_REMOTE_PREFIX}{RICHMAT_REMOTE_BT6500}",
            f"{_REMOTE_PREFIX}{RICHMAT_REMOTE_GGRM}",
            f"{_REMOTE_PREFIX}{RICHMAT_REMOTE_LP_QRRM}",
        }
    choices = tuple(
        sorted(
            choice
            for choice in {*matches, *receiver_apps, *remote_choices}
            if choice != current
            and choice != bed_type
            and (
                choice in SUPPORTED_BED_TYPES
                or choice in remote_choices
                or any(choice == f"{bed}:{app}" for bed, app in APP_VARIANT_CHOICES)
            )
        )
    )
    if not choices:
        return None
    suggested = (
        detected.bed_type
        if bed_type != detected.bed_type
        and detected.confidence >= 0.9
        and not receiver_ambiguities
        and not detected.requires_characteristic_check
        and not apps
        else None
    )
    kind = "profile_mismatch" if suggested else "profile_ambiguous"
    folded_detection = _folded_detection(detected)
    rules = [
        _route_rule(kind, earlier[0], variant, earlier[1:])
        for earlier in product(
            (bed_type, *_EARLIER_NAMES.get(bed_type, ())),
            *(
                (
                    name,
                    *_EARLIER_NAMES.get(name, ()),
                    *(folded_detection if name == detected.bed_type else ()),
                )
                for name in choices
            ),
        )
    ]
    # A decision saved on a bed type schema 5.14 folded into this route, which
    # stored no variant of its own.
    rules += [
        _route_rule(kind, folded, VARIANT_AUTO if target_variant else variant, choices)
        for folded, (target, target_variant) in FOLDED_BED_TYPES.items()
        if target == bed_type and target_variant in (None, variant)
    ]
    return Recommendation(
        rules[0],
        current,
        suggested,
        choices,
        kind,
        tuple(rules[1:]),
        detected.variant if suggested else None,
    )


# Detection signals whose bed type schema 5.14 folded into the route detection
# now returns for them.
_FOLDED_DETECTIONS: Final = {
    "name:ergomotion": "ergomotion",
    "name:okin_ffe": "okin_ffe",
    "uuid:comfort_motion": "comfort_motion",
    "uuid:comfort_motion_lierda3": "comfort_motion",
}

# What a route was saved as before a schema step renamed it. A decision saved
# under the earlier name still answers the same recommendation.
_EARLIER_NAMES: Final[dict[str, tuple[str, ...]]] = {
    "smartbed": ("okin_cb24",),
    "qplus_app": ("sbi",),
    "serta_mp_remote": ("serta",),
    **{route: (retired,) for retired, route in RETIRED_BED_TYPES.items()},
}


def _route_rule(kind: str, bed_type: str, variant: object, choices: Iterable[str]) -> str:
    """Return a rule id: it changes only with the route, its variant or the choices."""
    identity = repr((kind, bed_type, variant or VARIANT_AUTO, tuple(sorted(choices)))).encode()
    return f"{kind}_{sha256(identity).hexdigest()[:20]}"


@callback
def has_profile_assessment(hass: HomeAssistant, entry_id: str) -> bool:
    """Avoid a duplicate upgrade notice, including after keeping this assessment."""
    relevant = [
        watch
        for watch in _watches(hass).values()
        if watch.entry.entry_id == entry_id
        and (watch.side is None or get_child(watch.entry.data, watch.side) is not None)
        and watch.upgrade_review_key is not None
    ]
    return bool(relevant) and all(
        (
            watch.recommendation is not None
            and not watch.answered(watch.recommendation)
            and watch._covers_upgrade_review
        )
        or any(watch.dismissed.get(key) for key in _upgrade_review_keys(watch.profile_data))
        for watch in relevant
    )


def _upgrade_review_key(data: Mapping[str, object]) -> str | None:
    """Identify the upgrade review an explicit decision also confirms."""
    return next(iter(_upgrade_review_keys(data)), None)


def _upgrade_review_keys(data: Mapping[str, object]) -> tuple[str, ...]:
    """Return the upgrade review's key, then the keys it had under earlier route names."""
    bed_type, variant = data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT)
    if profile_review_mark({CONF_BED_TYPE: bed_type, CONF_PROTOCOL_VARIANT: variant}) is None:
        return ()
    choices = tuple(sorted(related_app_choices(bed_type, variant)))
    return tuple(
        f"upgrade_review_{sha256(repr((mark, choices)).encode()).hexdigest()[:20]}"
        for name in (bed_type, *_EARLIER_NAMES.get(str(bed_type), ()))
        if (mark := profile_review_mark({CONF_BED_TYPE: name, CONF_PROTOCOL_VARIANT: variant}))
    )


def _watches(hass: HomeAssistant) -> dict[str, ProfileRecommendationWatch]:
    return hass.data.setdefault(_WATCHES, {})


class ProfileRecommendationWatch:
    """Observe one physical bed and retain its explicit dismissal decisions."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        coordinator: AdjustableBedCoordinator,
        side: str | None,
        dismissed: dict[str, Any],
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self.side = side
        self.issue_id = f"{ISSUE_PREFIX}{entry.entry_id}_{side or 'standalone'}"
        self.dismissed = dismissed
        self.recommendation: Recommendation | None = None
        self._protocol_state: Mapping[str, object] = {}
        self._last_evidence: object = None
        self._observed_name = ""
        self._last_info: bluetooth.BluetoothServiceInfoBleak | None = None
        self._covers_upgrade_review = False
        self.review_flow_id: str | None = None
        self.review_recommendation: Recommendation | None = None
        self.review_profile: dict[str, str] | None = None

    @property
    def profile_data(self) -> Mapping[str, object]:
        """Return this physical bed's effective configuration."""
        return (
            effective_child_data(self.entry.data, self.side, self.entry.options)
            if self.side is not None
            else {**self.entry.data, **self.entry.options}
        )

    @property
    def upgrade_review_key(self) -> str | None:
        return _upgrade_review_key(self.profile_data)

    def answered(self, recommendation: Recommendation) -> bool:
        """Whether a decision was saved for this recommendation, under any name it had."""
        return any(
            self.dismissed.get(rule)
            for rule in (recommendation.rule, *recommendation.earlier_rules)
        )

    @callback
    def refresh(self, info: bluetooth.BluetoothServiceInfoBleak | None = None) -> None:
        """Re-evaluate observed evidence without reading or writing the bed."""
        if info is None:
            info = bluetooth.async_last_service_info(
                self.hass, self.coordinator.address, connectable=True
            )
            if info is None:
                info = self._last_info
        if info is not None and info.address.upper() == self.coordinator.address.upper():
            self._last_info = info
        if self.side is not None and get_child(self.entry.data, self.side) is None:
            self.recommendation = None
            self._last_evidence = None
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return
        data = self.profile_data
        self._observed_name = (info.name if info is not None else None) or self.coordinator.address
        # Keep observations over an idle disconnect; an offline capability
        # controller has not read the manufacturer. A later connection replaces
        # this evidence even when its manufacturer read fails or changes.
        controller = self.coordinator.controller
        if controller is not None and self.coordinator.is_connected:
            self._protocol_state = controller.protocol_diagnostics
        evidence = (
            data.get(CONF_BED_TYPE),
            data.get(CONF_PROTOCOL_VARIANT),
            data.get(CONF_RICHMAT_REMOTE),
            data.get(CONF_ADDRESS),
            (
                info.address,
                info.name,
                tuple(info.service_uuids or ()),
                dict(info.manufacturer_data or {}),
                dict(info.service_data or {}),
            )
            if info is not None
            else None,
            dict(self._protocol_state),
        )
        # Detection logs its matches. Do not re-run it for RSSI-only updates or
        # repeated advertisements, and do not use another side's cached identity.
        if evidence != self._last_evidence:
            self._last_evidence = evidence
            self.recommendation = (
                recommend_profile(data, info, self._protocol_state)
                if isinstance(data.get(CONF_ADDRESS), str)
                and str(data[CONF_ADDRESS]).upper() == self.coordinator.address.upper()
                and info is not None
                and info.address.upper() == self.coordinator.address.upper()
                else None
            )
            self._covers_upgrade_review = (
                self.recommendation is not None
                and self.upgrade_review_key is not None
                and covers_profile_review(
                    self.hass, data, self.recommendation.choices, info=self._last_info
                )
            )
        recommendation = self.recommendation
        if has_profile_assessment(self.hass, self.entry.entry_id):
            async_clear_profile_review_issue(self.hass, self.entry.entry_id)
        else:
            async_refresh_profile_review_issue(self.hass, self.entry)
        if (
            recommendation is None
            or self.answered(recommendation)
            # Keep on the app review already answered every choice offered here.
            or (
                bool(recommendation.choices)
                and set(recommendation.choices) <= kept_profile_choices(self.entry.data)
            )
        ):
            ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
            return
        current = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if (
            current is not None
            and current.dismissed_version
            and (current.data or {}).get("rule") != recommendation.rule
        ):
            # A new rule cannot inherit a native Ignore still being saved for the old rule.
            ir.async_ignore_issue(self.hass, DOMAIN, self.issue_id, False)
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self.issue_id,
            config_entry_id=self.entry.entry_id,
            is_fixable=True,
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=recommendation.translation_key,
            translation_placeholders=self.placeholders(),
            data={"rule": recommendation.rule},
        )

    def placeholders(self) -> dict[str, str]:
        """Name the physical side rather than implying the whole pair should switch."""
        assert self.recommendation is not None
        return {
            "name": self.entry.title,
            "target": f"{self.entry.title} ({self.side})" if self.side else self.entry.title,
            "side": self.side or "",
            "address": self.coordinator.address,
            "bluetooth_name": self._observed_name,
            "current": _recommendation_label(self.recommendation.current),
            "suggested": choice_label(self.recommendation.suggested)
            if self.recommendation.suggested
            else "",
            "choices": "\n".join(
                f"- {_recommendation_label(choice)}" for choice in self.recommendation.choices
            ),
            "pair_action": "Separate into two beds" if self.side else "Remove Left, Right and Both controls",
            "processor_guide_url": (
                "https://github.com/kristofferR/ha-adjustable-bed/blob/main/docs/beds/sleeptracker.md"
            ),
        }

    async def async_keep(
        self, recommendation: Recommendation, *, source: Literal["keep", "ignore"] = "keep"
    ) -> None:
        """Persist the exact recommendation before closing its notice."""
        await self.async_record_decision(
            recommendation, source=source, selected_data=self.profile_data
        )
        self.refresh()

    async def async_record_decision(
        self,
        recommendation: Recommendation,
        *,
        source: Literal["keep", "ignore", "configure"],
        selected_data: Mapping[str, object],
        previous_profile: dict[str, str] | None = None,
        confirmed_rules: tuple[str, ...] = (),
        defer_on_error: bool = False,
    ) -> None:
        """Retain the original suggestion even when the new profile needs no notice."""
        previous = (
            previous_profile
            if previous_profile is not None
            else profile_selection(self.profile_data)
        )
        selected = profile_selection(selected_data)
        rules = [recommendation.rule, *confirmed_rules]
        if (key := _upgrade_review_key(selected_data)) is not None and covers_profile_review(
            self.hass, selected_data, recommendation.choices, info=self._last_info
        ):
            rules.append(key)
        self.dismissed = await async_record_profile_decision(
            self.hass,
            self.coordinator.address,
            {
                "decided_at": decision_timestamp(),
                "decision": "accepted" if selected != previous else "dismissed",
                "source": source,
                "rule": recommendation.rule,
                "current": recommendation.current,
                "suggested": recommendation.suggested,
                "choices": list(recommendation.choices),
                "previous_profile": previous,
                "selected_profile": selected,
            },
            rules,
            defer_on_error=defer_on_error,
        )

    @callback
    def seen(self, info: bluetooth.BluetoothServiceInfoBleak, _: bluetooth.BluetoothChange) -> None:
        self.refresh(info)

    @callback
    def connected(self, connected: bool) -> None:
        if connected:
            self.refresh()

    async def async_issue_updated(self, event: Event[ir.EventIssueRegistryUpdatedData]) -> None:
        """HA's Ignore action also means keep, including across future HA versions."""
        if event.data["domain"] != DOMAIN or event.data["issue_id"] != self.issue_id:
            return
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        if issue is not None and issue.dismissed_version and self.recommendation is not None:
            try:
                await self.async_keep(self.recommendation, source="ignore")
            except OSError:
                _LOGGER.warning(
                    "Unable to save ignored profile recommendation; restoring notice", exc_info=True
                )
                # HA ignored the issue before firing this event. Undo that state
                # so the user can retry; Keep already exposes a retry form.
                if ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id) is not None:
                    ir.async_ignore_issue(self.hass, DOMAIN, self.issue_id, False)

    @callback
    def unload(self) -> None:
        _watches(self.hass).pop(self.issue_id, None)
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)


async def async_watch_profile_recommendations(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinators: Iterable[tuple[str | None, AdjustableBedCoordinator]],
) -> None:
    """Check after setup and on normal connections or passive advertisements."""
    watches: list[ProfileRecommendationWatch] = []
    for side, coordinator in coordinators:
        decisions = await app_state_store(hass, coordinator.address).async_slot(_SLOT)
        watch = ProfileRecommendationWatch(hass, entry, coordinator, side, decisions)
        _watches(hass)[watch.issue_id] = watch
        watches.append(watch)
    for watch in watches:
        coordinator = watch.coordinator
        entry.async_on_unload(watch.unload)
        entry.async_on_unload(coordinator.register_connection_state_callback(watch.connected))
        entry.async_on_unload(
            bluetooth.async_register_callback(
                hass,
                watch.seen,
                bluetooth.BluetoothCallbackMatcher(address=coordinator.address),
                bluetooth.BluetoothScanningMode.PASSIVE,
            )
        )
        entry.async_on_unload(
            hass.bus.async_listen(
                ir.EVENT_REPAIRS_ISSUE_REGISTRY_UPDATED, watch.async_issue_updated
            )
        )
        watch.refresh()


async def async_confirm_profile_review(
    hass: HomeAssistant, entry: ConfigEntry, flow_id: str, data: Mapping[str, object]
) -> None:
    """A saved Repairs handoff confirms the selected route, including ambiguity.

    Cancellation never reaches this hook. Keep dismissal separate from options
    so no confirmation flag leaks into paired-side configuration.
    """
    for watch in tuple(_watches(hass).values()):
        if (
            watch.entry is not entry
            or watch.review_flow_id != flow_id
            or watch.side is not None
            or watch.review_recommendation is None
            or watch.review_profile is None
            or not isinstance(data.get(CONF_ADDRESS), str)
            or str(data[CONF_ADDRESS]).upper() != watch.coordinator.address.upper()
        ):
            continue
        # Reassess the original selectors before confirming a rule for the new
        # selection. Later passive evidence must not dismiss an unseen notice.
        reviewed = recommend_profile(watch.review_profile, watch._last_info, watch._protocol_state)
        recommendation = (
            recommend_profile(
                data,
                watch._last_info,
                watch._protocol_state
                if data.get(CONF_BED_TYPE) == watch.review_profile.get(CONF_BED_TYPE)
                else {},
            )
            if reviewed == watch.review_recommendation
            else None
        )
        await watch.async_record_decision(
            watch.review_recommendation,
            source="configure",
            selected_data=data,
            previous_profile=watch.review_profile,
            confirmed_rules=(recommendation.rule,) if recommendation is not None else (),
            defer_on_error=True,
        )


async def async_keep_reviewed_profile(hass: HomeAssistant, entry: ConfigEntry, flow_id: str) -> None:
    """A Keep answered in the guided change a review opened keeps the current profile."""
    for watch in tuple(_watches(hass).values()):
        if watch.entry is not entry or watch.review_flow_id != flow_id:
            continue
        recommendation = watch.review_recommendation
        watch.review_flow_id = None
        watch.review_recommendation = None
        watch.review_profile = None
        if recommendation is not None and recommendation == watch.recommendation:
            try:
                await watch.async_keep(recommendation)
            except OSError:
                # The notice stays, so Keep in the repair can retry.
                _LOGGER.warning("Unable to save the kept profile recommendation", exc_info=True)


@callback
def async_complete_profile_review(hass: HomeAssistant, entry: ConfigEntry, flow_id: str) -> None:
    """Retire the notice even when an unchanged save fires no update listener."""
    for watch in tuple(_watches(hass).values()):
        if watch.entry is entry and watch.review_flow_id == flow_id:
            watch.review_flow_id = None
            watch.review_recommendation = None
            watch.review_profile = None
            watch.refresh()


def _reviews_within_guided_family(
    entry_data: Mapping[str, Any], recommendation: Recommendation
) -> bool:
    """Return True when every candidate stays in the entry's guided family.

    Such a review runs the family's question in Reconfigure, as the app review
    does, even without one suggested app.
    """
    family = managed_family(entry_data)
    if family is None or recommendation.rule == _TEMPUR_PROCESSOR_RULE:
        return False
    candidates = (recommendation.suggested,) if recommendation.suggested else recommendation.choices
    return bool(candidates) and all(
        not choice.startswith(_REMOTE_PREFIX)
        and choice.partition(":")[0] in family.managed
        for choice in candidates
    )


class ProfileRecommendationRepairFlow(RepairsFlow):
    """Review a suggestion; options owns validation and the final confirmation."""

    def __init__(self, issue_id: str, rule: str) -> None:
        self._issue_id = issue_id
        self._rule = rule

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        watch = _watches(self.hass).get(self._issue_id)
        if watch is None:
            return self.async_abort(reason="recommendation_changed")
        watch.refresh()
        recommendation = watch.recommendation
        if (
            recommendation is None
            or recommendation.rule != self._rule
            or watch.answered(recommendation)
        ):
            return self.async_abort(reason="recommendation_changed")
        action = (user_input or {}).get("action")
        errors: dict[str, str] = {}
        guided = _reviews_within_guided_family(watch.entry.data, recommendation)
        if action == "keep":
            try:
                await watch.async_keep(recommendation)
            except OSError:
                errors["base"] = "save_failed"
            else:
                return self.async_create_entry(title="", data={})
        elif action == "review":
            if recommendation.rule == _TEMPUR_PROCESSOR_RULE:
                return self.async_show_form(
                    step_id="processor",
                    description_placeholders=watch.placeholders(),
                )
            candidates = (
                (recommendation.suggested,)
                if recommendation.suggested
                else recommendation.choices
            )
            if guided or (
                not is_paired(watch.entry.data)
                and any(not choice.startswith(_REMOTE_PREFIX) for choice in candidates)
            ):
                # An app, bed type or route is chosen, checked and reviewed in
                # Reconfigure, with a single suggestion preselected.
                return await self._async_start_guided_change(watch, recommendation)
            if is_paired(watch.entry.data):
                # Existing per-side profile restrictions require an explicit split.
                # Open the menu; never split or change either side from this repair.
                result = await self.hass.config_entries.options.async_init(watch.entry.entry_id)
            else:
                # A remote setting, or nothing to choose, is checked in
                # Configure; saving it answers the review.
                manager = self.hass.config_entries.options
                original_data, original_options = watch.entry.data, watch.entry.options
                result = await manager.async_init(watch.entry.entry_id)
                if result.get("type") not in (FlowResultType.FORM, FlowResultType.MENU):
                    return self.async_abort(reason="recommendation_changed")
                flow_id = result["flow_id"]
                try:
                    result = await manager.async_configure(flow_id, {"next_step_id": "settings"})
                    watch.refresh()
                    if (
                        _watches(self.hass).get(self._issue_id) is not watch
                        or watch.entry.data != original_data
                        or watch.entry.options != original_options
                        or watch.recommendation != recommendation
                        or watch.answered(recommendation)
                    ):
                        manager.async_abort(flow_id)
                        return self.async_abort(reason="recommendation_changed")
                except BaseException:
                    try:
                        manager.async_abort(flow_id)
                    except UnknownFlow:
                        pass
                    raise
            if result.get("type") in (FlowResultType.FORM, FlowResultType.MENU):
                watch.review_flow_id = result["flow_id"]
                watch.review_recommendation = recommendation
                watch.review_profile = profile_selection(watch.profile_data)
                return self.async_abort(
                    reason="review_started", next_flow=(FlowType.OPTIONS_FLOW, result["flow_id"])
                )
            return self.async_abort(reason="recommendation_changed")
        return self.async_show_form(
            step_id="managed" if guided else "paired" if is_paired(watch.entry.data) else "init",
            description_placeholders=watch.placeholders(),
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required("action"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=["review", "keep"],
                            translation_key=(
                                "tempur_processor_action"
                                if recommendation.rule == _TEMPUR_PROCESSOR_RULE
                                else "profile_recommendation_action"
                            ),
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_paired(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_init(user_input)

    async def async_step_managed(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        return await self.async_step_init(user_input)

    async def _async_start_guided_change(
        self, watch: ProfileRecommendationWatch, recommendation: Recommendation
    ) -> RepairsFlowResult:
        """Open Reconfigure, with the suggested app preselected where it names one.

        The notice stays until Reconfigure saves a change or keeps the profile.
        """
        result = await self.hass.config_entries.flow.async_init(
            DOMAIN,
            context=reconfigure_context(
                watch.entry,
                recommendation.suggested
                if recommendation.suggested
                and not recommendation.suggested.startswith(_REMOTE_PREFIX)
                else None,
                recommendation.suggested_variant,
            ),
        )
        if result.get("type") is not FlowResultType.FORM:
            return self.async_abort(reason="recommendation_changed")
        watch.review_flow_id = result["flow_id"]
        watch.review_recommendation = recommendation
        watch.review_profile = profile_selection(watch.profile_data)
        return self.async_abort(
            reason="guided_change_started", next_flow=(FlowType.CONFIG_FLOW, result["flow_id"])
        )

    async def async_step_processor(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Acknowledge setup guidance, without claiming the processor was added."""
        return await self.async_step_init(
            {"action": "keep" if user_input is not None else "review"}
        )
