"""Compatibility entry point for services.production."""

import sys

from services import production as _implementation

sys.modules[__name__] = _implementation
