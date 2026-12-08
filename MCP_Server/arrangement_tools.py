"""Arrangement view MCP tools for Ableton Live."""

from __future__ import annotations

import json
import logging

from mcp.server.fastmcp import Context, FastMCP

logger = logging.getLogger("AbletonMCPServer")


def switch_to_arrangement_view(ctx: Context) -> str:
    """Switch Ableton's main window to the Arrangement view."""
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command("switch_to_arrangement_view")
        return "Switched to Arrangement view"
    except Exception as e:
        logger.error(f"Error switching to arrangement view: {e}")
        return f"Error switching to arrangement view: {e}"


def set_arrangement_time(ctx: Context, time: float) -> str:
    """
    Move the arrangement playhead to a specific position.

    Parameters:
    - time: Position in beats from the start of the arrangement (e.g. 8.0 = bar 3 in 4/4)
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command("set_current_song_time", {"time": time})
        return f"Playhead moved to beat {result.get('current_song_time', time)}"
    except Exception as e:
        logger.error(f"Error setting arrangement time: {e}")
        return f"Error setting arrangement time: {e}"


def get_arrangement_clips(ctx: Context, track_index: int) -> str:
    """
    List all clips placed in the Arrangement timeline for a track.

    Returns each clip's clip_index, name, start_time, end_time, length, and type.
    Use clip_index with get_arrangement_clip_notes to read MIDI notes in pages.

    Parameters:
    - track_index: The index of the track to inspect
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "get_arrangement_clips", {"track_index": track_index}
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting arrangement clips: {e}")
        return f"Error getting arrangement clips: {e}"


def get_arrangement_clip_notes(
    ctx: Context,
    track_index: int,
    clip_index: int,
    offset: int = 0,
    limit: int = 64,
) -> str:
    """Read one Arrangement MIDI clip without a full snapshot or a Session copy.

    First use get_arrangement_clips(track_index) to find the zero-based
    clip_index. Returns note IDs, pitch, start_time, duration, velocity, mute,
    and available probability/velocity fields. Times are in beats of absolute
    clip time, NOT Arrangement time. All source notes are included, even
    outside clip markers; marker and loop metadata accompany each page.

    Start with offset=0 and limit=64 (maximum 128). Responses are compact JSON
    capped at 24,000 bytes and may contain fewer notes than limit. Follow
    next_offset until has_more=false; do not assume a single page is complete.
    Avoid editing the clip while paging; restart at offset=0 after edits.
    This is read-only and never copies, selects, or alters clips.
    """
    from . import server
    from .script_handshake import require_capability

    try:
        missing = require_capability("get_arrangement_clip_notes")
        if missing:
            return missing
        for name, value in (
            ("track_index", track_index),
            ("clip_index", clip_index),
            ("offset", offset),
            ("limit", limit),
        ):
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if not 1 <= limit <= 128:
            raise ValueError("limit must be between 1 and 128")
        result = server.get_ableton_connection().send_command(
            "get_arrangement_clip_notes",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "offset": offset,
                "limit": limit,
            },
        )
        return json.dumps(result, separators=(",", ":"))
    except Exception as e:
        logger.exception("Error getting arrangement clip notes")
        return f"Error getting arrangement clip notes: {e}"


def duplicate_to_arrangement(
    ctx: Context,
    track_index: int,
    clip_index: int,
    destination_time: float,
) -> str:
    """
    Copy a Session-view clip into the Arrangement timeline.

    Uses Live's track.duplicate_clip_to_arrangement() API (Live 11 / 12).
    The clip is placed at destination_time beats from the start of the
    arrangement on the same track it lives in.

    Typical workflow:
      1. create_clip / add_notes_to_clip to build a Session clip
      2. Call duplicate_to_arrangement once per bar/section you need
      3. Call switch_to_arrangement_view to confirm the result in Live

    Parameters:
    - track_index:       Index of the track that owns the Session clip
    - clip_index:        Index of the clip slot in that track (Session view)
    - destination_time:  Beat position in the arrangement to place the clip
                         (e.g. 0.0 = start, 8.0 = bar 3 in 4/4)
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "duplicate_session_clip_to_arrangement",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "destination_time": destination_time,
            },
        )
        clip_name = result.get("clip_name", "clip")
        track_name = result.get("track_name", f"track {track_index}")
        return (
            f"Duplicated '{clip_name}' from Session slot {clip_index} "
            f"on '{track_name}' to arrangement at beat {destination_time}"
        )
    except Exception as e:
        logger.error(f"Error duplicating clip to arrangement: {e}")
        return f"Error duplicating clip to arrangement: {e}"


def create_locator(
    ctx: Context,
    name: str,
    time: float,
) -> str:
    """
    Create a named locator (cue point) in the Arrangement at a beat position.

    If a locator already exists at that beat (within ~1e-3 tolerance) it is
    renamed instead of toggled off. Time is in beats from the start of the
    arrangement (e.g. 0.0 = start, 16.0 = bar 5 in 4/4).

    Parameters:
    - name: The locator label (e.g. "Chorus", "Verse 1", "Drop")
    - time: Beat position where the locator should sit
    """
    from . import server
    from .script_handshake import require_capability

    try:
        missing = require_capability("create_locator")
        if missing:
            return missing
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "create_locator",
            {"name": name, "time": time},
        )
        return (
            f"Locator '{result.get('name', name)}' set at beat "
            f"{result.get('time', time)}"
        )
    except Exception as e:
        logger.error(f"Error creating locator: {e}")
        return f"Error creating locator: {e}"


_ARRANGEMENT_TOOLS = (
    switch_to_arrangement_view,
    set_arrangement_time,
    get_arrangement_clips,
    get_arrangement_clip_notes,
    duplicate_to_arrangement,
    create_locator,
)


def register_arrangement_tools(mcp: FastMCP) -> None:
    """Register Arrangement view MCP tools on the FastMCP server."""
    for fn in _ARRANGEMENT_TOOLS:
        mcp.tool()(fn)
