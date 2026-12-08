"""AbletonMCP FastMCP server entrypoint, lifecycle, and connection manager."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import threading
import time
from typing import Any, AsyncIterator, Dict

from mcp.server.fastmcp import FastMCP

from .arrangement_tools import (
    create_locator,
    duplicate_to_arrangement,
    get_arrangement_clip_notes,
    get_arrangement_clips,
    register_arrangement_tools,
    set_arrangement_time,
    switch_to_arrangement_view,
)
from .core_tools import (
    add_notes_to_clip,
    clear_notes_from_clip,
    create_audio_clip,
    create_audio_track,
    create_clip,
    create_midi_track,
    delete_clip,
    fire_clip,
    get_browser_items_at_path,
    get_browser_tree,
    get_clip_notes,
    get_device_parameters,
    get_remote_script_info,
    get_session_info,
    get_session_snapshot,
    get_track_info,
    load_drum_kit,
    load_instrument_or_effect,
    register_core_tools,
    set_arrangement_clip_name,
    set_clip_name,
    set_device_parameter,
    set_tempo,
    set_track_name,
    start_playback,
    stop_clip,
    stop_playback,
)
from .pilot_tools import register_pilot_tools
from .production_tools import register_production_tools
from .session_automation_tools import register_session_automation_tools
from .transport import (
    ABLETON_HOST,
    ABLETON_PORT,
    AbletonCommandError,
    AbletonConnection,
    _LONG_RUNNING_COMMANDS,
    _MODIFYING_COMMANDS,
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("AbletonMCPServer")

# Global persistent connection for tool handlers
_ableton_connection: AbletonConnection | None = None
_connection_lock = threading.RLock()


def get_ableton_connection() -> AbletonConnection:
    """Get or create a persistent Ableton connection."""
    global _ableton_connection

    with _connection_lock:
        if _ableton_connection is not None:
            if _ableton_connection.is_alive():
                return _ableton_connection
            logger.warning("Existing Ableton connection is no longer valid; reconnecting")
            _ableton_connection.disconnect()
            _ableton_connection = None
            from .script_handshake import reset_handshake

            reset_handshake()

        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            try:
                logger.info(
                    f"Connecting to Ableton at {ABLETON_HOST}:{ABLETON_PORT} "
                    f"(attempt {attempt}/{max_attempts})..."
                )
                conn = AbletonConnection(host=ABLETON_HOST, port=ABLETON_PORT)
                if conn.connect():
                    _ableton_connection = conn
                    logger.info("Created new persistent connection to Ableton")
                    return _ableton_connection
            except Exception as e:
                logger.error(f"Connection attempt {attempt} failed: {e}")

            if attempt < max_attempts:
                time.sleep(1.0)

        logger.error("Failed to connect to Ableton after multiple attempts")
        raise Exception(
            "Could not connect to Ableton. Make sure the Remote Script is running."
        )


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncIterator[Dict[str, Any]]:
    """Manage server startup and shutdown lifecycle."""
    try:
        logger.info("AbletonMCP server starting up")

        script_info = None
        try:
            ableton = get_ableton_connection()
            logger.info("Successfully connected to Ableton on startup")
            from .script_handshake import handshake

            script_info = handshake(ableton.send_command)
        except Exception as e:
            logger.warning(f"Could not connect to Ableton on startup: {e}")
            logger.warning("Make sure the Ableton Remote Script is running")

        yield {"script_info": script_info}
    finally:
        global _ableton_connection
        with _connection_lock:
            if _ableton_connection:
                logger.info("Disconnecting from Ableton on shutdown")
                _ableton_connection.disconnect()
                _ableton_connection = None
        logger.info("AbletonMCP server shut down")


mcp = FastMCP(
    "AbletonMCP",
    lifespan=server_lifespan,
)

# Register all tool modules
register_pilot_tools(mcp)
register_core_tools(mcp)
register_arrangement_tools(mcp)
register_production_tools(mcp)
register_session_automation_tools(mcp)


def main() -> None:
    """Run the MCP server."""
    mcp.run()


__all__ = [
    "ABLETON_HOST",
    "ABLETON_PORT",
    "AbletonCommandError",
    "AbletonConnection",
    "_LONG_RUNNING_COMMANDS",
    "_MODIFYING_COMMANDS",
    "add_notes_to_clip",
    "clear_notes_from_clip",
    "create_audio_clip",
    "create_audio_track",
    "create_clip",
    "create_locator",
    "create_midi_track",
    "delete_clip",
    "duplicate_to_arrangement",
    "fire_clip",
    "get_ableton_connection",
    "get_arrangement_clip_notes",
    "get_arrangement_clips",
    "get_browser_items_at_path",
    "get_browser_tree",
    "get_clip_notes",
    "get_device_parameters",
    "get_remote_script_info",
    "get_session_info",
    "get_session_snapshot",
    "get_track_info",
    "load_drum_kit",
    "load_instrument_or_effect",
    "main",
    "mcp",
    "server_lifespan",
    "set_arrangement_clip_name",
    "set_arrangement_time",
    "set_clip_name",
    "set_device_parameter",
    "set_tempo",
    "set_track_name",
    "start_playback",
    "stop_clip",
    "stop_playback",
    "switch_to_arrangement_view",
]


if __name__ == "__main__":
    main()
