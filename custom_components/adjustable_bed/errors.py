"""Errors users see, built from the translated keys in ``strings.json``.

Home Assistant shows the translation of the key. The English text is rendered
here too, from the same ``translations/en.json`` string, so the error reads
plainly in logs and anywhere ``str()`` runs without Home Assistant to look the
translation up. These builders are the only place an error message is written.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from bleak.exc import BleakError
from homeassistant.exceptions import (
    ConfigEntryError,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)

from .const import DOMAIN

# Read once at import, which Home Assistant runs outside the event loop.
_ENGLISH: dict[str, dict[str, str]] = json.loads(
    (Path(__file__).parent / "translations" / "en.json").read_text(encoding="utf-8")
)["exceptions"]


def _placeholders(values: dict[str, object]) -> dict[str, str]:
    return {name: str(value) for name, value in values.items()}


def _english(key: str, placeholders: dict[str, str]) -> str:
    return _ENGLISH[key]["message"].format(**placeholders)


def keyed(key: str, **placeholders: object) -> tuple[str, dict[str, Any]]:
    """English text and translation keywords, for the integration's own error classes."""
    values = _placeholders(placeholders)
    return _english(key, values), {
        "translation_domain": DOMAIN,
        "translation_key": key,
        "translation_placeholders": values,
    }


class BedNotConnectedError(HomeAssistantError, ConnectionError):
    """The bed could not be reached, or its link was lost.

    Still a ``ConnectionError``, so code that handles a lost link keeps doing so.
    Pass a translation key when the user needs a more specific reason.
    """

    def __init__(
        self, key: str = "bed_not_connected", *, receiver_address: str | None = None, **placeholders: object,
    ) -> None:
        self.receiver_address = receiver_address
        message, keywords = keyed(key, **placeholders)
        super().__init__(message, **keywords)


class BedModelMismatchError(BedNotConnectedError):
    """The bed says it is not the model chosen in setup, so trying again cannot help."""


class SmartOfficeSlotUnavailable(BedNotConnectedError):
    """Return a pre-connect scanner slot rejection to route selection immediately."""

    def __init__(self, source: str) -> None:
        self.source = source
        # A BleakError here would retry the same pinned scanner inside the connector.
        super().__init__()


class BedGattAccessDeniedError(BedNotConnectedError):
    """A receiver explicitly denied startup access to a GATT operation."""

    def __init__(self) -> None:
        super().__init__("bed_gatt_access_denied")


class ComfortBaseManagementBackendError(BedNotConnectedError):
    """The selected backend cannot fence ComfortBase writes before submission."""

    def __init__(self) -> None:
        super().__init__("comfortbase_ore_management_backend")


class SmartrestManagementBackendError(BedNotConnectedError):
    """The Smartrest profile cannot fence writes from HA's management backend."""

    def __init__(self) -> None:
        super().__init__("smartrest_management_backend")


class SherwoodManagementBackendError(BedNotConnectedError):
    """The management backend cannot fence Sherwood writes before submission."""

    def __init__(self) -> None:
        super().__init__("sherwood_management_backend")


class SherwoodProxyResponseError(BedNotConnectedError):
    """A proxy write response cannot identify which Sherwood frame it acknowledges."""

    def __init__(self) -> None:
        super().__init__("sherwood_proxy_response")


class EmonsManagementBackendError(BedNotConnectedError):
    """Emons release timing requires a backend that can fence the write."""

    def __init__(self) -> None:
        super().__init__("emons_management_backend")


class HildingAndersResponseBackendError(BedNotConnectedError):
    """This transport cannot distinguish a late motion reply from a release reply."""

    def __init__(self) -> None:
        super().__init__("hilding_anders_response_backend")


class DrOzAdvertisementError(BedNotConnectedError):
    """The connected source did not supply a qualifying Dr Oz raw packet."""

    def __init__(self) -> None:
        super().__init__("dr_oz_advertisement")


class DrOzBackendError(BedNotConnectedError):
    """The connected backend cannot guard Dr Oz write attempts."""

    def __init__(self) -> None:
        super().__init__("dr_oz_backend")


class BedCommandFailedError(HomeAssistantError, BleakError):
    """A Bluetooth error that ended a command, shown with the integration's wording.

    Still a ``BleakError``, so code that handles one keeps doing so. The message
    keeps the original error's text.
    """

    def __init__(self, error: BleakError) -> None:
        message, keywords = keyed("bluetooth_command_failed", error=error)
        super().__init__(message, **keywords)


class BedCommandTimedOutError(HomeAssistantError, TimeoutError):
    """A command that did not finish in time, shown with the integration's wording.

    Still a ``TimeoutError``, so code that handles one keeps doing so.
    """

    def __init__(self) -> None:
        message, keywords = keyed("bed_command_timed_out")
        super().__init__(message, **keywords)


@contextmanager
def bluetooth_errors_translated() -> Generator[None]:
    """Raise a Bluetooth error or a timeout that ends a command in the integration's wording."""
    try:
        yield
    except HomeAssistantError:
        raise
    except BleakError as err:
        raise BedCommandFailedError(err) from err
    except TimeoutError as err:
        raise BedCommandTimedOutError from err


def invalid(key: str, **placeholders: object) -> ServiceValidationError:
    """A request the user can correct."""
    values = _placeholders(placeholders)
    return ServiceValidationError(
        _english(key, values),
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=values,
    )


class PairedCapabilityRefused(ServiceValidationError):
    """A report on a checked pair refused this command before its write."""

    def __init__(self, links_are_current: Callable[[], bool]) -> None:
        message, kwargs = keyed("option_unavailable")
        super().__init__(message, **kwargs)
        self.links_are_current = links_are_current


def rejected(err: BaseException) -> ServiceValidationError:
    """A bed's own reason for refusing a request, passed on as it is."""
    return invalid("action_rejected", reason=err)


def failed(key: str, **placeholders: object) -> HomeAssistantError:
    """A request that could not be carried out."""
    values = _placeholders(placeholders)
    return HomeAssistantError(
        _english(key, values),
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=values,
    )


def not_ready(key: str, **placeholders: object) -> ConfigEntryNotReady:
    """Why a bed could not start; shown on the integration card while it retries."""
    values = _placeholders(placeholders)
    return ConfigEntryNotReady(
        _english(key, values),
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=values,
    )


def setup_stopped(key: str, **placeholders: object) -> ConfigEntryError:
    """Why a bed cannot start until the user changes it; Home Assistant does not retry."""
    values = _placeholders(placeholders)
    return ConfigEntryError(
        _english(key, values),
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=values,
    )
