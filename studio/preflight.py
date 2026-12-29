"""Compatibility entry point for infra.preflight."""

import sys

from infra import preflight as _implementation

sys.modules[__name__] = _implementation
