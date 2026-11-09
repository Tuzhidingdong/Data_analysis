"""Shared, dependency-light contracts and registry support."""

from .adapters import check_adapter_capability, get_adapter, list_adapter_descriptors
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
    "check_adapter_capability", "get_adapter", "list_adapter_descriptors",
    "OperationDescriptor", "OutputArtifact", "ParseResult", "TaskResult",
]

from .workflow import TaskContext, WorkflowEngine, WorkflowTask

__all__ += ["TaskContext", "WorkflowEngine", "WorkflowTask"]
