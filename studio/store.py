"""Compatibility entry point for infra.store."""

import sys

from infra import store as _implementation

sys.modules[__name__] = _implementation
