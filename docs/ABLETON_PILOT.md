# Ableton Pilot: project context and saved automation

Stages 1–2 add four read-only tools and a shared production-partner prompt to
the existing server. Live remains the music workspace; the existing Google
Doc remains the production log. No additional model API, database, UI, or
StudioPilot runtime is required. These tools do not install a Remote Script,
save a Set, draw automation, or fetch/edit the Google Doc themselves.

## Register a project once

Run from the checkout that contains these changes:

```sh
uv run --frozen python -m MCP_Server.project_context track-05 \
  --als '/absolute/path/to/Track 05.als' \
  --doc 'https://docs.google.com/document/d/YOUR_DOCUMENT_ID/edit'
```

An optional `--audio-folder '/absolute/path/to/Exports'` associates an existing
folder; it does not scan or upload audio. Use `--replace` to deliberately change
an existing association. Registration validates paths, locks the registry during
updates, and replaces it atomically with owner-only permissions. Registration
currently supports macOS/Linux. It never modifies the associated Set or Doc.

The default registry is
`~/Library/Application Support/ableton-pilot/projects.json` on macOS and
`$XDG_CONFIG_HOME/ableton-pilot/projects.json` (default `~/.config`) elsewhere.
Set `ABLETON_PILOT_PROJECTS` to override its location. It contains only project
IDs, Set paths, Doc URLs and optional audio folders. Do not commit this private
file or copy log contents into a parallel project-memory store.

Both clients must reach a server running this version and have access to the
same registry. Their Google Docs connection must separately be able to read
the linked document. A successful association does not establish that the
associated Set is currently open in Live.

## Start and finish a production session

If a client supports MCP prompts, choose `production_partner` with the project
ID. Otherwise use this ordinary chat instruction in either ChatGPT or Claude:

> Call get_project_context for track-05. Read the linked production log and
> follow the returned workflow. Confirm our current stage, today's outcome and
> accepted decisions, inspect the relevant Live state, then suggest one useful
> next experiment with a listening test.

The shared instructions are returned by `get_project_context`; their canonical
source is `WORKFLOW` in [pilot_tools.py](../MCP_Server/pilot_tools.py). They cover:

- Startup from the existing log, with conflicts between saved context and Live
  explicitly resolved instead of assuming the right Set is open.
- Targeted state reads and paginated Arrangement notes. No full snapshot is
  needed just to read a guitar clip; no Session copy is required.
- One experiment at a time, with a musical rationale and a listening test.
- Separate proposed, applied, auditioned, and accepted/rejected states. A
  successful parameter change does not establish that the user liked it.
- A concise wrap-up in the same Doc, preserving its structure and other edits.
  Log writes require user authorization and verification through the existing
  Docs connector. The MCP does not claim to have written a proposed update.

The tools themselves work without Google access. If the document cannot be
read, the partner must report that missing context. Installing this server
does not automatically add permanent instructions to either desktop client.

## Tool contract

| Tool | Purpose |
|---|---|
| `list_projects(limit=32, cursor=None)` | Discover explicitly registered projects. |
| `get_project_context(project_id)` | Get the Set path, existing Doc URL and shared workflow. Does not retrieve Doc text. |
| `list_automation(project_id, track_name=None, limit=32, cursor=None)` | Inventory saved Arrangement lanes; optional exact track-name filter. |
| `read_automation(project_id, lane_id, source_sha256, start_beat=None, end_beat=None, limit=64, cursor=None)` | Read raw points for one saved lane, optionally a beat range plus context. |

To inspect automation:

1. Call `list_automation` for the registered project. Inspect `source`, global
   warnings, lane warnings and target resolution. Page until `has_more=false`.
2. Choose the returned `lane_id`. Pass `source.sha256` as `source_sha256` to
   `read_automation`. This also catches a changed Set between listing and the
   first read, before any pagination cursor exists.
3. Follow `next_cursor` with the same project, lane, fingerprint and range.
   The page limit can change. Never treat a single page as the whole lane
   while `has_more` is true.
4. If the file changed, start again from `list_automation`. To include unsaved
   work, ask the user to save in Live, then re-list and read the new fingerprint.

Responses are compact JSON strings, limited to 24,000 UTF-8 bytes. Page limits
are 1–128 items and may be reduced by the byte budget. Items are never silently
truncated; a single oversized item/metadata produces an explicit error.

## Meaning and fidelity of automation reads

- **Saved Arrangement only.** The source includes the exact local path,
  SHA-256 of the compressed file bytes, nanosecond modification time, UTC
  modification time, file size, creator/schema fields, and
  `unsaved_changes_included=false`. The reader does not know if Live has
  unsaved changes or whether this Set is open. Modification time is a file
  timestamp, not proof of when a musical decision was made.
- **Targets.** Global `AutomationTarget` IDs are matched to each envelope's
  `EnvelopeTarget/PointeeId`. Track identity, nested device identity and full
  XML paths preserve rack/chain, mixer, send, return and main-track location.
  These file identities are not live track/device indices. Lane IDs identify
  an envelope location; retain the fingerprint with them across reads/saves.
  Missing and duplicate targets remain visible as unresolved/ambiguous.
- **Scope.** The reader recognizes track-level
  `AutomationEnvelopes/Envelopes/AutomationEnvelope`. Clip envelopes are
  explicitly counted and excluded. Envelopes in unsupported locations produce
  a warning and `coverage_complete=false`; this coverage flag refers to
  envelope locations, not a guarantee that every target/type is understood.
  Initial-only global tempo/meter lanes remain visible.
- **Time.** Breakpoint times are zero-based quarter-note beats. A range is
  `[start_beat, end_beat)`. The initial sentinel (`-63072000`) and all events
  sharing the closest time before and after the range are also returned,
  labelled with `range_role`. Context counts toward pagination. The sentinel
  is an initial-value record, not a musical bar to edit. No constant-4/4 bar
  map is inferred through meter changes; time-signature event values stay raw.
- **Order and values.** Original file order, duplicate-time jumps, exact
  textual time/value attributes, event tags, child data and envelope metadata
  are retained. Event `index` is the original source ordinal. Unknown events
  are surfaced with warnings. Unknown times prevent range filtering instead
  of quietly disappearing from a range.
- **Curves.** Curve attributes and child data are preserved as raw fields.
  The reader does not evaluate interpolation or claim to reproduce the audible
  curve. Values are not automatically labelled as Hz, dB or normalized 0–1.
  Even familiar-looking parameter names are not a verified unit mapping.
- **Read-only operation.** No Live connection is needed for these four tools.
  The existing server lifecycle can still attempt its normal Live handshake.
  Project/file tools do not use the optional telemetry or dataset decorators;
  their results are returned to the requesting MCP client.

For now, automation design means grounded suggestions and precise manual
instructions in Live, followed by a saved-file readback. Unsaved Arrangement
automation, verified curve interpolation and automation writing are later work.

## Validation and rollout record — 2026-11-15

Implementation was built on `feature/project-context-automation` in an
isolated checkout. The production checkout, desktop configs, tunnel service
and Remote Script were not changed during development.
The installed and loaded Remote Script remains 1.18.3.

Read-only runtime checks confirmed the native Arrangement clip listing and
note command: the first Lead clip on Lead Guitar returned 13 notes in two
pages of 8 and 5, approximately 2.0 KB and 1.4 KB. This verifies the Live bridge;
it is not a claim that both desktop clients have refreshed their tool lists.

Saved-file checks resolved all four lanes in the current Track 05 file and
all seven lanes in Course Track 03's saved Final Arrangement. The latter
includes two separate points at the same time on gain and delay lanes.
Synthetic tests cover nested racks, returns/main/mixer targets, meter events,
curves, jumps, initial values, range neighbors, byte limits, file changes,
unknown structures, registry updates and actual FastMCP tool serialization.
The complete regression suite passes **75 tests**. An isolated, short-lived
stdio MCP client/server check also retrieved the registered project context
and all four Track 05 lanes (16 events across 10 pages), without opening a
second Live bridge or a tunnel. The project association is stored locally,
outside the repository; no Doc contents or personal registry are committed.
Curve-field preservation is tested with synthetic fixtures; visual/audible
curve fidelity has not been validated against a specially authored Live Set.

## Production deployment — 2026-11-16

Production was fast-forwarded from `b7cfe4a` to implementation commit `5100b29`.
All 75 tests passed again in the production checkout. The existing managed
tunnel was restarted and reported healthy/ready; the existing ChatGPT
connection successfully read session information afterward. Hash checks verified
that desktop configuration, launch-agent configuration, dependency metadata
and the installed Remote Script were preserved.

A short-lived verification client used the actual production stdio entrypoint
and retrieved the project registry/context, all four Track 05 automation lanes
(16 events across 10 pages), and all 13 notes in the first Lead Guitar Arrangement
clip. The loaded Remote Script reported 1.18.3. All Live calls were read-only.

**Desktop discovery remains pending:** UI controls timed out, so the ChatGPT
plugin catalog was not refreshed and Claude Desktop was not restarted. Refresh
the existing Ableton connection in ChatGPT and start a new conversation; fully
quit/reopen Claude. Confirm the four new tool names in each client and run the
read-only checks below. No Live restart is needed.

The local rollback/verification record is
`~/Library/Application Support/ableton-pilot/deployments/2026-11-16-stages-1-2.json`.
It records commit IDs, protected-file hashes and test results, not credentials.

For future activation or redeployment:

1. Record the current production commit and ensure its checkout is clean.
   Merge the reviewed change into the existing production checkout; retain its
   local settings and telemetry opt-outs. Do not run StudioPilot's installer.
2. Restart the existing managed MCP runtime, then refresh the ChatGPT tool
   connection and reopen Claude's MCP connection as needed. Do not start a
   second unmanaged tunnel. No Live restart or Remote Script install is
   required for these saved-file tools; Arrangement notes require loaded 1.18.3.
   Confirm the new tool names are exposed in each client. If the private ChatGPT
   plugin retains a fixed tool catalog, update that schema as part of rollout;
   a server restart alone does not verify client-side tool availability.
3. In **each desktop client**, call `list_projects`, `get_project_context`,
   read the linked Doc, inspect one Arrangement clip, list automation and
   read a lane across at least two pages. Confirm `has_more=false`, correct
   project identity and the saved-source warning. Do not test with mutations.
4. If a regression appears, stop using the new tools and restore the recorded
   server revision using the normal reviewed revert/deployment process, then
   restart the managed runtime. The user registry can remain; older server
   versions ignore it. The Live Remote Script requires no rollback here.

Client activation and those desktop smoke tests are a separate rollout step;
development tests do not establish that the running connection has new tools.
