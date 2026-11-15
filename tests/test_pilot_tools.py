"""Hermetic contract tests; never connect to Live, Google or the user's registry."""
import asyncio
import gzip
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest
from mcp.server.fastmcp import FastMCP

from MCP_Server.pilot_tools import register_pilot_tools
from MCP_Server.project_context import get_project, read_registry, register_project
from MCP_Server.saved_automation import SavedAutomation, encoded, page, MAX_RESPONSE


DOC = "https://docs.google.com/document/d/test-document/edit"


def test_offline_modules_do_not_import_server_or_require_installed_packages():
    result = subprocess.run([sys.executable, "-S", "-c",
        "import sys; import MCP_Server.project_context; import MCP_Server.saved_automation; "
        "assert 'MCP_Server.server' not in sys.modules; assert 'mcp' not in sys.modules"],
        cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def build_set(path, *, points=None, target_id="100", extra="", target_extra=""):
    if points is None:
        points = '''<FloatEvent Id="0" Time="-63072000" Value="0.25"/>
        <FloatEvent Id="1" Time="0" Value="0.25"/>
        <FloatEvent Id="2" Time="8" Value="0.5" CurveControl1X="0.2">
          <CurveControls X1="0.2" Y1="0.4" X2="0.7" Y2="0.9"/>
        </FloatEvent>
        <FloatEvent Id="3" Time="8" Value="0.9"/>
        <FloatEvent Id="4" Time="16" Value="0.9"/>
        <FloatEvent Id="5" Time="24" Value="0.1"/>'''
    xml = f'''<Ableton Creator="Ableton Live 12.4.16" MajorVersion="5">
    <LiveSet><Tracks><MidiTrack Id="11"><Name><EffectiveName Value="Bass"/></Name>
    <AutomationEnvelopes><Envelopes><AutomationEnvelope Id="0">
      <EnvelopeTarget><PointeeId Value="{target_id}"/></EnvelopeTarget>
      <Automation><Events>{points}</Events><AutomationTransformViewState>
        <IsTransformPending Value="false"/>
      </AutomationTransformViewState></Automation>
    </AutomationEnvelope></Envelopes></AutomationEnvelopes>
    <DeviceChain><DeviceChain><Devices><AudioEffectGroupDevice Id="7">
      <UserName Value="Rack"/><Branches><AudioEffectBranch Id="2">
        <DeviceChain><Devices><AutoFilter2 Id="4"><UserName Value="Sweep"/>
          <Filter_Frequency><AutomationTarget Id="100"/>{target_extra}</Filter_Frequency>
        </AutoFilter2></Devices></DeviceChain>
      </AudioEffectBranch></Branches>
    </AudioEffectGroupDevice></Devices></DeviceChain></DeviceChain>
    </MidiTrack>{extra}</Tracks></LiveSet></Ableton>'''
    path.write_bytes(gzip.compress(xml.encode()))
    return path


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("ABLETON_PILOT_PROJECTS", str(tmp_path / "local/projects.json"))
    path = build_set(tmp_path / "Example.als")
    register_project("example", str(path), DOC)
    return path


def lane(saved):
    return saved.list("example")["items"][0]["lane_id"]


def test_context_registration_is_explicit_atomic_and_private(project, tmp_path):
    assert get_project("example")["doc_url"] == DOC
    assert get_project("example")["als_path"] == str(project)
    assert read_registry()["schema_version"] == 1
    assert (tmp_path / "local/projects.json").stat().st_mode & 0o777 == 0o600
    other = build_set(tmp_path / "Other.als")
    with pytest.raises(ValueError, match="--replace"):
        register_project("example", str(other), DOC)
    assert get_project("example")["als_path"] == str(project)
    register_project("example", str(other), DOC, replace=True)
    assert get_project("example")["als_path"] == str(other)
    with pytest.raises(ValueError, match="Unknown project"):
        get_project("guessed")


@pytest.mark.parametrize("project_id,doc", [("../bad", DOC), ("ok", "https://evil.test/document/d/a"),
                                          ("ok", "https://docs.google.com/other")])
def test_invalid_associations_are_rejected(project, project_id, doc):
    with pytest.raises(ValueError):
        register_project(project_id, str(project), doc)


def test_nested_targets_and_raw_curve_fields(project):
    saved = SavedAutomation(project)
    result = saved.read("example", lane(saved))
    target = result["lane"]["target"]
    assert target["resolution"] == "resolved"
    assert target["parameter"] == "Filter_Frequency"
    assert [x["name"] for x in target["devices"]] == ["Rack", "Sweep"]
    assert "AudioEffectBranch[@Id=2]" in target["xml_path"]
    assert target["owner_track"]["id"] == "11"
    points = result["items"]
    assert points[0]["is_initial_value"]
    assert points[0]["raw"]["attributes"]["Time"] == "-63072000"
    assert points[2]["raw"]["attributes"]["CurveControl1X"] == "0.2"
    assert points[2]["raw"]["children"][0]["attributes"]["Y2"] == "0.9"
    assert [p["raw"]["attributes"]["Value"] for p in points if p["time_beats"] == 8] == ["0.5", "0.9"]
    assert result["source"]["unsaved_changes_included"] is False
    assert result["source"]["live_set_match"] == "unverified"
    assert result["source"]["interpolation"].startswith("not_evaluated")


def test_range_preserves_jump_neighbors_and_initial_value_across_pages(project):
    saved = SavedAutomation(project)
    cursor = None
    all_points = []
    while True:
        result = saved.read("example", lane(saved), 9, 17, limit=2, cursor=cursor)
        all_points.extend(result["items"])
        if not result["has_more"]:
            break
        cursor = result["next_cursor"]
    assert [p["index"] for p in all_points] == [0, 2, 3, 4, 5]
    assert [p["range_role"] for p in all_points] == ["initial_value", "before_range", "before_range", "in_range", "after_range"]
    # The exclusive right edge includes every duplicate at that edge as context.
    edge = saved.read("example", lane(saved), 0, 8)
    assert [p["range_role"] for p in edge["items"] if p["time_beats"] == 8] == ["after_range", "after_range"]


def test_pagination_detects_replaced_file_and_changed_query(project):
    saved = SavedAutomation(project)
    first = saved.read("example", lane(saved), limit=1)
    with pytest.raises(ValueError, match="different query"):
        saved.read("example", lane(saved), start_beat=4, cursor=first["next_cursor"])
    build_set(project, points='<FloatEvent Time="0" Value="0.8"/>')
    changed = SavedAutomation(project)
    with pytest.raises(ValueError, match="Source changed"):
        changed.read("example", lane(changed), cursor=first["next_cursor"])


def test_unresolved_ambiguous_and_unknown_event_data_are_explicit(project):
    build_set(project, target_id="999", points='<FutureEvent Time="0" Value="strange"><Shape Mode="new"/></FutureEvent>')
    saved = SavedAutomation(project)
    result = saved.read("example", lane(saved))
    assert result["lane"]["target"]["resolution"] == "unresolved"
    assert len(result["lane"]["warnings"]) == 2
    assert result["items"][0]["raw"]["children"][0]["attributes"] == {"Mode": "new"}
    build_set(project, target_extra='<AutomationTarget Id="100"/>')
    assert SavedAutomation(project).list("example")["items"][0]["target"]["resolution"] == "ambiguous"


def test_unknown_time_cannot_silently_disappear_from_range(project):
    build_set(project, points='<FutureEvent Time="unknown" Value="0.1"/>')
    saved = SavedAutomation(project)
    assert saved.read("example", lane(saved))["items"][0]["time_beats"] is None
    with pytest.raises(ValueError, match="unrecognized event times"):
        saved.read("example", lane(saved), 0, 8)


def test_mixer_return_master_meter_and_clip_exclusion(project):
    root = ET.fromstring(gzip.decompress(project.read_bytes()))
    live = root.find("LiveSet")
    tracks = live.find("Tracks")
    for typ, parent, parameter, tid in [("ReturnTrack", tracks, "Volume", "200"),
                                       ("MainTrack", live, "TimeSignature", "201"),
                                       ("AudioTrack", tracks, "Send", "202")]:
        track = ET.SubElement(parent, typ, Id=tid)
        name = ET.SubElement(track, "Name")
        ET.SubElement(name, "EffectiveName", Value=typ)
        mixer = ET.SubElement(ET.SubElement(track, "DeviceChain"), "Mixer")
        ET.SubElement(ET.SubElement(mixer, parameter), "AutomationTarget", Id=tid)
        env = ET.SubElement(ET.SubElement(ET.SubElement(track, "AutomationEnvelopes"), "Envelopes"), "AutomationEnvelope", Id="0")
        ET.SubElement(ET.SubElement(env, "EnvelopeTarget"), "PointeeId", Value=tid)
        events = ET.SubElement(ET.SubElement(env, "Automation"), "Events")
        ET.SubElement(events, "EnumEvent", Time="-63072000", Value="201")
        if parameter == "TimeSignature":
            ET.SubElement(events, "EnumEvent", Time="16", Value="encoded-new-meter")
    clip = ET.SubElement(tracks[0], "MidiClip")
    ET.SubElement(clip, "AutomationEnvelope")
    project.write_bytes(gzip.compress(ET.tostring(root)))
    saved = SavedAutomation(project)
    result = saved.list("example")
    assert len(result["items"]) == 4
    assert all(x["target"]["resolution"] == "resolved" for x in result["items"])
    assert result["source"]["excluded_clip_envelope_count"] == 1
    meter = next(x for x in result["items"] if x["target"]["parameter"] == "TimeSignature")
    values = saved.read("example", meter["lane_id"])["items"]
    assert values[-1]["raw"]["attributes"]["Value"] == "encoded-new-meter"
    assert result["source"]["time_unit"] == "quarter_note_beats"
    assert "bar" not in values[-1]  # Never infer a 4/4 timeline through meter changes.
    assert saved.list("example", track_name="ReturnTrack")["total_count"] == 1


def test_unsupported_envelope_locations_report_incomplete_coverage(project):
    build_set(project, extra='<FutureTrack><AutomationEnvelope/></FutureTrack>')
    result = SavedAutomation(project).list("example")
    assert result["source"]["coverage_complete"] is False
    assert "unsupported locations" in result["warnings"][0]


def test_duplicate_envelope_ids_do_not_overwrite_lanes(project):
    root = ET.fromstring(gzip.decompress(project.read_bytes()))
    envelopes = root.find("LiveSet/Tracks/MidiTrack/AutomationEnvelopes/Envelopes")
    duplicate = ET.fromstring(ET.tostring(envelopes[0]))
    duplicate.find("Automation/AutomationTransformViewState/IsTransformPending").set("Value", "true")
    envelopes.append(duplicate)
    project.write_bytes(gzip.compress(ET.tostring(root)))
    result = SavedAutomation(project).list("example")
    assert result["total_count"] == 2
    assert len({x["lane_id"] for x in result["items"]}) == 2
    assert "Pending automation transform" in result["items"][1]["warnings"][0]


@pytest.mark.parametrize("start,end", [(float("nan"), 8), (0, float("inf")), (-1, 8), (8, 8), (True, 8)])
def test_invalid_ranges(project, start, end):
    saved = SavedAutomation(project)
    with pytest.raises(ValueError):
        saved.read("example", lane(saved), start, end)


def test_response_byte_budget_paginates_and_never_truncates():
    items = [{"raw": "é" * 2000, "index": i} for i in range(50)]
    collected = []
    cursor = None
    while True:
        result = page(items, {"test": True}, "hash", ["test"], 128, cursor)
        assert len(encoded(result)) <= MAX_RESPONSE
        collected += result["items"]
        if not result["has_more"]:
            break
        cursor = result["next_cursor"]
    assert collected == items
    with pytest.raises(ValueError, match="nothing was truncated"):
        page([{"raw": "x" * MAX_RESPONSE}], {}, "hash", [])


def test_bad_xml_and_decompression_limit(project, monkeypatch):
    import MCP_Server.saved_automation as module
    project.write_bytes(gzip.compress(b'<!DOCTYPE Ableton><Ableton><LiveSet/></Ableton>'))
    with pytest.raises(ValueError, match="DTD"):
        SavedAutomation(project)
    build_set(project)
    monkeypatch.setattr(module, "MAX_XML", 32)
    with pytest.raises(ValueError, match="decompressed"):
        SavedAutomation(project)


def test_registered_mcp_tools_prompt_and_stale_source_contract(project):
    # Exercise real FastMCP schemas/serialization with no server lifespan/Live socket.
    mcp = FastMCP("PilotTest")
    register_pilot_tools(mcp)

    async def call(name, args):
        blocks = await mcp.call_tool(name, args)
        if isinstance(blocks, tuple):
            blocks = blocks[0]
        return json.loads(blocks[0].text)

    async def exercise():
        tools = await mcp.list_tools()
        assert {t.name for t in tools} == {"list_projects", "get_project_context", "list_automation", "read_automation"}
        assert all(t.annotations.readOnlyHint for t in tools)
        projects = await call("list_projects", {})
        assert projects["items"][0]["project_id"] == "example"
        context = await call("get_project_context", {"project_id": "example"})
        assert context["doc_url"] == DOC
        assert context["log_contents_included"] is False
        prompt = await mcp.get_prompt("production_partner", {"project_id": "example"})
        assert DOC in prompt.messages[0].content.text
        result = await call("list_automation", {"project_id": "example"})
        args = {"project_id": "example", "lane_id": result["items"][0]["lane_id"],
                "source_sha256": result["source"]["sha256"], "limit": 2}
        points = await call("read_automation", args)
        assert points["returned_count"] == 2
        build_set(project, points='<FloatEvent Time="0" Value="0.2"/>')
        with pytest.raises(Exception, match="Source changed"):
            await call("read_automation", args)
    asyncio.run(exercise())
