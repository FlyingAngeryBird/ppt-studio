"""Compatibility entry point for infra.wecom."""

import sys

from infra import wecom as _implementation

sys.modules[__name__] = _implementation
