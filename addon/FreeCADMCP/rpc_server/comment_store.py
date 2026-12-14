"""Spatial comment storage. All access runs on FreeCAD's GUI thread."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
from typing import Any
import uuid

import FreeCAD


def _path(doc: Any) -> Path:
    if doc.FileName:
        return Path(doc.FileName + ".comments.json")
    # A new document can reuse the previous document's Name. Never adopt a
    # legacy name-based scratch file without knowing which document owned it.
    uid = uuid.UUID(str(doc.Uid)).hex
    return Path(FreeCAD.getUserAppDataDir()) / "freecad_mcp_comments" / f"{uid}.comments.json"


def sidecar_path_for_doc(doc: Any) -> str:
    """Do not write to either file while a Save As conflict is unresolved."""
    source = _pending.get(id(doc))
    if source and source[0] != _path(doc):
        raise RuntimeError(f"Comment transfer pending from {source[0]}. Check the Report view and save again.")
    return str(_path(doc))


def _read(path: Path, doc: Any) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream)
    except ValueError as exc:
        raise ValueError(f"Invalid comment file {path}: {exc}") from exc
    if (not isinstance(data, dict) or data.get("version") != 1
            or not isinstance(data.get("comments"), list)):
        raise ValueError(f"Invalid or unsupported comment file: {path}")
    if data.get("document_uid", str(doc.Uid)) != str(doc.Uid):
        raise ValueError(f"Comment file belongs to another document: {path}")
    return data


def load_comment_store(doc: Any) -> dict[str, Any]:
    """Read the original file without moving or truncating unreadable data."""
    return _read(Path(sidecar_path_for_doc(doc)), doc)


def _encoded(path: Path, doc: Any, store: dict[str, Any]) -> bytes:
    data = dict(store, version=1, document=doc.Name, document_uid=str(doc.Uid), sidecar_path=str(path))
    return json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _publish(path: Path, data: bytes, *, overwrite: bool) -> None:
    """Publish complete JSON in one filesystem operation, never a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, path)
        elif os.name == "nt":
            # Windows rename fails when the destination already exists.
            os.rename(temporary, path)
        else:
            # Save As must not clobber an existing sidecar, even in a race.
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_comment_store(doc: Any, store: dict[str, Any]) -> None:
    path = Path(sidecar_path_for_doc(doc))
    _publish(path, _encoded(path, doc, store), overwrite=True)


@contextmanager
def published_comments(doc: Any, store: dict[str, Any]) -> Iterator[None]:
    """Restore the exact previous file if the FreeCAD transaction cannot commit."""
    path = Path(sidecar_path_for_doc(doc))
    try:
        before = path.read_bytes()
    except FileNotFoundError:
        before = None
    save_comment_store(doc, store)
    try:
        yield
    except BaseException:
        if before is None:
            path.unlink()
        else:
            _publish(path, before, overwrite=True)
        raise


# FileName already contains the destination when slotStartSaveDocument runs.
# Remember the source before the change, then publish only after a finished save.
_pending: dict[int, tuple[Path, bool]] = {}


class CommentSaveObserver:
    def slotBeforeChangeDocument(self, doc: Any, prop: str) -> None:
        if prop != "FileName" or id(doc) in _pending:
            return
        source = _path(doc)
        if source.is_file():
            _pending[id(doc)] = (source, not doc.FileName)

    def slotFinishSaveDocument(self, doc: Any, filename: str) -> None:
        pending = _pending.get(id(doc))
        if not pending or Path(filename) != Path(doc.FileName):  # Save a Copy leaves FileName unchanged.
            return
        source, scratch = pending
        target = _path(doc)
        if source == target:
            _pending.pop(id(doc))
            return
        try:
            store = _read(source, doc)
            _publish(target, _encoded(target, doc, store), overwrite=False)
        except (OSError, ValueError) as exc:
            FreeCAD.Console.PrintWarning(
                f"MCP comments remain at {source}. Could not create {target}: {exc}. "
                "Resolve the conflict and save again.\n"
            )
            return
        _pending.pop(id(doc))
        if scratch:
            try:
                source.unlink()
            except OSError as exc:
                FreeCAD.Console.PrintWarning(f"Could not remove old scratch comments at {source}: {exc}\n")

    def slotDeletedDocument(self, doc: Any) -> None:
        _pending.pop(id(doc), None)
