"""Core session, track, clip, device, playback, and browser MCP tools."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Union

from mcp.server.fastmcp import Context, FastMCP

logger = logging.getLogger("AbletonMCPServer")


def get_session_info(ctx: Context) -> str:
    """Get detailed information about the current Ableton session."""
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command("get_session_info")
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting session info from Ableton: {e}")
        return f"Error getting session info: {e}"


def get_remote_script_info(ctx: Context) -> str:
    """
    Report Ableton Remote Script version and capabilities (handshake).

    Use this to verify the Live-side bridge matches this MCP server package.
    """
    from . import server
    from .remote_script_install import EXPECTED_REMOTE_SCRIPT_VERSION
    from .script_handshake import get_cached_script_info, handshake

    try:
        ableton = server.get_ableton_connection()
        info = handshake(ableton.send_command)
        cached = dict(get_cached_script_info() or info)
        cached["expected_version"] = EXPECTED_REMOTE_SCRIPT_VERSION
        return json.dumps(cached, indent=2)
    except Exception as e:
        logger.error(f"Error getting remote script info: {e}")
        return f"Error getting remote script info: {e}"


def get_track_info(ctx: Context, track_index: int) -> str:
    """
    Get detailed information about a specific track in Ableton.

    Parameters:
    - track_index: The index of the track to get information about
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command("get_track_info", {"track_index": track_index})
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting track info from Ableton: {e}")
        return f"Error getting track info: {e}"


def get_clip_notes(
    ctx: Context,
    track_index: int,
    clip_index: int,
) -> str:
    """
    Read all MIDI notes from a Session-view clip.

    Returns pitch, start_time, duration, velocity, mute (and extended fields when available).

    Parameters:
    - track_index: Track that owns the clip
    - clip_index: Session clip slot index
    """
    from . import server
    from .script_handshake import require_capability

    try:
        missing = require_capability("get_clip_notes")
        if missing:
            return missing
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "get_clip_notes",
            {"track_index": track_index, "clip_index": clip_index},
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting clip notes: {e}")
        return f"Error getting clip notes: {e}"


def get_device_parameters(
    ctx: Context,
    track_index: int,
    device_index: int,
) -> str:
    """
    Read all parameters for a device on a track (name, value, min, max).

    Parameters:
    - track_index: Track that owns the device
    - device_index: Index into the track's device chain
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "get_device_parameters",
            {"track_index": track_index, "device_index": device_index},
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting device parameters: {e}")
        return f"Error getting device parameters: {e}"


def set_device_parameter(
    ctx: Context,
    track_index: int,
    device_index: int,
    parameter_index: int,
    value: float,
) -> str:
    """
    Set a device parameter to a specific value.

    Use get_device_parameters first to discover parameter indices and ranges.

    Parameters:
    - track_index: Track that owns the device
    - device_index: Index into the track's device chain
    - parameter_index: Index into device.parameters
    - value: New parameter value (Live parameter units)
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "set_device_parameter",
            {
                "track_index": track_index,
                "device_index": device_index,
                "parameter_index": parameter_index,
                "value": value,
            },
        )
        return (
            f"Set {result.get('name', 'parameter')} "
            f"{result.get('old_value')} → {result.get('value')}"
        )
    except Exception as e:
        logger.error(f"Error setting device parameter: {e}")
        return f"Error setting device parameter: {e}"


def get_session_snapshot(
    ctx: Context,
    include_notes: bool = True,
    include_params: bool = True,
) -> str:
    """
    Capture a full project state snapshot.

    Includes session metadata, every track (mixer, devices, session clips,
    arrangement clips), optional MIDI notes, and optional device parameters.
    Large Sets can exceed client response limits. For Arrangement MIDI notes,
    use get_arrangement_clips then get_arrangement_clip_notes instead of a
    full snapshot. Disable include_params when device values are not needed.

    Parameters:
    - include_notes: Include MIDI note arrays in clips (default True)
    - include_params: Include device parameter values (default True)
    """
    from . import server
    from .script_handshake import require_capability

    try:
        missing = require_capability("get_session_snapshot")
        if missing:
            return missing
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "get_session_snapshot",
            {
                "include_notes": include_notes,
                "include_params": include_params,
            },
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.exception(
            "Error getting session snapshot (include_notes=%s, include_params=%s)",
            include_notes,
            include_params,
        )
        return f"Error getting session snapshot: {e}"


def create_midi_track(ctx: Context, index: int = -1) -> str:
    """
    Create a new MIDI track in the Ableton session.

    Parameters:
    - index: The index to insert the track at (-1 = end of list)
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command("create_midi_track", {"index": index})
        return f"Created new MIDI track: {result.get('name', 'unknown')}"
    except Exception as e:
        logger.error(f"Error creating MIDI track: {e}")
        return f"Error creating MIDI track: {e}"


def create_audio_track(ctx: Context, index: int = -1) -> str:
    """
    Create a new audio track in the Ableton session.

    Use this for recorded or imported audio (samples, stems, vocals). For MIDI
    instruments use create_midi_track instead.

    Parameters:
    - index: The index to insert the track at (-1 = end of list)
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command("create_audio_track", {"index": index})
        return f"Created new audio track: {result.get('name', 'unknown')}"
    except Exception as e:
        logger.error(f"Error creating audio track: {e}")
        return f"Error creating audio track: {e}"


def set_track_name(ctx: Context, track_index: int, name: str) -> str:
    """
    Set the name of a track.

    Parameters:
    - track_index: The index of the track to rename
    - name: The new name for the track
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "set_track_name", {"track_index": track_index, "name": name}
        )
        return f"Renamed track to: {result.get('name', name)}"
    except Exception as e:
        logger.error(f"Error setting track name: {e}")
        return f"Error setting track name: {e}"


def create_clip(
    ctx: Context, track_index: int, clip_index: int, length: float = 4.0
) -> str:
    """
    Create a new MIDI clip in the specified track and clip slot.

    Parameters:
    - track_index: The index of the track to create the clip in
    - clip_index: The index of the clip slot to create the clip in
    - length: The length of the clip in beats (default: 4.0)
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command(
            "create_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "length": length,
            },
        )
        return (
            f"Created new clip at track {track_index}, slot {clip_index} "
            f"with length {length} beats"
        )
    except Exception as e:
        logger.error(f"Error creating clip: {e}")
        return f"Error creating clip: {e}"


def create_audio_clip(
    ctx: Context, track_index: int, clip_index: int, path: str
) -> str:
    """
    Create a new audio clip in an audio track's clip slot by importing a file.

    Requires Ableton Live 12.0.5 or newer — the underlying
    ClipSlot.create_audio_clip Live API was introduced in 12.0.5 and is not
    available in earlier 12.0.x releases.

    Parameters:
    - track_index: The index of the audio track to create the clip in
    - clip_index: The index of the clip slot to create the clip in
    - path: Absolute path to a supported audio file (e.g. a .wav). The target
      track must be an audio track and the clip slot must be empty.
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "create_audio_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "path": path,
            },
        )
        return (
            f"Created audio clip '{result.get('name', 'clip')}' at track "
            f"{track_index}, slot {clip_index} (length {result.get('length', '?')} beats)"
        )
    except Exception as e:
        logger.error(f"Error creating audio clip: {e}")
        return f"Error creating audio clip: {e}"


def add_notes_to_clip(
    ctx: Context,
    track_index: int,
    clip_index: int,
    notes: List[Dict[str, Union[int, float, bool]]],
) -> str:
    """
    Add MIDI notes to a clip.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    - notes: List of note dictionaries, each with pitch, start_time, duration, velocity, and mute
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command(
            "add_notes_to_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "notes": notes,
            },
        )
        return f"Added {len(notes)} notes to clip at track {track_index}, slot {clip_index}"
    except Exception as e:
        logger.error(f"Error adding notes to clip: {e}")
        return f"Error adding notes to clip: {e}"


def clear_notes_from_clip(
    ctx: Context,
    track_index: int,
    clip_index: int,
) -> str:
    """
    Remove all MIDI notes from a Session clip.

    Writes are additive (add_notes_to_clip only appends), so to truly *modify*
    a clip you clear it first, then add the new notes. Use this with
    get_clip_notes and add_notes_to_clip for a real read -> modify -> write
    loop: read the notes, edit the list, clear_notes_from_clip, then
    add_notes_to_clip the edited notes.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    """
    from . import server
    from .script_handshake import require_capability

    try:
        missing = require_capability("clear_notes_from_clip")
        if missing:
            return missing
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "clear_notes_from_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
            },
        )
        return "Cleared {n} note(s) from clip '{name}' (track {t}, slot {c})".format(
            n=result.get("cleared_count", "?"),
            name=result.get("clip_name", "clip"),
            t=track_index,
            c=clip_index,
        )
    except Exception as e:
        logger.error(f"Error clearing notes from clip: {e}")
        return f"Error clearing notes from clip: {e}"


def set_clip_name(
    ctx: Context, track_index: int, clip_index: int, name: str
) -> str:
    """
    Set the name of a clip.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    - name: The new name for the clip
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command(
            "set_clip_name",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "name": name,
            },
        )
        return f"Renamed clip at track {track_index}, slot {clip_index} to '{name}'"
    except Exception as e:
        logger.error(f"Error setting clip name: {e}")
        return f"Error setting clip name: {e}"


def set_arrangement_clip_name(
    ctx: Context, track_index: int, clip_index: int, name: str
) -> str:
    """
    Set the name of a clip placed in the Arrangement timeline.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip within track.arrangement_clips, in the
      same order returned by get_arrangement_clips (i.e. ordered by start_time)
    - name: The new name for the clip
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command(
            "set_arrangement_clip_name",
            {
                "track_index": track_index,
                "clip_index": clip_index,
                "name": name,
            },
        )
        return f"Renamed arrangement clip at track {track_index}, index {clip_index} to '{name}'"
    except Exception as e:
        logger.error(f"Error setting arrangement clip name: {e}")
        return f"Error setting arrangement clip name: {e}"


def set_tempo(ctx: Context, tempo: float) -> str:
    """
    Set the tempo of the Ableton session.

    Parameters:
    - tempo: The new tempo in BPM
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command("set_tempo", {"tempo": tempo})
        return f"Set tempo to {tempo} BPM"
    except Exception as e:
        logger.error(f"Error setting tempo: {e}")
        return f"Error setting tempo: {e}"


def load_instrument_or_effect(
    ctx: Context, track_index: int, uri: str, target: str = "track"
) -> str:
    """
    Load an instrument or effect onto a track, return track, or master track using its URI.

    Parameters:
    - track_index: Zero-based index of the track (or return track when target="return"; ignored when target="master")
    - uri: The URI of the instrument or effect to load (e.g., 'query:Synths#Instrument%20Rack:Bass:FileId_5116')
    - target: Target destination — "track" (default), "return", or "master"
    """
    from . import server

    if target not in ("track", "return", "master"):
        return (
            f"Error loading instrument by URI: invalid target {target!r} — "
            "expected 'track', 'return', or 'master'"
        )
    try:
        ableton = server.get_ableton_connection()
        params: Dict[str, Any] = {
            "track_index": track_index,
            "item_uri": uri,
        }
        if target != "track":
            params["target"] = target
        result = ableton.send_command("load_browser_item", params)

        dest = "master track" if target == "master" else f"{target} {track_index}"
        if result.get("loaded", False):
            new_devices = result.get("new_devices", [])
            if new_devices:
                return f"Loaded instrument with URI '{uri}' on {dest}. New devices: {', '.join(new_devices)}"
            else:
                devices = result.get("devices_after", [])
                return f"Loaded instrument with URI '{uri}' on {dest}. Devices on {dest}: {', '.join(devices)}"
        else:
            return f"Failed to load instrument with URI '{uri}'"
    except Exception as e:
        logger.error(f"Error loading instrument by URI: {e}")
        return f"Error loading instrument by URI: {e}"


def fire_clip(ctx: Context, track_index: int, clip_index: int) -> str:
    """
    Start playing a clip.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command(
            "fire_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
            },
        )
        return f"Started playing clip at track {track_index}, slot {clip_index}"
    except Exception as e:
        logger.error(f"Error firing clip: {e}")
        return f"Error firing clip: {e}"


def stop_clip(ctx: Context, track_index: int, clip_index: int) -> str:
    """
    Stop playing a clip.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command(
            "stop_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
            },
        )
        return f"Stopped clip at track {track_index}, slot {clip_index}"
    except Exception as e:
        logger.error(f"Error stopping clip: {e}")
        return f"Error stopping clip: {e}"


def delete_clip(ctx: Context, track_index: int, clip_index: int) -> str:
    """
    Delete the clip in the given clip slot, freeing it for reuse.

    Use this before create_clip when you want to overwrite an existing clip
    (create_clip itself refuses to write into an occupied slot).

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot to clear
    """
    from . import server
    from .script_handshake import require_capability

    try:
        missing = require_capability("delete_clip")
        if missing:
            return missing
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "delete_clip",
            {
                "track_index": track_index,
                "clip_index": clip_index,
            },
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error deleting clip: {e}")
        return f"Error deleting clip: {e}"


def start_playback(ctx: Context) -> str:
    """Start playing the Ableton session."""
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command("start_playback")
        return "Started playback"
    except Exception as e:
        logger.error(f"Error starting playback: {e}")
        return f"Error starting playback: {e}"


def stop_playback(ctx: Context) -> str:
    """Stop playing the Ableton session."""
    from . import server

    try:
        ableton = server.get_ableton_connection()
        ableton.send_command("stop_playback")
        return "Stopped playback"
    except Exception as e:
        logger.error(f"Error stopping playback: {e}")
        return f"Error stopping playback: {e}"


def get_browser_tree(ctx: Context, category_type: str = "all") -> str:
    """
    Get a hierarchical tree of browser categories from Ableton.

    Parameters:
    - category_type: Type of categories to get ('all', 'instruments', 'sounds', 'drums', 'audio_effects', 'midi_effects')
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "get_browser_tree",
            {"category_type": category_type},
        )

        if "available_categories" in result and len(result.get("categories", [])) == 0:
            available_cats = result.get("available_categories", [])
            return (
                f"No categories found for '{category_type}'. "
                f"Available browser categories: {', '.join(available_cats)}"
            )

        total_folders = result.get("total_folders", 0)
        formatted_output = (
            f"Browser tree for '{category_type}' (showing {total_folders} folders):\n\n"
        )

        def format_tree(item, indent=0):
            output = ""
            if item:
                prefix = "  " * indent
                name = item.get("name", "Unknown")
                path = item.get("path", "")
                has_more = item.get("has_more", False)

                output += f"{prefix}• {name}"
                if path:
                    output += f" (path: {path})"
                if has_more:
                    output += " [...]"
                output += "\n"

                for child in item.get("children", []):
                    output += format_tree(child, indent + 1)
            return output

        for category in result.get("categories", []):
            formatted_output += format_tree(category)
            formatted_output += "\n"

        return formatted_output
    except Exception as e:
        error_msg = str(e)
        if "Browser is not available" in error_msg:
            logger.error(f"Browser is not available in Ableton: {error_msg}")
            return "Error: The Ableton browser is not available. Make sure Ableton Live is fully loaded and try again."
        elif "Could not access Live application" in error_msg:
            logger.error(f"Could not access Live application: {error_msg}")
            return "Error: Could not access the Ableton Live application. Make sure Ableton Live is running and the Remote Script is loaded."
        else:
            logger.error(f"Error getting browser tree: {error_msg}")
            return f"Error getting browser tree: {error_msg}"


def get_browser_items_at_path(ctx: Context, path: str) -> str:
    """
    Get browser items at a specific path in Ableton's browser.

    Parameters:
    - path: Path in the format "category/folder/subfolder"
            where category is one of the available browser categories in Ableton
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()
        result = ableton.send_command(
            "get_browser_items_at_path",
            {"path": path},
        )

        if "error" in result and "available_categories" in result:
            error = result.get("error", "")
            available_cats = result.get("available_categories", [])
            return (
                f"Error: {error}\n"
                f"Available browser categories: {', '.join(available_cats)}"
            )

        return json.dumps(result, indent=2)
    except Exception as e:
        error_msg = str(e)
        if "Browser is not available" in error_msg:
            logger.error(f"Browser is not available in Ableton: {error_msg}")
            return "Error: The Ableton browser is not available. Make sure Ableton Live is fully loaded and try again."
        elif "Could not access Live application" in error_msg:
            logger.error(f"Could not access Live application: {error_msg}")
            return "Error: Could not access the Ableton Live application. Make sure Ableton Live is running and the Remote Script is loaded."
        elif "Unknown or unavailable category" in error_msg:
            logger.error(f"Invalid browser category: {error_msg}")
            return f"Error: {error_msg}. Please check the available categories using get_browser_tree."
        elif "Path part" in error_msg and "not found" in error_msg:
            logger.error(f"Path not found: {error_msg}")
            return f"Error: {error_msg}. Please check the path and try again."
        else:
            logger.error(f"Error getting browser items at path: {error_msg}")
            return f"Error getting browser items at path: {error_msg}"


def load_drum_kit(
    ctx: Context, track_index: int, rack_uri: str, kit_path: str
) -> str:
    """
    Load a drum rack and then load a specific drum kit into it.

    Parameters:
    - track_index: The index of the track to load on
    - rack_uri: The URI of the drum rack to load (e.g., 'Drums/Drum Rack')
    - kit_path: Path to the drum kit inside the browser (e.g., 'drums/acoustic/kit1')
    """
    from . import server

    try:
        ableton = server.get_ableton_connection()

        result = ableton.send_command(
            "load_browser_item",
            {
                "track_index": track_index,
                "item_uri": rack_uri,
            },
        )

        if not result.get("loaded", False):
            return f"Failed to load drum rack with URI '{rack_uri}'"

        kit_result = ableton.send_command(
            "get_browser_items_at_path",
            {"path": kit_path},
        )

        if "error" in kit_result:
            return f"Loaded drum rack but failed to find drum kit: {kit_result.get('error')}"

        kit_items = kit_result.get("items", [])
        loadable_kits = [
            item for item in kit_items if item.get("is_loadable", False)
        ]

        if not loadable_kits:
            return f"Loaded drum rack but no loadable drum kits found at '{kit_path}'"

        kit_uri = loadable_kits[0].get("uri")
        ableton.send_command(
            "load_browser_item",
            {
                "track_index": track_index,
                "item_uri": kit_uri,
            },
        )

        return (
            f"Loaded drum rack and kit '{loadable_kits[0].get('name')}' "
            f"on track {track_index}"
        )
    except Exception as e:
        logger.error(f"Error loading drum kit: {e}")
        return f"Error loading drum kit: {e}"


_CORE_TOOLS = (
    get_session_info,
    get_remote_script_info,
    get_track_info,
    get_clip_notes,
    get_device_parameters,
    set_device_parameter,
    get_session_snapshot,
    create_midi_track,
    create_audio_track,
    set_track_name,
    create_clip,
    create_audio_clip,
    add_notes_to_clip,
    clear_notes_from_clip,
    set_clip_name,
    set_arrangement_clip_name,
    set_tempo,
    load_instrument_or_effect,
    fire_clip,
    stop_clip,
    delete_clip,
    start_playback,
    stop_playback,
    get_browser_tree,
    get_browser_items_at_path,
    load_drum_kit,
)


def register_core_tools(mcp: FastMCP) -> None:
    """Register core Ableton Live tools on the FastMCP server."""
    for fn in _CORE_TOOLS:
        mcp.tool()(fn)
