"""Compatibility entry point for services.delivery."""

import sys

from services import delivery as _implementation

sys.modules[__name__] = _implementation
