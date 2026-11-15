"""Read-only, bounded inspection of Arrangement automation in saved Live Sets.

No Live API access, interpolation, unit conversion or Set writes. Raw XML
attributes and children are preserved because Live's file schema is private.
"""
import base64
from collections import defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

MAX_COMPRESSED = 64 * 1024 * 1024
MAX_XML = 128 * 1024 * 1024
MAX_RESPONSE = 24000
TRACK_TYPES = {"MidiTrack", "AudioTrack", "GroupTrack", "ReturnTrack", "MainTrack", "MasterTrack"}
INITIAL_TIME = -63072000.0


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def page(items, base, source_hash, query, limit=64, cursor=None):
    """Bind continuation to source bytes and query; cap the entire JSON payload."""
    if type(limit) is not int or not 1 <= limit <= 128:
        raise ValueError("limit must be an integer from 1 to 128")
    query_hash = digest(query)
    offset = 0
    if cursor:
        try:
            if len(cursor) > 2048:
                raise ValueError()
            token = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
            if token["source"] != source_hash:
                raise ValueError("Source changed; restart pagination without a cursor")
            if token["query"] != query_hash:
                raise ValueError("Cursor belongs to a different query")
            offset = token["offset"]
            if type(offset) is not int or not 0 <= offset <= len(items):
                raise ValueError("Invalid cursor offset")
        except (KeyError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError("Invalid cursor") from exc

    def payload(end):
        next_cursor = None
        if end < len(items):
            next_cursor = base64.urlsafe_b64encode(encoded({
                "source": source_hash, "query": query_hash, "offset": end,
            })).decode("ascii")
        return {**base, "items": items[offset:end], "offset": offset,
                "returned_count": end - offset, "total_count": len(items),
                "has_more": end < len(items), "next_cursor": next_cursor}

    end = min(offset + limit, len(items))
    result = payload(end)
    while len(encoded(result)) > MAX_RESPONSE and end > offset:
        end -= 1
        result = payload(end)
    if len(encoded(result)) > MAX_RESPONSE or (end == offset and offset < len(items)):
        raise ValueError("One item or its metadata exceeds the 24000-byte response limit; nothing was truncated")
    return result


def raw_element(node):
    result = {"tag": node.tag, "attributes": dict(node.attrib)}
    if node.text and node.text.strip():
        result["text"] = node.text
    if len(node):
        result["children"] = [raw_element(child) for child in node]
    return result


def numeric_time(node):
    try:
        value = float(node.get("Time", ""))
        return value if math.isfinite(value) else None
    except ValueError:
        return None


class SavedAutomation:
    def __init__(self, als_path):
        path = Path(als_path).expanduser().resolve(strict=True)
        if path.suffix.lower() != ".als":
            raise ValueError("Expected an .als file")
        with path.open("rb") as stream:
            import os
            before = os.fstat(stream.fileno())
            packed = stream.read(MAX_COMPRESSED + 1)
            after = os.fstat(stream.fileno())
        if len(packed) > MAX_COMPRESSED:
            raise ValueError("Set exceeds compressed file size limit")
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("Set changed while reading; retry after saving finishes")
        with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
            xml = stream.read(MAX_XML + 1)
        if len(xml) > MAX_XML:
            raise ValueError("Set exceeds decompressed XML size limit")
        xml_text = xml.decode("utf-8-sig")
        if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
            raise ValueError("DTD/entity declarations are not supported")
        root = ET.fromstring(xml_text)
        live_set = root.find("LiveSet")
        if root.tag != "Ableton" or live_set is None:
            raise ValueError("Unrecognized Ableton Live Set XML schema")
        self.source = {
            "scope": "saved_arrangement", "als_path": str(path),
            "sha256": hashlib.sha256(packed).hexdigest(),
            "file_size_bytes": len(packed), "mtime_ns": before.st_mtime_ns,
            "modified_at_utc": datetime.fromtimestamp(before.st_mtime, timezone.utc).isoformat(),
            "creator": root.get("Creator"), "schema_attributes": dict(root.attrib),
            "unsaved_changes_included": False, "live_set_match": "unverified",
            "time_unit": "quarter_note_beats", "time_origin": "arrangement_start_zero",
            "value_units": "raw_saved_values; no display-unit conversion",
            "interpolation": "not_evaluated; raw curve metadata preserved",
        }
        self.parents = {child: parent for parent in root.iter() for child in parent}
        self.paths = {root: "/Ableton"}
        for parent in root.iter():
            counts = defaultdict(int)
            id_counts = defaultdict(int)
            for child in parent:
                counts[child.tag] += 1
                ident = "@Id=" + child.get("Id") if "Id" in child.attrib else str(counts[child.tag])
                id_counts[(child.tag, ident)] += 1
                occurrence = id_counts[(child.tag, ident)]
                suffix = "[" + str(occurrence) + "]" if occurrence > 1 else ""
                self.paths[child] = self.paths[parent] + "/" + child.tag + "[" + ident + "]" + suffix
        targets = defaultdict(list)
        for target in root.iter("AutomationTarget"):
            targets[target.get("Id")].append(target)
        self.lanes = {}
        self.warnings = []
        included = set()
        for track in live_set.iter():
            if track.tag not in TRACK_TYPES:
                continue
            for env in track.findall("AutomationEnvelopes/Envelopes/AutomationEnvelope"):
                included.add(env)
                self._add_lane(track, env, targets)
        clip_envelopes = 0
        unsupported_envelopes = 0
        for env in root.iter("AutomationEnvelope"):
            if env not in included:
                ancestors = self._ancestors(env)
                if any(n.tag in {"MidiClip", "AudioClip"} for n in ancestors):
                    clip_envelopes += 1
                else:
                    unsupported_envelopes += 1
        self.source["excluded_clip_envelope_count"] = clip_envelopes
        if unsupported_envelopes:
            self.warnings.append(f"{unsupported_envelopes} envelopes in unsupported locations were not interpreted")
        self.source["coverage_complete"] = not unsupported_envelopes

    def _ancestors(self, node):
        result = []
        while node in self.parents:
            node = self.parents[node]
            result.append(node)
        return result

    def _identity(self, node):
        name = node.find("Name/EffectiveName")
        if name is None or not name.get("Value"):
            name = node.find("UserName")
        return {"type": node.tag, "id": node.get("Id"),
                "name": name.get("Value") if name is not None else None,
                "xml_path": self.paths[node]}

    def _add_lane(self, track, env, targets):
        target_ref = env.find("EnvelopeTarget/PointeeId")
        target_id = target_ref.get("Value") if target_ref is not None else None
        matches = targets.get(target_id, []) if target_id is not None else []
        lane_id = hashlib.sha256(self.paths[env].encode()).hexdigest()[:24]
        warnings = []
        target = {"pointee_id": target_id, "resolution": "unresolved", "parameter": None,
                  "devices": [], "xml_path": None}
        if len(matches) == 1:
            parameter = self.parents[matches[0]]
            ancestors = self._ancestors(parameter)
            target.update(resolution="resolved", parameter=parameter.tag,
                          xml_path=self.paths[parameter],
                          devices=[self._identity(n) for n in reversed(ancestors)
                                   if self.parents.get(n) is not None
                                   and self.parents[n].tag == "Devices"],
                          owner_track=next((self._identity(n) for n in ancestors if n.tag in TRACK_TYPES), None))
        elif len(matches) > 1:
            target["resolution"] = "ambiguous"
            warnings.append("Duplicate AutomationTarget IDs; no target was guessed")
        else:
            warnings.append("Automation target could not be resolved")
        events_node = env.find("Automation/Events")
        nodes = list(events_node) if events_node is not None else []
        if events_node is None:
            warnings.append("Missing Automation/Events; unsupported envelope structure")
        if any(n.get("Value") == "true" for n in env.iter("IsTransformPending")):
            warnings.append("Pending automation transform is preserved but not applied to raw events")
        events = []
        for index, node in enumerate(nodes):
            beat = numeric_time(node)
            events.append({"index": index, "time_beats": beat,
                           "is_initial_value": beat == INITIAL_TIME,
                           "raw": raw_element(node)})
        if any(e["time_beats"] is None for e in events):
            warnings.append("Some event times are unrecognized; range filtering is unavailable")
        if any(n.tag not in {"FloatEvent", "EnumEvent", "BoolEvent", "IntEvent"} for n in nodes):
            warnings.append("Unrecognized event types preserved as raw XML fields")
        times = [e["time_beats"] for e in events if e["time_beats"] is not None]
        if times != sorted(times):
            warnings.append("Events are not time-ordered; original file order preserved")
        metadata = []
        for child in env:
            if child.tag != "Automation":
                metadata.append(raw_element(child))
            else:
                metadata.extend(raw_element(n) for n in child if n.tag != "Events")
        summary = {"lane_id": lane_id, "envelope_id": env.get("Id"),
                   "track": self._identity(track), "target": target,
                   "event_count": len(events),
                   "arrangement_event_count": sum(t >= 0 for t in times),
                   "initial_event_count": sum(e["is_initial_value"] for e in events),
                   "warnings": warnings}
        self.lanes[lane_id] = (summary, events, metadata)

    def list(self, project_id, track_name=None, limit=32, cursor=None):
        items = [v[0] for v in self.lanes.values()
                 if track_name is None or v[0]["track"]["name"] == track_name]
        return page(items, {"project_id": project_id, "source": self.source,
                            "warnings": self.warnings}, self.source["sha256"],
                    ["list_automation", project_id, track_name], limit, cursor)

    def read(self, project_id, lane_id, start_beat=None, end_beat=None, limit=64, cursor=None):
        if lane_id not in self.lanes:
            raise ValueError("Unknown lane_id; call list_automation for this saved Set")
        for value in (start_beat, end_beat):
            if value is not None and (isinstance(value, bool) or not isinstance(value, (float, int))
                                      or not math.isfinite(value) or value < 0):
                raise ValueError("Range bounds must be finite, nonnegative quarter-note beats")
        if start_beat is not None and end_beat is not None and end_beat <= start_beat:
            raise ValueError("end_beat must be greater than start_beat")
        summary, events, metadata = self.lanes[lane_id]
        selected = events
        if start_beat is not None or end_beat is not None:
            if any(e["time_beats"] is None for e in events):
                raise ValueError("Cannot range-filter unrecognized event times; request the full lane")
            lo = start_beat if start_beat is not None else 0
            hi = end_beat if end_beat is not None else math.inf
            left = max((e["time_beats"] for e in events if e["time_beats"] < lo), default=None)
            right = min((e["time_beats"] for e in events if e["time_beats"] >= hi), default=None)
            selected = []
            for event in events:
                time = event["time_beats"]
                role = ("in_range" if lo <= time < hi else
                        "initial_value" if event["is_initial_value"] else
                        "before_range" if left is not None and time == left else
                        "after_range" if right is not None and time == right else None)
                if role:
                    selected.append({**event, "range_role": role})
        return page(selected, {"project_id": project_id, "source": self.source,
                               "lane": summary, "envelope_metadata": metadata,
                               "range": {"start_beat": start_beat, "end_beat": end_beat,
                                         "end_exclusive": True, "neighbor_context_included": True},
                               "warnings": self.warnings}, self.source["sha256"],
                    ["read_automation", project_id, lane_id, start_beat, end_beat], limit, cursor)
