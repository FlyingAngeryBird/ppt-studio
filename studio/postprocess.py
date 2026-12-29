"""Compatibility entry point for services.postprocess."""

import sys

from services import postprocess as _implementation

sys.modules[__name__] = _implementation
