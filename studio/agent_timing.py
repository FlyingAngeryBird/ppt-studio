"""Compatibility entry point for engine_core.agent_timing."""

import sys

from engine_core import agent_timing as _implementation

sys.modules[__name__] = _implementation
