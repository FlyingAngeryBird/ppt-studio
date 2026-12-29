"""Compatibility entry point for sources.export_checkpoint."""

import sys

from sources import export_checkpoint as _implementation

sys.modules[__name__] = _implementation
