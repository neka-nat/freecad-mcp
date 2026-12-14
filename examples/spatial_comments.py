"""Smoke test for FreeCAD MCP spatial comments.

Prereqs:
- FreeCAD is running with the FreeCADMCP addon loaded.
- RPC server is started from the FreeCAD MCP toolbar or auto-start is enabled.
"""

import os
import xmlrpc.client

token = os.environ.get("FREECAD_MCP_TOKEN")
headers = [("Authorization", f"Bearer {token}")] if token else []
server = xmlrpc.client.ServerProxy("http://localhost:9875", allow_none=True, headers=headers)

# Always use a fresh document. FreeCAD may adjust names to avoid collisions.
document = server.create_document("MCPSpatialComments")
if not document.get("success"):
    raise RuntimeError(document)
doc = document["document_name"]
box = server.create_object(
    doc,
    {
        "Name": "Body",
        "Type": "Part::Box",
        "Properties": {"Length": 20, "Width": 10, "Height": 10},
    },
)
if not box.get("success"):
    raise RuntimeError(box)

comment = server.create_spatial_comment(
    doc,
    {
        "text": "Make the top face more oval.",
        "kind": "edit_request",
        "author": "user",
        "anchor": {
            "type": "subelement",
            "object_name": box["object_name"],
            "subelement": "Face6",
            "position": {"x": 10, "y": 5, "z": 10},
        },
    },
)
if not comment.get("success"):
    raise RuntimeError(comment)
print(server.list_spatial_comments(doc, {}))
proposal = server.update_spatial_comment(
    doc,
    comment["comment"]["id"],
    {
        "status": "resolution_proposed",
        "resolution_note": "Example proposal for review in the FreeCAD workbench.",
    },
)
if not proposal.get("success"):
    raise RuntimeError(proposal)
print("Use Confirm Comment Resolution in FreeCAD after reviewing the proposal.")
