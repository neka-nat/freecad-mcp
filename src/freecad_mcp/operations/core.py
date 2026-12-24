import logging
from typing import Any

from mcp.types import ImageContent

from ..freecad_client import FreeCADConnection
from ..responses import (
    ErrorResponse,
    ToolResponse,
    add_screenshot_if_available,
    error_response,
    json_response,
    text_response,
)
from ..version import addon_version_warning, is_missing_method_fault


logger = logging.getLogger("FreeCADMCPserver")


def _failure(message: str, details: dict[str, Any]) -> ErrorResponse:
    """Preserve task IDs and mutation outcomes across the MCP boundary."""
    if not any(key in details for key in ("task_id", "mutation_outcome", "code", "remaining_objects")):
        return error_response(message)
    return ErrorResponse([*error_response(message), *json_response(details)])


def get_task_status_operation(freecad: FreeCADConnection, task_id: str | None = None) -> ToolResponse:
    try:
        result = freecad.get_task_status(task_id)
        if not result.get("success"):
            return _failure(result.get("error", "Task status unavailable"), result)
        return json_response(result)
    except Exception as exc:
        return error_response(f"Failed to get GUI task status: {exc}")


def _optional_screenshot(
    freecad: FreeCADConnection, view_name: str, doc_name: str | None = None,
) -> str | None:
    """A failed optional image must not turn a completed edit into a failure."""
    try:
        if doc_name is None:
            return freecad.get_active_screenshot(view_name)
        return freecad.get_active_screenshot(view_name, doc_name=doc_name)
    except Exception as exc:
        logger.warning("Optional screenshot unavailable: %s", exc)
        return None


def create_document_operation(freecad: FreeCADConnection, name: str) -> ToolResponse:
    try:
        res = freecad.create_document(name)
        if res["success"]:
            return text_response(f"Document '{res['document_name']}' created successfully")
        return _failure(f"Failed to create document: {res['error']}", res)
    except Exception as e:
        logger.error(f"Failed to create document: {str(e)}")
        return error_response(f"Failed to create document: {str(e)}")


def create_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_type: str,
    obj_name: str,
    analysis_name: str | None = None,
    obj_properties: dict[str, Any] | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        obj_data = {
            "Name": obj_name,
            "Type": obj_type,
            "Properties": obj_properties or {},
            "Analysis": analysis_name,
        }
        res = freecad.create_object(doc_name, obj_data)
        if res["success"]:
            response = text_response(f"Object '{res['object_name']}' created successfully")
        else:
            return _failure(f"Failed to create object: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create object: {str(e)}")
        return error_response(f"Failed to create object: {str(e)}")


def edit_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    obj_properties: dict[str, Any],
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.edit_object(doc_name, obj_name, {"Properties": obj_properties})
        if res["success"]:
            response = text_response(f"Object '{res['object_name']}' edited successfully")
        else:
            return _failure(f"Failed to edit object: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to edit object: {str(e)}")
        return error_response(f"Failed to edit object: {str(e)}")


def delete_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.delete_object(doc_name, obj_name)
        if res["success"]:
            response = text_response(f"Object '{res['object_name']}' deleted successfully")
        else:
            return _failure(f"Failed to delete object: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to delete object: {str(e)}")
        return error_response(f"Failed to delete object: {str(e)}")


def execute_code_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    code: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
    timeout: float | None = None,
    rollback: bool = False,
) -> ToolResponse:
    try:
        res = freecad.execute_code(code, timeout, rollback) if rollback else freecad.execute_code(code, timeout)
        if res["success"]:
            response = text_response(f"Code executed successfully: {res['message']}")
            # Only attempt screenshot when code completed and screenshots are wanted.
            # Skipping on failure avoids a second hanging call while the worker thread
            # may still be running.
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name)
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        message = f"Failed to execute code: {res['error']}"
        if res.get("mutation_outcome") == "rolled_back":
            message += "\nUndo-recorded document changes were rolled back. Python state, files and view settings are not restored."
        elif res.get("mutation_outcome") == "cleanup_incomplete":
            message += "\nRollback incomplete: " + "; ".join(res.get("cleanup_errors", []))
        if res.get("output"):
            message += "\nOutput before failure:\n" + res["output"]
        return _failure(message, res)
    except Exception as e:
        logger.error(f"Failed to execute code: {str(e)}")
        return error_response(f"Failed to execute code: {str(e)}")


def execute_code_async_operation(
    freecad: FreeCADConnection,
    code: str,
) -> ToolResponse:
    try:
        res = freecad.execute_code_async(code)
        if res["success"]:
            job_id = res.get("job_id", "")
            if not job_id:
                return text_response(
                    "Code execution started in background.\n"
                    "This addon does not report job IDs; use get_object to poll "
                    "a document status object and inspect FreeCAD's Report View for errors."
                )
            return text_response(
                f"Code execution started in background (job_id: {job_id}).\n"
                f"Poll get_async_status(job_id=\"{job_id}\") for state, error "
                "and traceback. "
                "FreeCAD's Report View shows printed output when done."
            )
        return _failure(f"Failed to start async execution: {res.get('error', 'unknown')}", res)
    except Exception as e:
        logger.error(f"Failed to start async code execution: {str(e)}")
        return error_response(f"Failed to start async code execution: {str(e)}")


def format_headless_result(res: dict) -> str:
    if res.get("success"):
        text = "Headless FreeCAD script finished (exit 0)."
    else:
        text = f"Headless FreeCAD script FAILED: {res.get('error', 'unknown error')}"
    if res.get("output"):
        text += "\nOutput:\n" + str(res["output"]).rstrip()
    if res.get("success"):
        text += (
            "\nIf the script updated an open file, use reload_document only when the GUI "
            "has no unsaved edits. Otherwise preserve those edits separately and review both copies."
        )
    return text


def execute_code_headless_operation(
    command: list[str] | None, code: str, timeout: float
) -> ToolResponse:
    from ..headless import run_headless

    try:
        res = run_headless(code, timeout, command)
        if not res.get("success"):
            return _failure(format_headless_result(res), res)
        return text_response(format_headless_result(res))
    except Exception as e:
        logger.error(f"Failed to run headless code: {str(e)}")
        return error_response(f"Failed to run headless code: {str(e)}")


def get_async_status_operation(
    freecad: FreeCADConnection, job_id: str = ""
) -> ToolResponse:
    try:
        res = freecad.get_async_status(job_id)
        if not res.get("success"):
            return _failure(f"Failed to get async status: {res.get('error', 'unknown')}", res)
        job = res.get("job")
        if job is None:
            return json_response(res.get("jobs", []))
        text = f"Async job {job['id']}: {job.get('state', 'unknown')}"
        if job.get("error"):
            text += f"\nError: {job['error']}"
        if job.get("traceback"):
            text += f"\n{job['traceback']}"
        if job.get("mutation_outcome"):
            text += f"\nMutation outcome: {job['mutation_outcome']}"
        return text_response(text)
    except Exception as e:
        logger.error(f"Failed to get async status: {str(e)}")
        return error_response(f"Failed to get async status: {str(e)}")


def get_view_operation(
    freecad: FreeCADConnection,
    view_name: str,
    width: int | None = None,
    height: int | None = None,
    focus_object: str | None = None,
) -> ToolResponse:
    try:
        screenshot = freecad.get_active_screenshot(view_name, width, height, focus_object)
        if screenshot is not None:
            return [ImageContent(type="image", data=screenshot, mimeType="image/png")]
        return error_response("Cannot get screenshot in the current view type (such as TechDraw or Spreadsheet)")
    except Exception as e:
        logger.error(f"Failed to get view: {str(e)}")
        return error_response(f"Failed to get view: {str(e)}")


def insert_part_from_library_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    relative_path: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.insert_part_from_library(relative_path)
        if res["success"]:
            response = text_response(f"Part inserted from library: {res['message']}")
        else:
            return _failure(f"Failed to insert part from library: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to insert part from library: {str(e)}")
        return error_response(f"Failed to insert part from library: {str(e)}")


def get_objects_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        response = json_response(freecad.get_objects(doc_name))
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to get objects: {str(e)}")
        return error_response(f"Failed to get objects: {str(e)}")


def get_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        response = json_response(freecad.get_object(doc_name, obj_name))
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to get object: {str(e)}")
        return error_response(f"Failed to get object: {str(e)}")


def get_parts_list_operation(freecad: FreeCADConnection) -> ToolResponse:
    try:
        parts = freecad.get_parts_list()
    except Exception as e:
        logger.error(f"Failed to get parts list: {str(e)}")
        return error_response(f"Failed to get parts list: {str(e)}")
    if parts:
        return json_response(parts)
    return text_response("No parts found in the parts library. You must add parts_library addon.")


def list_documents_operation(freecad: FreeCADConnection) -> ToolResponse:
    try:
        return json_response(freecad.list_documents())
    except Exception as exc:
        logger.error("Failed to list documents: %s", exc)
        return error_response(f"Failed to list documents: {exc}")


def create_spatial_comment_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    text: str,
    anchor: dict[str, Any] | None = None,
    kind: str = "edit_request",
    author: str = "user",
    thread_id: str | None = None,
    capture_thumbnail: bool = False,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        data = {"text": text, "anchor": anchor, "kind": kind, "author": author}
        if thread_id:
            data["thread_id"] = thread_id
        res = freecad.create_spatial_comment(doc_name, data)
        if not res.get("success"):
            return ErrorResponse(json_response(res))
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = (
            _optional_screenshot(freecad, view_name, doc_name)
            if (capture_thumbnail or not skip_screenshot)
            else None
        )
        if capture_thumbnail and res.get("comment", {}).get("id"):
            # Creation has already committed. A failed optional update must not
            # invite a retry that creates a second comment.
            res = dict(res, thumbnail_saved=False)
            if screenshot:
                try:
                    update = freecad.update_spatial_comment(
                        doc_name, res["comment"]["id"], {"thumbnail_png_base64": screenshot}
                    )
                    res["thumbnail_saved"] = bool(update.get("success"))
                    if not res["thumbnail_saved"]:
                        res["thumbnail_error"] = update
                except Exception as exc:
                    res["thumbnail_error"] = str(exc)
        response = json_response(res)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create spatial comment: {str(e)}")
        return error_response(f"Failed to create spatial comment: {str(e)}")


def list_spatial_comments_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    status: str | None = None,
    object_name: str | None = None,
    include_resolved: bool = False,
    thread_id: str | None = None,
) -> ToolResponse:
    try:
        filters: dict[str, Any] = {"include_resolved": include_resolved}
        if status:
            filters["status"] = status
        if object_name:
            filters["object_name"] = object_name
        if thread_id:
            filters["thread_id"] = thread_id
        res = freecad.list_spatial_comments(doc_name, filters)
        response = json_response(res)
        return response if res.get("success") else ErrorResponse(response)
    except Exception as e:
        logger.error(f"Failed to list spatial comments: {str(e)}")
        return error_response(f"Failed to list spatial comments: {str(e)}")


def propose_spatial_comment_resolution_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    comment_id: str,
    resolution_note: str,
) -> ToolResponse:
    try:
        res = freecad.update_spatial_comment(
            doc_name,
            comment_id,
            {"status": "resolution_proposed", "resolution_note": resolution_note},
        )
        response = json_response(res)
        return response if res.get("success") else ErrorResponse(response)
    except Exception as e:
        logger.error(f"Failed to propose spatial comment resolution: {str(e)}")
        return error_response(f"Failed to propose spatial comment resolution: {str(e)}")


def delete_spatial_comment_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    comment_id: str,
) -> ToolResponse:
    try:
        res = freecad.delete_spatial_comment(doc_name, comment_id)
        response = json_response(res)
        return response if res.get("success") else ErrorResponse(response)
    except Exception as e:
        logger.error(f"Failed to delete spatial comment: {str(e)}")
        return error_response(f"Failed to delete spatial comment: {str(e)}")


def get_current_selection_anchor_operation(
    freecad: FreeCADConnection, doc_name: str
) -> ToolResponse:
    try:
        res = freecad.get_current_selection_anchor(doc_name)
        response = json_response(res)
        return response if res.get("success") else ErrorResponse(response)
    except Exception as e:
        logger.error(f"Failed to get current selection anchor: {str(e)}")
        return error_response(f"Failed to get current selection anchor: {str(e)}")


def get_rpc_status_operation(freecad: FreeCADConnection) -> ToolResponse:
    """Get bridge health through the GUI-independent RPC status method."""
    try:
        status = freecad.get_rpc_status()
        if isinstance(status, dict):
            status["version_check"] = addon_version_warning(status) or "ok"
        return json_response(status)
    except Exception as e:
        if is_missing_method_fault(e):
            return error_response(addon_version_warning(None))
        logger.error(f"Failed to get RPC status: {str(e)}")
        return error_response(f"Failed to get RPC status: {str(e)}")


def _describe_loads(loads: list[dict[str, Any]] | None) -> str:
    if loads is None:
        return " Applied loads unavailable: update the FreeCAD addon and verify the inputs."
    if not loads:
        return " No force, pressure or fixed constraints were reported."
    parts = []
    for load in loads:
        where = ", ".join(load.get("references", [])) or "no face"
        if load["kind"] == "force":
            parts.append(f"{load['name']} = {load['newtons']:.6g} N on {where}, direction {load['direction']} ({load['direction_from']})")
        elif load["kind"] == "pressure":
            parts.append(f"{load['name']} = {load['megapascals']:.6g} MPa on {where}")
        else:
            parts.append(f"{load['name']} fixed on {where}")
    note = (" Check these loads: native FreeCAD unitless Force values use millinewtons; set Force with its unit, e.g. '1000 N'."
            if any(load["kind"] == "force" for load in loads) else "")
    return " Loads applied: " + "; ".join(parts) + "." + note


def run_fem_analysis_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    analysis_name: str,
    timeout: int = 600,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.run_fem_analysis(doc_name, analysis_name, timeout)
        if res.get("success"):
            def fmt(v, unit):
                return f"{v:.4g} {unit}" if isinstance(v, (int, float)) else f"unavailable ({unit})"
            loads = res.get("applied_loads")
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            response = json_response({
                "summary": (
                    f"FEM analysis '{analysis_name}' solved. "
                    f"max von Mises = {fmt(res.get('max_von_mises_MPa'), 'MPa')}, "
                    f"max displacement = {fmt(res.get('max_displacement_mm'), 'mm')} "
                    f"({res.get('node_count')} nodes)."
                    + _describe_loads(loads)
                ),
                **res,
                "applied_loads": loads,
            })
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"FEM analysis '{analysis_name}' failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to run FEM analysis: {str(e)}")
        return error_response(f"Failed to run FEM analysis: {str(e)}")


def reload_document_operation(
    freecad: FreeCADConnection,
    doc_name: str,
) -> ToolResponse:
    """Close and re-open a document so the GUI picks up external file
    changes (e.g. headless edits via `freecadcmd`).
    """
    try:
        res = freecad.reload_document(doc_name)
        if res.get("success"):
            name = res.get("document_name", doc_name)
            if name == doc_name:
                return text_response(f"Document '{doc_name}' reloaded from disk.")
            return text_response(
                f"Document '{doc_name}' was reopened by FreeCAD as '{name}'."
                f" Use '{name}' in later calls."
            )
        return _failure(f"Failed to reload document: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to reload document: {str(e)}")
        return error_response(f"Failed to reload document: {str(e)}")
