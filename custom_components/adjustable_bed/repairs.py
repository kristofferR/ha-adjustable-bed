"""Repair issues and fix flows for the Adjustable Bed integration.

Surfaces the Dual Bed combine suggestion and a guided fix for the
``pairing_required`` issue. The latter walks the user through putting the base
into Bluetooth pairing mode, follows the controller-specific connection/bond
ordering, keeping native/authenticated bond proof separate from completed
pairing attempts. It also offers to replace a bond this host is still
holding but the bed no longer honours, whenever the evidence points at the
host.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult, repairs_flow_manager
from homeassistant.config_entries import SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, Event, HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.issue_registry import (
    IssueSeverity,
    async_create_issue,
    async_delete_issue,
)
from homeassistant.helpers.issue_registry import async_get as async_get_issue_registry
from homeassistant.helpers.translation import async_get_translations

from .adapter import get_discovered_service_info
from .address_lock import async_get_connect_lock
from .ble_auth import is_ble_authentication_error
from .bluetooth_transport import (
    TransportClass,
    async_clear_proxy_gatt_cache,
    async_path_for_source,
    client_source,
)
from .bond_recovery import (
    RecoveryEligibility,
    RecoveryOffer,
    async_recover_local_bond,
    async_recovery_offer,
    evidence_is_proxy_auth_failure,
    recovery_context,
)
from .bond_verification import (
    CONF_BLE_BOND_CONTEXT,
    BondEvidence,
    BondOwner,
    BondVerificationStatus,
    async_verify_authenticated_access,
    async_verify_native_bond,
    bond_context_matches,
    build_bond_context,
    has_evidence_backed_verifier,
    native_bond_context_matches,
)
from .combine_suggestion import async_dismiss, async_is_dismissed, normalize_addresses
from .const import (
    ADAPTER_AUTO,
    BED_TYPE_VIBRADORM_APP,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ATTEMPTED_SOURCE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_BLE_BOND_MARKER_UNRELIABLE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    CONF_SIDE,
    CONF_VIBRADORM_APP_PROFILE,
    DEVICE_INFO_CHARS,
    DOMAIN,
    PAIR_SIDES,
    RUNTIME_BOND_KEYS,
    grants_one_connection_per_pairing_window,
    requires_pairing_after_service_discovery,
    uses_route_native_bond,
)
from .pairing import (
    effective_child_data,
    is_paired,
    iter_children,
    with_updated_child,
)
from .pairing_candidates import (
    active_pairing_candidates,
    build_pair_selection_schema,
)
from .runtime_data import loaded_runtime
from .setup_operation import (
    BluetoothOperationMixin,
    OperationOutcome,
    OperationResult,
    SetupAction,
)
from .unsupported import (
    PAIRING_HELP_URL,
    PROXY_PAIRING_RECOVERY_URL,
    SETUP_BY_MODEL_URL,
    create_pairing_required_issue,
    defer_pairing_issue_deletion,
    delete_pairing_required_issue,
)

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

_LOGGER = logging.getLogger(__name__)

COMBINE_BEDS_ISSUE_ID = "combine_two_beds"


@callback
def async_refresh_combine_beds_issue(hass: HomeAssistant) -> None:
    """Create or clear the Dual Bed suggestion from current entry state."""
    candidates = active_pairing_candidates(hass)
    if len(candidates) < 2:
        # A bed still setting up or retrying may load as a candidate. Deleting
        # the issue now would drop a dismissal, and beds set up after startup.
        if not any(
            entry.disabled_by is None
            and entry.state in (ConfigEntryState.SETUP_IN_PROGRESS, ConfigEntryState.SETUP_RETRY)
            for entry in hass.config_entries.async_entries(DOMAIN)
        ):
            async_delete_issue(hass, DOMAIN, COMBINE_BEDS_ISSUE_ID)
        return

    addresses = [entry.data[CONF_ADDRESS] for entry in candidates]
    if async_is_dismissed(hass, addresses):
        # The user has said these are separate beds. Asking again about the
        # same beds or a remaining subset would make the answer meaningless.
        async_delete_issue(hass, DOMAIN, COMBINE_BEDS_ISSUE_ID)
        return

    async_create_issue(
        hass,
        DOMAIN,
        COMBINE_BEDS_ISSUE_ID,
        is_fixable=True,
        is_persistent=True,
        severity=IssueSeverity.WARNING,
        translation_key="combine_two_beds",
        data={"entry_count": len(candidates)},
    )


@callback
def async_setup_combine_beds_issue(hass: HomeAssistant) -> None:
    """Reconcile the suggestion once startup entry loading has settled.

    A persistent issue retains the user's dismissed state across restarts. Do
    not delete it while config entries are only temporarily not loaded during
    startup, because recreating it would make a dismissed suggestion nag again.
    """
    if hass.state is CoreState.running:
        async_refresh_combine_beds_issue(hass)
        return

    @callback
    def refresh_after_start(_: Event) -> None:
        async_refresh_combine_beds_issue(hass)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, refresh_after_start)


@callback
def async_track_combine_beds_issue(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Refresh the suggestion whenever this entry changes lifecycle state."""

    @callback
    def refresh() -> None:
        if hass.state is CoreState.running:
            async_refresh_combine_beds_issue(hass)

    entry.async_on_unload(entry.async_on_state_change(refresh))
    refresh()


OCTO_PIN_ISSUE_PREFIX = "octo_pin_required_"


class OctoPinRepairFlow(RepairsFlow):
    """Save the PIN a locked Octo receiver asks for, on the entry or its side."""

    def __init__(self, entry_id: str, address: str) -> None:
        self._entry_id = entry_id
        self._address = address.upper()

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Ask for the PIN and save it where Configure keeps it."""
        from homeassistant.helpers.selector import (
            TextSelector,
            TextSelectorConfig,
            TextSelectorType,
        )

        from .const import (
            BED_TYPE_COSYWORLD,
            BED_TYPE_OCTO,
            CONF_BED_TYPE,
            CONF_OCTO_PIN,
            CONF_PROTOCOL_VARIANT,
            CONF_SIDE,
            OCTO_VARIANT_STAR2,
        )
        from .pairing import get_child, iter_children, with_updated_child
        from .validators import is_valid_octo_pin, normalize_octo_pin

        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_missing")
        side = next(
            (
                child.get(CONF_SIDE)
                for child in iter_children(entry.data)
                if str(child.get(CONF_ADDRESS, "")).upper() == self._address
            ),
            None,
        )
        if side is None and str(entry.data.get(CONF_ADDRESS, "")).upper() != self._address:
            # The receiver this repair named is no longer part of the entry.
            return self.async_abort(reason="entry_missing")
        target = get_child(entry.data, side) if side is not None else entry.data
        if (
            target is None
            or target.get(CONF_BED_TYPE) not in {BED_TYPE_OCTO, BED_TYPE_COSYWORLD}
            # Star2 receivers have no PIN.
            or (target.get(CONF_BED_TYPE) == BED_TYPE_OCTO
                and target.get(CONF_PROTOCOL_VARIANT) == OCTO_VARIANT_STAR2)
            or target.get(CONF_OCTO_PIN)
        ):
            # Configure saved a PIN, or the bed changed, since the repair opened.
            return self.async_abort(reason="pin_saved")
        errors: dict[str, str] = {}
        # RepairsFlowManager passes {"issue_id": ...} to the first step.
        if user_input is not None and CONF_OCTO_PIN in user_input:
            pin = normalize_octo_pin(user_input[CONF_OCTO_PIN])
            if not pin or not is_valid_octo_pin(pin):
                errors[CONF_OCTO_PIN] = "invalid_pin"
            else:
                data = (
                    with_updated_child(entry.data, side, {CONF_OCTO_PIN: pin})
                    if side is not None
                    else {**entry.data, CONF_OCTO_PIN: pin}
                )
                # The entry's update listener reloads it with the PIN.
                self.hass.config_entries.async_update_entry(entry, data=data)
                return self.async_create_entry(data={})
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_OCTO_PIN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
            description_placeholders={"name": entry.title},
        )


class CombineBedsRepairFlow(RepairsFlow):
    """Route a Repairs suggestion through the canonical pairing config flow."""

    def __init__(self) -> None:
        """Track the delegated config flow across validation retries."""
        self._pairing_flow_id: str | None = None
        self._candidate_addresses: frozenset[str] | None = None

    def _description_placeholders(
        self, candidates: list[ConfigEntry] | None = None
    ) -> dict[str, str]:
        """Describe active candidates without exposing addresses."""
        if candidates is None:
            candidates = active_pairing_candidates(self.hass)
        return {
            "count": str(len(candidates)),
            "names": ", ".join(entry.title for entry in candidates),
        }

    def _schema(self) -> vol.Schema:
        """Build ordered side assignments without any same-bed choices."""
        return build_pair_selection_schema(
            active_pairing_candidates(self.hass)
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Ask which of the two answers applies before showing any form.

        A fixable Repairs issue gets no Ignore action from Home Assistant, so
        without this the only exit for someone who owns two separate beds is to
        close the dialog, leaving the suggestion in Repairs forever.
        """
        # RepairsFlowManager passes its internal {"issue_id": ...} payload to
        # the init step. It is flow metadata, not a submitted side assignment.
        candidates = active_pairing_candidates(self.hass)
        if len(candidates) < 2:
            async_refresh_combine_beds_issue(self.hass)
            return self.async_abort(reason="not_enough_beds")

        self._candidate_addresses = normalize_addresses(
            entry.data[CONF_ADDRESS] for entry in candidates
        )
        return self.async_show_menu(
            step_id="init",
            menu_options=["pair_beds", "separate_beds"],
            description_placeholders=self._description_placeholders(candidates),
        )

    async def async_step_separate_beds(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Record that these beds are separate and stop suggesting them."""
        current_addresses = normalize_addresses(
            entry.data[CONF_ADDRESS]
            for entry in active_pairing_candidates(self.hass)
        )
        if (
            self._candidate_addresses is None
            or current_addresses != self._candidate_addresses
        ):
            async_refresh_combine_beds_issue(self.hass)
            return self.async_abort(reason="beds_changed")

        await async_dismiss(self.hass, self._candidate_addresses)
        async_refresh_combine_beds_issue(self.hass)
        return self.async_abort(reason="beds_are_separate")

    async def async_step_pair_beds(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Select sides and delegate validation/creation to the config flow."""
        if len(active_pairing_candidates(self.hass)) < 2:
            self._pairing_flow_id = None
            async_refresh_combine_beds_issue(self.hass)
            return self.async_abort(reason="not_enough_beds")

        if user_input is None:
            return self.async_show_form(
                step_id="pair_beds",
                data_schema=self._schema(),
                description_placeholders=self._description_placeholders(),
            )

        if self._pairing_flow_id is None:
            result = await self.hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_USER},
                data={CONF_ADDRESS: "pair_beds"},
            )
            if (
                result.get("type") is not FlowResultType.FORM
                or result.get("step_id") != "pair_beds"
            ):
                return self._abort_like(result)
            self._pairing_flow_id = result["flow_id"]

        result = await self.hass.config_entries.flow.async_configure(
            self._pairing_flow_id, user_input
        )
        if result.get("type") is FlowResultType.CREATE_ENTRY:
            self._pairing_flow_id = None
            return self.async_create_entry(title="", data={})
        if result.get("type") is FlowResultType.FORM:
            self._pairing_flow_id = (
                result.get("flow_id") or self._pairing_flow_id
            )
            return self.async_show_form(
                step_id="pair_beds",
                data_schema=result.get("data_schema") or self._schema(),
                errors=result.get("errors"),
                description_placeholders=self._description_placeholders(),
            )
        self._pairing_flow_id = None
        return self._abort_like(result)

    def _abort_like(self, result: Mapping[str, Any]) -> RepairsFlowResult:
        """End this flow as the pairing config flow ended.

        Keep its translation domain, so a reason Home Assistant owns, such as
        ``already_in_progress``, still resolves.
        """
        return self.async_abort(
            reason=result.get("reason") or "pairing_flow_failed",
            description_placeholders=result.get("description_placeholders"),
            translation_domain=result.get("translation_domain"),
        )


class PairingRequiredRepairFlow(BluetoothOperationMixin, RepairsFlow):
    """Guided flow to (re-)pair a bed that requires Bluetooth bonding.

    Two branches. The ordinary one puts the bed back into pairing mode and bonds
    it. The other replaces a bond this host is still holding but the bed no
    longer honours, and it is offered only when the evidence that raised this
    repair actually points at the host (issue #459).
    """

    def __init__(
        self,
        address: str,
        name: str,
        entry_id: str | None,
        issue_data: dict[str, Any] | None = None,
        evidence: BondEvidence | None = None,
    ) -> None:
        """Store the target bed details from the issue data."""
        self._address = address
        self._name = name
        self._entry_id = entry_id
        self._issue_data = dict(issue_data or {})
        # The same evidence as ``_issue_data``, already parsed. Kept so a repair
        # can record what the pre-repair state was without re-deriving it.
        self._evidence = evidence
        self._offer: RecoveryOffer | None = None
        self._result_shown = False
        self._retry_route_mismatch = False
        self._retry_pairing_not_supported = False
        # The proxy whose stale GATT cache the last attempt cleared (issue #660).
        self._retry_gatt_cache_source: str | None = None
        # Whether the last attempt's verification failed authentication outright.
        self._retry_auth_failed = False

    def _async_flow_manager(self) -> Any:
        """Repairs flows are driven by their own manager, not the config one."""
        return repairs_flow_manager(self.hass)

    def _entry(self) -> ConfigEntry | None:
        """Return the config entry this repair belongs to, if it still exists."""
        if self._entry_id is None:
            return None
        return self.hass.config_entries.async_get_entry(self._entry_id)

    def _target_side(self) -> str | None:
        """Return the combined-bed side owning this repair's exact address."""
        entry = self._entry()
        if entry is None or not is_paired(entry.data) or entry.data.get(CONF_ADDRESS):
            return None
        address = self._address.upper()
        children = iter_children(entry.data)
        matches = []
        for child in children:
            child_address = child.get(CONF_ADDRESS)
            if isinstance(child_address, str) and child_address.upper() == address:
                matches.append(child)
        if len(matches) != 1:
            return None
        side = matches[0].get(CONF_SIDE)
        if side not in PAIR_SIDES:
            return None
        side_matches = [
            child
            for child in children
            if child.get(CONF_SIDE) == side
        ]
        return side if len(side_matches) == 1 else None

    def _target_data(self) -> dict[str, Any]:
        """Return the standalone-equivalent data for the repair's one BLE link."""
        entry = self._entry()
        if entry is None:
            return {}
        side = self._target_side()
        if side is None:
            return dict(entry.data)
        return effective_child_data(entry.data, side, entry.options)

    def _target_coordinator(self) -> Any | None:
        """Return the coordinator that owns the target address and its locks."""
        entry = self._entry()
        if entry is None:
            return None
        coordinator = loaded_runtime(self.hass, entry.entry_id)
        side = self._target_side()
        if coordinator is None or side is None:
            return coordinator
        child_for_side = getattr(coordinator, "child_for_side", None)
        return child_for_side(side) if callable(child_for_side) else None

    def _persist_target_bond_data(
        self,
        target_data: dict[str, Any],
        *,
        claim_internal_update: bool = False,
    ) -> bool:
        """Persist only this address's runtime bond state.

        A combined pair stores these keys on its child descriptor. Ordinary and
        single-address entries keep them at the top level. Returning whether a
        write occurred lets one-connection paths avoid restating an unchanged
        owner and triggering a needless reload.
        """
        entry = self._entry()
        if entry is None:
            return False
        current = self._target_data()
        if all(current.get(key) == target_data.get(key) for key in RUNTIME_BOND_KEYS):
            return False

        side = self._target_side()
        if side is None:
            new_entry_data = dict(entry.data)
            for key in RUNTIME_BOND_KEYS:
                if key in target_data:
                    new_entry_data[key] = target_data[key]
                else:
                    new_entry_data.pop(key, None)
        else:
            patch: dict[str, Any] = {
                key: target_data[key]
                for key in RUNTIME_BOND_KEYS
                if key in target_data
            }
            remove = {
                key for key in RUNTIME_BOND_KEYS if key not in target_data
            }
            new_entry_data = with_updated_child(
                entry.data,
                side,
                patch,
                remove=remove,
            )

        coordinator = self._target_coordinator()
        claim = getattr(coordinator, "begin_internal_bond_update", None)
        if claim_internal_update and callable(claim):
            claim(
                bool(target_data.get(CONF_BLE_BOND_ESTABLISHED, False)),
                marker_unreliable=bool(
                    target_data.get(CONF_BLE_BOND_MARKER_UNRELIABLE, False)
                ),
            )
        if side is not None:
            child_entry = getattr(coordinator, "entry", None)
            persist_child_data = getattr(child_entry, "persist_data", None)
            if callable(persist_child_data):
                persist_child_data(target_data, keys=RUNTIME_BOND_KEYS)
                return True
        self.hass.config_entries.async_update_entry(entry, data=new_entry_data)
        return True

    def _bed_type(self) -> tuple[str | None, str | None]:
        """Return the bed type and protocol variant for this bed."""
        data = self._target_data()
        return data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT)

    def _is_combined_pair(self) -> bool:
        """Return True when this repair belongs to a combined Dual Bed entry.

        A combined pair is one entry with two sides, and each side keeps its own
        address and bond state on a child descriptor. Recovery is allowed only
        after the repair's address identifies exactly one descriptor; malformed
        or legacy pair data remains on the non-destructive guided-pairing path.
        """
        entry = self._entry()
        return bool(
            entry is not None
            and is_paired(entry.data)
            and not entry.data.get(CONF_ADDRESS)
        )

    def _combined_target_is_resolved(self) -> bool:
        """Return whether the repair maps to exactly one combined child."""
        return not self._is_combined_pair() or self._target_side() is not None

    def _paired_entry_data(self, verified_owner: BondOwner | None) -> dict[str, Any] | None:
        """Return entry data for a repaired bond without stale ownership."""
        if self._entry() is None:
            return None

        current = self._target_data()
        data = {**current, CONF_BLE_BOND_ESTABLISHED: True}
        data.pop(CONF_BLE_BOND_ATTEMPTED_SOURCE, None)
        if verified_owner is not None and verified_owner.transport is not TransportClass.UNKNOWN:
            data.pop(CONF_BLE_BOND_MARKER_UNRELIABLE, None)
            prior_status = (
                str(self._evidence.status)
                if self._evidence is not None
                else "unknown"
            )
            context = build_bond_context(
                BondEvidence(
                    status=BondVerificationStatus.VERIFIED,
                    owner=verified_owner,
                    operation=f"repair_authenticated_read_after_{prior_status}",
                    observed_at=datetime.now(UTC).isoformat(),
                )
            )
            stored = current.get(CONF_BLE_BOND_CONTEXT)
            # A coordinator that proved the bond has already recorded the same
            # owner. Restating it with a fresh timestamp is still a real change
            # to the entry, and this write is not tagged as an internal
            # bond-marker update, so the reload it triggers would drop the link
            # a one-connection-per-pairing-window bed will not grant again.
            data[CONF_BLE_BOND_CONTEXT] = (
                stored if bond_context_matches(stored, context) else context
            )
        else:
            # Pairing may have succeeded while the auth probe was inconclusive.
            # The old context describes the bond that was just replaced and can
            # no longer authorize host-side removal.
            data.pop(CONF_BLE_BOND_CONTEXT, None)
        return data

    def _persist_repaired_bond(self, verified_owner: BondOwner | None) -> None:
        """Persist a successful repair and its freshly verified owner."""
        data = self._paired_entry_data(verified_owner)
        if data is None:
            return
        # Let a loaded coordinator claim this as one of its own bond writes, so
        # the update listener does not reload. That reload would drop the link
        # this repair just paired on, and a one-connection bed never offers
        # another. For a combined bed the claim and write both target its child.
        self._persist_target_bond_data(data, claim_internal_update=True)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Entry point — offer the branch that fits the evidence."""
        bed_type, variant = self._bed_type()
        if not self._combined_target_is_resolved():
            self._offer = RecoveryOffer(
                eligibility=RecoveryEligibility.COMBINED_PAIR
            )
        else:
            self._offer = await async_recovery_offer(
                self.hass,
                address=self._address,
                issue_data=self._issue_data,
                bed_type=bed_type,
                protocol_variant=variant,
            )
        if self._offer.is_eligible:
            return await self.async_step_stale_bond_confirm()
        if (
            evidence_is_proxy_auth_failure(self._issue_data)
            and self._combined_target_is_resolved()
        ):
            # A failed authenticated read does not prove a stale bond. Keep the
            # normal pairing retry, with manual recovery advice if it repeats.
            return await self.async_step_proxy_pairing()
        # Everything else, KEEPS_FIRST_LINK included, is a bed that simply needs
        # pairing rather than a bond removed.
        return await self.async_step_confirm()

    async def async_step_proxy_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Retry pairing, with recovery guidance for the proxy that failed."""
        issue_id = f"pairing_required_{self._address.replace(':', '_').lower()}"

        def issue_matches() -> bool:
            issue = async_get_issue_registry(self.hass).async_get_issue(DOMAIN, issue_id)
            if issue is None:
                return False
            current = issue.data or {}
            return (
                current.get("entry_id") == self._entry_id
                and current.get("evidence_status") == self._issue_data.get("evidence_status")
                and current.get("evidence_transport") == self._issue_data.get("evidence_transport")
                and current.get("evidence_source") == self._issue_data.get("evidence_source")
            )

        target_data = self._target_data()
        if (
            grants_one_connection_per_pairing_window(
                target_data.get(CONF_BED_TYPE) or "",
                target_data.get(CONF_PROTOCOL_VARIANT),
            )
            and not getattr(self._target_coordinator(), "is_connected", False)
        ):
            return self.async_abort(
                reason="proxy_pairing_requires_setup",
                description_placeholders={
                    "transport": self._issue_data.get("evidence_source") or "the failed proxy",
                    "recovery_url": PROXY_PAIRING_RECOVERY_URL,
                },
            )
        errors: dict[str, str] = {}
        if user_input is not None:
            if not issue_matches():
                return self.async_abort(reason="proxy_pairing_issue_changed")
            paired = await self._async_try_pair(
                expected_source=self._issue_data.get("evidence_source")
            )
            current_issue = async_get_issue_registry(self.hass).async_get_issue(
                DOMAIN, issue_id
            )
            if current_issue is not None and not issue_matches():
                return self.async_abort(reason="proxy_pairing_issue_changed")
            if paired:
                return self.async_create_entry(title="", data={})
            if current_issue is None and not self._retry_route_mismatch:
                return self.async_abort(reason="proxy_pairing_issue_changed")
            if self._retry_route_mismatch and current_issue is None:
                # A coordinator can clear its issue while bonding through a
                # different path. Keep the original proxy failure actionable.
                await create_pairing_required_issue(
                    self.hass,
                    self._address,
                    self._name,
                    self._entry_id,
                    evidence={
                        "status": self._issue_data.get("evidence_status"),
                        "owner": {
                            "transport": self._issue_data.get("evidence_transport"),
                            "source": self._issue_data.get("evidence_source"),
                            "adapter": self._issue_data.get("evidence_adapter"),
                        },
                        "observed_at": self._issue_data.get("evidence_observed_at"),
                    },
                )
            if self._retry_route_mismatch:
                errors["base"] = "pairing_route_mismatch"
            elif self._retry_pairing_not_supported:
                errors["base"] = "pairing_not_supported"
            else:
                errors["base"] = "pairing_failed"
        source = self._issue_data.get("evidence_source")
        path = async_path_for_source(self.hass, source)
        transport = source or "ESPHome proxy"
        if path is not None and path.display_name != transport:
            transport = f"{path.display_name} ({transport})"
        return self.async_show_form(
            step_id="proxy_pairing",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={
                "name": self._name,
                "address": self._address,
                "transport": transport,
                "setup_url": SETUP_BY_MODEL_URL,
                "recovery_url": PROXY_PAIRING_RECOVERY_URL,
            },
        )

    async def async_step_stale_bond_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Confirm replacing a host bond the bed no longer honours."""
        offer = self._offer
        record = offer.record if offer is not None else None
        # ``is_eligible`` already implies a record; naming it keeps that
        # guarantee visible to the type checker rather than only at runtime.
        if offer is None or not offer.is_eligible or record is None:
            return await self.async_step_confirm()

        if user_input is not None:
            self._result_shown = False
            self.async_begin_operation(
                name=self._name,
                address=self._address,
                action=SetupAction.LOCATING,
                placeholders={"name": self._name, "address": self._address},
            )
            return await self.async_step_stale_bond_progress()

        return self.async_show_form(
            step_id="stale_bond_confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": self._name,
                "address": self._address,
                "transport": record.adapter_address or record.adapter_path,
            },
        )

    async def _async_recovery_worker(self) -> OperationResult:
        """Remove the stale host bond and make a verified new one."""
        previous_offer = self._offer
        assert previous_offer is not None
        bed_type, variant = self._bed_type()
        issue_id = f"pairing_required_{self._address.replace(':', '_').lower()}"
        issue = async_get_issue_registry(self.hass).async_get_issue(DOMAIN, issue_id)
        if issue is None:
            return OperationResult(
                outcome=OperationOutcome.UNPAIR_FAILED,
                detail="pairing_issue_no_longer_exists",
            )
        current_offer = await async_recovery_offer(
            self.hass,
            address=self._address,
            issue_data=dict(issue.data or {}),
            bed_type=bed_type,
            protocol_variant=variant,
        )
        if (
            not current_offer.is_eligible
            or current_offer.record is None
            or previous_offer.record is None
            or not current_offer.record.is_same_bond_as(previous_offer.record)
            or current_offer.owner != previous_offer.owner
        ):
            return OperationResult(
                outcome=OperationOutcome.UNPAIR_FAILED,
                detail="pairing_evidence_changed",
            )
        self._offer = current_offer

        coordinator = self._target_coordinator()
        return await async_recover_local_bond(
            self.hass,
            address=self._address,
            name=self._name,
            offer=current_offer,
            bed_type=bed_type,
            protocol_variant=variant,
            transport_operation=(
                coordinator.async_transport_operation
                if coordinator is not None
                else None
            ),
            on_verified=self._async_persist_recovered_bond,
            on_bond_removed=self._async_clear_removed_bond,
            report_action=self.async_report_action,
            report_progress=self.async_report_progress,
            report_path=self.async_report_path,
        )

    async def async_step_stale_bond_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Run the recovery behind a live progress view."""
        return await self.async_run_operation_step(
            step_id="stale_bond_progress",
            worker=self._async_recovery_worker,
            next_step_id="stale_bond_result",
        )

    async def async_step_stale_bond_result(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Resolve the repair only when the new bond was actually proven."""
        result = self.operation.result
        succeeded = result is not None and result.succeeded

        if user_input is not None and self._result_shown:
            if succeeded:
                return self.async_create_entry(title="", data={})
            return self.async_abort(reason="stale_bond_recovery_failed")

        self._result_shown = True
        return self.async_show_form(
            step_id="stale_bond_result",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": self._name,
                "outcome": await self._async_recovery_note(result, succeeded),
            },
        )

    async def _async_recovery_note(
        self, result: OperationResult | None, succeeded: bool
    ) -> str:
        """Return the localized description of what recovery achieved."""
        if succeeded:
            note_key = "recovery_success"
        elif result is None or result.outcome is OperationOutcome.CANCELLED:
            note_key = "recovery_not_run"
        elif result.outcome is OperationOutcome.NOT_ADVERTISING:
            note_key = "recovery_not_advertising"
        elif result.outcome is OperationOutcome.BOND_VERIFICATION_FAILED and (
            result.detail != "authentication_state_unconfirmed"
        ):
            note_key = "recovery_partial"
        elif result.outcome is OperationOutcome.UNPAIR_UNCONFIRMED:
            note_key = "recovery_unpair_unconfirmed"
        elif result.outcome is OperationOutcome.UNPAIR_FAILED:
            note_key = "recovery_unpair_failed"
        else:
            note_key = "recovery_failed_unchanged"

        translations = await async_get_translations(
            self.hass,
            self.hass.config.language,
            "issues",
            integrations={DOMAIN},
        )
        return translations.get(
            f"component.{DOMAIN}.issues.pairing_required.fix_flow.abort.{note_key}",
            note_key,
        )

    async def _async_persist_recovered_bond(self, result: OperationResult | None) -> None:
        """Record the new bond and its owner, then ensure the entry reloads."""
        entry = self._entry()
        if entry is None or result is None or result.payload is None:
            return
        coordinator = self._target_coordinator()
        data = {
            **self._target_data(),
            CONF_BLE_BOND_ESTABLISHED: True,
            CONF_BLE_BOND_CONTEXT: recovery_context(result.payload),
        }
        data.pop(CONF_BLE_BOND_MARKER_UNRELIABLE, None)
        data.pop(CONF_BLE_BOND_ATTEMPTED_SOURCE, None)
        self._persist_target_bond_data(data)
        if coordinator is None:
            # A loaded entry has an update listener which schedules the reload.
            # Setup-retry entries have no listener yet, so reload those here.
            await self.hass.config_entries.async_reload(entry.entry_id)

    async def _async_clear_removed_bond(self) -> None:
        """Drop the marker and provenance for a bond that was just removed.

        Only ever called once removal was confirmed and the replacement was not.
        The repair stays open, so no reload is forced here: what matters is that
        the entry no longer claims a bond, so the next connection asks to pair
        instead of repeating the authentication failure on an unbonded device.
        """
        if self._entry() is None:
            return
        data = self._target_data()
        for key in RUNTIME_BOND_KEYS:
            data.pop(key, None)
        self._persist_target_bond_data(data)

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> RepairsFlowResult:
        """Pair with the bed when the user confirms."""
        if user_input is not None:
            if await self._async_try_pair():
                return self.async_create_entry(title="", data={})
            return self.async_abort(reason="pairing_failed")

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": self._name,
                "address": self._address,
                "setup_url": SETUP_BY_MODEL_URL,
                "pairing_url": PAIRING_HELP_URL,
            },
        )

    def _find_device(self, expected_source: str | None = None) -> BLEDevice | None:
        """Find the BLE device on the failed source or preferred adapter.

        BLE bonds live on the adapter/proxy that performed pairing, so a repair
        must pair on the same source the coordinator will use — otherwise it can
        bond one source, mark the entry bonded, and leave the configured source
        still unauthenticated.
        """
        preferred = expected_source or ADAPTER_AUTO
        if expected_source is None and self._entry_id is not None:
            entry = self.hass.config_entries.async_get_entry(self._entry_id)
            if entry is not None:
                preferred = self._target_data().get(
                    CONF_PREFERRED_ADAPTER,
                    ADAPTER_AUTO,
                )

        if not preferred or preferred == ADAPTER_AUTO:
            return bluetooth.async_ble_device_from_address(
                self.hass, self._address, connectable=True
            )

        address_upper = self._address.upper()
        for service_info in get_discovered_service_info(
            self.hass, include_non_connectable=True
        ):
            if service_info.address.upper() != address_upper:
                continue
            if getattr(service_info, "source", None) == preferred:
                return service_info.device
        return None

    def _bonded_now(self) -> bool:
        """Return True when the entry currently records a confirmed BLE bond."""
        if self._entry_id is None:
            return False
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return bool(
            entry is not None
            and self._target_data().get(CONF_BLE_BOND_ESTABLISHED)
        )

    def _native_pairing_was_saved(self, coordinator: Any) -> bool:
        """Match saved native provenance to the live route's fresh proof."""
        evidence = getattr(coordinator, "last_bond_evidence", None)
        return bool(
            isinstance(evidence, BondEvidence)
            and evidence.owner.source == getattr(coordinator, "connection_source", None)
            and self._bonded_now()
            and native_bond_context_matches(self._target_data().get(CONF_BLE_BOND_CONTEXT), evidence)
        )

    async def _async_pair_via_coordinator(
        self, expected_source: str | None = None
    ) -> bool | None:
        """Pair without ever opening a throwaway connection.

        Returns True/False for a bed requiring coordinator-owned pairing, or
        None when this repair may use its own client. Froli uses this route so
        native proof, readiness and surviving-client ownership remain together.

        For a one-connection bed, opening a second client here would consume
        its pairing window and then close that link. Froli also needs this
        ownership path, so its native verifier governs every repair attempt:

        * A loaded coordinator pairs on its own link via ``async_pair_now()``,
          which bonds an already-live link instead of reconnecting.
        * With no loaded coordinator the entry is typically in SETUP_RETRY (the
          very state that raises this repair), so reloading it lets
          ``async_setup_entry`` own connecting, discovering and bonding.

        Success is reported only when the bond is actually confirmed. Connecting
        is not the same as pairing: the connect path deliberately keeps an
        unbonded link, so treating a connection as success would resolve the
        pairing issue while the bed is still unbonded. Froli instead refuses
        readiness without exact native proof and keeps failed live links owned.
        """
        if self._entry_id is None:
            return None
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return None
        target_data = self._target_data()
        native_froli = (
            target_data.get(CONF_BED_TYPE) == BED_TYPE_VIBRADORM_APP
            and target_data.get(CONF_VIBRADORM_APP_PROFILE) == "froli"
        )
        if not native_froli and not grants_one_connection_per_pairing_window(
            target_data.get(CONF_BED_TYPE) or "",
            target_data.get(CONF_PROTOCOL_VARIANT),
        ):
            return None

        coordinator = self._target_coordinator()
        if coordinator is not None:
            actual_source = getattr(coordinator, "connection_source", None)
            if expected_source and (
                getattr(coordinator, "is_connected", False) is not True
                or actual_source != expected_source
            ):
                self._retry_route_mismatch = True
                return False
            _LOGGER.info(
                "Repair: pairing %s through the existing coordinator-owned link",
                self._address,
            )
            try:
                # async_pair_now() clears the runtime bond marker itself, which
                # editing entry.data alone would not do.
                paired = bool(await coordinator.async_pair_now())
            except Exception as err:
                _LOGGER.warning("Repair: pairing failed for %s: %s", self._address, err)
                return False
            if not paired and coordinator.pairing_supported is False:
                self._retry_pairing_not_supported = True
            actual_source = getattr(coordinator, "connection_source", None)
            evidence = getattr(coordinator, "last_bond_evidence", None)
            observed_source = (
                evidence.owner.source
                if isinstance(evidence, BondEvidence)
                else actual_source
            )
            if (
                expected_source
                and (paired or observed_source)
                and observed_source != expected_source
            ):
                self._retry_route_mismatch = True
                return False
            if native_froli:
                # The coordinator saves native provenance itself. Neither an
                # ordinary GATT read nor a pre-existing marker can replace it.
                return paired and self._native_pairing_was_saved(coordinator)
            if paired:
                # What matters is whether this pairing was proven, not whether
                # the stored context changed. The coordinator deliberately skips
                # rewriting provenance when the owner is identical, so comparing
                # contexts would read a correctly re-verified same-adapter bond
                # as "nothing was established" and delete a valid record.
                if isinstance(evidence, BondEvidence) and evidence.proves_bond:
                    self._persist_repaired_bond(evidence.owner)
                else:
                    # Nothing established an owner this time, so the stored
                    # context still describes the pre-repair bond and can no
                    # longer authorize a host-side removal.
                    self._persist_repaired_bond(None)
            return paired

        # No coordinator: the entry failed setup and is retrying. Clear the bond
        # marker so the next setup requests the bond, then let setup own the
        # connection instead of racing it with a client of our own.
        if expected_source:
            # A reload may pair during connect before this flow can inspect its
            # route. It cannot safely repair a particular proxy without a live
            # coordinator link on that proxy.
            self._retry_route_mismatch = True
            return False
        if target_data.get(CONF_BLE_BOND_ESTABLISHED):
            target_data[CONF_BLE_BOND_ESTABLISHED] = False
            self._persist_target_bond_data(target_data)
        _LOGGER.info(
            "Repair: reloading %s so setup owns pairing and its connection",
            self._address,
        )
        try:
            reloaded_ok = await self.hass.config_entries.async_reload(self._entry_id)
        except Exception as err:
            _LOGGER.warning("Repair: pairing failed for %s: %s", self._address, err)
            return False
        if native_froli and not reloaded_ok:
            return False
        bonded = self._bonded_now()
        if bonded:
            # Same rule as the coordinator-driven branch above: an unchanged
            # context is the expected result of re-verifying the same adapter,
            # so ask the reloaded coordinator what it actually proved rather
            # than reading "unchanged" as "unproven".
            reloaded = self._target_coordinator()
            evidence = getattr(reloaded, "last_bond_evidence", None)
            actual_source = getattr(reloaded, "connection_source", None)
            if native_froli:
                return self._native_pairing_was_saved(reloaded)
            observed_source = (
                evidence.owner.source
                if isinstance(evidence, BondEvidence)
                else actual_source
            )
            if expected_source and observed_source != expected_source:
                self._retry_route_mismatch = True
                return False
            if isinstance(evidence, BondEvidence) and evidence.proves_bond:
                self._persist_repaired_bond(evidence.owner)
            else:
                self._persist_repaired_bond(None)
        return bonded

    async def _async_try_pair(self, expected_source: str | None = None) -> bool:
        """Create a bond for beds that pair at connect time, and verify it.

        One-connection beds and Froli are handled by _async_pair_via_coordinator,
        which refuses to open a throwaway client. Other beds keep their ordering.
        """
        target_data = self._target_data()
        if (
            target_data.get(CONF_BED_TYPE) == BED_TYPE_VIBRADORM_APP
            and target_data.get(CONF_VIBRADORM_APP_PROFILE) == "froli"
        ):
            # Native proof alone cannot complete a repair whose save or reload
            # fails. Keep the issue until the whole transaction has succeeded.
            with defer_pairing_issue_deletion(self.hass, self._address):
                repaired = await self._async_pair_via_coordinator(expected_source)
            if repaired:
                await delete_pairing_required_issue(self.hass, self._address)
            return bool(repaired)
        via_coordinator = await self._async_pair_via_coordinator(expected_source)
        if via_coordinator is not None:
            return via_coordinator
        if await self._async_try_pair_once(expected_source, pair=True):
            return True
        cleared_source = self._retry_gatt_cache_source
        if cleared_source is None:
            return False
        # The verifier dropped the proxy's stale handles (issue #660). Check the
        # existing bond on that proxy's rediscovered handles before anyone pairs
        # again: re-pairing a bonded ESPHome device can fail with error 82.
        _LOGGER.info(
            "Repair: verifying %s once with rediscovered GATT services", self._address
        )
        if await self._async_try_pair_once(cleared_source, pair=False):
            return True
        if self._retry_route_mismatch:
            # HA reranks routes on connect; one reroute earns a final check.
            if await self._async_try_pair_once(cleared_source, pair=False):
                return True
        if not self._retry_auth_failed:
            return False
        # Fresh handles still fail authentication, so the bond really is gone.
        return await self._async_try_pair_once(cleared_source, pair=True)

    async def _async_try_pair_once(self, expected_source: str | None, *, pair: bool) -> bool:
        """Run one connect, optional pairing and verification attempt."""
        from bleak import BleakClient
        from bleak.exc import BleakError
        from bleak_retry_connector import establish_connection

        self._retry_route_mismatch = False
        self._retry_pairing_not_supported = False
        self._retry_gatt_cache_source = None
        self._retry_auth_failed = False
        device = self._find_device(expected_source)
        if device is None:
            _LOGGER.warning(
                "Repair: bed %s not reachable on the configured adapter — cannot pair",
                self._address,
            )
            return False

        client: BleakClient | None = None
        bed_type, variant = self._bed_type()
        route_native = uses_route_native_bond(bed_type, variant)
        pair_after_discovery = (
            pair and bed_type is not None
            and (route_native or requires_pairing_after_service_discovery(bed_type, variant))
        )
        reload_entry_id: str | None = None
        verified_owner: BondOwner | None = None
        # Hold the address lock for the whole client lifetime. Releasing it after
        # the connect would let the disconnect below land inside another caller's
        # connect attempt, where bleak's cleanup can abort it.
        async with async_get_connect_lock(self.hass, self._address):
            try:
                connect_kwargs: dict[str, Any] = (
                    {"pair": True} if pair and expected_source is None and not pair_after_discovery else {}
                )
                client = await establish_connection(
                    BleakClient,
                    device,
                    self._name,
                    max_attempts=1,
                    use_services_cache=False,
                    **connect_kwargs,
                )
            except Exception as err:
                _LOGGER.warning("Repair: pairing failed for %s: %s", self._address, err)
                return False

            try:
                source = client_source(client)
                if expected_source and source != expected_source:
                    self._retry_route_mismatch = True
                    _LOGGER.warning(
                        "Repair: pairing for %s used %s instead of failed proxy %s",
                        self._address,
                        source or "an unknown adapter",
                        expected_source,
                    )
                    return False
                path = async_path_for_source(self.hass, source) if source else None
                if route_native and (
                    path is None or path.transport not in (TransportClass.LOCAL, TransportClass.PROXY)
                    or not source or source == "unknown"
                ):
                    return False
                pair_error: Exception | None = None
                if pair and (expected_source or pair_after_discovery):
                    if route_native:
                        data = dict(self._target_data())
                        data[CONF_BLE_BOND_ESTABLISHED] = False
                        data.pop(CONF_BLE_BOND_CONTEXT, None)
                        data.pop(CONF_BLE_BOND_ATTEMPTED_SOURCE, None)
                        self._persist_target_bond_data(data, claim_internal_update=True)
                    try:
                        paired = await client.pair()
                        if route_native and paired is False:
                            raise ConnectionError("Native Bluetooth pairing was refused")
                    except (NotImplementedError, TypeError) as err:
                        self._retry_pairing_not_supported = True
                        _LOGGER.warning(
                            "Repair: pairing not supported for %s: %s",
                            self._address,
                            err,
                        )
                        return False
                    except Exception as err:
                        pair_error = err
                        _LOGGER.warning(
                            "Repair: pairing %s raised (%s); verifying the bond",
                            self._address,
                            err,
                        )
                bed_type, variant = self._bed_type()
                proven_bond = False
                native_evidence: BondEvidence | None = None
                if route_native:
                    native_evidence = await async_verify_native_bond(
                        self._address, path=path, operation="repair_native_pairing"
                    )
                    proven_bond = native_evidence.proves_bond
                    bonded = proven_bond or (
                        path is not None and path.transport is TransportClass.PROXY
                        and pair and pair_error is None
                    )
                elif has_evidence_backed_verifier(bed_type, variant):
                    evidence = await async_verify_authenticated_access(
                        client,
                        bed_type=bed_type,
                        protocol_variant=variant,
                        path=path,
                        operation="repair_pairing",
                    )
                    if evidence.gatt_cache_cleared:
                        self._retry_gatt_cache_source = evidence.owner.source
                    self._retry_auth_failed = (
                        evidence.status is BondVerificationStatus.AUTH_FAILED
                    )
                    bonded = evidence.proves_bond
                    proven_bond = bonded
                    if bonded:
                        verified_owner = evidence.owner
                else:
                    bonded = False
                    try:
                        await client.read_gatt_char(DEVICE_INFO_CHARS["model_number"])
                        bonded = True
                        if path is not None:
                            verified_owner = BondOwner.from_path(path)
                    except BleakError as err:
                        if is_ble_authentication_error(err):
                            _LOGGER.warning(
                                "Repair: bond verification failed for %s: %s",
                                self._address,
                                err,
                            )
                            self._retry_auth_failed = True
                            if path is not None and await async_clear_proxy_gatt_cache(
                                client, path
                            ):
                                self._retry_gatt_cache_source = path.source
                        else:
                            _LOGGER.debug(
                                "Repair: bond verification inconclusive for %s: %s",
                                self._address,
                                err,
                            )
                            bonded = True
                    except Exception as err:
                        _LOGGER.debug(
                            "Repair: bond verification inconclusive for %s: %s",
                            self._address,
                            err,
                        )
                        bonded = True

                if pair_error is not None and not proven_bond:
                    return False

                if not bonded:
                    return False

                # Persist the proof or scoped attempt before reloading so the
                # coordinator does not immediately repeat successful pairing.
                if self._entry_id is not None:
                    entry = self.hass.config_entries.async_get_entry(self._entry_id)
                    if entry is not None:
                        if native_evidence is not None:
                            data = dict(self._target_data())
                            data[CONF_BLE_BOND_ESTABLISHED] = True
                            data.pop(CONF_BLE_BOND_MARKER_UNRELIABLE, None)
                            if native_evidence.proves_bond:
                                data[CONF_BLE_BOND_CONTEXT] = build_bond_context(native_evidence)
                                data.pop(CONF_BLE_BOND_ATTEMPTED_SOURCE, None)
                            else:
                                data.pop(CONF_BLE_BOND_CONTEXT, None)
                                data[CONF_BLE_BOND_ATTEMPTED_SOURCE] = source
                            self._persist_target_bond_data(data, claim_internal_update=True)
                        else:
                            self._persist_repaired_bond(verified_owner)
                        reload_entry_id = self._entry_id
            finally:
                if client is not None:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass

        if reload_entry_id is not None:
            await self.hass.config_entries.async_reload(reload_entry_id)

        _LOGGER.info("Repair: pairing succeeded for %s", self._address)
        return True


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, Any] | None,
) -> RepairsFlow:
    """Create the repair flow for a fixable issue."""
    if issue_id == COMBINE_BEDS_ISSUE_ID:
        return CombineBedsRepairFlow()

    payload = data or {}
    if issue_id.startswith(OCTO_PIN_ISSUE_PREFIX):
        return OctoPinRepairFlow(payload.get("entry_id", ""), payload.get("address", ""))
    from .profile_recommendations import (
        ISSUE_PREFIX as RECOMMENDATION_ISSUE_PREFIX,
    )
    from .profile_recommendations import (
        ProfileRecommendationRepairFlow,
    )

    if issue_id.startswith(RECOMMENDATION_ISSUE_PREFIX):
        return ProfileRecommendationRepairFlow(issue_id, payload.get("rule", ""))

    from .beds.ibedflex.code import ISSUE_PREFIX as IBEDFLEX_ISSUE_PREFIX

    if issue_id.startswith(IBEDFLEX_ISSUE_PREFIX):
        from .beds.ibedflex.repair import UserCodeRepairFlow

        return UserCodeRepairFlow(payload.get("entry_id", ""))

    from .beds.furnimove.repair import ISSUE_PREFIX, FurniMoveLayoutRepairFlow

    if issue_id.startswith(ISSUE_PREFIX):
        return FurniMoveLayoutRepairFlow(payload.get("entry_id", ""), payload.get("side"))

    from .profile_review import ISSUE_PREFIX as PROFILE_REVIEW_ISSUE_PREFIX
    from .profile_review import ProfileReviewRepairFlow

    if issue_id.startswith(PROFILE_REVIEW_ISSUE_PREFIX):
        return ProfileReviewRepairFlow(payload.get("entry_id", ""))

    from .beds.remacro.discovery import ISSUE_PREFIX as REMACRO_ISSUE_PREFIX
    from .beds.remacro.discovery import RemacroAppRepairFlow

    if issue_id.startswith(REMACRO_ISSUE_PREFIX):
        return RemacroAppRepairFlow(
            payload.get("entry_id", ""), payload.get("side"), payload.get("company_id")
        )

    evidence: BondEvidence | None = None
    raw_status = payload.get("evidence_status")
    status: BondVerificationStatus | None = None
    if isinstance(raw_status, str):
        try:
            status = BondVerificationStatus(raw_status)
        except ValueError:
            pass
    if status is not None:
        raw_transport = payload.get("evidence_transport")
        transport = TransportClass.UNKNOWN
        if isinstance(raw_transport, str):
            try:
                transport = TransportClass(raw_transport)
            except ValueError:
                pass
        observed_at = payload.get("evidence_observed_at")
        evidence = BondEvidence(
            status=status,
            owner=BondOwner(
                transport=transport,
                source=payload.get("evidence_source"),
                adapter=payload.get("evidence_adapter"),
            ),
            operation="pairing_required_issue",
            observed_at=(
                observed_at
                if isinstance(observed_at, str)
                else datetime.now(UTC).isoformat()
            ),
        )
    return PairingRequiredRepairFlow(
        address=payload.get("address", ""),
        name=payload.get("name", "your bed"),
        entry_id=payload.get("entry_id"),
        issue_data=payload,
        evidence=evidence,
    )
