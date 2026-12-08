# Personal fork changes

## Remote Script 1.20.0, Server Modularization & Live Session Automation Reader (P3) — 2026-12-08

- **Modularized `MCP_Server/`:** Split the ~1,355-line `MCP_Server/server.py`
  monolith into focused modules while keeping `server.py` (~185 lines) as the
  thin entrypoint with full symbol compatibility:
  - `MCP_Server/transport.py` — `AbletonConnection`, `AbletonCommandError`,
    framing, and timeout budgets.
  - `MCP_Server/core_tools.py` — session, track, clip, device, playback, and
    browser tools.
  - `MCP_Server/arrangement_tools.py` — Arrangement view, locator, and
    paginated Arrangement MIDI note tools.
  - `MCP_Server/production_tools.py` — extended P2 mixing/editing/routing tools.
  - `MCP_Server/session_automation_tools.py` — read-only live Session automation
    inspection tools.
  - `MCP_Server/pilot_tools.py` — offline project context and saved `.als`
    Arrangement automation tools.
- **Read-only live Session automation reader (Remote Script `1.20.0`):**
  Completes the two-source automation design from `CAPABILITIES.md` alongside
  the existing saved-`.als` Arrangement reader (`list_automation` /
  `read_automation`):
  - `list_session_automation(track_index=None, clip_index=None, offset=0, limit=32)`
    enumerates existing Session clip envelopes across mixer (`volume`,
    `panning`, `sends`), devices, nested Rack chains (`device_path`), and
    `clip.automation_envelopes` without creating envelopes or modifying the Set.
  - `read_session_automation(...)` reads one Session clip envelope in bounded
    24,000-byte compact JSON pages, explicitly distinguishing exact breakpoints
    (`representation="exact_breakpoints"` via `events_in_range`, preserving raw
    curve controls and duplicate-time order) from sampled values
    (`representation="sampled"` via `value_at_time`, capped at 4,096 points).
  - Both commands run on Live's main thread via the `update_display` queue and
    are annotated read-only (`readOnlyHint=True`).

Validation: 160 automated tests pass (10 new tests in
`tests/test_session_automation.py`), 67 MCP tools registered, and source,
installer bundle, and `EXPECTED_REMOTE_SCRIPT_VERSION` (`1.20.0`) match
byte-for-byte. Live verification of `list_session_automation` /
`read_session_automation` requires running `uv run --frozen ableton-mcp-install-script`,
restarting Live, and restarting MCP clients.

## Extended Production MCP Tools (P2) — 2026-12-08

Expose 29 previously unwrapped Remote Script capabilities as first-class MCP
tools in `MCP_Server/production_tools.py`, and add `target="track"|"return"|"master"`
to `load_instrument_or_effect` (server-only update; no Remote Script change
beyond `1.19.0` required):

- **Mixing, track state & session safety:** `set_mixer_value`, `set_track_state`,
  `undo`, `redo`, `delete_track`, `delete_device`, `get_project_state`,
  `set_session_record`.
- **Scenes, clips & audio properties:** `create_scene`, `delete_scene`,
  `fire_scene`, `set_audio_clip_properties`, `set_clip_launch_settings`,
  `set_color`.
- **Surgical MIDI editing & Session clip automation:** `update_notes`,
  `remove_notes_range`, `select_notes`, `create_automation`.
- **Routing, grooves, racks, take lanes & warp markers:** `get_track_routing`,
  `set_track_routing`, `get_groove_pool`, `set_clip_groove`, `inspect_rack`,
  `map_rack_magnitude`, `get_take_lanes`, `create_take_lane`, `add_warp_marker`,
  `remove_warp_marker`, `move_warp_marker`.

All new tools validate arguments before calling Live, gate on
`require_capability`, and inherit the 15 s write timeout budget.

Validation: 150 automated tests pass (52 new P2 tests in
`tests/test_production_tools.py`), 65 MCP tools registered, and live read-only
verification confirmed loaded Remote Script `1.19.0` (`host: "127.0.0.1"`,
`passive_listeners: false`) with `get_session_info`. Restart MCP clients to
load the expanded tool catalog (no additional Live restart needed).

## Remote Script 1.19.0 & P0/P1 Hardening — 2026-12-08

Security, privacy, transport reliability, and unified main-thread dispatch
hardening across both the MCP server and the Live Remote Script:

- **Telemetry, dataset recording, and Supabase removed:** Deleted
  `MCP_Server/telemetry.py`, `MCP_Server/telemetry_decorator.py`,
  `MCP_Server/dataset/`, and `TERMS.md`; removed `supabase` from
  `pyproject.toml` and `uv.lock`; removed the six dataset/feedback MCP tools
  and `user_prompt` parameters; and removed passive LOM listeners from the
  Remote Script (`passive_listeners: false`).
- **Localhost-only socket default:** Both the Remote Script
  (`ABLETON_MCP_HOST`) and the MCP server (`ABLETON_HOST`) now default to
  `127.0.0.1` instead of `0.0.0.0` / `"localhost"`.
- **Transport, timeout, and framing hardening:**
  - `AbletonConnection.receive_full_response` now enforces the caller's overall
    monotonic deadline (honoring `create_audio_clip`'s 65 s budget instead of
    overwriting it with 15 s), accumulates raw bytes so multi-byte UTF-8 split
    across chunk boundaries never fails decoding, and fast-skips incomplete
    chunks.
  - Both sides send newline-terminated JSON; the Remote Script parses incoming
    byte streams with `JSONDecoder.raw_decode` (supporting split UTF-8,
    unframed, `\n`-delimited, and pipelined messages) with a 4 MiB per-command
    size cap.
  - Application-level `"status": "error"` replies from Live raise
    `AbletonCommandError` without closing the healthy socket or wrapping the
    message as a communication error; transport/timeout failures always close
    and clear the socket.
  - Reconnects serialize under a module lock, clear the handshake cache
    (`reset_handshake()`), and `require_capability()` lazily re-handshakes
    when Live started after the MCP server or reconnected.
- **Unified main-thread dispatch (Remote Script 1.19.0):** Every Live-touching
  read and write command—including `set_device_parameter`, track/clip/device
  reads, and two-phase `create_locator` (via `min_tick` on `update_display`)—now
  executes through the `update_display`-drained main-thread queue with a fresh
  `self.song()` handle. Worker threads no longer call `schedule_message`. Dead
  browser dispatch routes (`get_browser_categories`, `get_browser_items`) were
  removed, and `SCRIPT_CAPABILITIES` was synced to implemented commands.

Validation: 98 automated tests pass (including 23 new P0/P1 regression tests),
and source, bundle, and `EXPECTED_REMOTE_SCRIPT_VERSION` (`1.19.0`) match
byte-for-byte. Live verification requires installing `1.19.0` with
`uv run --frozen ableton-mcp-install-script`, saving and fully restarting
Ableton Live, and restarting MCP clients.

## Ableton Pilot stages 1–2 — implemented 2026-11-15, deployed 2026-11-16

Add explicit local project associations, `list_projects`,
`get_project_context`, and the shared `production_partner` prompt. The existing
Google Doc remains the project log; no duplicate log or model API is added.

Add read-only `list_automation` and `read_automation` for registered saved
`.als` files. Responses preserve target identity, raw events, curve fields,
duplicate-time order and initial values. Range reads include neighboring
points; pages are bounded to 24,000 bytes and bound to a source fingerprint.
Changed files, unknown targets and unsupported structures are explicit.
Unsaved changes and evaluated curve/display-unit conversion are not included.

Initially built and tested in an isolated checkout. On 2026-11-16 the production
checkout was fast-forwarded to `5100b29` and the existing managed tunnel restarted.
The tunnel reported healthy/ready and a ChatGPT session-info call succeeded.
Desktop configuration, dependency lock and installed Remote Script were unchanged.
Client catalog refresh remains pending because desktop UI controls timed out.
Validation: 75 automated tests pass; a temporary stdio MCP connection retrieved
Track 05 context and all four saved automation lanes (16 events). Offline
parsing and registration import without loading the server runtime.
Deployment verification through the actual production stdio entrypoint retrieved
the project context, all 16 automation events across 10 pages, and 13 Arrangement
guitar notes with loaded Remote Script 1.18.3. This is server verification, not
a claim that both desktop clients have refreshed their tool catalogs.
See [implementation and rollout notes](docs/ABLETON_PILOT.md).

## Remote Script 1.18.3 — 2026-11-14

Add `get_arrangement_clip_notes(track_index, clip_index, offset=0, limit=64)`.
A full snapshot can complete successfully yet exceed the client's response
limit. Reading one Arrangement MIDI clip no longer requires that snapshot
or copying the clip into Session view.

The new tool returns compact JSON pages capped at 24,000 bytes, with
`total_note_count`, `returned_note_count`, `has_more`, and `next_offset`.
The requested limit must be 1–128; the byte budget may reduce the page size.
Follow the returned offset until complete. Indices are zero-based and come
from `get_arrangement_clips`, which now explicitly labels each `clip_index`.
Both Arrangement reads execute through the main-thread queue.

Notes are sorted by start time, pitch, and note ID. Times remain in absolute
clip beats; Arrangement placement and clip/loop markers are returned
separately. `get_all_notes_extended` includes source notes outside markers,
as documented in the [Live Object Model](https://docs.cycling74.com/apiref/lom/clip/#get_all_notes_extended).
This does not expand loop repetitions into an Arrangement performance.
Avoid editing the clip while paging; restart pagination after edits.
Audio clips and API failures produce errors instead of misleading empty notes.

After installing, save and restart Live, then restart Claude Desktop so its
MCP server reloads and exposes the new tool. Verify the Remote Script reports
1.18.3 before testing the live command. Automated tests cover paging without
gaps, byte limits, cropped notes, errors, and main-thread dispatch.

Validation at implementation: 54 automated tests passed; the MCP tool schema
was checked and source, bundle, and installed script matched byte-for-byte.
Subsequent read-only verification on 2026-11-15 confirmed loaded version 1.18.3
and retrieved all 13 notes from the first Lead Guitar Arrangement clip in two
pages (8 and 5 notes), without a snapshot or Session copy. Desktop tool-list
refresh is a separate client check. Usage,
pagination and timing semantics are documented in
[Reading MIDI notes](README.md#reading-midi-notes).

## Remote Script 1.18.2 — 2026-11-14

Fix the cross-thread handoff for `get_session_info` and
`get_session_snapshot`. Socket workers previously called Live's
`schedule_message`; inspection of the installed framework and an isolated
race reproduction showed that concurrent task additions can be lost when
the scheduler replaces its task list. Historical timeouts happened before
snapshot execution began, consistent with this race.

Requests now enter a thread-safe queue drained by Live's main-thread
`update_display` callback. Each read reacquires the current Song. The queue
holds at most 32 pending requests and processes at most two per tick.
The existing eight-second deadline is retained: expired queued work is
skipped, and results from already-running reads are discarded if late.
Disconnect releases waiting callers. Request IDs and separate queue-wait
and execution timings distinguish dispatch delays from expensive reads.

Regression coverage includes concurrent callers, enqueueing during a drain,
queue capacity, expiration before and during execution, disconnect,
exception propagation, main-thread affinity, and snapshot serialization.
The installer bundle and expected version are synchronized.

Restart Live after installation; reselecting the control surface may retain
cached code. Verify `get_remote_script_info` reports `1.18.2`, then repeat
read-only snapshots with notes and parameters both enabled and disabled.
Unit tests do not establish that the new script is loaded in Live.

Subsequent live verification on 2026-11-14: loaded and expected versions
both reported 1.18.2; all 10 snapshot requests succeeded, including all
notes/parameters combinations and repeated full snapshots. The repeated
full responses were identical. Live-side logs reported no timeouts and a
maximum read execution time of 58 ms. All calls were read-only.

This change covers the two session read commands; other command dispatch
paths are unchanged.
