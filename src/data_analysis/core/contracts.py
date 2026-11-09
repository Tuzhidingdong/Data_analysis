"""Versioned, dependency-light contracts shared by adapters and operations.

These contracts describe execution and provenance. They do not make scientific
quality or acceptance decisions.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Literal, Mapping

ParseStatus = Literal["parsed", "partial", "failed", "unsupported", "ambiguous"]
Assurance = Literal[
    "not_assessed", "unverified", "structurally_validated",
    "compared_with_reference", "vendor_verified",
]
TaskState = Literal[
    "pending", "ready", "running", "succeeded", "partial", "failed",
    "skipped", "cancelled", "stale",
]
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _text(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")


def _sha256(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not _SHA256.fullmatch(value.lower()):
        raise ValueError(f"{field_name} must be a 64-character hexadecimal SHA-256")


def _json_mapping(value: Mapping[str, Any], field_name: str) -> None:
    if not isinstance(value, Mapping):
        raise ValueError(f"{field_name} must be a mapping")


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    return value


@dataclass(frozen=True)
class OutputArtifact:
    path: str
    sha256: str
    media_type: str | None = None

    def __post_init__(self) -> None:
        _text(self.path, "path")
        _sha256(self.sha256, "sha256")


@dataclass(frozen=True)
class AdapterDescriptor:
    adapter_id: str
    adapter_version: str
    supported_format_ids: tuple[str, ...]
    required_dependencies: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    validation_assurance: Assurance = "unverified"
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text(self.adapter_id, "adapter_id")
        _text(self.adapter_version, "adapter_version")
        if not self.supported_format_ids:
            raise ValueError("supported_format_ids must not be empty")
        for item in self.supported_format_ids + self.required_dependencies + self.capabilities + self.limitations:
            _text(item, "descriptor item")
        if self.validation_assurance not in {
            "not_assessed", "unverified", "structurally_validated",
            "compared_with_reference", "vendor_verified",
        }:
            raise ValueError("invalid validation_assurance")


@dataclass(frozen=True)
class CapabilityCheck:
    adapter_id: str
    available: bool
    reason: str | None = None
    detected_version: str | None = None

    def __post_init__(self) -> None:
        _text(self.adapter_id, "adapter_id")
        if not isinstance(self.available, bool):
            raise ValueError("available must be boolean")


@dataclass(frozen=True)
class ParseResult:
    adapter_id: str
    adapter_version: str
    status: ParseStatus
    assurance: Assurance = "unverified"
    source_artifact_ids: tuple[str, ...] = ()
    source_sha256: tuple[str, ...] = ()
    outputs: tuple[OutputArtifact, ...] = ()
    metadata: Mapping[str, Any] | None = None
    source_locators: tuple[Mapping[str, Any], ...] = ()
    warnings: tuple[str, ...] = ()
    undecoded_fields: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()
    schema_version: str = "1.0.0"

    def __post_init__(self) -> None:
        _text(self.adapter_id, "adapter_id")
        _text(self.adapter_version, "adapter_version")
        _text(self.schema_version, "schema_version")
        if self.status not in {"parsed", "partial", "failed", "unsupported", "ambiguous"}:
            raise ValueError("invalid parse status")
        if self.assurance not in {
            "not_assessed", "unverified", "structurally_validated",
            "compared_with_reference", "vendor_verified",
        }:
            raise ValueError("invalid assurance")
        for digest in self.source_sha256:
            _sha256(digest, "source_sha256")
        if self.metadata is not None:
            _json_mapping(self.metadata, "metadata")


@dataclass(frozen=True)
class OperationDescriptor:
    operation_id: str
    operation_version: str
    input_schema: str
    output_schema: str
    required_capabilities: tuple[str, ...] = ()
    parameters: Mapping[str, Any] | None = None
    assumptions: tuple[str, ...] = ()
    deterministic: bool = True

    def __post_init__(self) -> None:
        for name in ("operation_id", "operation_version", "input_schema", "output_schema"):
            _text(getattr(self, name), name)
        if self.parameters is not None:
            _json_mapping(self.parameters, "parameters")
        if not isinstance(self.deterministic, bool):
            raise ValueError("deterministic must be boolean")


@dataclass(frozen=True)
class AnalysisResult:
    run_id: str
    operation_id: str
    operation_version: str
    status: Literal["succeeded", "partial", "failed"]
    input_refs: tuple[str, ...] = ()
    config: Mapping[str, Any] | None = None
    software: Mapping[str, str] | None = None
    outputs: tuple[OutputArtifact, ...] = ()
    metrics: Mapping[str, Any] | None = None
    qc_findings: tuple[Mapping[str, Any], ...] = ()
    schema_version: str = "1.0.0"

    def __post_init__(self) -> None:
        for name in ("run_id", "operation_id", "operation_version", "schema_version"):
            _text(getattr(self, name), name)
        if self.status not in {"succeeded", "partial", "failed"}:
            raise ValueError("invalid analysis status")
        for name in ("config", "software", "metrics"):
            value = getattr(self, name)
            if value is not None:
                _json_mapping(value, name)


@dataclass(frozen=True)
class TaskResult:
    task_id: str
    state: TaskState
    started_at: str | None = None
    finished_at: str | None = None
    exit_code: int | None = None
    result_refs: tuple[str, ...] = ()
    failure: Mapping[str, Any] | None = None
    schema_version: str = "1.0.0"

    def __post_init__(self) -> None:
        _text(self.task_id, "task_id")
        _text(self.schema_version, "schema_version")
        if self.state not in {
            "pending", "ready", "running", "succeeded", "partial", "failed",
            "skipped", "cancelled", "stale",
        }:
            raise ValueError("invalid task state")
        if self.failure is not None:
            _json_mapping(self.failure, "failure")


def to_dict(record: Any) -> dict[str, Any]:
    """Serialize one contract dataclass to JSON-compatible built-in values."""
    return _plain(asdict(record))
