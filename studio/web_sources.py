"""Compatibility entry point for sources.web_sources."""

import sys

from sources import web_sources as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
