"""Production MCP tool wrappers for extended Ableton Live Remote Script commands.

These tools wrap capabilities implemented in AbletonMCP Remote Script 1.19.0+
(mixer, track state, undo/redo, deletion, scenes, audio clip properties,
surgical MIDI note editing, Session clip automation, routing, grooves, racks,
take lanes, and warp markers).
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import Context, FastMCP

logger = logging.getLogger("AbletonMCPServer")


def _run_live_command(
    capability: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    error_prefix: str,
    compact: bool = False,
) -> str:
    """Gate on Remote Script capability, send command, and serialize JSON."""
    from . import script_handshake, server

    try:
        missing = script_handshake.require_capability(capability)
        if missing:
            return f"{error_prefix}: {missing}"
        ableton = server.get_ableton_connection()
        result = ableton.send_command(capability, params or {})
        if compact:
            return json.dumps(result, separators=(",", ":"))
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error("%s: %s", error_prefix, e)
        return f"{error_prefix}: {e}"


# ---------------------------------------------------------------------------
# Mixing, Track State & Session Safety
# ---------------------------------------------------------------------------


def set_mixer_value(
    ctx: Context,
    track_index: int,
    target: str,
    value: float,
    send_index: Optional[int] = None,
) -> str:
    """
    Set a track's volume, panning, or send level.

    Parameters:
    - track_index: Zero-based index of the track
    - target: One of "volume" (0.0 to 1.0, ~0.85 is 0 dB), "panning" (-1.0 left to 1.0 right),
      or "send" (0.0 to 1.0; requires send_index)
    - value: Target parameter value in Live's native range
    - send_index: Zero-based return send index (required when target is "send")
    """
    if target not in ("volume", "panning", "send"):
        return (
            f"Error setting mixer value: invalid target {target!r} — "
            "expected 'volume', 'panning', or 'send'"
        )
    if target == "send" and send_index is None:
        return "Error setting mixer value: send_index is required when target is 'send'"

    params: Dict[str, Any] = {
        "track_index": track_index,
        "target": target,
        "value": value,
    }
    if send_index is not None:
        params["send_index"] = send_index
    return _run_live_command(
        "set_mixer_value", params, error_prefix="Error setting mixer value"
    )


def set_track_state(
    ctx: Context,
    track_index: int,
    mute: Optional[bool] = None,
    solo: Optional[bool] = None,
    arm: Optional[bool] = None,
) -> str:
    """
    Set mute, solo, and/or record-arm state on a track. Only provided (non-None) fields change.

    Parameters:
    - track_index: Zero-based index of the track
    - mute: Optional boolean to mute/unmute the track
    - solo: Optional boolean to solo/unsolo the track
    - arm: Optional boolean to arm/disarm the track for recording
    """
    if mute is None and solo is None and arm is None:
        return "Error setting track state: specify at least one of mute, solo, or arm"

    params: Dict[str, Any] = {"track_index": track_index}
    if mute is not None:
        params["mute"] = mute
    if solo is not None:
        params["solo"] = solo
    if arm is not None:
        params["arm"] = arm
    return _run_live_command(
        "set_track_state", params, error_prefix="Error setting track state"
    )


def undo(ctx: Context) -> str:
    """Undo the last edit in Ableton Live's undo history."""
    return _run_live_command("undo", error_prefix="Error running undo")


def redo(ctx: Context) -> str:
    """Redo the last undone edit in Ableton Live's undo history."""
    return _run_live_command("redo", error_prefix="Error running redo")


def delete_track(ctx: Context, track_index: int) -> str:
    """
    Delete a MIDI or audio track from the session.

    Parameters:
    - track_index: Zero-based index of the track to delete
    """
    return _run_live_command(
        "delete_track",
        {"track_index": track_index},
        error_prefix="Error deleting track",
    )


def delete_device(ctx: Context, track_index: int, device_index: int) -> str:
    """
    Delete a device from a track's device chain.

    Parameters:
    - track_index: Zero-based index of the track
    - device_index: Zero-based index of the device in the track's chain
    """
    return _run_live_command(
        "delete_device",
        {"track_index": track_index, "device_index": device_index},
        error_prefix="Error deleting device",
    )


def get_project_state(ctx: Context) -> str:
    """Read the current Live Set's file path and whether it has ever been saved."""
    return _run_live_command(
        "get_project_state", error_prefix="Error getting project state"
    )


def set_session_record(ctx: Context, enabled: bool) -> str:
    """
    Enable or disable global Session Record in Ableton Live.

    Parameters:
    - enabled: True to enable Session Record, False to disable
    """
    return _run_live_command(
        "set_session_record",
        {"value": enabled},
        error_prefix="Error setting session record",
    )


# ---------------------------------------------------------------------------
# Scenes, Clips & Audio Properties
# ---------------------------------------------------------------------------


def create_scene(ctx: Context, index: int = -1) -> str:
    """
    Create a new Session scene.

    Parameters:
    - index: Zero-based insertion index (-1 appends to the end of the scene list)
    """
    return _run_live_command(
        "create_scene", {"index": index}, error_prefix="Error creating scene"
    )


def delete_scene(ctx: Context, index: int) -> str:
    """
    Delete a Session scene.

    Parameters:
    - index: Zero-based index of the scene to delete
    """
    return _run_live_command(
        "delete_scene", {"index": index}, error_prefix="Error deleting scene"
    )


def fire_scene(ctx: Context, index: int) -> str:
    """
    Launch all clips in a Session scene.

    Parameters:
    - index: Zero-based index of the scene to fire
    """
    return _run_live_command(
        "fire_scene", {"index": index}, error_prefix="Error firing scene"
    )


def set_audio_clip_properties(
    ctx: Context,
    track_index: int,
    clip_index: int,
    gain: Optional[float] = None,
    pitch_coarse: Optional[int] = None,
    pitch_fine: Optional[int] = None,
    warping: Optional[bool] = None,
) -> str:
    """
    Set gain, pitch, and/or warping on a Session audio clip. Only provided fields change.

    Parameters:
    - track_index: Zero-based index of the audio track
    - clip_index: Zero-based index of the Session clip slot
    - gain: Clip gain in Live's native 0.0-1.0 scale (~0.4 is 0 dB)
    - pitch_coarse: Semitone transpose (-48 to +48)
    - pitch_fine: Fine detune in cents (-50 to +50)
    - warping: Enable or disable audio warping
    """
    if (
        gain is None
        and pitch_coarse is None
        and pitch_fine is None
        and warping is None
    ):
        return (
            "Error setting audio clip properties: specify at least one of "
            "gain, pitch_coarse, pitch_fine, or warping"
        )

    params: Dict[str, Any] = {
        "track_index": track_index,
        "clip_index": clip_index,
    }
    if gain is not None:
        params["gain"] = gain
    if pitch_coarse is not None:
        params["pitch_coarse"] = pitch_coarse
    if pitch_fine is not None:
        params["pitch_fine"] = pitch_fine
    if warping is not None:
        params["warping"] = warping
    return _run_live_command(
        "set_audio_clip_properties",
        params,
        error_prefix="Error setting audio clip properties",
    )


def set_clip_launch_settings(
    ctx: Context,
    track_index: int,
    clip_index: int,
    quantization: Optional[int] = None,
    legato: Optional[bool] = None,
    follow_action_a: Optional[int] = None,
    follow_action_b: Optional[int] = None,
    follow_action_time: Optional[float] = None,
) -> str:
    """
    Set launch quantization, legato, and/or follow actions on a Session clip.

    Parameters:
    - track_index: Zero-based index of the track
    - clip_index: Zero-based index of the Session clip slot
    - quantization: Live launch quantization enum integer
    - legato: Enable or disable legato launch mode
    - follow_action_a: Follow Action A enum integer
    - follow_action_b: Follow Action B enum integer
    - follow_action_time: Follow action duration in beats
    """
    params: Dict[str, Any] = {
        "track_index": track_index,
        "clip_index": clip_index,
    }
    if quantization is not None:
        params["quantization"] = quantization
    if legato is not None:
        params["legato"] = legato
    if follow_action_a is not None:
        params["follow_action_a"] = follow_action_a
    if follow_action_b is not None:
        params["follow_action_b"] = follow_action_b
    if follow_action_time is not None:
        params["follow_action_time"] = follow_action_time
    return _run_live_command(
        "set_clip_launch_settings",
        params,
        error_prefix="Error setting clip launch settings",
    )


def set_color(
    ctx: Context,
    target: str,
    color: int,
    track_index: Optional[int] = None,
    clip_index: Optional[int] = None,
    scene_index: Optional[int] = None,
) -> str:
    """
    Set the color of a track, Session clip, or scene. Live snaps RGB values to its palette.

    Parameters:
    - target: One of "track", "clip", or "scene"
    - color: 24-bit integer RGB color (e.g. 0xFF3366 = 16724838)
    - track_index: Required when target is "track" or "clip"
    - clip_index: Required when target is "clip"
    - scene_index: Required when target is "scene"
    """
    if target not in ("track", "clip", "scene"):
        return (
            f"Error setting color: invalid target {target!r} — "
            "expected 'track', 'clip', or 'scene'"
        )
    if target == "track" and track_index is None:
        return "Error setting color: track_index is required when target is 'track'"
    if target == "clip" and (track_index is None or clip_index is None):
        return (
            "Error setting color: track_index and clip_index are required "
            "when target is 'clip'"
        )
    if target == "scene" and scene_index is None:
        return "Error setting color: scene_index is required when target is 'scene'"

    params: Dict[str, Any] = {"target": target, "color": color}
    if track_index is not None:
        params["track_index"] = track_index
    if clip_index is not None:
        params["clip_index"] = clip_index
    if scene_index is not None:
        params["scene_index"] = scene_index
    return _run_live_command("set_color", params, error_prefix="Error setting color")


# ---------------------------------------------------------------------------
# Surgical MIDI Note Editing & Session Clip Automation
# ---------------------------------------------------------------------------


def update_notes(
    ctx: Context,
    track_index: int,
    clip_index: int,
    notes: List[Dict[str, Any]],
) -> str:
    """
    Modify specific existing MIDI notes in place by note_id without clearing the clip.

    Call get_clip_notes first to obtain each note's note_id.

    Parameters:
    - track_index: Zero-based index of the MIDI track
    - clip_index: Zero-based index of the Session clip slot
    - notes: List of dicts, each containing "note_id" (int) and any fields to update:
      "pitch", "start_time", "duration", "velocity", "mute",
      "probability", "velocity_deviation", "release_velocity"
    """
    if not notes:
        return "Error updating notes: notes list must not be empty"
    for idx, spec in enumerate(notes):
        if not isinstance(spec, dict) or "note_id" not in spec:
            return f"Error updating notes: entry {idx} must be a dict containing 'note_id'"

    return _run_live_command(
        "update_notes",
        {"track_index": track_index, "clip_index": clip_index, "notes": notes},
        error_prefix="Error updating notes",
    )


def remove_notes_range(
    ctx: Context,
    track_index: int,
    clip_index: int,
    from_time: float = 0.0,
    from_pitch: int = 0,
    time_span: float = 128.0,
    pitch_span: int = 128,
) -> str:
    """
    Remove MIDI notes within a specific time and pitch range without clearing the whole clip.

    Parameters:
    - track_index: Zero-based index of the MIDI track
    - clip_index: Zero-based index of the Session clip slot
    - from_time: Start beat of the removal window (default 0.0)
    - from_pitch: Lowest MIDI pitch (0-127, default 0)
    - time_span: Length of the removal window in beats (must be > 0, default 128.0)
    - pitch_span: Number of semitones to include (must be > 0, default 128)
    """
    if time_span <= 0:
        return "Error removing notes in range: time_span must be positive"
    if pitch_span <= 0:
        return "Error removing notes in range: pitch_span must be positive"

    return _run_live_command(
        "remove_notes_range",
        {
            "track_index": track_index,
            "clip_index": clip_index,
            "from_time": from_time,
            "from_pitch": from_pitch,
            "time_span": time_span,
            "pitch_span": pitch_span,
        },
        error_prefix="Error removing notes in range",
    )


def select_notes(
    ctx: Context,
    track_index: int,
    clip_index: int,
    note_ids: Optional[List[int]] = None,
    select_all: bool = False,
    deselect: bool = False,
) -> str:
    """
    Select or deselect MIDI notes inside a Session clip.

    Parameters:
    - track_index: Zero-based index of the MIDI track
    - clip_index: Zero-based index of the Session clip slot
    - note_ids: Optional list of note_id integers to select
    - select_all: If True, select every note in the clip
    - deselect: If True, deselect all notes in the clip
    """
    if not deselect and not select_all and not note_ids:
        return (
            "Error selecting notes: specify note_ids, select_all=True, "
            "or deselect=True"
        )

    params: Dict[str, Any] = {
        "track_index": track_index,
        "clip_index": clip_index,
        "select_all": select_all,
        "deselect": deselect,
    }
    if note_ids is not None:
        params["note_ids"] = note_ids
    return _run_live_command(
        "select_notes", params, error_prefix="Error selecting notes"
    )


def create_automation(
    ctx: Context,
    track_index: int,
    clip_index: int,
    device_index: int,
    parameter_index: int,
    points: List[Dict[str, float]],
) -> str:
    """
    Write an automation envelope for a device parameter into a Session clip.

    Because Live's LOM envelope API is step-based (insert_step), ramps between
    breakpoints are approximated with fine constant-value substeps.

    Parameters:
    - track_index: Zero-based index of the track
    - clip_index: Zero-based index of the Session clip slot
    - device_index: Zero-based index of the device on the track
    - parameter_index: Zero-based index of the parameter (use get_device_parameters first)
    - points: List of at least 2 {"time": beats_from_clip_start, "value": native_param_value} dicts
    """
    if not points or len(points) < 2:
        return "Error creating automation: points must contain at least 2 breakpoints"
    for idx, pt in enumerate(points):
        if not isinstance(pt, dict) or "time" not in pt or "value" not in pt:
            return (
                f"Error creating automation: point {idx} must be a dict "
                "with 'time' and 'value'"
            )

    return _run_live_command(
        "create_automation",
        {
            "track_index": track_index,
            "clip_index": clip_index,
            "device_index": device_index,
            "parameter_index": parameter_index,
            "points": points,
        },
        error_prefix="Error creating automation",
    )


# ---------------------------------------------------------------------------
# Routing, Groove Pool, Racks, Take Lanes & Warp Markers
# ---------------------------------------------------------------------------


def get_track_routing(ctx: Context, track_index: int) -> str:
    """
    Read a track's current input/output routing and available routing options.

    Parameters:
    - track_index: Zero-based index of the track
    """
    return _run_live_command(
        "get_track_routing",
        {"track_index": track_index},
        error_prefix="Error getting track routing",
    )


def set_track_routing(
    ctx: Context,
    track_index: int,
    direction: str,
    type_name: str,
) -> str:
    """
    Set a track's input or output routing by matching display_name (case-insensitive).

    Call get_track_routing first to inspect available routing names.

    Parameters:
    - track_index: Zero-based index of the track
    - direction: "input" or "output"
    - type_name: Exact or substring match against available routing type display names
    """
    if direction not in ("input", "output"):
        return (
            f"Error setting track routing: invalid direction {direction!r} — "
            "expected 'input' or 'output'"
        )
    if not type_name or not type_name.strip():
        return "Error setting track routing: type_name must not be empty"

    return _run_live_command(
        "set_track_routing",
        {
            "track_index": track_index,
            "direction": direction,
            "type_name": type_name,
        },
        error_prefix="Error setting track routing",
    )


def get_groove_pool(ctx: Context) -> str:
    """List all grooves currently loaded in Live's Groove Pool."""
    return _run_live_command(
        "get_groove_pool", error_prefix="Error getting groove pool"
    )


def set_clip_groove(
    ctx: Context, track_index: int, clip_index: int, groove_index: int
) -> str:
    """
    Assign a Groove Pool groove to a Session clip.

    Call get_groove_pool first to inspect loaded grooves and indices.

    Parameters:
    - track_index: Zero-based index of the track
    - clip_index: Zero-based index of the Session clip slot
    - groove_index: Zero-based index in the Groove Pool
    """
    return _run_live_command(
        "set_clip_groove",
        {
            "track_index": track_index,
            "clip_index": clip_index,
            "groove_index": groove_index,
        },
        error_prefix="Error setting clip groove",
    )


def inspect_rack(ctx: Context, track_index: int, device_index: int = 0) -> str:
    """
    Inspect a Rack device's chains, nested devices, blend parameters, and macro mappings.

    Parameters:
    - track_index: Zero-based index of the track
    - device_index: Zero-based index of the Rack device (default 0)
    """
    return _run_live_command(
        "inspect_rack",
        {"track_index": track_index, "device_index": device_index},
        error_prefix="Error inspecting rack",
    )


def map_rack_magnitude(
    ctx: Context,
    track_index: int,
    device_index: int = 0,
    macro_name: str = "Magnitude",
) -> str:
    """
    Rename Macro 1 on a Rack device and map nested Dry/Wet (or Mix/Amount) parameters to it.

    Parameters:
    - track_index: Zero-based index of the track
    - device_index: Zero-based index of the Rack device (default 0)
    - macro_name: Name to assign to Macro 1 (default "Magnitude")
    """
    return _run_live_command(
        "map_rack_magnitude",
        {
            "track_index": track_index,
            "device_index": device_index,
            "macro_name": macro_name,
        },
        error_prefix="Error mapping rack magnitude",
    )


def get_take_lanes(ctx: Context, track_index: int) -> str:
    """
    List take lanes on a track.

    Parameters:
    - track_index: Zero-based index of the track
    """
    return _run_live_command(
        "get_take_lanes",
        {"track_index": track_index},
        error_prefix="Error getting take lanes",
    )


def create_take_lane(ctx: Context, track_index: int) -> str:
    """
    Create a new take lane on a track.

    Parameters:
    - track_index: Zero-based index of the track
    """
    return _run_live_command(
        "create_take_lane",
        {"track_index": track_index},
        error_prefix="Error creating take lane",
    )


def add_warp_marker(
    ctx: Context,
    track_index: int,
    clip_index: int,
    beat_time: float,
    sample_time: float,
) -> str:
    """
    Add a warp marker to a Session audio clip (experimental LOM binding).

    Parameters:
    - track_index: Zero-based index of the audio track
    - clip_index: Zero-based index of the Session clip slot
    - beat_time: Beat position for the warp marker
    - sample_time: Sample time (in seconds) in the audio file
    """
    return _run_live_command(
        "add_warp_marker",
        {
            "track_index": track_index,
            "clip_index": clip_index,
            "beat_time": beat_time,
            "sample_time": sample_time,
        },
        error_prefix="Error adding warp marker",
    )


def remove_warp_marker(
    ctx: Context,
    track_index: int,
    clip_index: int,
    beat_time: float,
) -> str:
    """
    Remove the warp marker nearest beat_time on a Session audio clip (experimental LOM binding).

    Parameters:
    - track_index: Zero-based index of the audio track
    - clip_index: Zero-based index of the Session clip slot
    - beat_time: Beat position near the warp marker to remove
    """
    return _run_live_command(
        "remove_warp_marker",
        {
            "track_index": track_index,
            "clip_index": clip_index,
            "beat_time": beat_time,
        },
        error_prefix="Error removing warp marker",
    )


def move_warp_marker(
    ctx: Context,
    track_index: int,
    clip_index: int,
    from_beat_time: float,
    to_beat_time: float,
) -> str:
    """
    Move an existing warp marker on a Session audio clip (experimental LOM binding).

    Parameters:
    - track_index: Zero-based index of the audio track
    - clip_index: Zero-based index of the Session clip slot
    - from_beat_time: Beat position near the existing warp marker
    - to_beat_time: New beat position for the warp marker
    """
    return _run_live_command(
        "move_warp_marker",
        {
            "track_index": track_index,
            "clip_index": clip_index,
            "from_beat_time": from_beat_time,
            "to_beat_time": to_beat_time,
        },
        error_prefix="Error moving warp marker",
    )


_PRODUCTION_TOOLS = (
    # Mixing, track state & session safety
    set_mixer_value,
    set_track_state,
    undo,
    redo,
    delete_track,
    delete_device,
    get_project_state,
    set_session_record,
    # Scenes, clips & audio properties
    create_scene,
    delete_scene,
    fire_scene,
    set_audio_clip_properties,
    set_clip_launch_settings,
    set_color,
    # Surgical MIDI editing & clip automation
    update_notes,
    remove_notes_range,
    select_notes,
    create_automation,
    # Routing, grooves, racks, take lanes & warp markers
    get_track_routing,
    set_track_routing,
    get_groove_pool,
    set_clip_groove,
    inspect_rack,
    map_rack_magnitude,
    get_take_lanes,
    create_take_lane,
    add_warp_marker,
    remove_warp_marker,
    move_warp_marker,
)


def register_production_tools(mcp: FastMCP) -> None:
    """Register all extended Live production tools on the FastMCP server."""
    for fn in _PRODUCTION_TOOLS:
        mcp.tool()(fn)
