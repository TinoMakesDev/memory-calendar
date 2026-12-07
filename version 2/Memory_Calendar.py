"""Memory Calendar launcher.

The implementation lives in the `memory_calendar` package (see
ARCHITECTURE.md). This file stays as the double-clickable entry point and
re-exports the package namespace so older scripts that imported
`Memory_Calendar` keep working.
"""
import os
import sys

# Make the package importable even when this launcher is loaded by path
# (test harnesses, frozen builds, or a different working directory).
_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

from memory_calendar import bridge

bridge.load_modules()

# Publish a stable facade. Values that are replaced at runtime (theme colours,
# trash directory, font) stay out of this module's globals and are resolved
# through __getattr__, so an external `module.CURRENT_THEME` read is never a
# stale copy from import time.
_LIVE = set()
for _names in bridge.LIVE_NAMES.values():
    _LIVE.update(_names)
for _key, _value in bridge.EXPORTS.items():
    if _key not in _LIVE:
        globals()[_key] = _value


def __getattr__(name):
    try:
        return bridge.EXPORTS[name]
    except KeyError:
        raise AttributeError(name) from None


from memory_calendar.app import main  # noqa: E402

# Explicitly available for tests and portable profiles.
configure_data_root = bridge.configure_data_root


if __name__ == "__main__":
    main()
