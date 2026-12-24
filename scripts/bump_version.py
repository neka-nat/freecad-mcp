"""Update or verify the addon, Addon Manager and registry release metadata."""

import argparse
import json
from datetime import date
from importlib.metadata import PackageNotFoundError, version as installed_version
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
METADATA = ROOT / "addon" / "FreeCADMCP" / "package.xml"
ROOT_METADATA = ROOT / "package.xml"
REGISTRY = ROOT / "server.json"
NAMESPACE = "{https://wiki.freecad.org/Package_Metadata}"
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


def release_fields(path: Path, text: str) -> tuple[str, str]:
    """Require exactly one version and release date in a manifest."""
    root = ET.fromstring(text)
    for tag in ("version", "date"):
        if len(root.findall(NAMESPACE + tag)) != 1:
            raise ValueError(f"Expected exactly one <{tag}> in {path}")
    version = (root.findtext(NAMESPACE + "version") or "").strip()
    day = (root.findtext(NAMESPACE + "date") or "").strip()
    if not VERSION.fullmatch(version):
        raise ValueError(f"Invalid release version in {path}")
    try:
        parsed = date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError(f"Invalid release date in {path}") from exc
    if parsed.isoformat() != day:
        raise ValueError(f"Expected a YYYY-MM-DD release date in {path}")
    return version, day


def read_version(path: Path) -> str:
    return release_fields(path, path.read_text(encoding="utf-8"))[0]


def check_manifests(metadata: Path, root_metadata: Path) -> tuple[str, dict[Path, str]]:
    """Read both files once and retain their exact text for recovery."""
    if metadata.samefile(root_metadata):
        raise ValueError("The addon and root manifests must be separate files")
    originals = {p: p.read_bytes().decode("utf-8") for p in (metadata, root_metadata)}
    addon = release_fields(metadata, originals[metadata])
    manager = release_fields(root_metadata, originals[root_metadata])
    if manager != addon:
        raise ValueError(f"Root package.xml version/date {manager} != addon version/date {addon}")
    return addon[0], originals


def registry_metadata(path: Path, text: str, expected: str) -> dict:
    """Validate the published entry before checking or updating a release."""
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("packages"), list):
        raise ValueError(f"Invalid registry metadata in {path}")
    if not all(isinstance(p, dict) for p in data["packages"]):
        raise ValueError(f"Invalid package entry in {path}")
    packages = [p for p in data["packages"] if p.get("identifier") == "freecad-mcp"]
    if not packages:
        raise ValueError(f"Missing freecad-mcp package in {path}")
    versions = [data.get("version"), *(p.get("version") for p in packages)]
    if any(value != expected for value in versions):
        raise ValueError(f"Registry versions {versions} != package.xml version {expected}")
    return data


def check_registry(path: Path, expected: str) -> None:
    registry_metadata(path, path.read_text(encoding="utf-8"), expected)


def atomic_write(path: Path, text: str) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="", dir=path.parent, delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
        temporary.chmod(path.stat().st_mode)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def updated_manifest(
    path: Path, text: str, old_version: str, new_version: str, release_date: date,
) -> str:
    """Keep comments, formatting and each workbench's own subdirectory."""
    if not VERSION.fullmatch(new_version):
        raise ValueError("Use a release version in X.Y.Z format, without a v prefix")
    if new_version == old_version:
        return text
    if tuple(map(int, new_version.split("."))) < tuple(map(int, old_version.split("."))):
        raise ValueError(f"New version {new_version} must be greater than {old_version}")

    for tag, value in (("version", new_version), ("date", release_date.isoformat())):
        text, count = re.subn(rf"<{tag}>[^<]*</{tag}>", f"<{tag}>{value}</{tag}>", text)
        if count != 1:
            raise ValueError(f"Expected exactly one <{tag}> in {path}")
    if release_fields(path, text) != (new_version, release_date.isoformat()):
        raise ValueError(f"Could not update the release fields in {path}")
    return text


def bump_version(path: Path, new_version: str, release_date: date) -> str:
    """Update a single manifest, preserving its other contents."""
    original = path.read_bytes().decode("utf-8")
    previous, _ = release_fields(path, original)
    updated = updated_manifest(path, original, previous, new_version, release_date)
    if updated != original:
        atomic_write(path, updated)
    return previous


def bump_release(
    metadata: Path, registry: Path, new_version: str, release_date: date, *, root_metadata: Path,
) -> str:
    """Prepare all three files before replacing any of them."""
    previous, originals = check_manifests(metadata, root_metadata)
    replacements = {
        path: updated_manifest(path, text, previous, new_version, release_date)
        for path, text in originals.items()
    }
    originals[registry] = registry.read_bytes().decode("utf-8")
    data = registry_metadata(registry, originals[registry], previous)
    if new_version == previous:
        return previous
    data["version"] = new_version
    for package in data["packages"]:
        if package.get("identifier") == "freecad-mcp":
            package["version"] = new_version
    newline = "\r\n" if "\r\n" in originals[registry] else "\n"
    replacements[registry] = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").replace("\n", newline)

    written: list[Path] = []
    try:
        for path, text in replacements.items():
            atomic_write(path, text)
            written.append(path)
    except (OSError, KeyboardInterrupt) as error:
        failures = []
        for path in reversed(written):
            try:
                atomic_write(path, originals[path])
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        if failures:
            raise OSError(f"{error}. Could not restore {', '.join(failures)}") from error
        raise
    return previous


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("version", nargs="?", help="New release version (X.Y.Z)")
    mode.add_argument("--check", action="store_true", help="Check both manifests, installed package and registry")
    args = parser.parse_args()
    try:
        if args.check:
            expected, _ = check_manifests(METADATA, ROOT_METADATA)
            actual = installed_version("freecad-mcp")
            if actual != expected:
                raise ValueError(f"Installed version {actual} != package.xml version {expected}")
            check_registry(REGISTRY, expected)
            print(f"Package, addon, Addon Manager and registry version: {expected}")
        else:
            previous = bump_release(METADATA, REGISTRY, args.version, date.today(), root_metadata=ROOT_METADATA)
            print(f"{previous} -> {args.version} ({METADATA.relative_to(ROOT)})")
    except (OSError, ValueError, ET.ParseError, PackageNotFoundError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
