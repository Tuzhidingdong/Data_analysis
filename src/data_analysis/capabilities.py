"""Explicit runtime capability lookup; operation registration alone is not availability."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

CAPABILITY_STATUSES = frozenset(
    {
        "implemented",
        "synthetic_validated",
        "sample_validated",
        "vendor_verified",
        "blocked",
        "unsupported",
    }
)
AVAILABLE_STATUSES = frozenset(
    {"implemented", "synthetic_validated", "sample_validated", "vendor_verified"}
)


class CapabilityUnavailableError(RuntimeError):
    """Raised when a requested capability is blocked, unsupported, or not allowed."""

    def __init__(self, capability_id: str, status: str, reason: str = "") -> None:
        self.capability_id = capability_id
        self.status = status
        self.reason = reason
        message = f"Capability {capability_id!r} is not available (status={status!r})"
        if reason:
            message += f": {reason}"
        super().__init__(message)


def _default_registry_path() -> Path:
    return Path(__file__).resolve().parents[2] / "registries" / "capabilities.json"


def load_capability_registry(
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load and minimally validate the versioned capability registry.

    JSON Schema validation is deliberately performed by tests/build validation.
    Runtime loading still checks the structural invariants required for safe lookup.
    """
    path = Path(registry_path).expanduser() if registry_path is not None else _default_registry_path()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("capability registry root must be a JSON object")
    if not isinstance(payload.get("registry_version"), str) or not payload["registry_version"]:
        raise ValueError("capability registry has no registry_version")
    entries = payload.get("capabilities")
    if not isinstance(entries, list):
        raise ValueError("capability registry capabilities must be an array")

    seen: set[str] = set()
    for index, item in enumerate(entries):
        if not isinstance(item, dict):
            raise ValueError(f"capability entry {index} must be an object")
        capability_id = item.get("capability_id")
        if not isinstance(capability_id, str) or not capability_id:
            raise ValueError(f"capability entry {index} has no capability_id")
        if capability_id in seen:
            raise ValueError(f"duplicate capability_id: {capability_id}")
        seen.add(capability_id)
        status = item.get("status")
        if status not in CAPABILITY_STATUSES:
            raise ValueError(f"capability {capability_id!r} has unknown status {status!r}")
    return payload


def get_capability(
    capability_id: str,
    registry_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return a capability record by stable ID, or raise KeyError."""
    if not isinstance(capability_id, str) or not capability_id.strip():
        raise ValueError("capability_id must be a non-empty string")
    registry = load_capability_registry(registry_path)
    for item in registry["capabilities"]:
        if item["capability_id"] == capability_id:
            return item
    raise KeyError(f"capability is not registered: {capability_id}")


def require_capability(
    capability_id: str,
    *,
    registry_path: str | Path | None = None,
    allowed_statuses: Iterable[str] = AVAILABLE_STATUSES,
) -> dict[str, Any]:
    """Return an explicitly allowed capability or fail closed with its reason.

    By default, implemented capabilities may be invoked, while blocked and
    unsupported capabilities cannot be treated as fallbacks. Validation level
    remains visible in the returned record and is never silently upgraded.
    """
    item = get_capability(capability_id, registry_path)
    allowed = frozenset(allowed_statuses)
    unknown = allowed - CAPABILITY_STATUSES
    if unknown:
        raise ValueError(f"unknown allowed capability statuses: {sorted(unknown)}")
    if item["status"] not in allowed:
        limitations = "; ".join(item.get("limitations", []))
        raise CapabilityUnavailableError(
            capability_id,
            item["status"],
            limitations or "status is not in the caller's allowed_statuses",
        )
    return item
