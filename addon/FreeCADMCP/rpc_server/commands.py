"""Qt Command classes for the MCP Addon workbench menu.

Defines toolbar/menu entries for RPC server control, remote access settings,
and spatial comments.

``register_commands()`` and ``schedule_toggle_sync()`` are invoked from
``rpc_server.py`` at import time to preserve current side-effect behavior.
"""

import FreeCAD
import FreeCADGui
from PySide import QtCore, QtWidgets
from typing import Any

from rpc_server.comment_store import CommentSaveObserver
from rpc_server.comments import (
    marker_comment_id,
    list_comments as comments_list_comments,
    render_comment_markers,
)
from rpc_server.ip_filter import validate_allowed_ips
from rpc_server.settings import load_settings, save_settings


def _report_server_command(message: str, error: bool = False) -> None:
    """Show command feedback even when the Report View is closed."""
    printer = FreeCAD.Console.PrintError if error else FreeCAD.Console.PrintMessage
    printer(message + "\n")
    try:
        FreeCADGui.getMainWindow().statusBar().showMessage(message, 15000)
    except Exception:
        # Console feedback remains available if the main window is closing.
        pass


def _persist_settings(settings: dict[str, Any]) -> bool:
    try:
        save_settings(settings)
    except Exception as exc:
        _report_server_command(f"Settings were not saved: {exc}", error=True)
        return False
    return True


class StartRPCServerCommand:
    def GetResources(self):
        return {"MenuText": "Start RPC Server", "ToolTip": "Start RPC Server"}

    def Activated(self, checked: int = 0) -> None:
        try:
            from . import rpc_server  # late import: avoids circular at module load
            msg = rpc_server.start_rpc_server()
        except Exception as exc:
            _report_server_command(f"RPC Server failed to start: {type(exc).__name__}: {exc}", error=True)
            return
        _report_server_command(msg)

    def IsActive(self):
        return True


class StopRPCServerCommand:
    def GetResources(self):
        return {"MenuText": "Stop RPC Server", "ToolTip": "Stop RPC Server"}

    def Activated(self, checked: int = 0) -> None:
        try:
            from . import rpc_server
            msg = rpc_server.stop_rpc_server()
        except Exception as exc:
            _report_server_command(f"RPC Server failed to stop: {type(exc).__name__}: {exc}", error=True)
            return
        _report_server_command(msg)

    def IsActive(self):
        return True


class ToggleRemoteConnectionsCommand:
    def GetResources(self):
        settings = load_settings()
        return {
            "MenuText": "Remote Connections",
            "ToolTip": "Enable or disable remote connections for the RPC server.",
            "Checkable": bool(settings.get("remote_enabled", False)),
        }

    def Activated(self, checked=0):
        from . import rpc_server
        settings = load_settings()
        settings["remote_enabled"] = bool(checked)
        if not _persist_settings(settings):
            return

        if settings["remote_enabled"]:
            allowed_ips = settings.get("allowed_ips", "127.0.0.1")
            FreeCAD.Console.PrintMessage(
                f"Remote connections enabled. Allowed IPs: {allowed_ips}\n"
            )
            if not settings.get("auth_token", ""):
                FreeCAD.Console.PrintWarning(
                    "Remote connections have no auth token configured — anyone on "
                    "an allowed IP can execute code in FreeCAD. Set one via "
                    "'Set Auth Token' in the FreeCAD MCP menu.\n"
                )
        else:
            FreeCAD.Console.PrintMessage("Remote connections disabled.\n")

        if rpc_server.rpc_server_instance:
            FreeCAD.Console.PrintMessage(
                "Restart the RPC server for changes to take effect.\n"
            )

    def IsActive(self):
        return True


class ConfigureAllowedIPsCommand:
    def GetResources(self):
        return {
            "MenuText": "Configure Allowed IPs",
            "ToolTip": "Set which IP addresses or subnets are allowed to connect to the RPC server.",
        }

    def Activated(self):
        from . import rpc_server
        settings = load_settings()
        current_ips = settings.get("allowed_ips", "127.0.0.1")
        text, ok = QtWidgets.QInputDialog.getText(
            None,
            "Allowed IP Addresses",
            "Enter allowed IP addresses or subnets (comma-separated):\n"
            "Examples: 127.0.0.1, 192.168.1.0/24, 10.0.0.5",
            QtWidgets.QLineEdit.Normal,
            current_ips,
        )
        if ok and text.strip():
            valid, errors = validate_allowed_ips(text.strip())
            if errors:
                QtWidgets.QMessageBox.warning(
                    None,
                    "Invalid IP Configuration",
                    "The following errors were found:\n\n"
                    + "\n".join(f"• {e}" for e in errors)
                    + ("\n\nOnly valid entries will be saved."
                       if valid else "\n\nNo valid entries found. Settings not changed."),
                )
            if not valid:
                FreeCAD.Console.PrintWarning("Allowed IPs not changed — no valid entries.\n")
                return
            normalised = ", ".join(valid)
            settings["allowed_ips"] = normalised
            if not _persist_settings(settings):
                return
            FreeCAD.Console.PrintMessage(
                f"Allowed IPs updated to: {normalised}\n"
            )
            if rpc_server.rpc_server_instance:
                FreeCAD.Console.PrintMessage(
                    "Restart the RPC server for changes to take effect.\n"
                )
        else:
            FreeCAD.Console.PrintMessage("Allowed IPs not changed.\n")

    def IsActive(self):
        return True


class SetAuthTokenCommand:
    def GetResources(self):
        return {
            "MenuText": "Set Auth Token",
            "ToolTip": "Set the shared-secret token clients must present to connect. Blank disables authentication.",
        }

    def Activated(self):
        from . import rpc_server
        settings = load_settings()
        current = settings.get("auth_token", "")
        text, ok = QtWidgets.QInputDialog.getText(
            None,
            "Auth Token",
            "Enter the auth token clients must present (leave blank to disable\n"
            "authentication). The MCP server passes it via --auth-token or the\n"
            "FREECAD_MCP_TOKEN environment variable.",
            QtWidgets.QLineEdit.Normal,
            current,
        )
        if not ok:
            FreeCAD.Console.PrintMessage("Auth token not changed.\n")
            return
        settings["auth_token"] = text.strip()
        if not _persist_settings(settings):
            return
        if settings["auth_token"]:
            FreeCAD.Console.PrintMessage("Auth token set — clients must authenticate.\n")
        else:
            FreeCAD.Console.PrintMessage("Auth token cleared — authentication disabled.\n")
        if rpc_server.rpc_server_instance:
            FreeCAD.Console.PrintMessage(
                "Restart the RPC server for changes to take effect.\n"
            )

    def IsActive(self):
        return True


class ToggleAutoStartCommand:
    def GetResources(self):
        settings = load_settings()
        return {
            "MenuText": "Auto-Start Server",
            "ToolTip": "Automatically start the RPC server when FreeCAD launches.",
            "Checkable": bool(settings.get("auto_start_rpc", False)),
        }

    def Activated(self, checked=0):
        settings = load_settings()
        settings["auto_start_rpc"] = bool(checked)
        if not _persist_settings(settings):
            return

        if settings["auto_start_rpc"]:
            FreeCAD.Console.PrintMessage(
                "MCP RPC server will start automatically on next FreeCAD launch.\n"
            )
        else:
            FreeCAD.Console.PrintMessage(
                "MCP RPC server auto-start disabled.\n"
            )

    def IsActive(self):
        return True


_pending_spatial_comment_observer = None


class _SpatialCommentSelectionObserver:
    def __init__(self, command: "AddSpatialCommentCommand") -> None:
        self.command = command
        self.document = FreeCAD.ActiveDocument

    def addSelection(self, *args: Any) -> None:
        FreeCADGui.Selection.removeObserver(self)
        global _pending_spatial_comment_observer
        _pending_spatial_comment_observer = None
        QtCore.QTimer.singleShot(0, self._show_for_original_document)

    def _show_for_original_document(self) -> None:
        if FreeCAD.ActiveDocument is self.document:
            self.command._show_comment_dialog()


class AddSpatialCommentCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Add Spatial Comment",
            "ToolTip": "Select geometry in the 3D view, then add MCP feedback for the LLM.",
        }

    def _dialog_parent(self) -> Any:
        return FreeCADGui.getMainWindow()

    def _get_comment_text(self, title: str = "Add Spatial Comment", initial_text: str = "") -> str | None:
        dialog = QtWidgets.QDialog(self._dialog_parent())
        dialog.setWindowTitle(title)
        dialog.setWindowModality(QtCore.Qt.WindowModal)
        dialog.setSizeGripEnabled(True)
        dialog.resize(420, 260)

        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(QtWidgets.QLabel("Comment:"))
        editor = QtWidgets.QPlainTextEdit(dialog)
        editor.setPlainText(initial_text)
        layout.addWidget(editor)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel,
            QtCore.Qt.Horizontal,
            dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec_() != QtWidgets.QDialog.Accepted:
            return None
        return editor.toPlainText().strip()

    def _show_comment_dialog(self) -> None:
        from .rpc_server import FreeCADRPC

        doc = FreeCAD.ActiveDocument
        if not doc:
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "Spatial Comment",
                "Open or create a document first.",
            )
            return
        text = self._get_comment_text()
        if not text:
            return
        result = FreeCADRPC()._create_spatial_comment_gui(
            doc.Name,
            {"text": text, "author": "user"},
        )
        if result.get("success"):
            FreeCAD.Console.PrintMessage(
                f"Spatial comment saved to {result.get('sidecar_path')}\n"
            )
        else:
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "Spatial Comment",
                result.get("error", "Unknown error"),
            )

    def Activated(self) -> None:
        doc = FreeCAD.ActiveDocument
        if not doc:
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "Spatial Comment",
                "Open or create a document first.",
            )
            return
        if FreeCADGui.Selection.getSelectionEx(doc.Name):
            self._show_comment_dialog()
            return

        global _pending_spatial_comment_observer
        if _pending_spatial_comment_observer is not None:
            FreeCADGui.Selection.removeObserver(_pending_spatial_comment_observer)
        _pending_spatial_comment_observer = _SpatialCommentSelectionObserver(self)
        FreeCADGui.Selection.addObserver(_pending_spatial_comment_observer)
        QtWidgets.QMessageBox.information(
            self._dialog_parent(),
            "Spatial Comment",
            "Select a face, edge, vertex, object, or picked point to add a spatial comment.",
        )

    def IsActive(self) -> bool:
        return FreeCAD.ActiveDocument is not None


class SyncSpatialCommentsCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Sync Spatial Comments",
            "ToolTip": "Sync MCP comment markers with the sidecar JSON.",
        }

    def Activated(self) -> None:
        doc = FreeCAD.ActiveDocument
        if doc:
            try:
                render_comment_markers(doc)
            except Exception as exc:
                _report_server_command(f"Could not sync comments: {exc}", error=True)

    def IsActive(self) -> bool:
        return FreeCAD.ActiveDocument is not None


class EditSpatialCommentCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Edit Spatial Comment",
            "ToolTip": "Edit the text of an unresolved MCP spatial comment.",
        }

    def _dialog_parent(self) -> Any:
        return FreeCADGui.getMainWindow()

    def _get_updated_comment_text(self, current_text: str) -> str | None:
        return AddSpatialCommentCommand()._get_comment_text("Edit Spatial Comment", current_text)

    def Activated(self) -> None:
        from .rpc_server import FreeCADRPC

        doc = FreeCAD.ActiveDocument
        if not doc:
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "Spatial Comments",
                "Open or create a document first.",
            )
            return

        comments = _read_spatial_comments(doc, {"include_resolved": False})
        if comments is None:
            return
        if not comments:
            QtWidgets.QMessageBox.information(
                self._dialog_parent(),
                "Spatial Comments",
                "No unresolved spatial comments to edit.",
            )
            return

        labels = [
            f"{c['id']} — [{c.get('status', 'open')}] {c.get('text', '')[:60]}"
            for c in comments
        ]
        selected_id = _selected_marker_comment_id()
        index = next((i for i, item in enumerate(comments) if item["id"] == selected_id), 0)
        label, ok = QtWidgets.QInputDialog.getItem(
            self._dialog_parent(), "Edit Spatial Comment", "Comment:", labels, index, False
        )
        if not ok:
            return
        comment_id = label.split(" — ", 1)[0]
        selected = next(c for c in comments if c["id"] == comment_id)
        new_text = self._get_updated_comment_text(selected.get("text", ""))
        if new_text is None:
            return
        if not new_text:
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "Spatial Comments",
                "Comment text cannot be empty.",
            )
            return
        if new_text == selected.get("text", ""):
            return

        result = FreeCADRPC()._update_spatial_comment_gui(
            doc.Name, comment_id, {"text": new_text}
        )
        if result.get("success"):
            FreeCAD.Console.PrintMessage(f"MCP spatial comment updated: {comment_id}\n")
        else:
            QtWidgets.QMessageBox.warning(
                self._dialog_parent(),
                "Spatial Comments",
                result.get("error", "Unknown error"),
            )

    def IsActive(self) -> bool:
        return FreeCAD.ActiveDocument is not None


def _read_spatial_comments(doc: Any, filters: dict[str, Any]) -> list[dict[str, Any]] | None:
    try:
        return comments_list_comments(doc, filters)
    except Exception as exc:
        _report_server_command(f"Could not read comments: {exc}", error=True)
        return None


def _confirm_spatial_comment_resolution(doc: Any, selected: dict[str, Any]) -> None:
    from .rpc_server import FreeCADRPC

    note = selected.get("resolution_note") or "No resolution note supplied."
    confirmed = QtWidgets.QMessageBox.question(
        FreeCADGui.getMainWindow(),
        "Confirm Resolution",
        f"Comment:\n{selected.get('text', '')}\n\n"
        f"Proposed resolution:\n{note}\n\nMark this comment resolved?",
    )
    if confirmed != QtWidgets.QMessageBox.Yes:
        return
    result = FreeCADRPC()._confirm_spatial_comment_resolution_gui(
        doc.Name, selected["id"]
    )
    if not result.get("success"):
        QtWidgets.QMessageBox.warning(
            FreeCADGui.getMainWindow(),
            "Spatial Comments",
            result.get("error", "Unknown error"),
        )


def _selected_marker_comment_id() -> str | None:
    selected = FreeCADGui.Selection.getSelection()
    if len(selected) == 1 and getattr(selected[0], "Document", None) is FreeCAD.ActiveDocument:
        return marker_comment_id(selected[0])
    return None


class DeleteSelectedSpatialCommentCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Delete Spatial Comment",
            "ToolTip": "Permanently remove the selected comment and its marker.",
        }

    def IsActive(self) -> bool:
        return _selected_marker_comment_id() is not None

    def Activated(self) -> None:
        from .rpc_server import FreeCADRPC

        doc = FreeCAD.ActiveDocument
        comment_id = _selected_marker_comment_id()
        if not doc or not comment_id:
            return
        if QtWidgets.QMessageBox.question(
            FreeCADGui.getMainWindow(), "Delete Spatial Comment",
            "Delete the selected comment from the comment file? This cannot be undone.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No,
        ) != QtWidgets.QMessageBox.Yes:
            return
        result = FreeCADRPC()._delete_spatial_comment_gui(doc.Name, comment_id)
        if not result.get("success"):
            _report_server_command(result["error"], error=True)


class ConfirmSpatialCommentResolutionCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Confirm Comment Resolution",
            "ToolTip": "Confirm a proposed MCP comment resolution.",
        }

    def Activated(self) -> None:
        doc = FreeCAD.ActiveDocument
        if not doc:
            return
        comments = _read_spatial_comments(doc, {"status": "resolution_proposed"})
        if comments is None:
            return
        if not comments:
            QtWidgets.QMessageBox.information(
                None, "Spatial Comments", "No proposed resolutions to confirm."
            )
            return
        labels = [f"{c['id']} — {c.get('text', '')[:60]}" for c in comments]
        label, ok = QtWidgets.QInputDialog.getItem(
            None, "Confirm Resolution", "Comment:", labels, 0, False
        )
        if not ok:
            return
        comment_id = label.split(" — ", 1)[0]
        selected = next(c for c in comments if c["id"] == comment_id)
        _confirm_spatial_comment_resolution(doc, selected)

    def IsActive(self) -> bool:
        return FreeCAD.ActiveDocument is not None


class ConfirmSelectedSpatialCommentResolutionCommand:
    def GetResources(self) -> dict[str, str]:
        return {
            "MenuText": "Confirm Comment Resolution",
            "ToolTip": "Confirm the proposed resolution for the selected MCP spatial comment marker.",
        }

    def Activated(self) -> None:
        doc = FreeCAD.ActiveDocument
        comment_id = _selected_marker_comment_id()
        if not doc or not comment_id:
            QtWidgets.QMessageBox.information(
                FreeCADGui.getMainWindow(),
                "Spatial Comments",
                "Select a spatial comment marker first.",
            )
            return

        comments = _read_spatial_comments(doc, {"include_resolved": True})
        if comments is None:
            return
        selected = next((c for c in comments if c.get("id") == comment_id), None)
        if not selected:
            QtWidgets.QMessageBox.warning(
                FreeCADGui.getMainWindow(),
                "Spatial Comments",
                f"Comment '{comment_id}' was not found in the sidecar.",
            )
            return
        if selected.get("status") != "resolution_proposed":
            QtWidgets.QMessageBox.information(
                FreeCADGui.getMainWindow(),
                "Spatial Comments",
                "Only comments with a proposed resolution can be confirmed.",
            )
            return

        _confirm_spatial_comment_resolution(doc, selected)

    def IsActive(self) -> bool:
        return (
            FreeCAD.ActiveDocument is not None
            and _selected_marker_comment_id() is not None
        )


# An annotation can disappear during undo, group removal, or a cancelled edit.
# Only an explicit comment command may delete the corresponding sidecar entry.
_spatial_comment_observer = CommentSaveObserver()
FreeCAD.addDocumentObserver(_spatial_comment_observer)


def register_commands() -> None:
    FreeCADGui.addCommand("Start_RPC_Server", StartRPCServerCommand())
    FreeCADGui.addCommand("Stop_RPC_Server", StopRPCServerCommand())
    FreeCADGui.addCommand("Toggle_Auto_Start", ToggleAutoStartCommand())
    FreeCADGui.addCommand("Toggle_Remote_Connections", ToggleRemoteConnectionsCommand())
    FreeCADGui.addCommand("Configure_Allowed_IPs", ConfigureAllowedIPsCommand())
    FreeCADGui.addCommand("Set_Auth_Token", SetAuthTokenCommand())
    FreeCADGui.addCommand("Add_Spatial_Comment", AddSpatialCommentCommand())
    FreeCADGui.addCommand("Edit_Spatial_Comment", EditSpatialCommentCommand())
    FreeCADGui.addCommand("Sync_Spatial_Comments", SyncSpatialCommentsCommand())
    FreeCADGui.addCommand(
        "Confirm_Spatial_Comment_Resolution",
        ConfirmSpatialCommentResolutionCommand(),
    )
    FreeCADGui.addCommand(
        "Confirm_Selected_Spatial_Comment_Resolution",
        ConfirmSelectedSpatialCommentResolutionCommand(),
    )
    FreeCADGui.addCommand("Delete_Selected_Spatial_Comment", DeleteSelectedSpatialCommentCommand())


def schedule_toggle_sync() -> None:
    """Compatibility no-op; toggle state is initialized by ``GetResources``.

    FreeCAD treats the presence of the ``Checkable`` resource as making an
    action checkable and uses its boolean value as the action's initial checked
    state. Loading the saved setting in ``GetResources`` therefore avoids any
    delayed QAction lookup or workbench activation at startup.
    """
