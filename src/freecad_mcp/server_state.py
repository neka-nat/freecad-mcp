from dataclasses import dataclass, field
from pathlib import Path
import threading

from .freecad_client import FreeCADConnection


@dataclass
class ServerState:
    only_text_feedback: bool = False
    restricted_mode: bool = False
    rpc_host: str = "localhost"
    auth_token: str | None = None
    freecad_connection: FreeCADConnection | None = None
    freecadcmd: list[str] | None = None  # headless FreeCAD command; None = auto-detect
    version_notice: str | None = None  # addon version warning not yet shown in a tool reply
    last_version_notice: str | None = None
    feedback_path: Path | None = None  # None = default_feedback_path()
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    connection_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
