"""Compatibility entry point for infra.quota."""

import sys

from infra import quota as _implementation

sys.modules[__name__] = _implementation
