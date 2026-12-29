"""Per-bed storage for app-local state (``BedController.persisted_app_state``).

One Home Assistant Store per physical address holds a slot for each bed type
and app profile (the protocol variant, unless the controller supplies a finer
key), so a profile change never reads another profile's state. The address
already separates the sides of a two-address pair. Coordinators sharing an
address share one instance, so their saves never overwrite each other's slot.
The coordinator restores a slot into every new controller and saves it whenever
the controller publishes state. Changing profile keeps every profile's slot,
so changing back restores that profile's preferences.
The reserved profile-recommendation slot retains support decision history even
after the last config entry is removed; ordinary app preferences are forgotten.

Where a value belongs:

- Config entry data/options hold configuration: what the user chooses in the
  config or options flow, and capability snapshots that decide which entities
  exist (a change there reloads the entry).
- This store holds everything else a controller remembers for its app across
  restarts: values the user changes through entities or actions (levels,
  intensities, timers, movement settings), saved memories and their runtime
  names, and passive records read from the bed such as serials and versions.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from typing import Any, Final

from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CoreState, Event, HomeAssistant
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from homeassistant.util.json import SerializationError

from .app_session import drop_app_sessions
from .beds.cancellation import settled
from .const import DOMAIN
from .runtime_data import DomainKey, domain_registry

_REGISTRY_KEY: DomainKey[dict[str, AppStateStore]] = DomainKey("app_state_stores")
_LOGGER = logging.getLogger(__name__)
PROFILE_DECISIONS_SLOT: Final = "profile_recommendations"


class _AppStateStorage(Store[dict[str, dict[str, Any]]]):
    """Offer confirmed writes alongside Home Assistant's usual best-effort saves."""

    _write_confirmed: bool | None = None

    def __init__(self, hass: HomeAssistant, key: str, app_state_lock: asyncio.Lock) -> None:
        super().__init__(hass, 1, key)
        self._app_state_lock = app_state_lock

    async def _async_callback_final_write(self, _event: Event) -> None:
        # Store may defer a save requested during shutdown to its own listener.
        async with self._app_state_lock:
            await settled(super()._async_callback_final_write(_event))

    async def async_save_confirmed(self, data: dict[str, dict[str, Any]]) -> None:
        """Return only after the file write succeeded, under the app-state lock."""
        if self.hass.state is CoreState.stopping:
            raise OSError("Home Assistant is stopping")
        self._write_confirmed = False
        try:
            await self.async_save(data)
            if not self._write_confirmed:
                raise OSError("Home Assistant did not write the app state")
        finally:
            self._write_confirmed = None

    async def _async_write_data(self, data: dict[str, Any]) -> None:
        try:
            await super()._async_write_data(data)
        except (WriteError, SerializationError) as err:
            if self._write_confirmed is not None:
                # Store catches and logs these exceptions. Confirmed callers need the error.
                raise OSError("Unable to write app state") from err
            raise
        if self._write_confirmed is not None:
            self._write_confirmed = True


def app_state_storage_key(address: str) -> str:
    """Return the storage key for one physical bed address."""
    return f"{DOMAIN}.app_state_{address.replace(':', '_').lower()}"


def app_state_slot(bed_type: str | None, variant: str | None, key: str | None = None) -> str:
    """Return the slot of one profile within an address's store."""
    return f"{bed_type}:{key or variant or 'auto'}"


class AppStateStore:
    """Every profile slot stored for one physical address."""

    def __init__(self, hass: HomeAssistant, address: str) -> None:
        self._lock = asyncio.Lock()
        self._store = _AppStateStorage(hass, app_state_storage_key(address), self._lock)
        self._data: dict[str, dict[str, Any]] | None = None
        self._pending = False
        self._pending_confirmation = False
        self._cancel_save: Callable[[], None] | None = None
        self._cancel_final_write: Callable[[], None] | None = None

    async def _async_load(self) -> dict[str, dict[str, Any]]:
        if self._data is None:
            # Home Assistant may write a migrated envelope while loading it.
            stored = await settled(self._store.async_load(), eager_start=True)
            self._data = (
                {key: dict(value) for key, value in stored.items() if isinstance(value, dict)}
                if isinstance(stored, dict)
                else {}
            )
        return self._data

    async def async_slot(self, slot: str) -> dict[str, Any]:
        """Return a copy of one slot, loading the store on first use."""
        async with self._lock:
            data = await self._async_load()
        return dict(data.get(slot, {}))

    def update(self, slot: str, state: Mapping[str, Any]) -> None:
        """Schedule a save when a loaded slot changed."""
        if self._data is None or self._data.get(slot) == state:
            return
        self._data[slot] = dict(state)
        self._schedule_save()

    async def async_write(self, slot: str, state: Mapping[str, Any]) -> None:
        """Write one slot now; on failure raise and keep the previous value."""
        await self.async_update(slot, lambda _: state)

    async def async_update(
        self,
        slot: str,
        update: Callable[[dict[str, Any]], Mapping[str, Any]],
        *,
        defer_on_error: bool = False,
    ) -> dict[str, Any]:
        """Read, update and save a slot under one lock, without losing concurrent edits."""
        return await self._async_update(slot, update, defer_on_error=defer_on_error)

    async def async_update_durable(
        self, slot: str, update: Callable[[dict[str, Any]], Mapping[str, Any]], *,
        retain_on_error: bool = False,
    ) -> None:
        """Commit an edit or raise. A safety revocation can remain active while the save retries."""
        await self._async_update(slot, update, confirm_write=True, retain_on_error=retain_on_error)

    async def _async_update(
        self,
        slot: str,
        update: Callable[[dict[str, Any]], Mapping[str, Any]],
        *,
        defer_on_error: bool = False,
        confirm_write: bool = False,
        retain_on_error: bool = False,
    ) -> dict[str, Any]:
        async with self._lock:
            data = await self._async_load()
            state = dict(update(dict(data.get(slot, {}))))
            if not confirm_write and data.get(slot) == state:
                return dict(state)

            async def commit() -> None:
                pending = self._pending
                self._pending = False
                self._cancel_scheduled_save()
                try:
                    save = (
                        self._store.async_save_confirmed
                        if confirm_write or self._pending_confirmation
                        else self._store.async_save
                    )
                    await save({**data, slot: state})
                except OSError:
                    if not defer_on_error:
                        if retain_on_error:
                            data[slot] = state
                            self._pending_confirmation = True
                        if pending or retain_on_error:
                            self._schedule_save()
                        raise
                    # The settings have already committed. Keep their history and retry.
                    self._schedule_save()
                    _LOGGER.warning(
                        "Unable to persist committed profile history; retry scheduled",
                        exc_info=True,
                    )
                else:
                    self._pending_confirmation = False
                data[slot] = state

            # The executor write and cache update settle before another writer can enter.
            await settled(commit(), eager_start=True)
            # Updates during the write remain pending for the next locked save.
            return dict(state)

    async def async_save(self) -> None:
        """Flush pending changes at unload; retain failures for a later retry."""
        # Reloads can unload the entry while a profile decision is being saved.
        async with self._lock:
            if self._data is None or not self._pending:
                return

            async def flush() -> None:
                self._pending = False
                self._cancel_scheduled_save()
                try:
                    if self._pending_confirmation and self._store.hass.state is not CoreState.stopping:
                        await self._store.async_save_confirmed(self._snapshot())
                    else:
                        await self._store.async_save(self._snapshot())
                except OSError:
                    self._schedule_save()
                    _LOGGER.warning(
                        "Unable to persist app state during unload; retry scheduled", exc_info=True
                    )
                else:
                    self._pending_confirmation = False

            await settled(flush(), eager_start=True)

    async def async_rename_slots(self, old_prefix: str, new_prefix: str) -> None:
        """Move slots from ``old_prefix`` to ``new_prefix`` for a schema migration.

        A slot already stored under the new name is kept.
        """
        async with self._lock:
            data = await self._async_load()
            renamed = {
                new_prefix + slot.removeprefix(old_prefix): state
                for slot, state in data.items()
                if slot.startswith(old_prefix)
            }
            if not renamed:
                return
            kept = {slot: state for slot, state in data.items() if not slot.startswith(old_prefix)}
            updated = {**renamed, **kept}

            async def rename() -> None:
                await self._store.async_save(updated)
                data.clear()
                data.update(updated)

            await settled(rename(), eager_start=True)

    async def async_remove(self, *, keep_slots: Iterable[str] = ()) -> None:
        """Forget app preferences, optionally retaining durable support evidence."""
        async with self._lock:
            slots = frozenset(keep_slots)
            data = await self._async_load() if slots else {}
            retained = {slot: state for slot, state in data.items() if slot in slots}

            async def remove() -> None:
                if retained:
                    await self._store.async_save(retained)
                else:
                    await self._store.async_remove()
                self._data = None
                self._pending = False
                self._pending_confirmation = False
                self._cancel_scheduled_save()

            await settled(remove(), eager_start=True)

    def _schedule_save(self) -> None:
        self._pending = True
        if self._cancel_save is not None:
            self._cancel_save()
        self._cancel_save = async_call_later(self._store.hass, 1, self._async_delayed_save)
        if self._cancel_final_write is None:
            self._cancel_final_write = self._store.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_FINAL_WRITE, self._async_final_write
            )

    async def _async_delayed_save(self, _event: datetime) -> None:
        """Take the delayed snapshot only after obtaining the decision-update lock."""
        await self.async_save()

    async def _async_final_write(self, _event: Event) -> None:
        self._cancel_final_write = None
        await self.async_save()

    def _cancel_scheduled_save(self) -> None:
        for cancel in (self._cancel_save, self._cancel_final_write):
            if cancel is not None:
                cancel()
        self._cancel_save = self._cancel_final_write = None

    def _snapshot(self) -> dict[str, dict[str, Any]]:
        """Copy loaded slots; taking a delayed snapshot cannot confirm persistence."""
        return dict(self._data or {})


def jensen_memory_store_key(address: str) -> str:
    """Jensen keeps app-stored memory positions in one file per bed."""
    return f"{DOMAIN}.jensen_memory.{address.replace(':', '_').lower()}"


def pairlink_sdk_store_key(entry_id: str, address: str | None = None) -> str:
    """A Pairlink entry's SDK metadata file; each side of a pair keeps its own."""
    suffix = f".{address.upper().replace('-', ':')}" if address is not None else ""
    return f"{DOMAIN}.pairlink_sdk.{entry_id}{suffix}"


def _registry(hass: HomeAssistant) -> dict[str, AppStateStore]:
    return domain_registry(hass, _REGISTRY_KEY, dict)


def app_state_store(hass: HomeAssistant, address: str) -> AppStateStore:
    """Return the shared store for one physical address."""
    key = address.upper()
    registry = _registry(hass)
    if key not in registry:
        registry[key] = AppStateStore(hass, address)
    return registry[key]


def discard_app_state_store(hass: HomeAssistant, address: str) -> None:
    """Forget an unsaved address's store object without touching storage."""
    _registry(hass).pop(address.upper(), None)


async def async_remove_app_states(hass: HomeAssistant, addresses: Iterable[str]) -> None:
    """Forget the app state and sessions of beds no config entry owns any more."""
    addresses = list(addresses)
    for address in addresses:
        drop_app_sessions(hass, address)
    for address in addresses:
        # Re-adding the bed uses the same lock while the removal is settling.
        await app_state_store(hass, address).async_remove(keep_slots=(PROFILE_DECISIONS_SLOT,))
        await Store(hass, 1, jensen_memory_store_key(address)).async_remove()
