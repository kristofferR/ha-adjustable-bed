"""Shared transaction for guided app and layout changes of an existing entry.

Configure and Repairs open the same reconfigure wizard for a family that has
one. The wizard works only on staged data:

1. snapshot the saved data and options (``MigrationSnapshot``);
2. ask the family's app and layout questions;
3. verify the family's exact requirements while the old runtime's transport is
   reserved, where the family has endpoint or bond requirements;
4. show the control changes computed from the two routes' entity sets
   (``async_control_changes``) with a note that a passed check does not prove
   the physical layout;
5. save only against an unchanged snapshot.

Keep, cancel, failure or a concurrent edit leave the saved entry as it was.
A label change that resolves to the saved route never migrates anything.

Families reuse this transaction, never another family's protocol checks.
"""

from __future__ import annotations

import copy
import hashlib
import logging
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import import_module
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigFlowContext,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations

from .app_families import GUIDED_FAMILIES, AppFamily
from .const import (
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_STAREEP,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_QMS_TRIMIX_RECEIVER,
    CONF_STAREEP_RECEIVER,
    DOMAIN,
    PAIR_SIDES,
)
from .pairing import effective_child_data, get_child, is_paired
from .runtime_data import loaded_runtime

if TYPE_CHECKING:
    from .entity_runtime import EntityRuntime

_LOGGER = logging.getLogger(__name__)


def _receivers(entry_data: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Return the entry's receiver, or each side of a pair as well."""
    receivers = [entry_data]
    if is_paired(entry_data):
        receivers.extend(
            effective_child_data(entry_data, side)
            for side in PAIR_SIDES
            if get_child(entry_data, side) is not None
        )
    return receivers


def managed_family(entry_data: Mapping[str, Any]) -> AppFamily | None:
    """Return the guided family of the entry's receiver, or of either paired side."""
    bed_types = {receiver.get(CONF_BED_TYPE) for receiver in _receivers(entry_data)}
    return next(
        (family for family in GUIDED_FAMILIES if family.managed & bed_types),
        None,
    )


def reconfigure_family(entry_data: Mapping[str, Any]) -> AppFamily | None:
    """Return the family whose question Reconfigure asks for the entry.

    That is the guided family, or a family whose question also chooses the
    entry's route (``asks_for``). Repairs and Configure's refusals follow only
    the guided family, since that question may not offer what they suggest.
    """
    return managed_family(entry_data) or next(
        (
            family
            for family in GUIDED_FAMILIES
            for receiver in _receivers(entry_data)
            if family.asks_for(receiver)
        ),
        None,
    )


@dataclass(frozen=True, slots=True)
class MigrationSnapshot:
    """The saved setup a guided change starts from and must still match."""

    data: Mapping[str, Any]
    options: Mapping[str, Any]

    @classmethod
    def of(cls, entry: ConfigEntry) -> MigrationSnapshot:
        return cls(
            MappingProxyType(copy.deepcopy(dict(entry.data))),
            MappingProxyType(copy.deepcopy(dict(entry.options))),
        )

    def matches(self, entry: ConfigEntry) -> bool:
        """Return True while nobody else has saved the entry."""
        return dict(self.data) == dict(entry.data) and dict(self.options) == dict(entry.options)

    def is_unchanged_by(self, staged: Mapping[str, Any]) -> bool:
        """Return True when a staged answer resolves to the saved setup.

        A standalone bed runs the route its data stores, so a route saved only
        in options still needs the change written to data.
        """
        saved = {**self.data, **self.options}
        return {
            key: value for key, value in staged.items() if key in saved or key != CONF_NAME
        } == saved and self.runs_route_of(staged)

    def runs_route_of(self, staged: Mapping[str, Any]) -> bool:
        """Return True when the saved data already runs the staged route."""
        return all(
            self.data.get(key) == staged.get(key) for key in (CONF_BED_TYPE, CONF_PROTOCOL_VARIANT)
        )

    def staged(self, title: str) -> dict[str, Any]:
        """Return a mutable working copy that the wizard may change."""
        staged = copy.deepcopy({**self.data, **self.options})
        staged.setdefault(CONF_NAME, title)
        return staged


# Context key a repair sets to preselect the app it suggests in Reconfigure.
SUGGESTED_CHOICE: Final = "suggested_choice"


def reconfigure_context(entry: ConfigEntry, suggested: str | None = None) -> ConfigFlowContext:
    """Return the flow context that opens Reconfigure for an entry.

    ``suggested`` is a bed-type list value the bed-type question preselects.
    """
    context = ConfigFlowContext(source=SOURCE_RECONFIGURE, entry_id=entry.entry_id)
    if suggested is not None:
        # HA passes extra context keys through to the flow.
        context[SUGGESTED_CHOICE] = suggested  # ty: ignore[invalid-typed-dict-key]
    return context


@dataclass(frozen=True, slots=True)
class ControlChanges:
    """What a staged change does to the entry's Home Assistant controls."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    # Kept entities whose name changes, so they mean something else: (old, new).
    reinterpreted: tuple[tuple[str, str], ...] = ()
    unchanged: int = 0
    # Automations and scripts that reference a removed entity.
    references: tuple[str, ...] = ()
    # False when the staged route's controls are only known after connecting.
    known: bool = True


_PLATFORMS: Final = (
    "binary_sensor",
    "button",
    "climate",
    "cover",
    "light",
    "number",
    "select",
    "sensor",
    "switch",
)


@contextmanager
def _read_only_entity_registry(hass: HomeAssistant) -> Generator[None]:
    """Ignore entity registry writes while entities are only being listed.

    Entity builders migrate legacy unique IDs as they build. A preview of a
    route that is not saved must never remove or rewrite an existing row.
    ``er.async_get`` is cached per instance, so the instance's write methods are
    shadowed, and only around synchronous code, so nothing else runs meanwhile.
    """
    registry = er.async_get(hass)

    def ignore_remove(entity_id: str) -> None:
        """Keep the row."""

    def ignore_update(entity_id: str, **_changes: Any) -> er.RegistryEntry | None:
        return registry.async_get(entity_id)

    shadowed = {"async_remove": ignore_remove, "async_update_entity": ignore_update}
    for name, method in shadowed.items():
        setattr(registry, name, method)
    try:
        yield
    finally:
        for name in shadowed:
            delattr(registry, name)


async def _async_entity_labels(
    hass: HomeAssistant, runtime: EntityRuntime
) -> dict[str, tuple[str, str]]:
    """Return ``unique_id -> (platform, label)`` for the entities a runtime exposes."""
    language = hass.config.language
    names = await async_get_translations(hass, language, "entity", {DOMAIN})
    built: list[tuple[str, Any]] = []
    with _read_only_entity_registry(hass):
        # Builders are synchronous, so nothing else runs while writes are hidden.
        for platform in _PLATFORMS:
            module = import_module(f".{platform}", __package__)
            builder = getattr(module, f"_{platform}_entities_for")
            built.extend((platform, entity) for entity in builder(hass, runtime))
    entities: dict[str, tuple[str, str]] = {}
    for platform, entity in built:
        unique_id = entity.unique_id
        if unique_id is None:
            continue
        key = entity.translation_key
        label = names.get(f"component.{DOMAIN}.entity.{platform}.{key}.name") if key else None
        if label and (placeholders := entity.translation_placeholders):
            try:
                label = label.format(**placeholders)
            except KeyError, IndexError, ValueError:
                pass
        if not label:
            name = entity.name
            label = name if isinstance(name, str) and name else key or unique_id
        entities[unique_id] = (platform, label)
    return entities


async def _async_preview_labels(
    hass: HomeAssistant, entry: ConfigEntry, data: Mapping[str, Any]
) -> dict[str, tuple[str, str]] | None:
    """Mint the staged configuration offline and list its controls, if possible.

    The preview runs under its own address. App sessions, selection intent and
    stored app state are kept per address, and minting a controller for another
    profile would otherwise replace the live bed's session. Unique IDs are
    mapped back to the real address afterwards.
    """
    from .app_session import drop_app_sessions
    from .app_state_store import discard_app_state_store
    from .coordinator import AdjustableBedCoordinator

    address = str(data.get(CONF_ADDRESS, "")).upper()
    # Controllers validate a Bluetooth address shape. A locally administered
    # address derived from the entry keeps the preview's sessions separate.
    digest = hashlib.sha256(f"preview:{entry.entry_id}".encode()).digest()
    preview_address = ":".join(f"{byte:02X}" for byte in (0x02, *digest[:5]))
    from .profile_id import with_profile_ids

    preview_data = {**data, CONF_ADDRESS: preview_address}
    if data.get(CONF_BED_TYPE) == BED_TYPE_QMS_TRIMIX:
        from .profiles.qms_trimix import selection_errors

        if not selection_errors(data, address):
            preview_data[CONF_QMS_TRIMIX_RECEIVER] = preview_address
    elif data.get(CONF_BED_TYPE) == BED_TYPE_STAREEP:
        from .profiles.stareep import receiver_confirmed

        if receiver_confirmed(address, data.get(CONF_STAREEP_RECEIVER)):
            preview_data[CONF_STAREEP_RECEIVER] = preview_address

    preview = ConfigEntry(
        # The runtime builds from the stored profile id, which staged data
        # still carries for the saved route.
        data=with_profile_ids(preview_data),
        disabled_by=ConfigEntryDisabler.USER,
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        entry_id=entry.entry_id,
        minor_version=entry.minor_version,
        options={},
        source=entry.source,
        subentries_data=(),
        title=entry.title,
        unique_id=entry.unique_id,
        version=entry.version,
    )
    try:
        runtime = await AdjustableBedCoordinator.async_create(hass, preview)
        await runtime.async_prime_offline_controller(preview=True)
        if runtime.capability_controller is None:
            return None
        labels = await _async_entity_labels(hass, runtime)
    except Exception:
        _LOGGER.debug("Could not list the staged controls for %s", entry.title, exc_info=True)
        return None
    finally:
        drop_app_sessions(hass, preview_address)
        discard_app_state_store(hass, preview_address)
    return {
        address + unique_id[len(preview_address) :]
        if unique_id.startswith(preview_address)
        else unique_id: label
        for unique_id, label in labels.items()
    }


async def _async_current_labels(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, tuple[str, str]]:
    """List the entry's controls: the running runtime, else the saved setup, else the registry."""
    from .coordinator import AdjustableBedCoordinator

    runtime = loaded_runtime(hass, entry.entry_id)
    if isinstance(runtime, AdjustableBedCoordinator) and runtime.capability_controller is not None:
        try:
            return await _async_entity_labels(hass, runtime)
        except Exception:
            _LOGGER.debug("Could not list the running controls of %s", entry.title, exc_info=True)
    labels = await _async_preview_labels(hass, entry, {**entry.data, **entry.options})
    if labels is not None:
        return labels
    registry = er.async_get(hass)
    return {
        row.unique_id: (row.domain, row.name or row.original_name or row.entity_id)
        for row in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


def _references(hass: HomeAssistant, entity_ids: list[str]) -> tuple[str, ...]:
    """Name the automations and scripts that use any of the given entities."""
    found: dict[str, str] = {}
    for component, finder_name in (
        ("automation", "automations_with_entity"),
        ("script", "scripts_with_entity"),
    ):
        if component not in hass.config.components:
            continue
        finder = getattr(import_module(f"homeassistant.components.{component}"), finder_name)
        for entity_id in entity_ids:
            for referrer in finder(hass, entity_id):
                state = hass.states.get(referrer)
                found[referrer] = state.name if state is not None else referrer
    return tuple(sorted(found.values(), key=str.lower))


async def async_control_changes(
    hass: HomeAssistant, entry: ConfigEntry, staged: Mapping[str, Any]
) -> ControlChanges:
    """Compare the entry's controls with those of the staged configuration.

    Unique IDs are address-based, so a control the staged route keeps keeps its
    entity, history and automations. A kept control whose name changes is
    reinterpreted: the same entity now stands for another control. Only the
    staged route's declared controls are known before it connects; controls a
    bed reports later can differ.
    """
    staged_data = {key: value for key, value in staged.items() if key != CONF_NAME}
    staged_data[CONF_ADDRESS] = entry.data.get(CONF_ADDRESS, staged.get(CONF_ADDRESS))
    target = await _async_preview_labels(hass, entry, staged_data)
    if target is None:
        return ControlChanges(known=False)
    current = await _async_current_labels(hass, entry)
    removed_ids = sorted(current.keys() - target.keys())
    registry = er.async_get(hass)
    removed_entities = [
        entity_id
        for unique_id in removed_ids
        if (entity_id := registry.async_get_entity_id(current[unique_id][0], DOMAIN, unique_id))
    ]
    kept = current.keys() & target.keys()
    reinterpreted = sorted(
        (
            (current[uid][1], target[uid][1])
            for uid in kept
            if current[uid][0] == target[uid][0] and current[uid][1] != target[uid][1]
        ),
        key=lambda names: names[0].lower(),
    )
    return ControlChanges(
        added=tuple(
            sorted((target[uid][1] for uid in target.keys() - current.keys()), key=str.lower)
        ),
        removed=tuple(sorted((current[uid][1] for uid in removed_ids), key=str.lower)),
        reinterpreted=tuple(reinterpreted),
        unchanged=len(kept) - len(reinterpreted),
        references=_references(hass, removed_entities),
    )
