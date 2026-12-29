"""Compatibility entry point for infra.auth."""

import sys

from infra import auth as _implementation

sys.modules[__name__] = _implementation
