"""Content-addressed cache for deterministic parser and analysis outputs."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def make_cache_key(
    *,
    source_sha256: str,
    operation_id: str,
    operation_version: str,
    config: dict[str, Any] | None = None,
    schema_version: str = "1.0.0",
) -> str:
    if len(source_sha256) != 64 or any(c not in "0123456789abcdef" for c in source_sha256.lower()):
        raise ValueError("source_sha256 must be a 64-character hexadecimal SHA-256")
    payload = {"source_sha256": source_sha256.lower(), "operation_id": operation_id,
               "operation_version": operation_version, "config": config or {},
               "schema_version": schema_version}
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()

class ExtractionCache:
    """A cache hit requires every output to exist inside the project and match its hash."""

    def __init__(self, cache_dir: str | Path, project_root: str | Path):
        self.cache_dir = Path(cache_dir).expanduser().resolve()
        self.project_root = Path(project_root).expanduser().resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _entry_path(self, key: str) -> Path:
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key.lower()):
            raise ValueError("cache key must be a 64-character SHA-256 hex string")
        return self.cache_dir / f"{key.lower()}.json"

    def _safe_output(self, relative: str) -> Path:
        candidate = (self.project_root / relative).resolve()
        try:
            candidate.relative_to(self.project_root)
        except ValueError as exc:
            raise ValueError(f"cache output escapes project root: {relative}") from exc
        return candidate

    def get(self, key: str) -> dict | None:
        path = self._entry_path(key)
        if not path.is_file():
            return None
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("cache_key") != key.lower() or not isinstance(record.get("outputs"), list) or not record["outputs"]:
                return None
            for output in record["outputs"]:
                target = self._safe_output(output["relative_path"])
                if not target.is_file() or sha256_file(target) != output.get("sha256"):
                    return None
            return record
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None

    def put(
        self,
        key: str,
        *,
        operation_id: str,
        operation_version: str,
        source_sha256: str,
        config: dict[str, Any] | None,
        output_paths: Iterable[str | Path],
        status: str = "completed",
        assurance: str = "not_assessed",
    ) -> dict:
        if len(source_sha256) != 64 or any(c not in "0123456789abcdef" for c in source_sha256.lower()):
            raise ValueError("source_sha256 must be a 64-character hexadecimal SHA-256")
        outputs = []
        for supplied in output_paths:
            path = Path(supplied)
            absolute = (path if path.is_absolute() else self.project_root / path).resolve()
            try:
                relative = absolute.relative_to(self.project_root).as_posix()
            except ValueError as exc:
                raise ValueError(f"cache output must be inside project root: {supplied}") from exc
            if not absolute.is_file():
                raise FileNotFoundError(absolute)
            outputs.append({"relative_path": relative, "sha256": sha256_file(absolute)})
        if not outputs:
            raise ValueError("at least one output is required for a reusable cache entry")
        record = {"cache_schema_version": "1.0.0", "cache_key": key.lower(),
                  "source_sha256": source_sha256.lower(), "operation_id": operation_id,
                  "operation_version": operation_version, "config": config or {},
                  "status": status, "assurance": assurance, "outputs": outputs}
        target = self._entry_path(key)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        temporary.replace(target)
        return record
