"""Compatibility entry point for services.reconstruction."""

import sys

from services import reconstruction as _implementation

sys.modules[__name__] = _implementation
