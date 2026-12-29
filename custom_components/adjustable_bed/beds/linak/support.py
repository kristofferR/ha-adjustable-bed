"""Admission of a Bed Control side's separately configured support receiver."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS

from ...command_scheduler import (
    copy_context_without_command,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
)
from ...const import CONF_LINAK_SUPPORT_ENTRY, DOMAIN, PAIR_SIDES
from ...errors import BedNotConnectedError, invalid
from ...pairing import (
    effective_child_data,
    get_child,
    is_bed_control_6_2,
    is_paired,
    pair_member_addresses,
)
from ...runtime_data import loaded_runtime
from ..cancellation import settled

if TYPE_CHECKING:
    from bleak import BleakClient
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from ...coordinator import AdjustableBedCoordinator
    from ...entity_runtime import EntityRuntime
    from ..base import BedController
    from .bed_control import BedControlController


def claimed_support_entries(hass: HomeAssistant, *, except_address: object = None) -> set[str]:
    """Find the support entries assigned to current Bed Control 6.2 receivers."""
    excluded_address = except_address.upper() if isinstance(except_address, str) else None
    claimed: set[str] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        if is_paired(entry.data):
            sides = [
                effective_child_data(entry.data, side, entry.options)
                for side in PAIR_SIDES if get_child(entry.data, side)
            ]
        else:
            sides = [{**entry.data, CONF_LINAK_SUPPORT_ENTRY: entry.options.get(
                CONF_LINAK_SUPPORT_ENTRY, entry.data.get(CONF_LINAK_SUPPORT_ENTRY),
            )}]
        for side_data in sides:
            claim = side_data.get(CONF_LINAK_SUPPORT_ENTRY)
            if (
                is_bed_control_6_2(side_data)
                and isinstance(claim, str) and claim != "none"
                and (excluded_address is None or str(side_data.get(CONF_ADDRESS)).upper() != excluded_address)
            ):
                claimed.add(claim)
    return claimed


def support_choices(
    hass: HomeAssistant, data: Mapping[str, object], entry_id: str | None,
) -> dict[str, str]:
    """Offer standalone Bed Control 6.2 entries owned by at most one main."""
    claimed = claimed_support_entries(hass, except_address=data.get(CONF_ADDRESS))
    if entry_id in claimed:
        return {}
    entries = hass.config_entries.async_entries(DOMAIN)
    reserved_addresses = {
        address for entry in entries if is_paired(entry.data)
        for address in pair_member_addresses(entry.data)
    }
    if isinstance(owner_address := data.get(CONF_ADDRESS), str):
        reserved_addresses.add(owner_address.upper())
    return {
        entry.entry_id: entry.title
        for entry in entries
        if entry.entry_id != entry_id
        and entry.entry_id not in claimed
        and not is_paired(entry.data)
        and is_bed_control_6_2(entry.data)
        and isinstance(address := entry.data.get(CONF_ADDRESS), str)
        and address.upper() not in reserved_addresses
        and {**entry.data, **entry.options}.get(CONF_LINAK_SUPPORT_ENTRY) in (None, "none")
    }


def support_selection_valid(
    hass: HomeAssistant, data: Mapping[str, object], entry_id: str | None = None,
) -> bool:
    """Recheck the staged support assignment against current configuration."""
    selected = data.get(CONF_LINAK_SUPPORT_ENTRY)
    return (
        not is_bed_control_6_2(data)
        or selected in (None, "none")
        or isinstance(selected, str) and selected in support_choices(hass, data, entry_id)
    )


def configured_support(owner: AdjustableBedCoordinator) -> AdjustableBedCoordinator | None:
    from ...coordinator import AdjustableBedCoordinator

    selected = owner.entry.options.get(CONF_LINAK_SUPPORT_ENTRY, owner.entry.data.get(CONF_LINAK_SUPPORT_ENTRY))
    if not isinstance(selected, str) or selected == "none":
        return None
    if selected not in support_choices(owner.hass, owner.entry.data, owner.entry.entry_id):
        raise invalid("linak_support_unavailable")
    target = loaded_runtime(owner.hass, selected)
    if not isinstance(target, AdjustableBedCoordinator):
        raise invalid("linak_support_unavailable")
    return target


def watch_support_capabilities(
    hass: HomeAssistant, entry: ConfigEntry, owner: EntityRuntime, discover: Callable[[], None],
) -> None:
    """Refresh the main's covers when its support finishes setup or reconnects."""
    from ...coordinator import AdjustableBedCoordinator

    selected = owner.entry.options.get(CONF_LINAK_SUPPORT_ENTRY, owner.entry.data.get(CONF_LINAK_SUPPORT_ENTRY))
    support = hass.config_entries.async_get_entry(selected) if isinstance(selected, str) and selected != "none" else None
    if support is None:
        return
    unsubscribe_link: Callable[[], None] | None = None

    def on_connection(connected: bool) -> None:
        if connected:
            discover()

    def remove_link_watch() -> None:
        nonlocal unsubscribe_link
        if unsubscribe_link is not None:
            unsubscribe_link()
            unsubscribe_link = None

    def on_entry_state() -> None:
        nonlocal unsubscribe_link
        remove_link_watch()
        if support.state is ConfigEntryState.LOADED:
            target = loaded_runtime(hass, support.entry_id)
            if isinstance(target, AdjustableBedCoordinator):
                unsubscribe_link = target.register_connection_state_callback(on_connection)
                discover()

    entry.async_on_unload(support.async_on_state_change(on_entry_state))
    entry.async_on_unload(remove_link_watch)
    on_entry_state()


@dataclass
class SupportWrite:
    packet: bytes
    result: asyncio.Future[bool]
    cleanup: bool
    characteristic: str | None
    before_write: Callable[[], None] | None


class SupportLane:
    """Keep the support's scheduler and GATT session owned for one sequence."""

    def __init__(self, release: bytes | None) -> None:
        loop = asyncio.get_running_loop()
        self._ready: asyncio.Future[tuple[BedControlController, BleakClient | None]] = loop.create_future()
        self._queue: asyncio.Queue[SupportWrite | None] = asyncio.Queue()
        self._release = release
        self._task: asyncio.Task[None]
        self._target: AdjustableBedCoordinator
        self._stop_epoch: int

    @property
    def controller(self) -> BedControlController:
        return self._ready.result()[0]

    def require_active(self) -> None:
        """Check the support reservation before the main sends another frame."""
        if self._target.stop_epoch != self._stop_epoch:
            raise invalid("bed_changed")
        controller, client = self._ready.result()
        if (
            self._task.done() or self._target.controller is not controller
            or client is None or controller.client is not client or not client.is_connected
        ):
            raise BedNotConnectedError

    async def _run(self, controller: BedController) -> None:
        from .bed_control import BedControlController

        if not isinstance(controller, BedControlController):
            raise BedNotConnectedError
        await controller.async_validate_linked_readiness()
        client = controller.client
        self._ready.set_result((controller, client))
        attempted = False

        def mark_attempted() -> None:
            nonlocal attempted
            attempted = True

        async def release() -> None:
            if (
                attempted and self._release is not None and client is not None
                and controller.client is client and client.is_connected
            ):
                await controller._write_carpe(self._release, client, cancel_event=asyncio.Event())

        async with controller.releasing(release):
            while (write := await self._queue.get()) is not None:
                if write.result.cancelled():
                    continue
                sent = False

                def mark_sent() -> None:
                    nonlocal sent
                    sent = True

                def before_write() -> None:
                    if not write.cleanup and write.result.cancelled():
                        note_frame_skipped()
                        raise invalid("bed_changed")
                    if write.before_write is not None:
                        write.before_write()
                    if not write.cleanup:
                        self.require_active()
                        if self._release is not None:
                            mark_attempted()

                try:
                    await controller._write_carpe(
                        write.packet, client,
                        characteristic_uuid=write.characteristic,
                        before_write=before_write,
                        on_write=mark_sent,
                        cancel_event=asyncio.Event() if write.cleanup else None,
                    )
                except Exception as err:
                    if not write.result.done():
                        write.result.set_exception(err)
                else:
                    if write.cleanup:
                        attempted = False
                    if not write.result.done():
                        write.result.set_result(sent)

    async def _await[T](self, future: asyncio.Future[T]) -> T:
        await asyncio.wait((future, self._task), return_when=asyncio.FIRST_COMPLETED)
        if not future.done():
            await self._task
            raise BedNotConnectedError
        return future.result()

    async def send(
        self, packet: bytes, *, cleanup: bool = False, characteristic: str | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        if cleanup and self._target.stop_epoch != self._stop_epoch:
            return  # The support scheduler now owns its STOP.
        if not cleanup:
            self.require_active()
        result: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._queue.put_nowait(SupportWrite(packet, result, cleanup, characteristic, before_write))
        try:
            sent = await self._await(result)
            if not cleanup and (context := current_command_context()) is not None:
                if sent:
                    note_frame_written(context.cancel_event)
                else:
                    note_frame_skipped()
        except BedNotConnectedError:
            if cleanup and self._target.stop_epoch != self._stop_epoch:
                return
            if not cleanup:
                self.require_active()
            raise
        finally:
            if result.done() and not result.cancelled():
                # Cancellation can win the wait after the writer has failed.
                result.exception()
            else:
                result.cancel()

    @asynccontextmanager
    async def acquire(
        self, target: AdjustableBedCoordinator, *, stop_epoch: int,
    ) -> AsyncGenerator[SupportLane]:
        self._target = target
        self._stop_epoch = stop_epoch
        self._task = asyncio.create_task(
            target.async_execute_controller_command(
                self._run, resource="*", read_positions_after_operation=False,
                expected_stop_epoch=stop_epoch,
            ),
            context=copy_context_without_command(),
        )
        try:
            await self._await(self._ready)
            yield self
        finally:
            if not self._ready.done():
                self._task.cancel()
            self._queue.put_nowait(None)
            await settled(self._settle())

    async def _settle(self) -> None:
        await self._task
