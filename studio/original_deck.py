"""Compatibility entry point for services.original_deck."""

import sys

from services import original_deck as _implementation

if __name__ == "__main__":
    _implementation.main()
else:
    sys.modules[__name__] = _implementation
