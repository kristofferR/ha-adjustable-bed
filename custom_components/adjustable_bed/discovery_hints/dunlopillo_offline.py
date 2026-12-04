"""Shared scan signals for the Dunlopillo app's offline layout.

Both signals (Device Information 0x180A and DewertOkin company ID 0x066B) are
shared and only refine an already-admitted bed candidate, so they emit no
standalone manifest matchers.
"""

from ._hints import Hint

SCAN_COMPANY = 0x066B
SCAN_SERVICE = "0000180a-0000-1000-8000-00805f9b34fb"
HINTS: tuple[Hint, ...] = ()
