"""The setup a bed ran before its last Reconfigure change, so it can switch back.

Trying another app replaces the answers the saved one was set up with.
Applying a change remembers the setup it leaves, and Reconfigure then offers
it again with those answers. Only the latest one is kept, so switching back
remembers the setup it leaves in turn. It lives in its own store, never in the
entry, and goes with the entry.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import (
    BED_TYPE_SLEEP_ASSIST_PRO,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_PAIR_MODE,
    DOMAIN,
    RUNTIME_BOND_KEYS,
)
from .pairing import (
    SPLIT_RETAINED_KEYS,
    is_paired,
    pair_member_addresses,
    swap_pair_sides,
)

# What the receiver is reached by and has proven since. A setup switched back
# to keeps these as they are now, as a separated bed does.
CURRENT_KEYS = (*SPLIT_RETAINED_KEYS, *RUNTIME_BOND_KEYS, CONF_BLE_DEVICE_NAME, CONF_NAME)


class PreviousSetup(TypedDict):
    """An entry's data and options as they were before its last change."""

    data: dict[str, Any]
    options: dict[str, Any]


# Entry ID -> its previous setup.
type _Records = dict[str, PreviousSetup]
_STORE: HassKey[tuple[Store[_Records], _Records]] = HassKey(f"{DOMAIN}_previous_setups")


async def _async_state(hass: HomeAssistant) -> tuple[Store[_Records], _Records]:
    if (state := hass.data.get(_STORE)) is None:
        store: Store[_Records] = Store(hass, 1, f"{DOMAIN}.previous_setups")
        # A concurrent first use keeps the records the first load stored.
        state = hass.data.setdefault(_STORE, (store, await store.async_load() or {}))
    return state


def _same_bed(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    """Return True while the entry is still combined, or not, the way it was."""
    return (
        is_paired(previous) == is_paired(current)
        and previous.get(CONF_PAIR_MODE) == current.get(CONF_PAIR_MODE)
        and pair_member_addresses(previous) == pair_member_addresses(current)
    )


async def async_previous_setup(hass: HomeAssistant, entry: ConfigEntry) -> PreviousSetup | None:
    """Return the setup the entry can switch back to, if it still fits the entry.

    A setup remembered before schema 5.13 or 5.14 may name a bed type those
    steps fold, such as Okin DOT or Ergomotion; it is returned as the
    migration saves it.
    """
    from . import migrate_v5_13_entry, migrate_v5_14_entry

    previous = (await _async_state(hass))[1].get(entry.entry_id)
    if previous is None:
        return None
    data, options = previous["data"], previous["options"]
    if is_paired(data) and pair_member_addresses(data) != pair_member_addresses(entry.data):
        # The sides may have been swapped since. Other beds still differ below.
        data = swap_pair_sides(data)
    if not _same_bed(data, entry.data):
        return None
    for migrate in (migrate_v5_13_entry, migrate_v5_14_entry):
        data, options = migrate(data, options, from_version=5, from_minor_version=12)
    return PreviousSetup(data=data, options=options)


async def async_remember_previous_setup(
    hass: HomeAssistant, entry_id: str, data: Mapping[str, Any], options: Mapping[str, Any]
) -> None:
    """Remember the setup an applied change leaves."""
    store, records = await _async_state(hass)
    records[entry_id] = PreviousSetup(data=dict(data), options=dict(options))
    await store.async_save(records)


async def async_forget_previous_setup(hass: HomeAssistant, entry_id: str) -> None:
    """Forget a removed entry's previous setup."""
    store, records = await _async_state(hass)
    if records.pop(entry_id, None) is not None:
        await store.async_save(records)


def with_current_keys(previous: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    """Return a previous setup with the receiver's current connection and bond state."""
    staged = dict(previous)
    app_receiver_id = BED_TYPE_SLEEP_ASSIST_PRO in (
        previous.get(CONF_BED_TYPE), current.get(CONF_BED_TYPE),
    )
    for key in CURRENT_KEYS:
        if key == CONF_BLE_DEVICE_NAME and app_receiver_id:
            # Sleep Assist Pro stores the app's receiver ID in this field.
            continue
        if key in current:
            staged[key] = current[key]
        else:
            staged.pop(key, None)
    return staged
