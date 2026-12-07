"""agent-hub: an agent-native command line hub.

Public API: main (the CLI entry point). See README.md for usage.
"""

from agent_hub._version import __version__
from agent_hub.cli import main

__all__ = ["__version__", "main"]
