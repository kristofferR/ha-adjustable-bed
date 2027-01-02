"""Bounded in-memory evidence, including installations which log to stdout."""

from __future__ import annotations

import codecs
import logging
import re
from collections import deque
from collections.abc import Generator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from copy import copy
from datetime import UTC, datetime

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_CLOSE
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util.hass_dict import HassKey

from .beds.kaidi import protocol as kaidi
from .codec import zleep
from .const import DOMAIN
from .diagnostic_payloads import PRIVATE_COMPANIES
from .profiles import delavender, massage_mattress

MAX_LOG_ENTRIES = 500
MAX_PAIRING_LOG_ENTRIES = 200
MAX_PAIRING_AUTH_ENTRIES = 20
MAX_PAIRING_LOG_ADDRESSES = 4
MAX_LOG_MESSAGE_LENGTH = 4096
_LOGGER_NAMES = (
    "custom_components.adjustable_bed",
    "homeassistant.components.bluetooth",
    "habluetooth",
    "bleak",
    "bleak_esphome",
    "bleak_retry_connector",
)
_PAIRING_TARGET: ContextVar[str | None] = ContextVar("adjustable_bed_pairing_target", default=None)
_SECRETS = re.compile(
    r"(?i)(\b(?:\w*_pin|pin|passkey|password|noise_psk|encryption_key|api_key|ltk|irk|csrk|"
    r"bryte_license|bryte_serial|tec_moon_unit_id|authorization|token|\w*_token|secret|\w*_secret)\b['\"]?\s*[:=]\s*)"
    r"(?:'[^']*'|\"[^\"]*\"|(?:Bearer\s+)?[^\s,;}]+)"
)
# BlueZ prints D-Bus variants and HA prints merged manufacturer dictionaries.
# Drop the whole record so nested bytes and multiline representations stay private.
_PRIVATE_AD = re.compile(
    r"(?is)manufacturer[ _]?data.*?\b(?:"
    + "|".join(f"{company}|0x{company:04x}" for company in sorted(PRIVATE_COMPANIES))
    + rf")\b|service[ _]?data.*?\b{zleep.ADVERTISEMENT}['\"]?\s*:"
)
_DELAVENDER_NAME = re.compile(r"(?<![\w:])(?:" + "|".join(delavender.PREFIXES) + ")(?!:)")
# Skip quoted data (including the BlueZ signature 'a{qv}') and stop at the
# dictionary's closing brace. A source address can also contain "06:".
_MANUFACTURER_FIELD = re.compile(r"""(?i)manufacturer[ _]?data['"]?(?=\s*[:={<])""")
_EMPTY_MANUFACTURER = re.compile(r"\s*[:=]\s*(?:\{\s*\}|None\b)")
_QUOTED = r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
_MANUFACTURER_ITEM = re.compile(
    r"""(?i)[{,]\s*['"]?(0x[0-9a-f]{1,4}|[0-9]{1,5})['"]?\s*:\s*|(\})|"""
    + _QUOTED
)
# Bounded to a single advertising field. No evaluation of arbitrary log text.
_MANUFACTURER_BYTES = re.compile(
    r"""(?:<[\w.]*Variant \(['"]ay['"], |bytearray\()?"""
    r"""b(['"])((?:\\x[\da-fA-F]{2}|\\[\\'"nrt]|(?!\1)[^\\\r\n]){0,254})\1"""
)
_BLE_GATT_PAYLOAD = re.compile(
    r"(?im)(\b(?:read|reading|write|writing|notification(?:\s+from)?|notify(?:\s+from)?)"
    r"\s+(?:gatt\s+)?(?:characteristic|descriptor)\b"
    r"[^\r\n]*?:\s*)[^\r\n]*"
)
_BLE_NOTIFICATION_PAYLOAD = re.compile(
    r"(?im)(\bnotification\b[^\r\n]*?:\s*)(?:bytearray\(|b['\"]|[0-9a-f]{16,})[^\r\n]*"
)
# The integration's own notification lines, whatever the payload length.
_GATT_NOTIFY_PAYLOAD = re.compile(
    r"(\b(?:GATT notify from \S+ \([^)\r\n]*\)|Notification on \S+): )[0-9a-fA-F]+"
)
_BYTES_REPR = rf"b{_QUOTED}"
# Bleak's BlueZ backend logs D-Bus signals (values in Variants) and its cached
# properties (values unpacked), GATT values included.
_DBUS_GATT_VALUE = re.compile(
    rf"('Value': )(?:<[\w.]*Variant \('ay', {_BYTES_REPR}\)>|bytearray\({_BYTES_REPR}\)|{_BYTES_REPR})"
)
# Bleak's CoreBluetooth backend warns about an update nothing waited for.
_COREBLUETOOTH_VALUE = re.compile(r"(\bwith value: ).*?( and error: )")
_FAILED_BLE_WRITE_PAYLOAD = re.compile(
    r"(?i)(\b(?:could not|failed to)\s+write\s+value\s+).+?"
    r"(\s+to\s+(?:characteristic|descriptor)\b)"
)
DATA_SUPPORT_LOGS: HassKey[SupportLogBuffer] = HassKey("adjustable_bed_support_logs")


def contains_manufacturer_data(message: str) -> bool:
    """BlueZ can log just the changed property, without its device name."""
    return _MANUFACTURER_FIELD.search(message) is not None


def _private_manufacturer_log(message: str) -> bool:
    """BlueZ may log an ID without any device name. Keep only known public records."""
    for field in _MANUFACTURER_FIELD.finditer(message):
        if _EMPTY_MANUFACTURER.match(message, field.end()):
            continue
        if (
            massage_mattress.has_identity(message)
            or _DELAVENDER_NAME.search(message)
            or delavender.SERVICE in message.lower()
        ):
            return True
        public_record = False
        for match in _MANUFACTURER_ITEM.finditer(message, field.end()):
            if match[2]:
                break
            if not match[1]:
                continue
            company = int(match[1], 16 if match[1].lower().startswith("0x") else 10)
            raw = _MANUFACTURER_BYTES.match(message, match.end())
            if raw is None or company != 0xFFFF:
                return True
            payload = codecs.escape_decode(raw[2].encode())[0]
            advertisement = kaidi.parse_kaidi_manufacturer_payload(payload)
            if advertisement is None or advertisement.adv_type not in (
                kaidi.KAIDI_ADV_TYPE_SINGLE,
                kaidi.KAIDI_ADV_TYPE_BROADCAST,
                kaidi.KAIDI_ADV_TYPE_DISCOVERABLE,
            ):
                return True
            public_record = True
        if not public_record:
            return True
    return False


def sanitize_log_message(message: str) -> str:
    """Keep connection details while removing credentials and BLE payloads."""
    if _PRIVATE_AD.search(message) or _private_manufacturer_log(message):
        return "Bluetooth advertisement data **REDACTED**"
    message = _SECRETS.sub(r"\1**REDACTED**", message)
    message = _BLE_GATT_PAYLOAD.sub(r"\1**REDACTED**", message)
    message = _BLE_NOTIFICATION_PAYLOAD.sub(r"\1**REDACTED**", message)
    message = _GATT_NOTIFY_PAYLOAD.sub(r"\1**REDACTED**", message)
    message = _FAILED_BLE_WRITE_PAYLOAD.sub(r"\1**REDACTED**\2", message)
    message = _DBUS_GATT_VALUE.sub(r"\1**REDACTED**", message)
    message = _COREBLUETOOTH_VALUE.sub(r"\1**REDACTED**\2", message)
    return message[:MAX_LOG_MESSAGE_LENGTH]


class _SanitizedRecordForwarder(logging.Handler):
    """Forward a sanitized copy to root handlers during debug capture."""

    def emit(self, record: logging.LogRecord) -> None:
        sanitized_record = copy(record)
        sanitized_record.msg = sanitize_log_message(self.format(sanitized_record))
        sanitized_record.args = ()
        sanitized_record.exc_info = None
        sanitized_record.exc_text = None
        sanitized_record.stack_info = None
        logging.getLogger().handle(sanitized_record)


class SupportLogBuffer(logging.Handler):
    """Retain recent records without keeping LogRecords or exception objects alive."""

    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self._entries: deque[dict[str, str]] = deque(maxlen=MAX_LOG_ENTRIES)
        self._active_pairings: dict[str, deque[dict[str, str]]] = {}
        self._active_pairing_auth: dict[str, deque[dict[str, str]]] = {}
        self._pairing_counts: dict[str, int] = {}
        self._pairing_history: dict[str, tuple[list[dict[str, str]], bool]] = {}
        self._captures = 0
        self._levels: dict[logging.Logger, int] = {}
        self._propagates: dict[logging.Logger, bool] = {}
        self._forwarder = _SanitizedRecordForwarder(logging.DEBUG)

    def emit(self, record: logging.LogRecord) -> None:
        """Copy relevant records; logging's handler lock serializes writers."""
        if not any(
            record.name == name or record.name.startswith(name + ".")
            for name in _LOGGER_NAMES
        ):
            return
        entry = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "name": record.name,
            "message": sanitize_log_message(self.format(record)),
        }
        self._entries.append(entry)
        for address, pairing in self._active_pairings.items():
            pairing.append(entry)
            self._pairing_counts[address] += 1
        target = _PAIRING_TARGET.get()
        if target in self._active_pairing_auth and record.name == "custom_components.adjustable_bed.beds.sleep_number.auth":
            self._active_pairing_auth[target].append(entry)

    def snapshot(self) -> list[dict[str, str]]:
        """Copy records under the handler lock because workers can log too."""
        self.acquire()
        try:
            return list(self._entries)
        finally:
            self.release()

    def pairing_snapshot(self, address: str) -> tuple[list[dict[str, str]], bool]:
        """Return the latest pairing attempt, even after the general log ring wraps."""
        self.acquire()
        try:
            entries, truncated = self._pairing_history.get(address.upper(), ([], False))
            return list(entries), truncated
        finally:
            self.release()

    @contextmanager
    def capture_pairing(self, address: str) -> Generator[None]:
        """Keep a bounded, sanitized attempt trace for the next support bundle."""
        address = address.upper()
        entries: deque[dict[str, str]] = deque(maxlen=MAX_PAIRING_LOG_ENTRIES)
        auth_entries: deque[dict[str, str]] = deque(maxlen=MAX_PAIRING_AUTH_ENTRIES)
        self.acquire()
        try:
            self._active_pairings[address] = entries
            self._active_pairing_auth[address] = auth_entries
            self._pairing_counts[address] = 0
        finally:
            self.release()
        token = _PAIRING_TARGET.set(address)
        try:
            with self.capture_debug():
                yield
        finally:
            _PAIRING_TARGET.reset(token)
            self.acquire()
            try:
                if self._active_pairings.get(address) is entries:
                    self._active_pairings.pop(address, None)
                    self._active_pairing_auth.pop(address, None)
                    # A full ring might have dropped earlier records. Preserve
                    # that limitation instead of presenting it as complete.
                    truncated = self._pairing_counts.pop(address, 0) > MAX_PAIRING_LOG_ENTRIES
                    retained = list(entries)
                    retained_ids = {id(entry) for entry in retained}
                    retained.extend(entry for entry in auth_entries if id(entry) not in retained_ids)
                    retained.sort(key=lambda entry: entry["timestamp"])
                    self._pairing_history.pop(address, None)
                    self._pairing_history[address] = (retained, truncated)
                    while len(self._pairing_history) > MAX_PAIRING_LOG_ADDRESSES:
                        self._pairing_history.pop(next(iter(self._pairing_history)))
            finally:
                self.release()

    @contextmanager
    def capture_debug(self) -> Generator[None]:
        """Temporarily enable debug logs, sharing ownership across captures."""
        if self._captures == 0:
            for name in _LOGGER_NAMES:
                logger = logging.getLogger(name)
                if logger.getEffectiveLevel() > logging.DEBUG:
                    self._levels[logger] = logger.level
                    logger.setLevel(logging.DEBUG)
                self._propagates[logger] = logger.propagate
                logger.addHandler(self._forwarder)
                logger.propagate = False
        self._captures += 1
        try:
            yield
        finally:
            self._captures -= 1
            if self._captures == 0:
                for logger, level in self._levels.items():
                    if logger.level == logging.DEBUG:
                        logger.setLevel(level)
                self._levels.clear()
                for logger, propagate in self._propagates.items():
                    logger.removeHandler(self._forwarder)
                    if logger.propagate is False:
                        logger.propagate = propagate
                self._propagates.clear()


@callback
def known_bluetooth_addresses(hass: HomeAssistant, target: str) -> set[str]:
    """Addresses a support file may name: the target, configured beds, own adapters.

    Upper case with colons. Log lines naming any other address are about a
    neighbour's or a household member's device and are left out.
    """
    # Imported here: pairing pulls in every app catalog, and this module loads early.
    from .pairing import is_paired, pair_member_addresses

    known = {target.upper()}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if isinstance(address := entry.data.get(CONF_ADDRESS), str):
            known.add(address.upper())
        if is_paired(entry.data):
            known.update(member.upper() for member in pair_member_addresses(entry.data))
    # Diagnostics degrade rather than fail when Bluetooth is not running.
    with suppress(RuntimeError):
        known.update(
            str(scanner.source).upper() for scanner in bluetooth.async_current_scanners(hass)
        )
    return known


@callback
def async_setup_support_logs(hass: HomeAssistant) -> SupportLogBuffer:
    """Start once per HA instance, before bed setup can fail."""
    if DATA_SUPPORT_LOGS in hass.data:
        return hass.data[DATA_SUPPORT_LOGS]
    buffer = hass.data[DATA_SUPPORT_LOGS] = SupportLogBuffer()
    logging.getLogger().addHandler(buffer)

    @callback
    def close(_event: Event) -> None:
        logging.getLogger().removeHandler(buffer)
        buffer.close()
        hass.data.pop(DATA_SUPPORT_LOGS, None)

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_CLOSE, close)
    return buffer
