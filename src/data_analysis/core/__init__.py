"""Shared, dependency-light contracts and registry support."""

from .contracts import (
    AdapterDescriptor,
    AnalysisResult,
    CapabilityCheck,
    OperationDescriptor,
    OutputArtifact,
    ParseResult,
    TaskResult,
)

__all__ = [
    "AdapterDescriptor", "AnalysisResult", "CapabilityCheck",
    "OperationDescriptor", "OutputArtifact", "ParseResult", "TaskResult",
]
