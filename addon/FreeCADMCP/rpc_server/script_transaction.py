"""Best-effort script transactions with conservative rollback outcomes.

Only undo-recorded document changes are covered. Scripts that manipulate
transactions or undo history cannot be reported as completely restored.
"""

from typing import Any
import uuid


def _alive(doc: Any) -> bool:
    try:
        return bool(doc.Name)
    except Exception:
        return False


class ScriptTransaction:
    """Own a transaction in each open document without undoing pre-call work."""

    def __init__(self, freecad: Any, name: str) -> None:
        self._freecad = freecad
        self._name = f"MCP {name[:40] or 'execute_code'} [{uuid.uuid4().hex}]"
        self._docs: list[Any] = []
        self._undo_before: dict[str, list[str]] = {}
        self._undo_mode: dict[str, int] = {}
        self._names_before: set[str] = set()
        self._problems: list[str] = []
        self._observing = False
        self._managed = True
        self._opened: set[int] = set()

    def open(self) -> None:
        docs = list(self._freecad.listDocuments().values())
        # Do not implicitly commit or abort a user's pre-existing transaction.
        for doc in docs:
            if doc.HasPendingTransaction:
                raise RuntimeError(f"{doc.Name}: finish the existing document transaction first")
        self._names_before = {d.Name for d in docs}
        self._freecad.addDocumentObserver(self)
        self._observing = True
        for doc in docs:
            name = doc.Name
            self._undo_mode[name] = doc.UndoMode
            self._undo_before[name] = list(doc.UndoNames)
            self._docs.append(doc)
            if not doc.UndoMode:
                doc.UndoMode = 1
            doc.openTransaction(self._name)
        self._managed = False

    def _changed_history(self, doc: Any, action: str) -> None:
        if not self._managed and any(doc is d for d in self._docs):
            message = f"{doc.Name}: script {action}; changes outside our transaction may remain"
            if message not in self._problems:
                self._problems.append(message)

    def slotOpenTransaction(self, doc: Any, name: str) -> None:
        # FreeCAD may emit this lazily on the first recorded change, after
        # openTransaction() has returned and the script has started.
        if name == self._name and id(doc) not in self._opened:
            self._opened.add(id(doc))
            return
        self._changed_history(doc, "opened a transaction")

    def slotCommitTransaction(self, doc: Any) -> None:
        self._changed_history(doc, "committed a transaction")

    def slotAbortTransaction(self, doc: Any) -> None:
        self._changed_history(doc, "aborted a transaction")

    def slotUndoDocument(self, doc: Any) -> None:
        self._changed_history(doc, "changed undo history")

    def slotRedoDocument(self, doc: Any) -> None:
        self._changed_history(doc, "changed redo history")

    def slotChangedObject(self, obj: Any, prop: str) -> None:
        self._observe_undo(obj.Document)

    def slotCreatedObject(self, obj: Any) -> None:
        self._observe_undo(obj.Document)

    def slotDeletedObject(self, obj: Any) -> None:
        self._observe_undo(obj.Document)

    def slotChangedDocument(self, doc: Any, prop: str) -> None:
        # Document-level settings, unlike ordinary object properties, are not
        # necessarily included in FreeCAD's undo records.
        self._changed_history(doc, f"changed document property {prop}")

    def _observe_undo(self, doc: Any) -> None:
        if not self._managed and not doc.UndoMode:
            self._changed_history(doc, "modified objects with undo disabled")

    def close(self) -> list[str]:
        self._managed = True
        errors: list[str] = []
        if self._observing:
            try:
                self._freecad.removeDocumentObserver(self)
            except Exception as exc:
                errors.append(f"remove transaction observer: {exc}")
            self._observing = False
        for doc in self._docs:
            try:
                if _alive(doc) and doc.Name in self._undo_mode:
                    mode = self._undo_mode[doc.Name]
                    if doc.UndoMode != mode:
                        doc.UndoMode = mode
            except Exception as exc:
                errors.append(f"restore UndoMode: {exc}")
        return errors

    def commit(self) -> list[str]:
        """Finalize owned transactions; never hide commit/restore failures."""
        self._managed = True
        errors: list[str] = []
        try:
            for doc in self._docs:
                try:
                    if _alive(doc):
                        doc.commitTransaction()
                except Exception as exc:
                    errors.append(f"commit {doc.Name}: {exc}")
        finally:
            errors += self.close()
        return errors

    def rollback(self) -> dict[str, Any]:
        """Abort pending changes and undo only entries above our unique marker."""
        self._managed = True
        if not self._docs and not self._observing:
            return {"mutation_outcome": "not_started"}
        problems = list(self._problems)
        reverted: list[Any] = []
        try:
            live = [d for d in self._docs if _alive(d)]
            current = self._freecad.listDocuments()
            closed = sorted(self._names_before - set(current))
            if closed:
                problems.append(f"closed by the script, not restored: {', '.join(closed)}")
            opened = sorted(set(current) - self._names_before)
            if opened:
                problems.append(f"opened by the script, left open: {', '.join(opened)}")
            if any(not _alive(d) or current.get(d.Name) is not d for d in self._docs):
                problems.append("an original document was closed or replaced; its state was not restored")
            for doc in live:
                try:
                    before = self._undo_before[doc.Name]
                    now = list(doc.UndoNames)
                    changed = doc.HasPendingTransaction or now != before
                    if doc.UndoMode != 1:
                        problems.append(f"{doc.Name}: undo mode changed; earlier changes may not be recorded")
                    doc.abortTransaction()
                    now = list(doc.UndoNames)
                    if self._name in now:
                        # Unlike matching user-supplied labels, this marker
                        # cannot alias an older transaction with the same name.
                        for _ in range(now.index(self._name) + 1):
                            doc.undo()
                        problems.append(f"{doc.Name}: script committed our transaction; untracked changes may remain")
                    elif now != before:
                        problems.append(f"{doc.Name}: undo history changed; previous user history was not undone")
                    if changed:
                        reverted.append(doc)
                except Exception as exc:
                    problems.append(f"{doc.Name}: {type(exc).__name__}: {exc}")
            try:
                reverted.sort(key=lambda d: len(d.getDependentDocuments()))
            except Exception as exc:
                problems.append(f"determine recompute order: {exc}")
            for doc in reverted:
                try:
                    doc.recompute()
                except Exception as exc:
                    problems.append(f"recompute {doc.Name}: {type(exc).__name__}: {exc}")
        except Exception as exc:
            problems.append(f"inspect rollback state: {type(exc).__name__}: {exc}")
        finally:
            problems += self.close()
        if problems:
            return {"mutation_outcome": "cleanup_incomplete", "cleanup_errors": list(dict.fromkeys(problems))}
        return {"mutation_outcome": "rolled_back"}
