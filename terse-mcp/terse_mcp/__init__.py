"""terse_mcp — thin MCP middleware that shells out to the terse-py CLI.

The MCP server spawns ``terse-py`` as a subprocess for each tool call,
piping mutation/query text via stdin and returning the tagged envelope
emitted on stdout. The state file on disk is the source of truth.

Usage (start the MCP server):
    terse-mcp                     # uses ~/.terse (or $TERSE_HOME)
    terse-mcp --home /some/root   # explicit home root
"""

from .config import TerseMcpConfig, load_config
from .mcp_server import main

__version__ = "0.4.0"
__all__ = ["TerseMcpConfig", "load_config", "main"]
