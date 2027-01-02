import os as _os
import sys as _sys

import FreeCAD
import FreeCADGui as Gui
from PySide import QtCore

try:
    _addon_dir = _os.path.dirname(_os.path.abspath(__file__))
except NameError:
    import inspect as _inspect

    _addon_dir = _os.path.dirname(
        _os.path.abspath(_inspect.getfile(_inspect.currentframe()))
    )
if _addon_dir not in _sys.path:
    _sys.path.insert(0, _addon_dir)

try:
    _WorkbenchBase = Workbench
except NameError:
    _WorkbenchBase = Gui.Workbench


class FreeCADMCPAddonWorkbench(_WorkbenchBase):
    MenuText = "MCP Addon"
    ToolTip = "Addon for MCP Communication"

    def Initialize(self):
        from rpc_server import rpc_server  # noqa: F401

        commands = [
            "Start_RPC_Server",
            "Stop_RPC_Server",
            "Toggle_Auto_Start",
            "Toggle_Remote_Connections",
            "Configure_Allowed_IPs",
            "Set_Auth_Token",
        ]
        comment_commands = [
            "Add_Spatial_Comment",
            "Edit_Spatial_Comment",
            "Sync_Spatial_Comments",
            "Confirm_Spatial_Comment_Resolution",
        ]
        self.appendToolbar("FreeCAD MCP", commands)
        self.appendToolbar("Spatial Comments", comment_commands)
        self.appendMenu("FreeCAD MCP", commands + ["Separator"] + comment_commands)

    def Activated(self):
        pass

    def Deactivated(self):
        pass

    def ContextMenu(self, recipient: str) -> None:
        from rpc_server.commands import _selected_marker_comment_id

        if recipient == "Tree" and _selected_marker_comment_id() is not None:
            self.appendContextMenu(
                "Spatial Comment",
                ["Edit_Spatial_Comment", "Confirm_Selected_Spatial_Comment_Resolution",
                 "Delete_Selected_Spatial_Comment"],
            )

    def GetClassName(self):
        return "Gui::PythonWorkbench"


Gui.addWorkbench(FreeCADMCPAddonWorkbench())


def _auto_start_mcp():
    try:
        from rpc_server import rpc_server
        from rpc_server.settings import auto_start_requested

        settings = rpc_server.load_settings()
        if not auto_start_requested(settings):
            return

        msg = rpc_server.start_rpc_server()
        FreeCAD.Console.PrintMessage(f"[MCP] Auto-start: {msg}\n")
    except Exception as e:
        FreeCAD.Console.PrintWarning(f"[MCP] Auto-start failed: {e}\n")


QtCore.QTimer.singleShot(0, _auto_start_mcp)
