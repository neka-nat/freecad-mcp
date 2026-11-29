"""Search an index of the installed FreeCAD's Python API.

The index is built on first use by running ``api_introspect`` in a headless
``freecadcmd`` and is kept in memory until the server process ends.
"""

import json
import re
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Literal

from .api_introspect import MARKER, build_script, doc_signature
from .headless import detect_freecadcmd, run_headless

ApiKind = Literal["function", "class", "method", "attribute", "type", "property"]

BUILD_TIMEOUT = 180
REPLY_LIMIT = 8000
SUMMARY_LIMIT = 160
_MORE_ROOM = 40  # room kept for the "... (N more, narrow the query)" line

_SEGMENT = re.compile(r"[^0-9A-Za-z]+")
_FILLER = frozenset("a an and as at by for from in into of on or the to with".split())
_CAMEL = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")


class IndexBuildError(Exception):
    """The FreeCAD API index could not be built."""


def _terms(text: str) -> set[str]:
    """Lowercase terms of a name: whole segments and their camelCase parts."""
    terms = set()
    for segment in _SEGMENT.split(text):
        if segment:
            terms.add(segment.lower())
            terms.update(part.lower() for part in _CAMEL.findall(segment))
    return terms


@dataclass
class Entry:
    name: str
    kind: str
    signature: str | None
    doc: str
    type: str | None
    group: str | None
    enum: list[str]
    see: list[str]  # classes or types that list the members this one inherits
    lower: str
    tokens: set[str]
    doc_lower: str


@dataclass
class Index:
    version: str
    command: list[str]
    entries: list[Entry]
    notes: list[str]
    by_name: dict[str, Entry]  # qualified name as written and in lowercase
    children: dict[str, list[Entry]]  # class or type name -> its members and properties


def _entry(raw: dict[str, Any]) -> Entry:
    name = str(raw["name"])
    doc = str(raw.get("doc") or "")
    return Entry(
        name=name, kind=str(raw["kind"]), signature=raw.get("signature"), doc=doc,
        type=raw.get("type"), group=raw.get("group"), enum=[str(v) for v in raw.get("enum") or []],
        see=[str(v) for v in raw.get("see") or []], lower=name.lower(), tokens=_terms(name),
        doc_lower=doc.lower(),
    )


def _build_error(reason: str, result: dict[str, Any]) -> IndexBuildError:
    message = f"Could not build the FreeCAD API index: {reason}"
    tail = str(result.get("output") or "")[-2000:]
    if tail:
        message += "\nOutput (end):\n" + tail
    return IndexBuildError(message)


def parse_index(result: dict[str, Any], command: list[str]) -> Index:
    """Read the marker lines from a ``run_headless`` result."""
    sections: dict[str, Any] = {}
    for line in str(result.get("output") or "").splitlines():
        at = line.find(MARKER + " ")
        if at < 0:
            continue
        section, _, payload = line[at + len(MARKER) + 1:].partition(" ")
        if section in sections:  # e.g. an addon printed a line that looks like ours
            raise _build_error(f"the {section} index was printed twice", result)
        try:
            sections[section] = json.loads(payload)
        except ValueError as exc:
            raise _build_error(f"could not read the {section} index ({exc})", result) from exc
    if "modules" not in sections:
        raise _build_error(result.get("error") or "the introspection script printed no index", result)
    modules = sections["modules"]
    notes = []
    if modules.get("errors"):
        notes.append("Not indexed (import failed): " + ", ".join(sorted(modules["errors"])))
    raw = list(modules.get("entries") or [])
    if "types" in sections:
        raw += sections["types"].get("entries") or []
    else:
        reason = result.get("error") or "the introspection script stopped early"
        notes.append(f"Document object types are missing ({reason}); only module functions and classes are indexed.")
    entries = [_entry(item) for item in raw]
    children: dict[str, list[Entry]] = {}
    for entry in entries:
        if entry.kind in ("method", "attribute", "property", "class") and "." in entry.name:
            children.setdefault(entry.name.rpartition(".")[0], []).append(entry)
    by_name = {e.lower: e for e in reversed(entries)}
    by_name.update((e.name, e) for e in reversed(entries))  # Draft.array must not find Draft.Array
    return Index(
        version=str(modules.get("version") or "unknown"), command=list(command), entries=entries,
        notes=notes, by_name=by_name, children=children,
    )


def _build(command: list[str] | None) -> Index:
    resolved = command or detect_freecadcmd()
    if not resolved:
        raise IndexBuildError("freecadcmd not found: install FreeCAD, or pass --freecadcmd to freecad-mcp")
    return parse_index(run_headless(build_script(), BUILD_TIMEOUT, resolved), resolved)


class IndexCache:
    """One index per configured command. Callers that arrive during a build share its result."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._built: dict[tuple[str, ...] | None, Index] = {}
        self._building: dict[tuple[str, ...] | None, Future] = {}

    def get(self, command: list[str] | None) -> Index:
        key = tuple(command) if command else None
        with self._lock:
            if key in self._built:
                return self._built[key]
            pending = self._building.get(key)
            owner = pending is None
            if owner:
                pending = self._building[key] = Future()
        if not owner:
            return pending.result()  # a failed build raises its error here too
        try:
            index = _build(command)
        except BaseException as exc:
            with self._lock:
                del self._building[key]
            pending.set_exception(exc)
            raise
        with self._lock:
            self._built[key] = index
            del self._building[key]
        pending.set_result(index)
        return index


index_cache = IndexCache()


@dataclass
class _Word:
    text: str  # lowercase
    stem: str
    pieces: set[str]
    in_doc: re.Pattern[str]

    @classmethod
    def of(cls, word: str) -> "_Word":
        text = word.lower()
        stem = text[:-1] if len(text) > 3 and text.endswith("s") else text  # "edges" also finds "edgeList"
        return cls(text, stem, _terms(word), re.compile(r"\b" + re.escape(stem)))

    def score(self, entry: Entry) -> int:
        """The name ends with the word, a name term starts with it, or a docstring word starts with it."""
        score = 0
        if entry.lower == self.text or entry.lower.endswith(("." + self.text, "::" + self.text)):
            score += 100
        if any(token.startswith(self.stem) for token in entry.tokens):
            score += 20
        elif len(self.pieces) > 1 and all(any(t.startswith(p) for t in entry.tokens) for p in self.pieces):
            score += 15
        elif self.in_doc.search(entry.doc_lower):
            score += 3
        return score


def _summary(entry: Entry) -> str:
    short = entry.name.rpartition(".")[2]
    parts: list[str] = []
    for line in entry.doc.splitlines():
        line = line.strip()
        if not line:
            if parts:
                break
            continue
        signature = doc_signature(short, line)
        if signature:
            line = line[len(signature):].lstrip(" -:")  # the description after the signature, if any
            if not line:
                continue
        parts.append(line)
    text = " ".join(" ".join(parts).split())
    if len(text) > SUMMARY_LIMIT:
        text = text[:SUMMARY_LIMIT - 3].rstrip() + "..."
    return text


def _line(index: Index, entry: Entry, summary: bool = True) -> str:
    if entry.signature:
        parent = entry.name.rpartition(".")[0]
        display = f"{parent}.{entry.signature}" if parent else entry.signature
    elif entry.kind in ("function", "method"):
        display = entry.name + "(...)"
    else:
        display = entry.name
    fields = [display, entry.kind]
    if entry.kind == "property":
        fields[1] = f"property {entry.type}" + (f" [{entry.group}]" if entry.group else "")
        if entry.enum:
            fields.append("values: " + ", ".join(v[1:] + " (hidden)" if v.startswith("?") else v for v in entry.enum))
    if summary:
        text = _summary(entry)
        if not text and entry.kind == "type":
            text = f"{len(index.children.get(entry.name, []))} members"
        if text:
            fields.append(text)
    return "  ".join(fields)


def _render(head: list[str], lines: list[str], total: int) -> str:
    text = "\n".join(head)
    if len(text) > REPLY_LIMIT - _MORE_ROOM:
        text = text[:REPLY_LIMIT - _MORE_ROOM - len("\n(cut)")].rstrip() + "\n(cut)"
    out = [text]
    size = len(text) + 1
    shown = 0
    for line in lines:
        if size + len(line) + 1 > REPLY_LIMIT - _MORE_ROOM:
            break
        out.append(line)
        size += len(line) + 1
        shown += 1
    if shown < total:
        out.append(f"... ({total - shown} more, narrow the query)")
    return "\n".join(out)


def _title(index: Index) -> str:
    return f"FreeCAD {index.version} API (freecadcmd: {' '.join(index.command)})"


def _detail(index: Index, entry: Entry) -> str:
    head = [f"{_title(index)}, exact match", *index.notes, _line(index, entry, summary=False)]
    if entry.doc:
        head.append(entry.doc)
    if entry.see:
        head.append("More members under: " + ", ".join(entry.see))
    children = index.children.get(entry.name, [])
    if entry.kind in ("class", "type"):
        head.append(f"Members ({len(children)}):")
    return _render(head, [_line(index, child) for child in children], len(children))


def _named(index: Index, name: str) -> Entry | None:
    return index.by_name.get(name) or index.by_name.get(name.lower())


def _exact(index: Index, name: str) -> Entry | None:
    """The entry with this qualified name, or the member a class gets from a base or through an alias.

    Inherited members are indexed once, under the class that defines them, so
    Part.Solid.makeFillet is found as Part.Shape.makeFillet.
    """
    entry = _named(index, name)
    owner_name, _, member = name.rpartition(".")
    owner = _named(index, owner_name) if entry is None and owner_name else None
    pending = list(owner.see) if owner else []
    seen: set[str] = set()
    while entry is None and pending:
        base = pending.pop(0)
        if base in seen:
            continue
        seen.add(base)
        entry = _named(index, f"{base}.{member}")
        base_entry = _named(index, base)
        if base_entry is not None:
            pending.extend(base_entry.see)
    return entry


def search(index: Index, query: str, kind: str | None = None, limit: int = 15) -> str:
    """Rank entries for ``query``; an exact qualified name returns that entry in full."""
    exact = _exact(index, query.strip())
    if exact is not None and kind in (None, exact.kind):
        return _detail(index, exact)
    all_words = query.split()
    words = [_Word.of(w) for w in all_words if w.lower() not in _FILLER] or [_Word.of(w) for w in all_words]
    scored = []
    for entry in index.entries:
        if kind and entry.kind != kind:
            continue
        scores = [word.score(entry) for word in words]
        if any(scores):
            # Entries that match more of the query words come first.
            matched = sum(1 for score in scores if score)
            scored.append((-matched, -sum(scores), len(entry.name), entry.name, entry))
    scored.sort(key=lambda item: item[:4])
    count = f"{len(scored)} match" + ("" if len(scored) == 1 else "es")
    head = [f"{_title(index)}, {count}", *index.notes]
    if not scored:
        shown = query.strip()
        if len(shown) > 80:
            shown = shown[:77] + "..."  # keep the reply under REPLY_LIMIT for any query
        head.append(
            f"No match for {shown!r}. Try fewer or broader words, a name such as makeBox, "
            "or a type id such as PartDesign::Pad."
        )
        return "\n".join(head)
    return _render(head, [_line(index, item[-1]) for item in scored[:limit]], len(scored))
