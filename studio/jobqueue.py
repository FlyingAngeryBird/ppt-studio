"""Compatibility entry point for infra.jobqueue."""

import sys

from infra import jobqueue as _implementation

sys.modules[__name__] = _implementation
