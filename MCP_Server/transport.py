"""TCP socket transport and command framing for the Ableton Live Remote Script."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
import socket
import threading
import time
from typing import Any, Dict, List

ABLETON_HOST = os.environ.get("ABLETON_HOST", "127.0.0.1")
ABLETON_PORT = int(os.environ.get("ABLETON_PORT", "9877"))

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
    sock: socket.socket | None = None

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
        self, command_type: str, params: Dict[str, Any] | None = None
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
        self, command_type: str, params: Dict[str, Any] | None = None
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
