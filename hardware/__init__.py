"""Hardware driver abstractions and automatic registry for the Hallspeak Field Kit."""

from .base import (
    CATEGORIES,
    CATEGORY_LABELS,
    CATEGORY_SHORT_LABELS,
    CheckItem,
    CheckStatus,
    HardwareCategory,
    HardwareDriver,
    LaptopDriver,
    RouterDriver,
    SwitchDriver,
    WapDriver,
)
from .registry import HardwareRegistry, HardwareSelection

__all__ = [
    "CATEGORIES",
    "CATEGORY_LABELS",
    "CATEGORY_SHORT_LABELS",
    "CheckItem",
    "CheckStatus",
    "HardwareCategory",
    "HardwareDriver",
    "HardwareRegistry",
    "HardwareSelection",
    "LaptopDriver",
    "RouterDriver",
    "SwitchDriver",
    "WapDriver",
]
