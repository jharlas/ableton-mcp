# ableton_mcp_server.py
from mcp.server.fastmcp import FastMCP, Context
import socket
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from contextlib import asynccontextmanager
from typing import AsyncIterator, Dict, Any, List, Union

ABLETON_HOST = os.environ.get("ABLETON_HOST", "127.0.0.1")
ABLETON_PORT = int(os.environ.get("ABLETON_PORT", "9877"))

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("AbletonMCPServer")

_MODIFYING_COMMANDS = frozenset({
    "create_midi_track",
    "create_audio_track",
    "set_track_name",
    "delete_track",
    "create_clip",
    "create_audio_clip",
    "add_notes_to_clip",
    "clear_notes_from_clip",
    "update_notes",
    "remove_notes_range",
    "select_notes",
    "set_clip_name",
    "set_arrangement_clip_name",
    "delete_clip",
    "set_tempo",
    "fire_clip",
    "stop_clip",
    "set_device_parameter",
    "delete_device",
    "set_mixer_value",
    "set_track_state",
    "set_audio_clip_properties",
    "create_scene",
    "delete_scene",
    "fire_scene",
    "set_clip_groove",
    "set_track_routing",
    "set_session_record",
    "set_color",
    "set_clip_launch_settings",
    "create_automation",
    "add_warp_marker",
    "remove_warp_marker",
    "move_warp_marker",
    "create_take_lane",
    "map_rack_magnitude",
    "undo",
    "redo",
    "start_playback",
    "stop_playback",
    "load_instrument_or_effect",
    "load_browser_item",
    # Arrangement view commands
    "switch_to_arrangement_view",
    "set_current_song_time",
    "duplicate_session_clip_to_arrangement",
    "create_locator",
})

# Commands whose work on Live's main thread can take noticeably longer than the
# default modifying-command budget (e.g. importing/decoding a large audio file).
_LONG_RUNNING_COMMANDS = {"create_audio_clip": 65.0}


class AbletonCommandError(Exception):
    """Application-level error returned by the Ableton Remote Script."""


@dataclass
class AbletonConnection:
    host: str
    port: int
    sock: socket.socket = None

    # Serialise request/response exchanges (and reconnect/health-check) on the
    # shared TCP socket so concurrent callers cannot interleave frames.
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def _close_socket_locked(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception as e:
                logger.debug(f"Error closing Ableton socket: {e}")
            finally:
                self.sock = None

    def connect(self) -> bool:
        """Connect to the Ableton Remote Script socket server."""
        with self._lock:
            if self.sock:
                return True

            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(5.0)
                sock.connect((self.host, self.port))
                sock.settimeout(None)
                self.sock = sock
                logger.info(f"Connected to Ableton at {self.host}:{self.port}")
                return True
            except Exception as e:
                logger.error(
                    f"Failed to connect to Ableton at {self.host}:{self.port}: {e}"
                )
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                self.sock = None
                return False

    def disconnect(self) -> None:
        """Disconnect from the Ableton Remote Script."""
        with self._lock:
            self._close_socket_locked()

    def is_alive(self) -> bool:
        """Return True if the underlying socket is connected and not closed by peer."""
        with self._lock:
            if self.sock is None:
                return False
            prev_timeout = self.sock.gettimeout()
            try:
                self.sock.setblocking(False)
                try:
                    data = self.sock.recv(1, socket.MSG_PEEK)
                    if data == b"":
                        return False
                except BlockingIOError:
                    return True
                return True
            except Exception:
                return False
            finally:
                if self.sock is not None:
                    try:
                        self.sock.settimeout(prev_timeout)
                    except Exception:
                        pass

    def receive_full_response(
        self,
        sock: socket.socket,
        timeout: float = 15.0,
        buffer_size: int = 8192,
    ) -> bytes:
        """Receive a complete JSON response within an overall monotonic deadline.

        Accumulates raw bytes so multi-byte UTF-8 characters split across
        socket chunk boundaries never fail decoding mid-message, and avoids
        re-parsing incomplete chunks when the trailing byte cannot close a JSON
        object/array.
        """
        chunks: List[bytes] = []
        deadline = time.monotonic() + timeout

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise socket.timeout(
                    f"Timed out after {timeout:.1f}s waiting for Ableton response"
                )
            sock.settimeout(remaining)
            try:
                chunk = sock.recv(buffer_size)
            except socket.timeout:
                raise socket.timeout(
                    f"Timed out after {timeout:.1f}s waiting for Ableton response"
                )
            except (ConnectionError, BrokenPipeError, ConnectionResetError) as e:
                logger.error(f"Socket connection error during receive: {e}")
                raise

            if not chunk:
                if not chunks:
                    raise ConnectionError(
                        "Connection closed before receiving any data"
                    )
                data = b"".join(chunks)
                try:
                    json.loads(data.decode("utf-8"))
                    return data
                except (UnicodeDecodeError, json.JSONDecodeError) as e:
                    raise ConnectionError(
                        f"Connection closed with incomplete JSON response: {e}"
                    ) from e

            chunks.append(chunk)
            trimmed = chunk.rstrip()
            # Fast-skip intermediate chunks that cannot end a JSON value.
            if not trimmed.endswith((b"}", b"]")):
                continue

            data = b"".join(chunks)
            try:
                json.loads(data.decode("utf-8"))
                logger.info(f"Received complete response ({len(data)} bytes)")
                return data
            except (UnicodeDecodeError, json.JSONDecodeError):
                # Multi-byte UTF-8 char or nested JSON object still in flight.
                continue

    def send_command(
        self, command_type: str, params: Dict[str, Any] = None
    ) -> Dict[str, Any]:
        """Send a command to Ableton and return the response.

        Serialised on ``self._lock``: the request and its response are one
        indivisible exchange on a shared socket.
        """
        with self._lock:
            return self._send_command_locked(command_type, params)

    def _timeout_for_command(self, command_type: str) -> float:
        if command_type in _LONG_RUNNING_COMMANDS:
            return _LONG_RUNNING_COMMANDS[command_type]
        return 15.0 if command_type in _MODIFYING_COMMANDS else 10.0

    def _send_command_locked(
        self, command_type: str, params: Dict[str, Any] = None
    ) -> Dict[str, Any]:
        if not self.sock and not self.connect():
            raise ConnectionError("Not connected to Ableton")

        command = {
            "type": command_type,
            "params": params or {},
        }
        timeout = self._timeout_for_command(command_type)

        try:
            logger.info(f"Sending command: {command_type} with params: {params}")
            payload = (json.dumps(command) + "\n").encode("utf-8")
            self.sock.settimeout(min(timeout, 10.0))
            self.sock.sendall(payload)
            logger.info("Command sent, waiting for response...")

            response_data = self.receive_full_response(self.sock, timeout=timeout)
            logger.info(f"Received {len(response_data)} bytes of data")

            response = json.loads(response_data.decode("utf-8"))
            logger.info(
                f"Response parsed, status: {response.get('status', 'unknown')}"
            )

            if response.get("status") == "error":
                logger.error(f"Ableton error: {response.get('message')}")
                raise AbletonCommandError(
                    response.get("message", "Unknown error from Ableton")
                )

            return response.get("result", {})
        except AbletonCommandError:
            # Application-level errors from Ableton leave the TCP stream
            # synchronized; propagate the clean message without closing.
            raise
        except socket.timeout:
            logger.error("Socket timeout while waiting for response from Ableton")
            self._close_socket_locked()
            raise Exception("Timeout waiting for Ableton response")
        except (ConnectionError, BrokenPipeError, ConnectionResetError) as e:
            logger.error(f"Socket connection error: {e}")
            self._close_socket_locked()
            raise Exception(f"Connection to Ableton lost: {e}")
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON response from Ableton: {e}")
            if "response_data" in locals() and response_data:
                logger.error(
                    f"Raw response (first 200 bytes): {response_data[:200]}"
                )
            self._close_socket_locked()
            raise Exception(f"Invalid response from Ableton: {e}")
        except Exception as e:
            self._close_socket_locked()
            logger.error(f"Error communicating with Ableton: {e}")
            raise Exception(f"Communication error with Ableton: {e}")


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


# Create the MCP server with lifespan support
mcp = FastMCP(
    "AbletonMCP",
    lifespan=server_lifespan,
)

# Saved-file/context tools do not use the Live bridge or modify a Set.
from .pilot_tools import register_pilot_tools
from .production_tools import register_production_tools

register_pilot_tools(mcp)
register_production_tools(mcp)

# Global connection for tool handlers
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


# Core Tool endpoints


@mcp.tool()
def get_session_info(ctx: Context) -> str:
    """Get detailed information about the current Ableton session."""
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command("get_session_info")
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting session info from Ableton: {e}")
        return f"Error getting session info: {e}"


@mcp.tool()
def get_remote_script_info(ctx: Context) -> str:
    """
    Report Ableton Remote Script version and capabilities (handshake).

    Use this to verify the Live-side bridge matches this MCP server package.
    """
    try:
        from .remote_script_install import EXPECTED_REMOTE_SCRIPT_VERSION
        from .script_handshake import get_cached_script_info, handshake

        ableton = get_ableton_connection()
        info = handshake(ableton.send_command)
        cached = dict(get_cached_script_info() or info)
        cached["expected_version"] = EXPECTED_REMOTE_SCRIPT_VERSION
        return json.dumps(cached, indent=2)
    except Exception as e:
        logger.error(f"Error getting remote script info: {e}")
        return f"Error getting remote script info: {e}"


@mcp.tool()
def get_track_info(ctx: Context, track_index: int) -> str:
    """
    Get detailed information about a specific track in Ableton.

    Parameters:
    - track_index: The index of the track to get information about
    """
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command("get_track_info", {"track_index": track_index})
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting track info from Ableton: {e}")
        return f"Error getting track info: {e}"


@mcp.tool()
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
    try:
        from .script_handshake import require_capability

        missing = require_capability("get_clip_notes")
        if missing:
            return missing
        ableton = get_ableton_connection()
        result = ableton.send_command(
            "get_clip_notes",
            {"track_index": track_index, "clip_index": clip_index},
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting clip notes: {e}")
        return f"Error getting clip notes: {e}"


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command(
            "get_device_parameters",
            {"track_index": track_index, "device_index": device_index},
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting device parameters: {e}")
        return f"Error getting device parameters: {e}"


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        from .script_handshake import require_capability

        missing = require_capability("get_session_snapshot")
        if missing:
            return missing
        ableton = get_ableton_connection()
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


@mcp.tool()
def create_midi_track(ctx: Context, index: int = -1) -> str:
    """
    Create a new MIDI track in the Ableton session.

    Parameters:
    - index: The index to insert the track at (-1 = end of list)
    """
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command("create_midi_track", {"index": index})
        return f"Created new MIDI track: {result.get('name', 'unknown')}"
    except Exception as e:
        logger.error(f"Error creating MIDI track: {e}")
        return f"Error creating MIDI track: {e}"


@mcp.tool()
def create_audio_track(ctx: Context, index: int = -1) -> str:
    """
    Create a new audio track in the Ableton session.

    Use this for recorded or imported audio (samples, stems, vocals). For MIDI
    instruments use create_midi_track instead.

    Parameters:
    - index: The index to insert the track at (-1 = end of list)
    """
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command("create_audio_track", {"index": index})
        return f"Created new audio track: {result.get('name', 'unknown')}"
    except Exception as e:
        logger.error(f"Error creating audio track: {e}")
        return f"Error creating audio track: {e}"


@mcp.tool()
def set_track_name(ctx: Context, track_index: int, name: str) -> str:
    """
    Set the name of a track.

    Parameters:
    - track_index: The index of the track to rename
    - name: The new name for the track
    """
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command(
            "set_track_name", {"track_index": track_index, "name": name}
        )
        return f"Renamed track to: {result.get('name', name)}"
    except Exception as e:
        logger.error(f"Error setting track name: {e}")
        return f"Error setting track name: {e}"


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        from .script_handshake import require_capability

        missing = require_capability("clear_notes_from_clip")
        if missing:
            return missing
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
def set_tempo(ctx: Context, tempo: float) -> str:
    """
    Set the tempo of the Ableton session.

    Parameters:
    - tempo: The new tempo in BPM
    """
    try:
        ableton = get_ableton_connection()
        ableton.send_command("set_tempo", {"tempo": tempo})
        return f"Set tempo to {tempo} BPM"
    except Exception as e:
        logger.error(f"Error setting tempo: {e}")
        return f"Error setting tempo: {e}"


@mcp.tool()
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
    if target not in ("track", "return", "master"):
        return (
            f"Error loading instrument by URI: invalid target {target!r} — "
            "expected 'track', 'return', or 'master'"
        )
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
def fire_clip(ctx: Context, track_index: int, clip_index: int) -> str:
    """
    Start playing a clip.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    """
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
def stop_clip(ctx: Context, track_index: int, clip_index: int) -> str:
    """
    Stop playing a clip.

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot containing the clip
    """
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
def delete_clip(ctx: Context, track_index: int, clip_index: int) -> str:
    """
    Delete the clip in the given clip slot, freeing it for reuse.

    Use this before create_clip when you want to overwrite an existing clip
    (create_clip itself refuses to write into an occupied slot).

    Parameters:
    - track_index: The index of the track containing the clip
    - clip_index: The index of the clip slot to clear
    """
    try:
        from .script_handshake import require_capability

        missing = require_capability("delete_clip")
        if missing:
            return missing
        ableton = get_ableton_connection()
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


@mcp.tool()
def start_playback(ctx: Context) -> str:
    """Start playing the Ableton session."""
    try:
        ableton = get_ableton_connection()
        ableton.send_command("start_playback")
        return "Started playback"
    except Exception as e:
        logger.error(f"Error starting playback: {e}")
        return f"Error starting playback: {e}"


@mcp.tool()
def stop_playback(ctx: Context) -> str:
    """Stop playing the Ableton session."""
    try:
        ableton = get_ableton_connection()
        ableton.send_command("stop_playback")
        return "Stopped playback"
    except Exception as e:
        logger.error(f"Error stopping playback: {e}")
        return f"Error stopping playback: {e}"


@mcp.tool()
def get_browser_tree(ctx: Context, category_type: str = "all") -> str:
    """
    Get a hierarchical tree of browser categories from Ableton.

    Parameters:
    - category_type: Type of categories to get ('all', 'instruments', 'sounds', 'drums', 'audio_effects', 'midi_effects')
    """
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
def get_browser_items_at_path(ctx: Context, path: str) -> str:
    """
    Get browser items at a specific path in Ableton's browser.

    Parameters:
    - path: Path in the format "category/folder/subfolder"
            where category is one of the available browser categories in Ableton
    """
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()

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


# ── Arrangement view tools ────────────────────────────────────────────────────


@mcp.tool()
def switch_to_arrangement_view(ctx: Context) -> str:
    """Switch Ableton's main window to the Arrangement view."""
    try:
        ableton = get_ableton_connection()
        ableton.send_command("switch_to_arrangement_view")
        return "Switched to Arrangement view"
    except Exception as e:
        logger.error(f"Error switching to arrangement view: {e}")
        return f"Error switching to arrangement view: {e}"


@mcp.tool()
def set_arrangement_time(ctx: Context, time: float) -> str:
    """
    Move the arrangement playhead to a specific position.

    Parameters:
    - time: Position in beats from the start of the arrangement (e.g. 8.0 = bar 3 in 4/4)
    """
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command("set_current_song_time", {"time": time})
        return f"Playhead moved to beat {result.get('current_song_time', time)}"
    except Exception as e:
        logger.error(f"Error setting arrangement time: {e}")
        return f"Error setting arrangement time: {e}"


@mcp.tool()
def get_arrangement_clips(ctx: Context, track_index: int) -> str:
    """
    List all clips placed in the Arrangement timeline for a track.

    Returns each clip's clip_index, name, start_time, end_time, length, and type.
    Use clip_index with get_arrangement_clip_notes to read MIDI notes in pages.

    Parameters:
    - track_index: The index of the track to inspect
    """
    try:
        ableton = get_ableton_connection()
        result = ableton.send_command(
            "get_arrangement_clips", {"track_index": track_index}
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        logger.error(f"Error getting arrangement clips: {e}")
        return f"Error getting arrangement clips: {e}"


@mcp.tool()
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
    try:
        from .script_handshake import require_capability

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
        result = get_ableton_connection().send_command(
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


@mcp.tool()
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
    try:
        ableton = get_ableton_connection()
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


@mcp.tool()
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
    try:
        from .script_handshake import require_capability

        missing = require_capability("create_locator")
        if missing:
            return missing
        ableton = get_ableton_connection()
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


# Main execution
def main():
    """Run the MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
