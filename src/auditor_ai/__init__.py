"""auditor_ai: trial balance -> draft financial statements.

The internal package name is deliberately neutral; the product's display
name lives only in :mod:`auditor_ai.config` (``Settings.app_name``).
"""

from importlib.metadata import version

__version__ = version("auditor-ai")
