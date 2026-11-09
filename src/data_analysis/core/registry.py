"""Validation and inspection for the repository's declarative JSON registries."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

REGISTRY_FILES = {
    "formats": "formats.json",
    "readers": "readers.json",
    "operations": "operations.json",
}
_REQUIRED = {
    "formats": {"root": ("registry_version", "formats"), "item": ("format_id", "family", "adapter_status")},
    "readers": {"root": ("registry_version", "readers"), "item": ("reader_id", "kind", "status")},
    "operations": {"root": ("registry_version", "operations"), "item": ("operation_id", "family", "status")},
}
_STATUSES = {
    "formats": {"implemented", "candidate", "planned"},
    "readers": {"implemented", "candidate", "available_with_python"},
    "operations": {"implemented", "planned"},
}


def validate_registry_document(kind: str, document: Any) -> list[str]:
    """Return structural errors for one registry; unknown candidate IDs are not fatal."""
    if kind not in _REQUIRED:
        return [f"unknown registry kind: {kind}"]
    if not isinstance(document, dict):
        return [f"{kind}: root must be a JSON object"]
    errors: list[str] = []
    for key in _REQUIRED[kind]["root"]:
        if key not in document:
            errors.append(f"{kind}: missing root field {key}")
    items_key = kind
    items = document.get(items_key)
    if not isinstance(items, list):
        return errors + [f"{kind}: {items_key} must be an array"]
    id_key = {"formats": "format_id", "readers": "reader_id", "operations": "operation_id"}[kind]
    seen: set[str] = set()
    for index, item in enumerate(items):
        label = f"{kind}[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: item must be an object")
            continue
        for key in _REQUIRED[kind]["item"]:
            if key not in item:
                errors.append(f"{label}: missing field {key}")
        identifier = item.get(id_key)
        if not isinstance(identifier, str) or not identifier.strip():
            errors.append(f"{label}: {id_key} must be a non-empty string")
        elif identifier in seen:
            errors.append(f"{label}: duplicate {id_key} {identifier}")
        else:
            seen.add(identifier)
        status_key = "adapter_status" if kind == "formats" else "status"
        if item.get(status_key) not in _STATUSES[kind]:
            errors.append(f"{label}: invalid {status_key} {item.get(status_key)!r}")
        if kind == "formats":
            for key in ("extensions", "reader_candidates"):
                if key in item and (not isinstance(item[key], list) or not all(isinstance(x, str) for x in item[key])):
                    errors.append(f"{label}: {key} must be an array of strings")
        elif kind == "readers":
            for key in ("capabilities", "limits", "formats"):
                if key in item and (not isinstance(item[key], list) or not all(isinstance(x, str) for x in item[key])):
                    errors.append(f"{label}: {key} must be an array of strings")
        else:
            for key in ("inputs", "outputs"):
                if key in item and (not isinstance(item[key], list) or not all(isinstance(x, str) for x in item[key])):
                    errors.append(f"{label}: {key} must be an array of strings")
            for key in ("deterministic", "model_required"):
                if key in item and not isinstance(item[key], bool):
                    errors.append(f"{label}: {key} must be boolean")
    if not isinstance(document.get("registry_version"), str) or not document.get("registry_version", "").strip():
        errors.append(f"{kind}: registry_version must be a non-empty string")
    return errors


def load_registry(path: str | Path, kind: str) -> dict[str, Any]:
    source = Path(path)
    document = json.loads(source.read_text(encoding="utf-8"))
    errors = validate_registry_document(kind, document)
    if errors:
        raise ValueError("\n".join(errors))
    return document


def validate_registry_directory(directory: str | Path) -> dict[str, Any]:
    root = Path(directory)
    errors: list[str] = []
    loaded: dict[str, dict[str, Any]] = {}
    for kind, filename in REGISTRY_FILES.items():
        path = root / filename
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{filename}: {exc}")
            continue
        errors.extend(validate_registry_document(kind, document))
        if isinstance(document, dict):
            loaded[kind] = document

    warnings: list[str] = []
    format_items = loaded.get("formats", {}).get("formats", [])
    reader_items = loaded.get("readers", {}).get("readers", [])
    if isinstance(format_items, list) and isinstance(reader_items, list):
        reader_ids = {item["reader_id"] for item in reader_items
                      if isinstance(item, dict) and isinstance(item.get("reader_id"), str)}
        for item in format_items:
            if not isinstance(item, dict):
                continue
            candidates = item.get("reader_candidates", [])
            if not isinstance(candidates, list):
                continue
            for reader_id in candidates:
                if reader_id not in reader_ids:
                    warnings.append(f"format {item.get('format_id')}: external/unregistered reader candidate {reader_id}")
        format_ids = {item["format_id"] for item in format_items
                      if isinstance(item, dict) and isinstance(item.get("format_id"), str)}
        for item in reader_items:
            if not isinstance(item, dict):
                continue
            capabilities = item.get("formats", [])
            if not isinstance(capabilities, list):
                continue
            for format_id in capabilities:
                if format_id not in format_ids:
                    warnings.append(f"reader {item.get('reader_id')}: format label/capability not a registry format ID: {format_id}")
    return {
        "schema_version": "1.0.0",
        "valid": not errors,
        "registry_directory": str(root.resolve()),
        "counts": {kind: len(document.get(kind, [])) for kind, document in loaded.items()},
        "errors": errors,
        "warnings": warnings,
        "note": "Unregistered reader candidates and reader capability labels are warnings, not fatal errors; they may describe external tools or broader capabilities.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    default_dir = Path(__file__).resolve().parents[3] / "registries"
    parser.add_argument("--registry-dir", type=Path, default=default_dir)
    args = parser.parse_args()
    result = validate_registry_directory(args.registry_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
