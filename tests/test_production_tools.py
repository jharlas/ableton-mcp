"""Unit tests for the extended P2 production MCP tool wrappers."""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

import MCP_Server.production_tools as pt
import MCP_Server.script_handshake as handshake
import MCP_Server.server as server

ROOT = Path(__file__).resolve().parents[1]


class FakeConnection:
    def __init__(self, response=None, raise_exc=None):
        self.response = {"ok": True} if response is None else response
        self.raise_exc = raise_exc
        self.sent = []

    def send_command(self, command_type, params=None):
        self.sent.append((command_type, params or {}))
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.response


@pytest.fixture
def fake_conn(monkeypatch):
    def _make(response=None, raise_exc=None):
        conn = FakeConnection(response=response, raise_exc=raise_exc)
        monkeypatch.setattr(server, "get_ableton_connection", lambda: conn)
        return conn

    return _make


@pytest.fixture(autouse=True)
def _capabilities_present(monkeypatch):
    monkeypatch.setattr(handshake, "require_capability", lambda name, **kwargs: None)


# ---------------------------------------------------------------------------
# Registration, Capability & Timeout Parity
# ---------------------------------------------------------------------------


def test_all_production_tools_registered_and_backed_by_remote_script():
    registered = set(server.mcp._tool_manager._tools.keys())
    expected_tools = {fn.__name__ for fn in pt._PRODUCTION_TOOLS}
    assert len(expected_tools) == 29
    assert expected_tools.issubset(registered)

    remote_src = (ROOT / "AbletonMCP_Remote_Script/__init__.py").read_text()
    m = re.search(r"SCRIPT_CAPABILITIES\s*=\s*\[(.*?)\]", remote_src, re.S)
    assert m is not None
    caps = set(re.findall(r'"([^"]+)"', m.group(1)))
    assert expected_tools.issubset(caps)

    read_tools = {
        "get_project_state",
        "get_track_routing",
        "get_groove_pool",
        "inspect_rack",
        "get_take_lanes",
    }
    write_tools = expected_tools - read_tools
    assert write_tools.issubset(server._MODIFYING_COMMANDS)


# ---------------------------------------------------------------------------
# Command & Parameter Forwarding for Every P2 Tool
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fn,kwargs,expected_cmd,expected_params",
    [
        (
            pt.set_mixer_value,
            {"track_index": 2, "target": "volume", "value": 0.75},
            "set_mixer_value",
            {"track_index": 2, "target": "volume", "value": 0.75},
        ),
        (
            pt.set_mixer_value,
            {"track_index": 1, "target": "send", "value": 0.4, "send_index": 0},
            "set_mixer_value",
            {"track_index": 1, "target": "send", "value": 0.4, "send_index": 0},
        ),
        (
            pt.set_track_state,
            {"track_index": 3, "mute": True, "solo": False},
            "set_track_state",
            {"track_index": 3, "mute": True, "solo": False},
        ),
        (pt.undo, {}, "undo", {}),
        (pt.redo, {}, "redo", {}),
        (pt.delete_track, {"track_index": 4}, "delete_track", {"track_index": 4}),
        (
            pt.delete_device,
            {"track_index": 1, "device_index": 2},
            "delete_device",
            {"track_index": 1, "device_index": 2},
        ),
        (pt.get_project_state, {}, "get_project_state", {}),
        (
            pt.set_session_record,
            {"enabled": True},
            "set_session_record",
            {"value": True},
        ),
        (pt.create_scene, {"index": 2}, "create_scene", {"index": 2}),
        (pt.delete_scene, {"index": 1}, "delete_scene", {"index": 1}),
        (pt.fire_scene, {"index": 0}, "fire_scene", {"index": 0}),
        (
            pt.set_audio_clip_properties,
            {
                "track_index": 0,
                "clip_index": 1,
                "gain": 0.5,
                "pitch_coarse": -2,
                "warping": True,
            },
            "set_audio_clip_properties",
            {
                "track_index": 0,
                "clip_index": 1,
                "gain": 0.5,
                "pitch_coarse": -2,
                "warping": True,
            },
        ),
        (
            pt.set_clip_launch_settings,
            {
                "track_index": 0,
                "clip_index": 0,
                "legato": True,
                "follow_action_time": 4.0,
            },
            "set_clip_launch_settings",
            {
                "track_index": 0,
                "clip_index": 0,
                "legato": True,
                "follow_action_time": 4.0,
            },
        ),
        (
            pt.set_color,
            {"target": "track", "color": 0xFF3366, "track_index": 1},
            "set_color",
            {"target": "track", "color": 0xFF3366, "track_index": 1},
        ),
        (
            pt.set_color,
            {"target": "clip", "color": 0x00FF00, "track_index": 0, "clip_index": 2},
            "set_color",
            {"target": "clip", "color": 0x00FF00, "track_index": 0, "clip_index": 2},
        ),
        (
            pt.set_color,
            {"target": "scene", "color": 0x3366FF, "scene_index": 3},
            "set_color",
            {"target": "scene", "color": 0x3366FF, "scene_index": 3},
        ),
        (
            pt.update_notes,
            {
                "track_index": 0,
                "clip_index": 0,
                "notes": [{"note_id": 7, "velocity": 110}],
            },
            "update_notes",
            {
                "track_index": 0,
                "clip_index": 0,
                "notes": [{"note_id": 7, "velocity": 110}],
            },
        ),
        (
            pt.remove_notes_range,
            {
                "track_index": 1,
                "clip_index": 2,
                "from_time": 4.0,
                "from_pitch": 36,
                "time_span": 4.0,
                "pitch_span": 12,
            },
            "remove_notes_range",
            {
                "track_index": 1,
                "clip_index": 2,
                "from_time": 4.0,
                "from_pitch": 36,
                "time_span": 4.0,
                "pitch_span": 12,
            },
        ),
        (
            pt.select_notes,
            {"track_index": 0, "clip_index": 1, "note_ids": [1, 2]},
            "select_notes",
            {
                "track_index": 0,
                "clip_index": 1,
                "note_ids": [1, 2],
                "select_all": False,
                "deselect": False,
            },
        ),
        (
            pt.create_automation,
            {
                "track_index": 0,
                "clip_index": 0,
                "device_index": 1,
                "parameter_index": 3,
                "points": [{"time": 0.0, "value": 0.2}, {"time": 4.0, "value": 0.8}],
            },
            "create_automation",
            {
                "track_index": 0,
                "clip_index": 0,
                "device_index": 1,
                "parameter_index": 3,
                "points": [{"time": 0.0, "value": 0.2}, {"time": 4.0, "value": 0.8}],
            },
        ),
        (
            pt.get_track_routing,
            {"track_index": 2},
            "get_track_routing",
            {"track_index": 2},
        ),
        (
            pt.set_track_routing,
            {"track_index": 2, "direction": "output", "type_name": "Master"},
            "set_track_routing",
            {"track_index": 2, "direction": "output", "type_name": "Master"},
        ),
        (pt.get_groove_pool, {}, "get_groove_pool", {}),
        (
            pt.set_clip_groove,
            {"track_index": 0, "clip_index": 1, "groove_index": 0},
            "set_clip_groove",
            {"track_index": 0, "clip_index": 1, "groove_index": 0},
        ),
        (
            pt.inspect_rack,
            {"track_index": 1, "device_index": 0},
            "inspect_rack",
            {"track_index": 1, "device_index": 0},
        ),
        (
            pt.map_rack_magnitude,
            {"track_index": 1, "device_index": 0, "macro_name": "FX Depth"},
            "map_rack_magnitude",
            {"track_index": 1, "device_index": 0, "macro_name": "FX Depth"},
        ),
        (
            pt.get_take_lanes,
            {"track_index": 0},
            "get_take_lanes",
            {"track_index": 0},
        ),
        (
            pt.create_take_lane,
            {"track_index": 0},
            "create_take_lane",
            {"track_index": 0},
        ),
        (
            pt.add_warp_marker,
            {"track_index": 0, "clip_index": 0, "beat_time": 4.0, "sample_time": 2.0},
            "add_warp_marker",
            {"track_index": 0, "clip_index": 0, "beat_time": 4.0, "sample_time": 2.0},
        ),
        (
            pt.remove_warp_marker,
            {"track_index": 0, "clip_index": 0, "beat_time": 4.0},
            "remove_warp_marker",
            {"track_index": 0, "clip_index": 0, "beat_time": 4.0},
        ),
        (
            pt.move_warp_marker,
            {
                "track_index": 0,
                "clip_index": 0,
                "from_beat_time": 4.0,
                "to_beat_time": 4.25,
            },
            "move_warp_marker",
            {
                "track_index": 0,
                "clip_index": 0,
                "from_beat_time": 4.0,
                "to_beat_time": 4.25,
            },
        ),
    ],
)
def test_production_tool_forwarding(
    fake_conn, fn, kwargs, expected_cmd, expected_params
):
    conn = fake_conn(response={"status": "done"})
    out = fn(None, **kwargs)
    assert conn.sent == [(expected_cmd, expected_params)]
    assert json.loads(out) == {"status": "done"}


def test_load_instrument_or_effect_supports_target_parameter(fake_conn):
    conn = fake_conn(response={"loaded": True, "new_devices": ["Limiter"]})

    # Default target ("track") stays backward compatible and omits "target" key.
    out_track = server.load_instrument_or_effect(None, 0, "uri:synth")
    assert "on track 0" in out_track
    assert conn.sent[-1] == ("load_browser_item", {"track_index": 0, "item_uri": "uri:synth"})

    # Master target forwards target="master".
    out_master = server.load_instrument_or_effect(None, 0, "uri:limiter", target="master")
    assert "on master track" in out_master
    assert conn.sent[-1] == (
        "load_browser_item",
        {"track_index": 0, "item_uri": "uri:limiter", "target": "master"},
    )

    # Return target forwards target="return".
    out_return = server.load_instrument_or_effect(None, 1, "uri:reverb", target="return")
    assert "on return 1" in out_return
    assert conn.sent[-1] == (
        "load_browser_item",
        {"track_index": 1, "item_uri": "uri:reverb", "target": "return"},
    )

    # Invalid target fails before hitting Live.
    count_before = len(conn.sent)
    err = server.load_instrument_or_effect(None, 0, "uri:x", target="bus")
    assert "invalid target" in err
    assert len(conn.sent) == count_before


# ---------------------------------------------------------------------------
# Input Validation, Capability Gating & Error Propagation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fn,kwargs,expected_substr",
    [
        (pt.set_mixer_value, {"track_index": 0, "target": "gain", "value": 0.5}, "invalid target"),
        (pt.set_mixer_value, {"track_index": 0, "target": "send", "value": 0.5}, "send_index"),
        (pt.set_track_state, {"track_index": 0}, "at least one"),
        (pt.set_audio_clip_properties, {"track_index": 0, "clip_index": 0}, "at least one"),
        (pt.set_color, {"target": "bus", "color": 0}, "invalid target"),
        (pt.set_color, {"target": "track", "color": 0}, "track_index"),
        (pt.set_color, {"target": "clip", "color": 0, "track_index": 0}, "clip_index"),
        (pt.set_color, {"target": "scene", "color": 0}, "scene_index"),
        (pt.update_notes, {"track_index": 0, "clip_index": 0, "notes": []}, "must not be empty"),
        (
            pt.update_notes,
            {"track_index": 0, "clip_index": 0, "notes": [{"pitch": 60}]},
            "note_id",
        ),
        (
            pt.remove_notes_range,
            {"track_index": 0, "clip_index": 0, "time_span": 0},
            "time_span",
        ),
        (
            pt.remove_notes_range,
            {"track_index": 0, "clip_index": 0, "pitch_span": -1},
            "pitch_span",
        ),
        (pt.select_notes, {"track_index": 0, "clip_index": 0}, "specify note_ids"),
        (
            pt.create_automation,
            {
                "track_index": 0,
                "clip_index": 0,
                "device_index": 0,
                "parameter_index": 0,
                "points": [{"time": 0.0, "value": 0.5}],
            },
            "at least 2",
        ),
        (
            pt.create_automation,
            {
                "track_index": 0,
                "clip_index": 0,
                "device_index": 0,
                "parameter_index": 0,
                "points": [{"time": 0.0}, {"time": 4.0, "value": 1.0}],
            },
            "'time' and 'value'",
        ),
        (
            pt.set_track_routing,
            {"track_index": 0, "direction": "sidechain", "type_name": "Ext"},
            "invalid direction",
        ),
        (
            pt.set_track_routing,
            {"track_index": 0, "direction": "input", "type_name": "   "},
            "must not be empty",
        ),
    ],
)
def test_validation_rejects_bad_arguments_before_sending(
    fake_conn, fn, kwargs, expected_substr
):
    conn = fake_conn()
    out = fn(None, **kwargs)
    assert out.startswith("Error ")
    assert expected_substr in out
    assert conn.sent == []


def test_capability_gating_and_error_propagation(monkeypatch, fake_conn):
    conn = fake_conn()
    monkeypatch.setattr(
        handshake,
        "require_capability",
        lambda name, **kwargs: f"Missing {name} — restart Live",
    )
    out = pt.set_mixer_value(None, 0, "volume", 0.5)
    assert "Missing set_mixer_value" in out
    assert conn.sent == []

    monkeypatch.setattr(handshake, "require_capability", lambda name, **kwargs: None)
    fake_conn(raise_exc=server.AbletonCommandError("Track index out of range"))
    err = pt.delete_track(None, 99)
    assert err == "Error deleting track: Track index out of range"
