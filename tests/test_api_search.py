"""Index parsing, search, the build cache and the search_api tool, with a fake runner."""

import asyncio
import json
import threading
from concurrent.futures import Future
from typing import Any, get_args

import pytest
from mcp.types import CallToolResult

from freecad_mcp import api_search, server
from freecad_mcp.api_introspect import KINDS, MARKER
from freecad_mcp.api_search import ApiKind, IndexBuildError, IndexCache, parse_index, search
from freecad_mcp.server_state import ServerState

COMMAND = ["fake-freecadcmd"]

MODULES = {
    "version": "1.1.4",
    "errors": {"CAM": "ImportError: No module named 'CAM'"},
    "entries": [
        {"name": "Part.makeBox", "kind": "function", "signature": "makeBox(length,width,height,[pnt,dir])",
         "doc": "makeBox(length,width,height,[pnt,dir]) -- Make a box located in pnt with the dimensions "
                "(length,width,height).\nBy default pnt=Vector(0,0,0) and dir=Vector(0,0,1)"},
        {"name": "Part.makeCylinder", "kind": "function", "signature": "makeCylinder(radius,height,[pnt,dir,angle])",
         "doc": "makeCylinder(radius,height,[pnt,dir,angle]) -- Make a cylinder; use makeBox for a box."},
        {"name": "Part.wordy", "kind": "function", "signature": None, "doc": ("Wordy " * 60).strip()},
        {"name": "Part.Shape", "kind": "class", "signature": None,
         "doc": "TopoShape is the OpenCasCade topological shape wrapper.", "see": []},
        {"name": "Part.Shape.Edges", "kind": "attribute", "signature": None, "doc": "List of Edges in this shape."},
        {"name": "Part.Edge", "kind": "class", "signature": None, "doc": "An edge.", "see": ["Part.Shape"]},
        {"name": "Part.Shape.makeFillet", "kind": "method", "signature": "makeFillet(radius,edgeList) -> Shape",
         "doc": "Make fillet.\nmakeFillet(radius,edgeList) -> Shape"},
        {"name": "Part.Shape.Volume", "kind": "attribute", "signature": None, "doc": "Total volume."},
        {"name": "Part.Solid.makeFillet", "kind": "method", "signature": "makeFillet(radius,edgeList) -> Shape",
         "doc": "Make fillet.\nmakeFillet(radius,edgeList) -> Shape"},
        {"name": "FreeCAD.Document.abortTransaction", "kind": "method", "signature": None,
         "doc": "Abort an Undo/Redo transaction (contents will be discarded)."},
        {"name": "FreeCAD.DocumentObject.recompute", "kind": "method", "signature": "recompute(recursive=False)",
         "doc": "recompute(recursive=False): Recomputes this object"},
        {"name": "Draft.make_wire", "kind": "function", "signature": "make_wire(pointslist, closed=False)",
         "doc": "Create a Wire object from the given list of vectors."},
    ],
}
TYPES = {
    "entries": [
        {"name": "Part::Box", "kind": "type", "doc": "", "see": ["Part.Feature"]},
        {"name": "Part::Box.Shape", "kind": "property", "type": "Part::PropertyPartShape", "group": "", "doc": ""},
        {"name": "Part::Box.Length", "kind": "property", "type": "App::PropertyLength", "group": "Box",
         "doc": "The length of the box"},
        {"name": "PartDesign::Pad", "kind": "type", "doc": ""},
        {"name": "PartDesign::Pad.Length", "kind": "property", "type": "App::PropertyLength", "group": "Side1",
         "doc": "Pad length"},
        {"name": "PartDesign::Pad.Type", "kind": "property", "type": "App::PropertyEnumeration", "group": "Side1",
         "doc": "Pad type", "enum": ["Length", "UpToLast", "UpToFace", "?TwoLengths"]},
    ],
}


def _output(modules: dict | None = MODULES, types: dict | None = TYPES) -> str:
    lines = ["FreeCAD 1.1.4, Libs: 1.1.4R", "Loading the workbenches..."]
    if modules is not None:
        lines.append(f"{MARKER} modules {json.dumps(modules)}")
    if types is not None:
        lines.append(f"{MARKER} types {json.dumps(types)}")
    return "\n".join(lines)


def _ok(output: str) -> dict[str, Any]:
    return {"success": True, "mutation_outcome": "completed", "returncode": 0, "output": output}


def _crashed(output: str) -> dict[str, Any]:
    return {
        "success": False, "mutation_outcome": "partial_or_unknown", "returncode": -11, "output": output,
        "crashed": True, "error": "headless FreeCAD crashed with SIGSEGV (OCCT native crash; the GUI is unaffected)",
    }


def _failed(output: str) -> dict[str, Any]:
    return {
        "success": False, "mutation_outcome": "partial_or_unknown", "returncode": 1, "output": output,
        "error": "script failed (exit code 1)",
    }


@pytest.fixture(scope="module")
def index() -> api_search.Index:
    return parse_index(_ok(_output()), COMMAND)


def _hits(reply: str) -> list[str]:
    return [line for line in reply.splitlines() if line.startswith(("Part", "FreeCAD.", "Draft.", "Lib."))]


def _names(reply: str) -> list[str]:
    return [line.split("(")[0].split("  ")[0] for line in _hits(reply)]


# Parsing


def test_kind_filter_values_match_the_kinds_the_index_produces() -> None:
    assert set(get_args(ApiKind)) == set(KINDS)


def test_header_names_version_command_and_match_count(index) -> None:
    first = search(index, "makeFillet").splitlines()[0]
    assert first.startswith("FreeCAD 1.1.4 API (freecadcmd: fake-freecadcmd), ")
    assert first.endswith(", 2 matches")


def test_failed_module_imports_are_reported(index) -> None:
    assert "CAM" in search(index, "makeBox")


def test_marker_after_text_without_a_newline_is_found() -> None:
    output = _output().replace(f"\n{MARKER} modules", f"\nProgress 50%{MARKER} modules")
    assert _names(search(parse_index(_ok(output), COMMAND), "makeBox"))[0] == "Part.makeBox"


def test_missing_modules_line_is_an_error_with_the_output_tail() -> None:
    output = "Traceback (most recent call last):\nModuleNotFoundError: No module named 'FreeCAD'"
    with pytest.raises(IndexBuildError) as error:
        parse_index(_failed(output), COMMAND)
    assert "exit code 1" in str(error.value)
    assert "No module named 'FreeCAD'" in str(error.value)


def test_timeout_without_index_is_an_error() -> None:
    result = {
        "success": False, "mutation_outcome": "partial_or_unknown", "timed_out": True,
        "error": "headless FreeCAD did not finish within 180 s", "output": "Loading the workbenches...",
    }
    with pytest.raises(IndexBuildError, match="did not finish within 180 s"):
        parse_index(result, COMMAND)


def test_a_section_printed_twice_is_an_error() -> None:
    # A FreeCAD module or addon that printed a marker line must not replace the real index.
    output = _output() + f"\n{MARKER} modules {json.dumps({'version': '0', 'errors': {}, 'entries': []})}"
    with pytest.raises(IndexBuildError, match="modules index was printed twice"):
        parse_index(_ok(output), COMMAND)


def test_unparseable_index_is_an_error() -> None:
    output = f"{MARKER} modules {{not json"
    with pytest.raises(IndexBuildError, match="could not read"):
        parse_index(_ok(output), COMMAND)


def test_crash_after_the_modules_line_gives_a_partial_index_that_says_so() -> None:
    partial = parse_index(_crashed(_output(types=None)), COMMAND)
    reply = search(partial, "makeBox")
    assert "SIGSEGV" in reply and "types" in reply
    assert _names(reply)[0] == "Part.makeBox"
    assert "No match" in search(partial, "PartDesign::Pad")


# Search


def test_exact_last_segment_ranks_above_name_prefix_above_docstring(index) -> None:
    names = _names(search(index, "box"))
    assert names[0] == "Part::Box"
    assert names.index("Part.makeBox") < names.index("Part.makeCylinder")
    assert names.index("Part::Box.Length") < names.index("Part.makeCylinder")


def test_name_query_puts_that_function_first(index) -> None:
    assert _names(search(index, "makeBox"))[0] == "Part.makeBox"
    assert _names(search(index, "make_wire"))[0] == "Draft.make_wire"


def test_entries_matching_more_words_rank_first(index) -> None:
    # "edges" also finds "edgeList" in the makeFillet docstring.
    assert set(_names(search(index, "fillet edges"))[:2]) == {"Part.Shape.makeFillet", "Part.Solid.makeFillet"}


def test_hit_line_shows_signature_kind_and_summary_without_the_signature_line(index) -> None:
    line = _hits(search(index, "makeBox"))[0]
    assert line.startswith("Part.makeBox(length,width,height,[pnt,dir])  function  Make a box located in pnt")
    assert " -- " not in line


def test_callable_without_signature_shows_ellipsis_and_description(index) -> None:
    line = _hits(search(index, "abortTransaction"))[0]
    assert line.startswith("FreeCAD.Document.abortTransaction(...)  method  Abort an Undo/Redo transaction")


def test_summary_keeps_text_after_a_signature_line_without_dashes(index) -> None:
    line = _hits(search(index, "recompute"))[0]
    assert line == "FreeCAD.DocumentObject.recompute(recursive=False)  method  Recomputes this object"


def test_long_summary_is_cut_at_160_characters(index) -> None:
    line = _hits(search(index, "wordy"))[0]
    summary = line.split("  function  ")[1]
    assert len(summary) <= 160 and summary.endswith("...")


def test_property_hit_shows_type_group_and_enumeration_values(index) -> None:
    line = _hits(search(index, "PartDesign Pad Type", kind="property"))[0]
    assert line.startswith("PartDesign::Pad.Type  property App::PropertyEnumeration [Side1]")
    assert "UpToFace" in line and "TwoLengths (hidden)" in line and "?TwoLengths" not in line


def test_property_without_group_shows_no_brackets(index) -> None:
    line = [h for h in _hits(search(index, "Part::Box.Shape")) if h.startswith("Part::Box.Shape")][0]
    assert line == "Part::Box.Shape  property Part::PropertyPartShape"


def test_kind_filter_keeps_only_that_kind(index) -> None:
    hits = _hits(search(index, "length", kind="property"))
    assert {h.split("  ")[0] for h in hits} == {"Part::Box.Length", "PartDesign::Pad.Length"}


def test_filler_words_add_no_matches(index) -> None:
    assert search(index, "a box to the").splitlines()[0] == search(index, "box").splitlines()[0]


def test_docstring_matches_start_at_a_word(index) -> None:
    # "ylinder" is inside "cylinder" in the makeCylinder docstring, not at a word start.
    assert "No match" in search(index, "ylinder")


def test_no_match_reply_stays_short_for_a_long_query(index) -> None:
    reply = search(index, "zq" * 5000)
    assert "No match" in reply and len(reply) < 600


def test_zero_hits_suggests_broader_terms(index) -> None:
    reply = search(index, "zzzunknownzzz")
    assert "0 matches" in reply.splitlines()[0]
    assert "No match" in reply


def test_limit_cuts_the_list_and_counts_the_rest() -> None:
    reply = search(_many(), "widget", limit=3)
    assert len(_hits(reply)) == 3
    assert reply.splitlines()[-1] == "... (297 more, narrow the query)"


# Exact lookup


def test_exact_type_lists_its_properties_case_insensitively(index) -> None:
    reply = search(index, "partdesign::pad")
    assert "exact match" in reply.splitlines()[0]
    assert "Members (2):" in reply
    assert "PartDesign::Pad.Length  property App::PropertyLength [Side1]  Pad length" in reply
    assert "TwoLengths (hidden)" in reply


def test_exact_class_lists_only_its_own_members(index) -> None:
    reply = search(index, "Part.Shape")
    assert "TopoShape is the OpenCasCade topological shape wrapper." in reply
    assert "Members (3):" in reply
    assert "Part.Shape.makeFillet(radius,edgeList) -> Shape" in reply
    assert "Part.Solid.makeFillet" not in reply


def test_exact_class_names_where_inherited_members_are_listed(index) -> None:
    assert "More members under: Part.Shape" in search(index, "Part.Edge")
    assert "More members under: Part.Feature" in search(index, "Part::Box")
    assert "More members under" not in search(index, "Part.Shape")


def test_exact_function_returns_its_full_docstring(index) -> None:
    reply = search(index, "Part.wordy")
    assert ("Wordy " * 60).strip() in reply


def _small(entries: list[dict[str, Any]]) -> api_search.Index:
    return parse_index(_ok(_output({"version": "1.1.4", "errors": {}, "entries": entries}, {"entries": []})), COMMAND)


def test_exact_lookup_prefers_the_name_with_the_same_case() -> None:
    # Draft has both a class Array and a factory function array.
    index = _small([
        {"name": "Draft.Array", "kind": "class", "signature": None, "doc": "The Draft Array object."},
        {"name": "Draft.array", "kind": "function", "signature": "array(objs, xnum=2)", "doc": "Create an array."},
    ])
    assert "Draft.array(objs, xnum=2)  function" in search(index, "Draft.array")
    assert "Draft.Array  class" in search(index, "Draft.Array")


def test_exact_lookup_finds_an_inherited_member_through_the_subclass(index) -> None:
    reply = search(index, "Part.Edge.makeFillet")
    assert "exact match" in reply.splitlines()[0]
    assert "Part.Shape.makeFillet(radius,edgeList) -> Shape  method" in reply


def test_exact_lookup_follows_an_alias_and_its_bases() -> None:
    index = _small([
        {"name": "Base.Persistence", "kind": "class", "signature": None, "doc": "", "see": []},
        {"name": "Base.Persistence.dumpContent", "kind": "method", "signature": None, "doc": "Dump the content."},
        {"name": "Part.Shape", "kind": "class", "signature": None, "doc": "A shape.", "see": ["Base.Persistence"]},
        {"name": "Part.Shape.makeFillet", "kind": "method", "signature": "makeFillet(radius,edgeList)", "doc": ""},
        {"name": "Part.TopoShape", "kind": "class", "signature": None, "doc": "A shape.", "see": ["Part.Shape"]},
    ])
    assert "Part.Shape.makeFillet(radius,edgeList)  method" in search(index, "Part.TopoShape.makeFillet")
    assert "Base.Persistence.dumpContent(...)  method" in search(index, "Part.TopoShape.dumpContent")
    assert "No match" in search(index, "Part.TopoShape.nothing")


# Reply cap


def _many() -> api_search.Index:
    entries = [{"name": "Lib.Fake", "kind": "class", "signature": None, "doc": "A class with many members."}]
    entries += [
        {"name": f"Lib.Fake.widget{i:03d}", "kind": "attribute", "signature": None,
         "doc": f"Widget number {i:03d}. " + "padding " * 16 + "end."}
        for i in range(300)
    ]
    modules = {"version": "1.1.4", "errors": {}, "entries": entries}
    return parse_index(_ok(_output(modules, {"entries": []})), COMMAND)


def test_exact_reply_is_capped_when_the_entry_itself_is_too_long() -> None:
    index = _small([
        {"name": "Lib.Long", "kind": "class", "signature": None, "doc": "word " * 3000, "see": []},
        {"name": "Lib.Long.member", "kind": "attribute", "signature": None, "doc": "A member."},
    ])
    reply = search(index, "Lib.Long")
    assert len(reply) <= 8000
    assert "(cut)" in reply
    assert reply.splitlines()[-1] == "... (1 more, narrow the query)"


@pytest.mark.parametrize("query", ["widget", "Lib.Fake"])
def test_reply_is_capped_between_entries(query: str) -> None:
    reply = search(_many(), query, limit=50)
    lines = reply.splitlines()
    shown = [line for line in lines if line.startswith("Lib.Fake.widget")]
    assert len(reply) <= 8000
    assert shown and all(line.endswith("end.") for line in shown)
    assert lines[-1] == f"... ({300 - len(shown)} more, narrow the query)"


# Build cache


class _Runner:
    def __init__(self, *results: dict[str, Any], block: threading.Event | None = None) -> None:
        self.results = list(results)
        self.commands: list[list[str]] = []
        self.entered = threading.Event()
        self.block = block

    def __call__(self, code: str, timeout: float, command: list[str]) -> dict[str, Any]:
        self.commands.append(command)
        self.entered.set()
        if self.block is not None:
            assert self.block.wait(5)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


def test_index_is_built_once_and_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _Runner(_ok(_output()))
    monkeypatch.setattr(api_search, "run_headless", runner)
    cache = IndexCache()
    first = cache.get(COMMAND)
    assert cache.get(COMMAND) is first
    assert runner.commands == [COMMAND]


def test_failed_build_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _Runner(_failed("Traceback: boom"), _ok(_output()))
    monkeypatch.setattr(api_search, "run_headless", runner)
    cache = IndexCache()
    with pytest.raises(IndexBuildError, match="boom"):
        cache.get(COMMAND)
    assert _names(search(cache.get(COMMAND), "makeBox"))[0] == "Part.makeBox"
    assert len(runner.commands) == 2


def test_default_command_is_detected_once_and_named_in_the_header(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _Runner(_ok(_output()))
    monkeypatch.setattr(api_search, "run_headless", runner)
    monkeypatch.setattr(api_search, "detect_freecadcmd", lambda: ["detected-freecadcmd"])
    index = IndexCache().get(None)
    assert runner.commands == [["detected-freecadcmd"]]
    assert "(freecadcmd: detected-freecadcmd)" in search(index, "makeBox").splitlines()[0]


def test_missing_freecadcmd_is_an_error_that_names_the_option(monkeypatch: pytest.MonkeyPatch) -> None:
    runner = _Runner(_ok(_output()))
    monkeypatch.setattr(api_search, "run_headless", runner)
    monkeypatch.setattr(api_search, "detect_freecadcmd", lambda: None)
    with pytest.raises(IndexBuildError, match="--freecadcmd"):
        IndexCache().get(None)
    assert runner.commands == []


@pytest.mark.parametrize("result", [_ok(_output()), _failed("Traceback: boom")])
def test_concurrent_first_calls_share_one_build(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]) -> None:
    release = threading.Event()
    runner = _Runner(result, block=release)
    waiting = threading.Event()

    class ObservedFuture(Future):
        def result(self, timeout: float | None = None) -> Any:
            waiting.set()
            return super().result(timeout)

    monkeypatch.setattr(api_search, "run_headless", runner)
    monkeypatch.setattr(api_search, "Future", ObservedFuture)
    cache = IndexCache()
    outcomes: list[Any] = [None, None]

    def call(slot: int) -> None:
        try:
            outcomes[slot] = cache.get(COMMAND)
        except IndexBuildError as exc:
            outcomes[slot] = str(exc)

    first = threading.Thread(target=call, args=(0,))
    first.start()
    assert runner.entered.wait(5)
    second = threading.Thread(target=call, args=(1,))
    second.start()
    assert waiting.wait(5)
    release.set()
    first.join(5)
    second.join(5)
    assert len(runner.commands) == 1
    assert outcomes[0] is outcomes[1] or outcomes[0] == outcomes[1]
    assert outcomes[0] is not None


# Tool


def _text(result: Any) -> str:
    content = result.content if isinstance(result, CallToolResult) else result
    return "\n".join(item.text for item in content)


def _is_error(result: Any) -> bool:
    return isinstance(result, CallToolResult) and result.model_dump(by_alias=True)["isError"]


@pytest.fixture
def tool_runner(monkeypatch: pytest.MonkeyPatch):
    def install(*results: dict[str, Any]) -> _Runner:
        runner = _Runner(*results)
        state = ServerState()
        state.freecadcmd = COMMAND
        monkeypatch.setattr(server, "state", state)
        monkeypatch.setattr(api_search, "index_cache", IndexCache())
        monkeypatch.setattr(api_search, "run_headless", runner)
        return runner

    return install


def test_tool_returns_matches(tool_runner) -> None:
    tool_runner(_ok(_output()))
    result = server.search_api(None, "makeBox")
    assert not _is_error(result)
    assert _names(_text(result))[0] == "Part.makeBox"


def test_tool_reports_a_build_failure_as_error(tool_runner) -> None:
    tool_runner(_crashed("Loading the workbenches..."))
    result = server.search_api(None, "makeBox")
    assert _is_error(result)
    assert "SIGSEGV" in _text(result)


def test_tool_rejects_a_blank_query_before_building(tool_runner) -> None:
    runner = tool_runner(_ok(_output()))
    result = server.search_api(None, "   ")
    assert _is_error(result)
    assert runner.commands == []


@pytest.mark.parametrize("arguments", [
    {"query": "box", "limit": 0},
    {"query": "box", "limit": 51},
    {"query": "box", "limit": True},
    {"query": "box", "kind": "module"},
    {"query": "x" * 501},
])
def test_tool_schema_rejects_bad_arguments(tool_runner, arguments: dict[str, Any]) -> None:
    runner = tool_runner(_ok(_output()))

    async def call() -> None:
        try:
            result = await server.mcp.call_tool("search_api", arguments)
        except Exception as exc:
            assert "validation" in str(exc).lower()
        else:
            assert "validation" in str(result).lower()

    asyncio.run(call())
    assert runner.commands == []
