"""Compatibility entry point for sources.drafts."""

import sys

from sources import drafts as _implementation

sys.modules[__name__] = _implementation
