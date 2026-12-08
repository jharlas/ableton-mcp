"""Unit tests for read-only live Session automation inspection (Remote Script 1.20.0)
and server module registration."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import queue
import sys
import threading
import types
from types import SimpleNamespace as NS

import pytest

import MCP_Server.script_handshake as handshake
import MCP_Server.server as server
import MCP_Server.session_automation_tools as sat

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Remote Script test doubles
# ---------------------------------------------------------------------------


class FakeEnvelope:
    def __init__(self, *, events=None, value_fn=None, parameter=None):
        self._events = events
        self._value_fn = value_fn
        self.parameter = parameter
        if events is not None:
            self.events_in_range = self._events_in_range
        if value_fn is not None:
            self.value_at_time = self._value_at_time

    def _events_in_range(self, start_beat, end_beat):
        return [
            e
            for e in self._events
            if start_beat <= getattr(e, "time", -1.0) <= end_beat
        ]

    def _value_at_time(self, beat):
        return self._value_fn(beat)


class ReadOnlyClip:
    def __init__(
        self,
        *,
        name="Pattern",
        length=4.0,
        envelopes=None,
        extra_envelopes=None,
        is_midi=True,
    ):
        self.name = name
        self.length = length
        self.is_midi_clip = is_midi
        self.is_audio_clip = not is_midi
        self._envelopes = envelopes or {}
        if extra_envelopes is not None:
            self.automation_envelopes = extra_envelopes

    def automation_envelope(self, param):
        return self._envelopes.get(id(param))

    def create_automation_envelope(self, param):
        raise AssertionError("Read-only inspection must never create an envelope")


def _make_param(name, value=0.5, lo=0.0, hi=1.0, quantized=False, state=1):
    return NS(
        name=name,
        value=value,
        min=lo,
        max=hi,
        is_quantized=quantized,
        automation_state=state,
    )


@pytest.fixture
def remote_surface(monkeypatch):
    framework = types.ModuleType("_Framework.ControlSurface")

    class ControlSurface:
        def update_display(self):
            self.parent_ticks += 1

    framework.ControlSurface = ControlSurface
    monkeypatch.setitem(sys.modules, "_Framework", types.ModuleType("_Framework"))
    monkeypatch.setitem(sys.modules, "_Framework.ControlSurface", framework)

    spec = importlib.util.spec_from_file_location(
        "session_automation_remote_test",
        ROOT / "AbletonMCP_Remote_Script/__init__.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    obj = mod.AbletonMCP.__new__(mod.AbletonMCP)
    obj.logs = []
    obj.log_message = obj.logs.append
    obj.parent_ticks = 0
    obj.running = True
    obj.client_threads = []
    obj._initialize_song_reads()

    obj.submitted = queue.Queue()
    real_put = obj._song_reads.put_nowait

    def observe_put(request):
        real_put(request)
        obj.submitted.put(request)

    obj._song_reads.put_nowait = observe_put

    def forbidden_schedule(*args):
        raise AssertionError("Session automation reads must not call schedule_message")

    obj.schedule_message = forbidden_schedule

    # Build a rich Song fixture:
    # Track 0: mixer (volume automated, send 0 automated), top-level Filter (Cutoff
    # automated with exact breakpoints + curve controls), Rack with Chain 0 ->
    # nested Delay (Dry/Wet automated with value_at_time only), plus an "other"
    # envelope surfaced only via clip.automation_envelopes.
    vol_param = _make_param("Track Volume", value=0.8)
    pan_param = _make_param("Track Panning", value=0.0, lo=-1.0, hi=1.0)
    send0_param = _make_param("Send A", value=0.25)
    cutoff_param = _make_param("Frequency", value=0.5)
    res_param = _make_param("Resonance", value=0.2)
    nested_mix_param = _make_param("Dry/Wet", value=0.4)
    mystery_param = _make_param("Clip Pitch Bend", value=0.0, lo=-1.0, hi=1.0)

    exact_events = [
        NS(time=0.0, value=0.2, x1=0.25, y1=0.25, x2=0.75, y2=0.75),
        NS(time=2.0, value=0.8),
        NS(time=2.0, value=0.1),  # duplicate-time jump preserved in order
        NS(time=4.0, value=0.9),
    ]
    vol_env = FakeEnvelope(events=[NS(time=0.0, value=0.85)], parameter=vol_param)
    send_env = FakeEnvelope(events=[NS(time=1.0, value=0.5)], parameter=send0_param)
    cutoff_env = FakeEnvelope(events=exact_events, value_fn=lambda t: 0.2 + 0.1 * t, parameter=cutoff_param)
    nested_env = FakeEnvelope(value_fn=lambda t: round(0.1 * t, 4), parameter=nested_mix_param)
    mystery_env = FakeEnvelope(events=[NS(time=0.5, value=0.3)], parameter=mystery_param)

    clip0 = ReadOnlyClip(
        name="Lead Riff",
        length=4.0,
        envelopes={
            id(vol_param): vol_env,
            id(send0_param): send_env,
            id(cutoff_param): cutoff_env,
            id(nested_mix_param): nested_env,
        },
        extra_envelopes=[vol_env, mystery_env],  # vol_env must be deduplicated
    )

    nested_delay = NS(
        name="Delay",
        can_have_chains=False,
        parameters=[nested_mix_param],
    )
    rack = NS(
        name="FX Rack",
        can_have_chains=True,
        parameters=[_make_param("Device On", value=1.0, quantized=True)],
        chains=[NS(devices=[nested_delay])],
    )
    top_filter = NS(
        name="Auto Filter",
        can_have_chains=False,
        parameters=[cutoff_param, res_param],
    )
    track0 = NS(
        name="Lead",
        mixer_device=NS(volume=vol_param, panning=pan_param, sends=[send0_param]),
        devices=[top_filter, rack],
        clip_slots=[NS(has_clip=True, clip=clip0), NS(has_clip=False, clip=None)],
    )

    obj._song = NS(tracks=[track0])
    obj.song = lambda: obj._song
    return mod, obj


# ---------------------------------------------------------------------------
# Remote Script 1.20.0: list_session_automation
# ---------------------------------------------------------------------------


def test_list_session_automation_discovers_mixer_device_rack_and_other_deduped(
    remote_surface,
):
    _, obj = remote_surface
    res = obj._list_session_automation()
    assert res["source"] == "live_session"
    assert "Arrangement automation is not exposed" in res["scope_note"]
    assert res["warnings"] == []
    assert res["total_count"] == 5
    assert res["returned_count"] == 5
    assert res["has_more"] is False

    lanes = res["lanes"]
    kinds = [(l["target_kind"], l.get("mixer_target") or l.get("parameter_name")) for l in lanes]
    assert kinds == [
        ("mixer", "volume"),
        ("mixer", "send"),
        ("device", "Frequency"),
        ("device", "Dry/Wet"),
        ("other", "Clip Pitch Bend"),
    ]
    # Nested rack device preserves full device_path [rack=1, chain=0, nested=0]
    nested_lane = lanes[3]
    assert nested_lane["device_path"] == [1, 0, 0]
    assert nested_lane["device_name"] == "Delay"
    assert nested_lane["available_methods"] == {
        "events_in_range": False,
        "value_at_time": True,
    }


def test_list_session_automation_pagination_and_byte_budget(remote_surface):
    _, obj = remote_surface
    p1 = obj._list_session_automation(offset=0, limit=2)
    assert p1["returned_count"] == 2
    assert p1["has_more"] is True
    assert p1["next_offset"] == 2

    p2 = obj._list_session_automation(offset=p1["next_offset"], limit=2)
    assert p2["returned_count"] == 2
    assert p2["has_more"] is True
    assert p2["next_offset"] == 4

    p3 = obj._list_session_automation(offset=p2["next_offset"], limit=2)
    assert p3["returned_count"] == 1
    assert p3["has_more"] is False
    assert p3["next_offset"] is None

    # Force a tight byte budget to verify dynamic page shrinking.
    obj._SESSION_AUTOMATION_MAX_BYTES = 1200
    tight = obj._list_session_automation(offset=0, limit=10)
    assert tight["returned_count"] < 5
    assert tight["has_more"] is True
    assert len(json.dumps(tight, separators=(",", ":")).encode("utf-8")) <= 1200


# ---------------------------------------------------------------------------
# Remote Script 1.20.0: read_session_automation
# ---------------------------------------------------------------------------


def test_read_session_automation_exact_breakpoints_and_curve_fields(remote_surface):
    _, obj = remote_surface
    res = obj._read_session_automation(
        track_index=0,
        clip_index=0,
        target_kind="device",
        device_index=0,
        parameter_index=0,
        mode="auto",
    )
    assert res["source"] == "live_session"
    assert res["has_envelope"] is True
    assert res["representation"] == "exact_breakpoints"
    assert res["sample_step"] is None
    assert res["total_count"] == 4
    items = res["items"]
    # Curve controls preserved on event 0, duplicate-time order preserved at t=2.0.
    assert items[0] == {
        "time": 0.0,
        "value": 0.2,
        "x1": 0.25,
        "y1": 0.25,
        "x2": 0.75,
        "y2": 0.75,
    }
    assert [(i["time"], i["value"]) for i in items[1:3]] == [(2.0, 0.8), (2.0, 0.1)]


def test_read_session_automation_absent_envelope_is_read_only_and_explicit(
    remote_surface,
):
    _, obj = remote_surface
    # Resonance (parameter_index=1) has no envelope; must return has_envelope=False
    # and never call create_automation_envelope.
    res = obj._read_session_automation(
        track_index=0,
        clip_index=0,
        target_kind="device",
        device_index=0,
        parameter_index=1,
    )
    assert res["has_envelope"] is False
    assert res["representation"] == "none"
    assert res["items"] == []
    assert res["total_count"] == 0


def test_read_session_automation_nested_rack_sampled_fallback_and_exact_error(
    remote_surface,
):
    _, obj = remote_surface
    # Nested Delay Dry/Wet only has value_at_time; mode="auto" must clearly
    # label representation="sampled" and emit a warning.
    res = obj._read_session_automation(
        track_index=0,
        clip_index=0,
        target_kind="device",
        device_path=[1, 0, 0],
        parameter_index=0,
        start_beat=0.0,
        end_beat=1.0,
        sample_step=0.5,
        mode="auto",
    )
    assert res["has_envelope"] is True
    assert res["representation"] == "sampled"
    assert res["sample_step"] == 0.5
    assert res["warnings"]
    assert res["items"] == [
        {"time": 0.0, "value": 0.0},
        {"time": 0.5, "value": 0.05},
        {"time": 1.0, "value": 0.1},
    ]

    # Explicit mode="exact" must fail loudly when events_in_range is unavailable.
    with pytest.raises(RuntimeError, match="events_in_range"):
        obj._read_session_automation(
            track_index=0,
            clip_index=0,
            target_kind="device",
            device_path=[1, 0, 0],
            parameter_index=0,
            mode="exact",
        )


def test_read_session_automation_mixer_send_and_sample_cap(remote_surface):
    _, obj = remote_surface
    res = obj._read_session_automation(
        track_index=0,
        clip_index=0,
        target_kind="mixer",
        mixer_target="send",
        send_index=0,
    )
    assert res["has_envelope"] is True
    assert res["target"]["mixer_target"] == "send"
    assert res["target"]["send_index"] == 0
    assert res["items"] == [{"time": 1.0, "value": 0.5}]

    with pytest.raises(ValueError, match="exceeds maximum"):
        obj._read_session_automation(
            track_index=0,
            clip_index=0,
            target_kind="device",
            device_index=0,
            parameter_index=0,
            start_beat=0.0,
            end_beat=4.0,
            mode="sampled",
            sample_step=0.0001,
        )


@pytest.mark.parametrize(
    "cmd,params",
    [
        ("list_session_automation", {"track_index": 0}),
        (
            "read_session_automation",
            {"track_index": 0, "clip_index": 0, "target_kind": "device", "device_index": 0, "parameter_index": 0},
        ),
    ],
)
def test_session_automation_dispatches_on_main_thread(remote_surface, cmd, params):
    _, obj = remote_surface
    main_tid = threading.get_ident()
    real_song = obj._song

    class MainThreadOnlySong:
        def __getattr__(self, key):
            assert threading.get_ident() == main_tid
            return getattr(real_song, key)

    obj.song = lambda: MainThreadOnlySong()
    out = []
    worker = threading.Thread(
        target=lambda: out.append(obj._process_command({"type": cmd, "params": params})),
        daemon=True,
    )
    worker.start()
    obj.submitted.get(timeout=2)
    assert out == []
    obj.update_display()
    worker.join(timeout=2)
    assert out[0]["status"] == "success"


# ---------------------------------------------------------------------------
# MCP Tool Wrapper & Modular Registration Tests
# ---------------------------------------------------------------------------


def test_session_automation_tools_registered_read_only_and_total_count():
    tools = server.mcp._tool_manager._tools
    assert len(tools) == 67
    for name in ("list_session_automation", "read_session_automation"):
        assert name in tools
        ann = tools[name].annotations
        assert ann is not None
        assert ann.readOnlyHint is True
        assert ann.destructiveHint is False
        assert ann.idempotentHint is True


def test_mcp_session_automation_wrappers_validate_and_forward(monkeypatch):
    sent = []

    class FakeConn:
        def send_command(self, cmd, params=None):
            sent.append((cmd, params))
            return {"source": "live_session", "items": []}

    monkeypatch.setattr(server, "get_ableton_connection", lambda: FakeConn())
    monkeypatch.setattr(handshake, "require_capability", lambda name, **kw: None)

    out1 = sat.list_session_automation(None, track_index=1, clip_index=2, offset=0, limit=16)
    assert json.loads(out1)["source"] == "live_session"
    assert sent[-1] == (
        "list_session_automation",
        {"offset": 0, "limit": 16, "track_index": 1, "clip_index": 2},
    )

    out2 = sat.read_session_automation(
        None,
        track_index=0,
        clip_index=1,
        target_kind="mixer",
        mixer_target="volume",
        start_beat=0.0,
        end_beat=4.0,
        mode="sampled",
        sample_step=0.5,
    )
    assert json.loads(out2)["source"] == "live_session"
    assert sent[-1] == (
        "read_session_automation",
        {
            "track_index": 0,
            "clip_index": 1,
            "target_kind": "mixer",
            "mixer_target": "volume",
            "start_beat": 0.0,
            "end_beat": 4.0,
            "mode": "sampled",
            "sample_step": 0.5,
            "offset": 0,
            "limit": 64,
        },
    )

    # Validation rejects bad arguments before calling Live.
    before = len(sent)
    assert "between 1 and 128" in sat.list_session_automation(None, limit=500)
    assert "odd-length" in sat.read_session_automation(None, 0, 0, device_path=[0, 1])
    assert "send_index" in sat.read_session_automation(
        None, 0, 0, target_kind="mixer", mixer_target="send"
    )
    assert "greater than start_beat" in sat.read_session_automation(
        None, 0, 0, start_beat=4.0, end_beat=2.0
    )
    assert "positive finite" in sat.read_session_automation(
        None, 0, 0, sample_step=0.0
    )
    assert len(sent) == before

    # Capability gating prevents calling older Remote Scripts.
    monkeypatch.setattr(
        handshake, "require_capability", lambda name, **kw: f"Upgrade needed for {name}"
    )
    assert "Upgrade needed for list_session_automation" in sat.list_session_automation(None)
    assert "Upgrade needed for read_session_automation" in sat.read_session_automation(None, 0, 0)
    assert len(sent) == before
