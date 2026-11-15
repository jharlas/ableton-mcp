"""Ableton Live integration through the Model Context Protocol."""

__version__ = "0.1.0"

# Keep saved-file/registration imports independent of the MCP runtime while
# preserving the package's existing convenience imports.
def __getattr__(name):
    if name in {"AbletonConnection", "get_ableton_connection"}:
        from . import server
        return getattr(server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
