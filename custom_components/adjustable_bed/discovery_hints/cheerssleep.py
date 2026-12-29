"""CheersSleep's shared service and manufacturer-led model selection."""

from ..codec.cheerssleep import SERVICE
from ._hints import manufacturer, services

HINTS = (*services(SERVICE, bed_types={"cheerssleep"}), manufacturer(89, bed_types={"cheerssleep"}))
