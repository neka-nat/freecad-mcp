"""Verify rollback outcomes against real FreeCAD documents."""
import importlib.util
from pathlib import Path

import FreeCAD as App

spec = importlib.util.spec_from_file_location(
    "native_script_transaction", str(Path(ADDON_PATH) / "rpc_server/script_transaction.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
cases = ["ordinary", "commit_then_untracked"]
probe = App.newDocument("UndoProbe")
probe.UndoMode = 0
if not probe.UndoMode:  # FreeCAD 26.3 keeps undo on
    cases += ["initial_undo_off", "undo_off_then_on"]
App.closeDocument(probe.Name)
for case in cases:
    doc = App.newDocument("RollbackNative")
    try:
        doc.UndoMode = 0 if case == "initial_undo_off" else 1
        box = doc.addObject("Part::Box", "Box")
        box.Length = 10
        doc.recompute()
        txn = module.ScriptTransaction(App, "native test")
        txn.open()
        box.Length = 20
        if case == "commit_then_untracked":
            doc.commitTransaction()
            doc.addObject("Part::Box", "Untracked")
        if case == "undo_off_then_on":
            doc.UndoMode = 0
            box.Length = 30
            doc.UndoMode = 1
        reply = txn.rollback()
        if case in ("ordinary", "initial_undo_off"):
            assert reply["mutation_outcome"] == "rolled_back", reply
            assert box.Length.Value == 10, box.Length
            assert doc.UndoMode == (0 if case == "initial_undo_off" else 1)
        else:
            assert reply["mutation_outcome"] == "cleanup_incomplete", reply
        if case == "commit_then_untracked":
            assert doc.getObject("Untracked") is not None
        if case == "undo_off_then_on":
            assert box.Length.Value == 30
    finally:
        App.closeDocument(doc.Name)
print("NATIVE_ROLLBACK_OUTCOMES_OK")
