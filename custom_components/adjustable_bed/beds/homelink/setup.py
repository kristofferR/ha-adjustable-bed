"""Admission, active setup and entry ownership for a single HomeLink electric bed."""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, TypedDict

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.storage import Store

from ...codec import homelink as codec
from ...const import BED_TYPE_HOMELINK, CONF_BED_TYPE, CONF_MOTOR_COUNT, DOMAIN
from ...controller_factory import create_controller
from ...errors import BedNotConnectedError, not_ready, setup_stopped
from ...profiles import homelink as app
from ...runtime_data import DomainKey, domain_registry, loaded_runtime
from ...setup_operation import OperationOutcome, OperationResult
from ..cancellation import settled
from .transport import Session, adapters

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


@dataclass(frozen=True, slots=True, repr=False)
class Request:
    target: app.Target
    did: bytes | None


_RESERVATIONS = DomainKey[dict[str, Request]]("_homelink_reservations")


class Allocation(TypedDict):
    family: str
    device: str
    address: int


_ALLOCATION_LOCK = DomainKey[asyncio.Lock]("_homelink_allocation_lock")


def _store(hass: HomeAssistant) -> Store[dict[str, Allocation]]:
    return Store(hass, 1, f"{DOMAIN}.homelink_allocations", private=True, atomic_writes=True)


async def _record_assignment(hass: HomeAssistant, target: app.Target, did: bytes) -> None:
    # A missing heartbeat does not undo a transmitted registration. Keep the
    # address bound even if the entry never gets created or is later removed.
    async with domain_registry(hass, _ALLOCATION_LOCK, asyncio.Lock):
        allocations = await _store(hass).async_load() or {}
        assignment = Allocation(
            family=hashlib.sha256(target.key).hexdigest(),
            device=hashlib.sha256(did).hexdigest(),
            address=target.address,
        )
        if allocations.get(target.mac) == assignment:
            return
        allocations[target.mac] = assignment
        await settled(_store(hass).async_save(allocations))
        # Store logs write errors. Require the durable copy before advertising.
        if await _store(hass).async_load() != allocations:
            raise BedNotConnectedError("homelink_unavailable")


def setup_schema(sources: dict[str, str]) -> vol.Schema:
    secret = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
    return vol.Schema(
        {
            vol.Required(app.SOURCE): vol.In(
                {source: f"{adapter} ({source})" for source, adapter in sources.items()}
            ),
            vol.Required("key_type", default="key"): vol.In(
                {"key": "Family key (hex)", "legacy": "Legacy family ID", "v2": "V2 family ID"}
            ),
            vol.Required("family"): secret,
            vol.Optional(app.ADDRESS): str,
            vol.Optional(app.DID): secret,
            vol.Optional("used_addresses"): str,
            vol.Required("owned", default=False): bool,
        }
    )


def release(hass: HomeAssistant, flow_id: str) -> None:
    domain_registry(hass, _RESERVATIONS, dict).pop(flow_id, None)


def _occupied(
    hass: HomeAssistant, key: bytes, did: bytes | None, *, exclude: str | None = None
) -> set[int]:
    occupied: set[int] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == exclude or entry.data.get(CONF_BED_TYPE) != BED_TYPE_HOMELINK:
            continue
        if did and entry.data.get(app.DID) == did.hex():
            raise ValueError
        if entry.data.get(app.KEY) == key.hex():
            occupied.add(entry.data[app.ADDRESS])
    return occupied


def _number(text: str) -> int:
    if not re.fullmatch("[1-9][0-9]{0,3}", text) or int(text) > 4095:
        raise ValueError
    return int(text)


async def reserve(
    hass: HomeAssistant, flow_id: str, mac: str, values: Mapping[str, Any]
) -> Request:
    source = values[app.SOURCE]
    if any(e.data.get(CONF_ADDRESS) == mac for e in hass.config_entries.async_entries(DOMAIN)):
        raise ValueError
    if values.get("owned") is not True or source not in adapters(hass):
        raise ValueError
    family = values["family"]
    if values["key_type"] == "key":
        if not re.fullmatch("[0-9a-fA-F]{8}", family):
            raise ValueError
        key = bytes.fromhex(family)
    else:
        key = codec.family_key(family, legacy=values["key_type"] == "legacy")
    known = values.get(app.ADDRESS, "").strip()
    identity = values.get(app.DID, "").strip()
    if bool(known) == bool(identity):
        raise ValueError
    did = None
    if identity:
        if not re.fullmatch("[0-9a-fA-F]{12}", identity):
            raise ValueError
        did = bytes.fromhex(identity)
    async with domain_registry(hass, _ALLOCATION_LOCK, asyncio.Lock):
        allocations = await _store(hass).async_load() or {}
    family_id = hashlib.sha256(key).hexdigest()
    device_id = hashlib.sha256(did).hexdigest() if did else None
    previous = allocations.get(mac)
    if previous and (
        previous["family"] != family_id or (device_id and previous["device"] != device_id)
    ):
        raise ValueError
    occupied = _occupied(hass, key, did)
    for owner, assignment in allocations.items():
        if owner == mac:
            continue
        if assignment["device"] == device_id:
            raise ValueError
        if assignment["family"] == family_id:
            occupied.add(assignment["address"])
    reservations = domain_registry(hass, _RESERVATIONS, dict)
    for other in reservations.values():
        if other.target.mac == mac or (did and other.did == did):
            raise ValueError
        if other.target.key == key:
            occupied.add(other.target.address)
    if known:
        address = _number(known)
        if address in occupied or (previous and previous["address"] != address):
            raise ValueError
    else:
        if used := values.get("used_addresses", "").strip():
            occupied.update(_number(item.strip()) for item in used.split(","))
        if previous:
            address = previous["address"]
            if address in occupied:
                raise ValueError
        else:
            available = sorted(set(range(1, 255)) - occupied)
            if not available:
                raise ValueError
            address = secrets.choice(available)
    request = Request(app.Target(mac, source, address, key), did)
    reservations[flow_id] = request
    return request


async def verify(hass: HomeAssistant, request: Request, *, register: bool) -> OperationResult:
    target = request.target
    session = Session(target)
    data = {
        CONF_ADDRESS: target.mac,
        CONF_NAME: "HomeLink bed",
        CONF_BED_TYPE: BED_TYPE_HOMELINK,
        CONF_MOTOR_COUNT: 2,
        app.KEY: target.key.hex(),
        app.ADDRESS: target.address,
        app.SOURCE: target.source,
        "homelink_confirmed": target.mac,
    }
    try:
        await session.open(hass)
        if request.did is not None:
            if not register:
                return OperationResult(OperationOutcome.CANCELLED)
            pending = await session.discover()
            if pending is None or pending.did != request.did:
                return OperationResult(OperationOutcome.ROUTE_MISMATCH)
            await _record_assignment(hass, target, pending.did)
            beat = await session.register(pending)
            if beat is None or not beat.version:
                return OperationResult(OperationOutcome.TIMEOUT)
            data.update(
                {
                    app.DID: request.did.hex(),
                    "homelink_version": beat.version,
                    "homelink_group": beat.group,
                }
            )
        state = await session.query(setup=True)
        if request.did is None and (state is None or codec.readings(state.data) is None):
            return OperationResult(OperationOutcome.ROUTE_MISMATCH)
        return OperationResult(OperationOutcome.SUCCESS, payload=data)
    except BedNotConnectedError, ImportError:
        return OperationResult(OperationOutcome.CONNECTION_FAILED)
    finally:
        session.close()


async def setup_local(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: AdjustableBedCoordinator,
    finish: Callable[[], Awaitable[None]],
) -> bool:
    data = entry.data
    try:
        mac = data[CONF_ADDRESS]
        if data["homelink_confirmed"] != mac or entry.unique_id != mac:
            raise ValueError
        key = bytes.fromhex(data[app.KEY])
        address = data[app.ADDRESS]
        did = bytes.fromhex(data[app.DID]) if app.DID in data else None
        if (
            len(key) != 4
            or type(address) is not int
            or not 1 <= address <= 4095
            or address in _occupied(hass, key, did, exclude=entry.entry_id)
        ):
            raise ValueError
        target = app.Target(mac, data[app.SOURCE], address, key)
    except KeyError, ValueError, TypeError:
        raise setup_stopped("homelink_invalid") from None
    controller = await create_controller(coordinator, BED_TYPE_HOMELINK, None, None)
    from .controller import HomeLinkController

    assert isinstance(controller, HomeLinkController)
    session = Session(target)
    controller.session = session
    try:
        await session.open(hass)
        await coordinator.async_start_local_controller(controller)
        await finish()
    except BaseException as err:
        session.close()
        if isinstance(err, (BedNotConnectedError, ImportError)):
            raise not_ready("homelink_unavailable") from None
        raise

    async def poll(_: object) -> None:
        try:
            await controller.read_positions()
        except BedNotConnectedError:
            pass  # Offline until the next successful poll.

    entry.async_on_unload(async_track_time_interval(hass, poll, timedelta(seconds=app.POLL_S)))
    return True


class ScenesFlow(OptionsFlow):
    """Capture the current local angles. A scene is never a bed memory write."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_homelink_scenes(user_input)

    async def async_step_homelink_scenes(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        scenes = dict(self.config_entry.options.get(app.SCENES, {}))
        errors: dict[str, str] = {}
        if user_input is not None:
            identity = user_input["scene"]
            name = user_input.get("name", "").strip()
            capture = user_input["capture"]
            if user_input["delete"]:
                if identity not in scenes or not user_input["confirm"]:
                    errors["base"] = "homelink_confirm"
                else:
                    del scenes[identity]
            elif identity in scenes and capture and not user_input["confirm"]:
                errors["base"] = "homelink_confirm"
            elif (
                not name
                or sum(1 if ord(ch) < 128 else 2 if ord(ch) <= 65535 else 4 for ch in name) > 12
            ):
                errors["name"] = "homelink_name"
            elif identity == "new" or capture:
                from ...coordinator import AdjustableBedCoordinator
                from .controller import HomeLinkController

                runtime = loaded_runtime(self.hass, self.config_entry.entry_id)
                controller = (
                    runtime.controller if isinstance(runtime, AdjustableBedCoordinator) else None
                )
                try:
                    sample = (
                        await controller.capture_angles()
                        if isinstance(controller, HomeLinkController)
                        else None
                    )
                except BedNotConnectedError:
                    sample = None
                if sample is None:
                    errors["base"] = "homelink_unavailable"
                else:
                    if identity == "new":
                        identity = secrets.token_hex(8)
                    scenes[identity] = {"name": name, "back": sample.back, "legs": sample.foot}
            else:
                scenes[identity] = {**scenes[identity], "name": name}
            if not errors:
                return self.async_create_entry(
                    data={**self.config_entry.options, app.SCENES: scenes}
                )
        choices = {"new": "New position", **{key: value["name"] for key, value in scenes.items()}}
        return self.async_show_form(
            step_id="homelink_scenes",
            data_schema=vol.Schema(
                {
                    vol.Required("scene", default="new"): vol.In(choices),
                    vol.Optional("name"): str,
                    vol.Required("capture", default=False): bool,
                    vol.Required("delete", default=False): bool,
                    vol.Required("confirm", default=False): bool,
                }
            ),
            errors=errors,
        )
