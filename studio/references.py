"""Compatibility entry point for sources.references."""

import sys

from sources import references as _implementation

sys.modules[__name__] = _implementation
