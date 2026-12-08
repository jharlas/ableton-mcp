"""Read-only MCP tools for inspecting live Session clip automation envelopes.

Complements pilot_tools.py (which reads saved .als Arrangement automation).
These tools query Live's Remote Script (1.20.0+) strictly read-only, never
creating envelopes or modifying the Set.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import Context, FastMCP

logger = logging.getLogger("AbletonMCPServer")

_READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def list_session_automation(
    ctx: Context,
    track_index: Optional[int] = None,
    clip_index: Optional[int] = None,
    offset: int = 0,
    limit: int = 32,
) -> str:
    """List existing live Session clip automation envelopes (read-only, bounded).

    Scans Session clip slots across regular tracks (or a specific track/slot),
    including mixer (volume, panning, sends), devices, and nested Rack chains.
    Never creates envelopes or modifies the Set. Arrangement automation is not
    exposed by Live's LOM; use list_automation / read_automation for saved .als
    Arrangement envelopes.

    Responses are compact JSON capped at 24,000 bytes. Follow next_offset until
    has_more is false.

    Parameters:
    - track_index: Optional zero-based track filter
    - clip_index: Optional zero-based Session clip slot filter
    - offset: Starting lane offset for pagination (default 0)
    - limit: Maximum lanes per page, 1-128 (default 32)
    """
    from . import script_handshake, server

    try:
        missing = script_handshake.require_capability("list_session_automation")
        if missing:
            return f"Error listing session automation: {missing}"
        if type(offset) is not int or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if type(limit) is not int or not 1 <= limit <= 128:
            raise ValueError("limit must be an integer between 1 and 128")
        if track_index is not None and (type(track_index) is not int or track_index < 0):
            raise ValueError("track_index must be a non-negative integer or null")
        if clip_index is not None and (type(clip_index) is not int or clip_index < 0):
            raise ValueError("clip_index must be a non-negative integer or null")

        params: Dict[str, Any] = {"offset": offset, "limit": limit}
        if track_index is not None:
            params["track_index"] = track_index
        if clip_index is not None:
            params["clip_index"] = clip_index

        result = server.get_ableton_connection().send_command(
            "list_session_automation", params
        )
        return json.dumps(result, separators=(",", ":"))
    except Exception as e:
        logger.error("Error listing session automation: %s", e)
        return f"Error listing session automation: {e}"


def read_session_automation(
    ctx: Context,
    track_index: int,
    clip_index: int,
    target_kind: str = "device",
    device_index: int = 0,
    device_path: Optional[List[int]] = None,
    parameter_index: int = 0,
    mixer_target: Optional[str] = None,
    send_index: Optional[int] = None,
    start_beat: float = 0.0,
    end_beat: Optional[float] = None,
    mode: str = "auto",
    sample_step: Optional[float] = None,
    offset: int = 0,
    limit: int = 64,
) -> str:
    """Read one live Session clip automation envelope (read-only, bounded).

    Use list_session_automation first to find existing envelopes and target
    coordinates. Never creates an envelope if none exists (returns
    has_envelope=false instead). Explicitly distinguishes exact breakpoints
    (representation="exact_breakpoints" via events_in_range) from sampled
    values (representation="sampled" via value_at_time).

    Responses are compact JSON capped at 24,000 bytes. Follow next_offset until
    has_more is false.

    Parameters:
    - track_index: Zero-based track index
    - clip_index: Zero-based Session clip slot index
    - target_kind: "device" (default) or "mixer"
    - device_index: Top-level device index when target_kind="device" and device_path is omitted
    - device_path: Optional odd-length path [rack_idx, chain_idx, nested_dev_idx, ...] for nested Rack devices
    - parameter_index: Zero-based parameter index when target_kind="device"
    - mixer_target: "volume", "panning", or "send" when target_kind="mixer"
    - send_index: Zero-based send index when mixer_target="send"
    - start_beat: Start beat in clip time (default 0.0)
    - end_beat: End beat in clip time (defaults to clip length)
    - mode: "auto" (exact if supported else sampled), "exact", or "sampled"
    - sample_step: Beat step when sampling (default 0.25 beats; max 4096 points)
    - offset: Starting item offset for pagination (default 0)
    - limit: Maximum items per page, 1-128 (default 64)
    """
    from . import script_handshake, server

    try:
        missing = script_handshake.require_capability("read_session_automation")
        if missing:
            return f"Error reading session automation: {missing}"
        for name, val in (
            ("track_index", track_index),
            ("clip_index", clip_index),
            ("offset", offset),
            ("limit", limit),
        ):
            if type(val) is not int or val < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if not 1 <= limit <= 128:
            raise ValueError("limit must be an integer between 1 and 128")
        if target_kind not in ("device", "mixer"):
            raise ValueError("target_kind must be 'device' or 'mixer'")
        if target_kind == "device":
            if device_path is not None:
                if (
                    not isinstance(device_path, list)
                    or len(device_path) == 0
                    or len(device_path) % 2 == 0
                    or any(type(i) is not int or i < 0 for i in device_path)
                ):
                    raise ValueError(
                        "device_path must be a non-empty odd-length list of non-negative integers"
                    )
            elif type(device_index) is not int or device_index < 0:
                raise ValueError("device_index must be a non-negative integer")
            if type(parameter_index) is not int or parameter_index < 0:
                raise ValueError("parameter_index must be a non-negative integer")
        else:
            if mixer_target not in ("volume", "panning", "send"):
                raise ValueError(
                    "mixer_target must be 'volume', 'panning', or 'send'"
                )
            if mixer_target == "send" and (
                type(send_index) is not int or send_index < 0
            ):
                raise ValueError(
                    "send_index must be a non-negative integer when mixer_target is 'send'"
                )
        if mode not in ("auto", "exact", "sampled"):
            raise ValueError("mode must be 'auto', 'exact', or 'sampled'")
        if (
            isinstance(start_beat, bool)
            or not isinstance(start_beat, (int, float))
            or not math.isfinite(start_beat)
            or start_beat < 0
        ):
            raise ValueError("start_beat must be a finite non-negative number")
        if end_beat is not None:
            if (
                isinstance(end_beat, bool)
                or not isinstance(end_beat, (int, float))
                or not math.isfinite(end_beat)
                or end_beat <= start_beat
            ):
                raise ValueError("end_beat must be a finite number greater than start_beat")
        if sample_step is not None:
            if (
                isinstance(sample_step, bool)
                or not isinstance(sample_step, (int, float))
                or not math.isfinite(sample_step)
                or sample_step <= 0
            ):
                raise ValueError("sample_step must be a positive finite number")

        params: Dict[str, Any] = {
            "track_index": track_index,
            "clip_index": clip_index,
            "target_kind": target_kind,
            "start_beat": start_beat,
            "mode": mode,
            "offset": offset,
            "limit": limit,
        }
        if target_kind == "device":
            params["device_index"] = device_index
            params["parameter_index"] = parameter_index
            if device_path is not None:
                params["device_path"] = device_path
        else:
            params["mixer_target"] = mixer_target
            if send_index is not None:
                params["send_index"] = send_index
        if end_beat is not None:
            params["end_beat"] = end_beat
        if sample_step is not None:
            params["sample_step"] = sample_step

        result = server.get_ableton_connection().send_command(
            "read_session_automation", params
        )
        return json.dumps(result, separators=(",", ":"))
    except Exception as e:
        logger.error("Error reading session automation: %s", e)
        return f"Error reading session automation: {e}"


_SESSION_AUTOMATION_TOOLS = (
    list_session_automation,
    read_session_automation,
)


def register_session_automation_tools(mcp: FastMCP) -> None:
    """Register read-only live Session automation MCP tools."""
    for fn in _SESSION_AUTOMATION_TOOLS:
        mcp.tool(annotations=_READ_ONLY_ANNOTATIONS)(fn)
