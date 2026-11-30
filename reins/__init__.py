"""Reins - a tiny desktop-assistant harness for small local models.

The public API is everything a plugin needs:

    from reins import tool, ToolResult, SETTINGS, CONTEXT, require_input
"""
__version__ = "0.4.0"

from .coord import CONTEXT, require_input
from .tools import SETTINGS, ToolResult, tool

__all__ = ["tool", "ToolResult", "SETTINGS", "CONTEXT", "require_input", "__version__"]
