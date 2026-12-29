"""Compatibility entry point for sources.materials."""

import sys

from sources import materials as _implementation

sys.modules[__name__] = _implementation
