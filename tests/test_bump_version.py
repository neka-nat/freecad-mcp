"""Release updates must preserve addon metadata and reject partial edits."""

from datetime import date
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "bump_version.py"
spec = importlib.util.spec_from_file_location("bump_version", SCRIPT)
assert spec is not None and spec.loader is not None
bump = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bump)

XML = '''<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<package format="1" xmlns="https://wiki.freecad.org/Package_Metadata">
  <version>1.2.3</version>
  <date>2025-01-02</date>
  <!-- Keep the workbench loader instructions. -->
  <description>Control FreeCAD — MCP</description>
</package>
'''


@pytest.fixture
def metadata(tmp_path: Path) -> Path:
    path = tmp_path / "addon" / "FreeCADMCP" / "package.xml"
    path.parent.mkdir(parents=True)
    path.write_text(XML, encoding="utf-8")
    return path


@pytest.fixture
def root_metadata(tmp_path: Path) -> Path:
    path = tmp_path / "package.xml"
    path.write_text(XML.replace("loader instructions", "Addon Manager path"), encoding="utf-8")
    return path


@pytest.fixture
def registry(tmp_path: Path) -> Path:
    path = tmp_path / "server.json"
    path.write_text(json.dumps({
        "version": "1.2.3",
        "packages": [
            {"identifier": "freecad-mcp", "version": "1.2.3"},
            {"identifier": "unrelated", "version": "3.0.0"},
        ],
    }), encoding="utf-8")
    return path


def test_bump_preserves_unrelated_metadata(metadata: Path) -> None:
    before_mode = metadata.stat().st_mode
    assert bump.bump_version(metadata, "1.2.4", date(2026, 10, 13)) == "1.2.3"
    assert metadata.read_text(encoding="utf-8") == XML.replace(
        "1.2.3", "1.2.4"
    ).replace("2025-01-02", "2026-10-13")
    assert bump.read_version(metadata) == "1.2.4"
    assert metadata.stat().st_mode == before_mode


def test_repeating_version_does_not_change_date_or_file(metadata: Path) -> None:
    before = metadata.stat().st_mtime_ns
    bump.bump_version(metadata, "1.2.3", date(2026, 10, 13))
    assert metadata.read_text(encoding="utf-8") == XML
    assert metadata.stat().st_mtime_ns == before


@pytest.mark.parametrize("version", ["v1.2.4", "01.2.4", "1.2", "1.2.4rc1", "<x>", "1.2.2"])
def test_invalid_or_older_version_leaves_file_untouched(metadata: Path, version: str) -> None:
    with pytest.raises(ValueError):
        bump.bump_version(metadata, version, date(2026, 10, 13))
    assert metadata.read_text(encoding="utf-8") == XML


@pytest.mark.parametrize("dates", ["", "<date>2025-01-02</date>" * 2])
def test_bad_date_field_does_not_partially_update_version(metadata: Path, dates: str) -> None:
    text = XML.replace("<date>2025-01-02</date>", dates)
    metadata.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one <date>"):
        bump.bump_version(metadata, "1.2.4", date(2026, 10, 13))
    assert metadata.read_text(encoding="utf-8") == text


def test_failed_replace_keeps_original_and_cleans_temporary(
    metadata: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_replace(self: Path, target: Path) -> None:
        raise OSError("replacement failed")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="replacement failed"):
        bump.bump_version(metadata, "1.2.4", date(2026, 10, 13))
    assert metadata.read_text(encoding="utf-8") == XML
    assert list(metadata.parent.iterdir()) == [metadata]


def test_check_rejects_installed_version_mismatch(
    metadata: Path, root_metadata: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(bump, "METADATA", metadata)
    monkeypatch.setattr(bump, "ROOT_METADATA", root_metadata)
    monkeypatch.setattr(bump, "installed_version", lambda name: "1.2.2")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "--check"])
    with pytest.raises(SystemExit) as error:
        bump.main()
    assert error.value.code == 1
    assert "Installed version 1.2.2 != package.xml version 1.2.3" in capsys.readouterr().err
    assert metadata.read_text(encoding="utf-8") == XML


def test_bump_cli_works_outside_checkout(
    tmp_path: Path, metadata: Path, root_metadata: Path, registry: Path,
) -> None:
    script = tmp_path / "scripts" / SCRIPT.name
    script.parent.mkdir()
    script.write_bytes(SCRIPT.read_bytes())
    result = subprocess.run(
        [sys.executable, str(script), "1.2.4"],
        cwd=tmp_path.parent, capture_output=True, text=True, check=True,
    )
    assert "1.2.3 -> 1.2.4" in result.stdout
    assert bump.read_version(metadata) == bump.read_version(root_metadata) == "1.2.4"
    bump.check_registry(registry, "1.2.4")


def test_release_syncs_root_addon_manager_manifest(
    metadata: Path, root_metadata: Path, registry: Path,
) -> None:
    paths = [metadata, root_metadata, registry]
    assert not metadata.samefile(root_metadata)
    old = {p: p.read_bytes() for p in paths}
    assert bump.bump_release(
        metadata, registry, "1.2.4", date(2026, 11, 16), root_metadata=root_metadata,
    ) == "1.2.3"
    for path in (metadata, root_metadata):
        assert path.read_bytes() == old[path].replace(
            b"1.2.3", b"1.2.4"
        ).replace(b"2025-01-02", b"2026-11-16")
    bump.check_registry(registry, "1.2.4")
    assert json.loads(registry.read_text())["packages"][1]["version"] == "3.0.0"

    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}
    bump.bump_release(metadata, registry, "1.2.4", date(2026, 12, 17), root_metadata=root_metadata)
    assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}


@pytest.mark.parametrize("problem", [
    "missing", "malformed", "missing_date", "invalid_date", "wrong_date", "version", "registry", "bad_json",
])
def test_invalid_release_fails_check_and_bump_before_first_write(
    metadata: Path, root_metadata: Path, registry: Path, problem: str,
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    if problem == "missing":
        root_metadata.unlink()
    elif problem == "malformed":
        root_metadata.write_text("<package>")
    elif problem == "missing_date":
        root_metadata.write_text(XML.replace("<date>2025-01-02</date>", ""), encoding="utf-8")
    elif problem == "invalid_date":
        root_metadata.write_text(XML.replace("2025-01-02", "2025-02-30"), encoding="utf-8")
    elif problem == "wrong_date":
        root_metadata.write_text(XML.replace("2025-01-02", "2024-01-01"), encoding="utf-8")
    elif problem == "version":
        root_metadata.write_text(XML.replace("1.2.3", "1.2.4"), encoding="utf-8")
    elif problem == "registry":
        data = json.loads(registry.read_text())
        data["packages"][0]["version"] = "1.2.2"
        registry.write_text(json.dumps(data))
    else:
        registry.write_text("{")

    monkeypatch.setattr(bump, "METADATA", metadata)
    monkeypatch.setattr(bump, "ROOT_METADATA", root_metadata)
    monkeypatch.setattr(bump, "REGISTRY", registry)
    monkeypatch.setattr(bump, "installed_version", lambda name: "1.2.3")
    monkeypatch.setattr(bump, "atomic_write", lambda path, text: pytest.fail(f"Replaced {path}"))
    for arg in ("--check", "1.2.4"):
        monkeypatch.setattr(sys, "argv", [str(SCRIPT), arg])
        with pytest.raises(SystemExit) as exc:
            bump.main()
        assert exc.value.code == 1
        err = capsys.readouterr().err
        assert err
        if problem == "registry":
            assert "Registry versions" in err


@pytest.mark.parametrize("fail_at", [0, 1, 2])
def test_failed_release_restores_every_replaced_file(
    metadata: Path, root_metadata: Path, registry: Path, fail_at: int, monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = [metadata, root_metadata, registry]
    root_metadata.write_bytes(root_metadata.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    before = {p: p.read_bytes() for p in paths}
    replace = Path.replace

    def fail_replace(self: Path, target: Path) -> Path:
        if target == paths[fail_at]:
            raise OSError("cannot replace")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="cannot replace"):
        bump.bump_release(metadata, registry, "1.2.4", date(2026, 11, 16), root_metadata=root_metadata)
    assert {p: p.read_bytes() for p in paths} == before
    assert set(metadata.parent.iterdir()) == {metadata}
    assert set(root_metadata.parent.iterdir()) == {root_metadata, registry, metadata.parents[1]}


def test_failed_rollback_still_attempts_other_files(
    metadata: Path, root_metadata: Path, registry: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    write = bump.atomic_write
    original = metadata.read_bytes()

    def fail_write(path: Path, text: str) -> None:
        if path == registry or (path == root_metadata and "1.2.3" in text):
            raise OSError("write failed")
        write(path, text)

    monkeypatch.setattr(bump, "atomic_write", fail_write)
    with pytest.raises(OSError, match="Could not restore") as exc:
        bump.bump_release(metadata, registry, "1.2.4", date(2026, 11, 16), root_metadata=root_metadata)
    assert str(root_metadata) in str(exc.value)
    assert metadata.read_bytes() == original
    assert bump.read_version(root_metadata) == "1.2.4"


def test_addon_manager_and_manual_install_find_the_same_workbench() -> None:
    for path in (bump.METADATA, bump.ROOT_METADATA):
        workbench = ET.parse(path).find("{*}content/{*}workbench")
        assert workbench is not None
        assert workbench.findtext("{*}classname") == "FreeCADMCPAddonWorkbench"
        folder = workbench.findtext("{*}subdirectory")
        assert folder
        assert (path.parent / folder / "InitGui.py").samefile(bump.METADATA.parent / "InitGui.py")


def test_rejects_aliased_manifests(metadata: Path, registry: Path) -> None:
    with pytest.raises(ValueError, match="separate files"):
        bump.bump_release(metadata, registry, "1.2.4", date(2026, 11, 16), root_metadata=metadata)
    assert metadata.read_text(encoding="utf-8") == XML
