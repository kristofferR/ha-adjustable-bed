"""Typed public settings requests for the classic Richmat apps, never arbitrary bytes."""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import time
from typing import Final, Literal, Protocol, runtime_checkable

BEFORE_SETTINGS_WRITE: Final[ContextVar[Callable[[], bool] | None]] = ContextVar(
    "richmat_before_settings_write", default=None
)

Operation = Literal[
    "query", "alarm", "cancel_alarm", "rgb", "lamp_slider", "lamp_save", "aroma",
    "massage_timer", "massage_popup", "lamp_timeout", "desk_target", "desk_unit", "desk_recall", "desk_reset",
]


@dataclass(frozen=True, slots=True)
class Request:
    operation: Operation
    action: str | None = None
    when: time | None = None
    minutes: int | None = None
    color: tuple[int, int, int] | None = None
    aroma_values: tuple[int, int, int] | None = None
    progress: int | None = None
    height: float | None = None
    unit: Literal["cm", "inches"] | None = None
    slot: int | None = None
    duration_ms: int = 1000
    popup: str | None = None
    seconds: int | None = None


@runtime_checkable
class SettingsController(Protocol):
    """Classic settings writers with a connection identity for batch admission."""

    @property
    def settings_transport(self) -> object | None: ...

    def settings_session(self, request: Request) -> object: ...

    async def async_prepare_settings(self, request: Request) -> object: ...

    def validate_richmat_classic_request(self, request: Request) -> None: ...

    async def async_execute_richmat_classic_request(self, request: Request) -> None: ...
