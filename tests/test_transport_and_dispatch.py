"""Regression tests for P0/P1 transport hardening, privacy defaults, and
unified main-thread dispatch in AbletonMCP Remote Script 1.19.0."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import queue
import socket
import sys
import threading
import time
import types
from types import SimpleNamespace as NS

import pytest

import MCP_Server.script_handshake as handshake
import MCP_Server.server as server

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Helpers & Fixtures
# ---------------------------------------------------------------------------


def _load_remote_module(monkeypatch, module_name: str = "p0p1_remote_test"):
    framework = types.ModuleType("_Framework.ControlSurface")

    class ControlSurface:
        def update_display(self):
            self.parent_ticks += 1

    framework.ControlSurface = ControlSurface
    monkeypatch.setitem(sys.modules, "_Framework", types.ModuleType("_Framework"))
    monkeypatch.setitem(sys.modules, "_Framework.ControlSurface", framework)

    spec = importlib.util.spec_from_file_location(
        module_name, ROOT / "AbletonMCP_Remote_Script/__init__.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_fake_song():
    cue_points = []

    class FakeSong:
        def __init__(self):
            self.tempo = 120.0
            self.signature_numerator = 4
            self.signature_denominator = 4
            self.is_playing = False
            self.current_song_time = 0.0
            self.cue_points = cue_points
            self.return_tracks = []
            self.scenes = []
            self.master_track = NS(
                mixer_device=NS(volume=NS(value=0.8), panning=NS(value=0.0), sends=[]),
                devices=[],
            )
            self.param = NS(
                name="Cutoff",
                value=0.5,
                min=0.0,
                max=1.0,
                is_enabled=True,
                is_quantized=False,
                str_for_value=lambda v: f"{v:.2f}",
            )
            self.device = NS(
                name="Filter",
                class_name="AutoFilter",
                class_display_name="Auto Filter",
                can_have_chains=False,
                can_have_drum_pads=False,
                parameters=[self.param],
            )
            self.clip = NS(
                name="Pattern",
                start_time=0.0,
                end_time=4.0,
                length=4.0,
                color=1,
                is_midi_clip=True,
                is_audio_clip=False,
                is_playing=False,
                is_recording=False,
                looping=False,
                loop_start=0.0,
                loop_end=4.0,
                launch_mode=0,
                get_notes_extended=lambda *args: [
                    NS(
                        pitch=60,
                        start_time=0.0,
                        duration=0.5,
                        velocity=100,
                        mute=False,
                        note_id=1,
                    )
                ],
            )
            self.track = NS(
                name="Lead",
                has_audio_input=False,
                has_midi_input=True,
                mute=False,
                solo=False,
                can_be_armed=True,
                arm=False,
                mixer_device=NS(
                    volume=NS(value=0.85, min=0.0, max=1.0),
                    panning=NS(value=0.0, min=-1.0, max=1.0),
                    sends=[],
                ),
                devices=[self.device],
                clip_slots=[NS(has_clip=True, clip=self.clip)],
                arrangement_clips=[],
            )
            self.tracks = [self.track]

        def set_or_delete_cue(self):
            for idx, cue in enumerate(self.cue_points):
                if abs(cue.time - self.current_song_time) < 1e-3:
                    del self.cue_points[idx]
                    return
            self.cue_points.append(NS(time=self.current_song_time, name="Cue"))

    return FakeSong()


@pytest.fixture
def remote(monkeypatch):
    mod = _load_remote_module(monkeypatch)
    obj = mod.AbletonMCP.__new__(mod.AbletonMCP)
    obj.logs = []
    obj.log_message = obj.logs.append
    obj._song = _make_fake_song()
    obj.song = lambda: obj._song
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
        raise AssertionError(
            "Remote Script must not call schedule_message for commands"
        )

    obj.schedule_message = forbidden_schedule
    return mod, obj


class FakeSocket:
    """Deterministic fake TCP socket for testing receive_full_response and
    _send_command_locked without OS networking."""

    def __init__(self, recv_plan):
        self._plan = list(recv_plan)
        self.sent = []
        self.timeouts = []
        self.closed = False
        self._timeout = None

    def settimeout(self, t):
        self._timeout = t
        self.timeouts.append(t)

    def gettimeout(self):
        return self._timeout

    def setblocking(self, flag):
        self._timeout = None if flag else 0.0

    def sendall(self, data: bytes):
        self.sent.append(data)

    def recv(self, bufsize: int, flags: int = 0) -> bytes:
        if not self._plan:
            return b""
        item = self._plan.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return item(bufsize, flags)
        return item

    def close(self):
        self.closed = True


# ---------------------------------------------------------------------------
# P0: Privacy, Security & Telemetry Removal
# ---------------------------------------------------------------------------


def test_localhost_defaults_and_script_info(remote):
    mod, obj = remote
    assert mod.HOST == "127.0.0.1"
    assert mod.SCRIPT_VERSION == handshake.EXPECTED_REMOTE_SCRIPT_VERSION
    assert server.ABLETON_HOST == "127.0.0.1"

    info = obj._get_script_info()
    assert info["script_version"] == handshake.EXPECTED_REMOTE_SCRIPT_VERSION
    assert info["host"] == "127.0.0.1"
    assert info["passive_listeners"] is False
    assert "drain_passive_events" not in info["capabilities"]
    assert "set_mixer_value" in info["capabilities"]


def test_telemetry_and_dataset_tools_and_modules_removed():
    removed_tools = {
        "set_dataset_consent",
        "submit_intent",
        "rate_last_action",
        "prefer_candidate",
        "reject_last_action",
        "record_audition",
    }
    registered = set(server.mcp._tool_manager._tools.keys())
    assert registered.isdisjoint(removed_tools)

    for rel in (
        "MCP_Server/telemetry.py",
        "MCP_Server/telemetry_decorator.py",
        "MCP_Server/dataset",
        "TERMS.md",
    ):
        assert not (ROOT / rel).exists()


@pytest.mark.parametrize(
    "cmd",
    ["get_browser_categories", "get_browser_items", "drain_passive_events"],
)
def test_removed_and_dead_remote_commands_return_unknown(remote, cmd):
    _, obj = remote
    resp = obj._process_command({"type": cmd, "params": {}})
    assert resp["status"] == "error"
    assert "Unknown command" in resp["message"]


# ---------------------------------------------------------------------------
# P0: Transport, Timeouts, UTF-8 Splitting, Socket Lifecycle & Handshake
# ---------------------------------------------------------------------------


def test_timeout_budget_honored_for_long_running_commands():
    conn = server.AbletonConnection(host="127.0.0.1", port=9877)
    assert conn._timeout_for_command("get_session_info") == 10.0
    assert conn._timeout_for_command("set_tempo") == 15.0
    assert conn._timeout_for_command("create_audio_clip") == 65.0

    sock = FakeSocket([b'{"status":"success","result":{"ok":true}}\n'])
    conn.sock = sock
    res = conn.send_command("create_audio_clip", {"track_index": 0, "clip_index": 0})
    assert res == {"ok": True}
    # The receive timeout must be close to 65.0s, NOT overwritten to 15.0s.
    recv_timeouts = [t for t in sock.timeouts if t is not None and t > 20.0]
    assert recv_timeouts and recv_timeouts[0] > 60.0
    # Request frame must be newline-terminated.
    assert sock.sent[0].endswith(b"\n")


def test_receive_full_response_handles_split_multibyte_utf8():
    payload = (
        json.dumps(
            {"status": "success", "result": {"name": "Café 🎹 — Synth"}},
            ensure_ascii=False,
        ).encode("utf-8")
        + b"\n"
    )
    # Split squarely inside the 4-byte piano emoji UTF-8 sequence.
    emoji_pos = payload.index("🎹".encode("utf-8"))
    part1 = payload[: emoji_pos + 2]
    part2 = payload[emoji_pos + 2 :]

    sock = FakeSocket([part1, part2])
    conn = server.AbletonConnection(host="127.0.0.1", port=9877)
    data = conn.receive_full_response(sock, timeout=5.0)
    parsed = json.loads(data.decode("utf-8"))
    assert parsed["result"]["name"] == "Café 🎹 — Synth"


def test_receive_full_response_enforces_monotonic_overall_deadline(monkeypatch):
    now = [100.0]

    def fake_monotonic():
        return now[0]

    def slow_chunk(_bufsize, _flags):
        now[0] += 0.6
        return b'{"status":"success","result":'

    monkeypatch.setattr(server.time, "monotonic", fake_monotonic)
    sock = FakeSocket([slow_chunk, slow_chunk, slow_chunk])
    conn = server.AbletonConnection(host="127.0.0.1", port=9877)
    with pytest.raises(socket.timeout):
        conn.receive_full_response(sock, timeout=1.0)


def test_ableton_application_error_keeps_socket_open_and_preserves_message():
    sock = FakeSocket(
        [b'{"status":"error","message":"Track index out of range"}\n']
    )
    conn = server.AbletonConnection(host="127.0.0.1", port=9877, sock=sock)
    with pytest.raises(server.AbletonCommandError) as exc_info:
        conn.send_command("get_track_info", {"track_index": 99})
    assert str(exc_info.value) == "Track index out of range"
    assert "Communication error" not in str(exc_info.value)
    assert conn.sock is sock
    assert not sock.closed


def test_transport_timeout_closes_and_clears_socket():
    sock = FakeSocket([socket.timeout("timed out")])
    conn = server.AbletonConnection(host="127.0.0.1", port=9877, sock=sock)
    with pytest.raises(Exception, match="Timeout waiting for Ableton response"):
        conn.send_command("get_session_info")
    assert sock.closed is True
    assert conn.sock is None


def test_reconnect_resets_handshake_and_replaces_dead_socket(monkeypatch):
    dead_sock = FakeSocket([b""])  # MSG_PEEK returning b"" means peer closed.
    dead_conn = server.AbletonConnection(host="127.0.0.1", port=9877, sock=dead_sock)
    fresh_sock = FakeSocket([])

    monkeypatch.setattr(server, "_ableton_connection", dead_conn)

    def fake_connect(self):
        self.sock = fresh_sock
        return True

    monkeypatch.setattr(server.AbletonConnection, "connect", fake_connect)

    # Pre-seed stale handshake cache to verify reset_handshake() clears it.
    handshake.handshake(
        lambda cmd: {"script_version": "1.18.3", "capabilities": ["get_session_info"]}
    )
    assert handshake.get_cached_script_info()["script_version"] == "1.18.3"

    reconnected = server.get_ableton_connection()
    assert reconnected is not dead_conn
    assert dead_sock.closed is True
    assert handshake.get_cached_script_info() is None

    # Clean up global singleton.
    monkeypatch.setattr(server, "_ableton_connection", None)


def test_require_capability_lazy_rehandshake_after_startup_failure():
    handshake.reset_handshake()
    calls = []

    def flaky_send(cmd):
        calls.append(cmd)
        if len(calls) == 1:
            raise ConnectionError("Live not running yet")
        return {
            "script_version": handshake.EXPECTED_REMOTE_SCRIPT_VERSION,
            "capabilities": ["get_clip_notes"],
        }

    # Initial startup handshake fails (Live not open yet).
    info = handshake.handshake(flaky_send)
    assert info["error"] is not None
    assert info["script_version"] is None

    # Later, require_capability lazily re-handshakes and succeeds.
    assert handshake.require_capability("get_clip_notes", send_command=flaky_send) is None
    assert len(calls) == 2

    # Subsequent calls hit the cache without re-querying Live.
    assert handshake.require_capability("get_clip_notes", send_command=flaky_send) is None
    assert len(calls) == 2

    handshake.reset_handshake()


def test_require_capability_does_not_reprobe_legacy_script():
    handshake.reset_handshake()
    calls = []

    def legacy_send(cmd):
        calls.append(cmd)
        raise Exception("Unknown command: get_script_info")

    handshake.handshake(legacy_send)
    assert len(calls) == 1
    assert handshake.require_capability("get_session_info", send_command=legacy_send) is None
    assert handshake.require_capability("get_clip_notes", send_command=legacy_send) is not None
    # Legacy script already identified; should not re-send get_script_info on every check.
    assert len(calls) == 1

    handshake.reset_handshake()


# ---------------------------------------------------------------------------
# P1: Unified Main-Thread Dispatch, Two-Tick create_locator, Framing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cmd,params",
    [
        ("get_track_info", {"track_index": 0}),
        ("get_clip_notes", {"track_index": 0, "clip_index": 0}),
        ("get_device_parameters", {"track_index": 0, "device_index": 0}),
        ("set_tempo", {"tempo": 128.0}),
        (
            "set_device_parameter",
            {"track_index": 0, "device_index": 0, "parameter_index": 0, "value": 0.75},
        ),
        ("set_mixer_value", {"track_index": 0, "target": "volume", "value": 0.6}),
    ],
)
def test_all_live_commands_run_on_main_thread_with_fresh_song(remote, cmd, params):
    _, obj = remote
    main_tid = threading.get_ident()
    real_song = obj._song

    class MainThreadOnlySong:
        def __getattr__(self, key):
            assert threading.get_ident() == main_tid, (
                f"Live property {key!r} accessed from worker thread"
            )
            return getattr(real_song, key)

        def __setattr__(self, key, value):
            assert threading.get_ident() == main_tid, (
                f"Live property {key!r} mutated from worker thread"
            )
            setattr(real_song, key, value)

    class StaleSong:
        def __getattr__(self, key):
            raise TypeError("stale song handle accessed instead of fresh self.song()")

    obj._song = StaleSong()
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
    assert not worker.is_alive()
    assert out[0]["status"] == "success"


def test_create_locator_new_and_rename_use_display_ticks_without_schedule_message(
    remote,
):
    _, obj = remote
    obj._song.current_song_time = 2.0

    # 1. Creating a brand-new locator spans 2 update_display ticks.
    out = []
    worker = threading.Thread(
        target=lambda: out.append(
            obj._process_command(
                {"type": "create_locator", "params": {"name": "Drop", "time": 32.0}}
            )
        ),
        daemon=True,
    )
    worker.start()

    # Tick 1: Phase 1 moves playhead to 32.0 and queues Phase 2 for tick >= 2.
    obj.submitted.get(timeout=2)
    obj.update_display()
    assert obj._song.current_song_time == 32.0
    assert out == []

    # Wait until worker enqueues Phase 2, then run Tick 2.
    obj.submitted.get(timeout=2)
    obj.update_display()
    worker.join(timeout=2)
    assert not worker.is_alive()

    assert out[0]["status"] == "success"
    assert out[0]["result"] == {"time": 32.0, "name": "Drop", "renamed": False}
    assert obj._song.current_song_time == 2.0  # playhead restored
    assert len(obj._song.cue_points) == 1
    assert obj._song.cue_points[0].name == "Drop"

    # 2. Renaming an existing locator completes in 1 tick.
    out2 = []
    worker2 = threading.Thread(
        target=lambda: out2.append(
            obj._process_command(
                {"type": "create_locator", "params": {"name": "Chorus", "time": 32.0}}
            )
        ),
        daemon=True,
    )
    worker2.start()
    obj.submitted.get(timeout=2)
    obj.update_display()
    worker2.join(timeout=2)
    assert out2[0]["status"] == "success"
    assert out2[0]["result"] == {"time": 32.0, "name": "Chorus", "renamed": True}


def test_create_locator_disconnect_cancels_pending_phase2(remote):
    _, obj = remote
    out = []
    worker = threading.Thread(
        target=lambda: out.append(
            obj._process_command(
                {"type": "create_locator", "params": {"name": "Bridge", "time": 64.0}}
            )
        ),
        daemon=True,
    )
    worker.start()

    obj.submitted.get(timeout=2)
    obj.update_display()  # Phase 1 completes
    obj.submitted.get(timeout=2)  # Phase 2 queued

    # Simulate Live shutting down before Tick 2 arrives.
    obj._close_song_reads()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert out[0]["status"] == "error"
    assert "disconnect" in out[0]["message"].lower()


def test_handle_client_handles_split_utf8_and_pipelined_commands(remote):
    _, obj = remote

    cmd1 = (
        json.dumps(
            {"type": "set_track_name", "params": {"track_index": 0, "name": "Café 🎹"}},
            ensure_ascii=False,
        ).encode("utf-8")
        + b"\n"
    )
    cmd2 = json.dumps({"type": "get_script_info", "params": {}}).encode("utf-8") + b"\n"

    # Split cmd1 across a multi-byte UTF-8 sequence, and pipeline cmd2 onto the tail.
    emoji_pos = cmd1.index("🎹".encode("utf-8"))
    chunk1 = cmd1[: emoji_pos + 1]
    chunk2 = cmd1[emoji_pos + 1 :] + cmd2

    client = FakeSocket([chunk1, chunk2, b""])

    def run_client():
        obj._handle_client(client)

    t = threading.Thread(target=run_client, daemon=True)
    t.start()

    # cmd1 (set_track_name) queues on main thread; drain it on update_display.
    obj.submitted.get(timeout=2)
    obj.update_display()
    t.join(timeout=2)
    assert not t.is_alive()

    assert len(client.sent) == 2
    assert all(frame.endswith(b"\n") for frame in client.sent)
    r1 = json.loads(client.sent[0].decode("utf-8"))
    r2 = json.loads(client.sent[1].decode("utf-8"))
    assert r1["status"] == "success"
    assert r1["result"]["name"] == "Café 🎹"
    assert r2["status"] == "success"
    assert r2["result"]["script_version"] == handshake.EXPECTED_REMOTE_SCRIPT_VERSION


def test_handle_client_rejects_oversized_and_non_dict_payloads(remote):
    mod, obj = remote

    # Non-dict JSON payload
    client1 = FakeSocket([b"[1, 2, 3]\n", b""])
    obj._handle_client(client1)
    r1 = json.loads(client1.sent[0].decode("utf-8"))
    assert r1["status"] == "error"
    assert "JSON object" in r1["message"]

    # Oversized payload (> _MAX_COMMAND_BYTES)
    oversized = b'{"type":"ping","pad":"' + (b"x" * (mod._MAX_COMMAND_BYTES + 16))
    client2 = FakeSocket([oversized, b""])
    obj._handle_client(client2)
    r2 = json.loads(client2.sent[0].decode("utf-8"))
    assert r2["status"] == "error"
    assert "size limit" in r2["message"]
