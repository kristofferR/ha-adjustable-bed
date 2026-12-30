"""Name rules of the Richmat remote apps, the same for every brand of the app."""

from __future__ import annotations

from functools import cache

from ...profiles.richmat_remote_apps import APPS, PICKERS, SPLIT, products
from ..goodvibe.discovery import KEYWORDS, name_product


def suggested_product(app: str, name: str | None, *, russian: bool = False) -> str | None:
    """The product the app picks from this Bluetooth name, if it picks one by itself."""
    if not name or APPS[app].own is not None:
        return None
    try:
        code = name_product(name, russian=russian)
    except ValueError:
        return None
    available = products(app)
    # V9RM and RNRN still ask which base they are.
    return code if code in available and code + SPLIT not in available else None


@cache
def scan_words(app: str) -> tuple[str, ...]:
    """The words and product codes the app looks for in a name, case-sensitive."""
    selected = APPS[app]
    if selected.keywords:
        return (*selected.keywords, *sorted(selected.only))
    codes = {code for code in products(app) if SPLIT not in code} | set(PICKERS)
    return (*KEYWORDS, *sorted(codes))


def scan_matches(app: str, name: str | None) -> bool:
    """Whether the app lists a bed advertising this name."""
    return name is not None and any(word in name for word in scan_words(app))


@cache
def current_scan_words() -> tuple[str, ...]:
    from .products_2141 import scan_products

    return (*KEYWORDS, *sorted(scan_products()))


def current_suggested_product(name: str, *, russian: bool = False) -> str | None:
    """Resolve the advertising prefix only after the 21.4.1 scan and flavor gates."""
    from .products_2141 import LAYOUT_PRODUCTS, product_choices

    if not any(word in name for word in current_scan_words()) or len(name) < 4:
        return None
    # Keyword-only results still require a product choice. A chooser or
    # split-head product also needs the user to pick its effective layout.
    code = name[:4]
    if russian and code == "OTRM":
        code = "O0RM"
    if code in product_choices() and code not in LAYOUT_PRODUCTS:
        return code
    return None
