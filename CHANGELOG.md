# Personal fork changes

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
