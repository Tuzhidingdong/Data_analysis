from __future__ import annotations

import json

import pytest

from data_analysis.core.contracts import (
    AdapterDescriptor, AnalysisResult, CapabilityCheck, OperationDescriptor,
    OutputArtifact, ParseResult, TaskResult, to_dict,
)


def test_contracts_serialize_to_json_compatible_values():
    output = OutputArtifact(path="derived/table.csv", sha256="a" * 64, media_type="text/csv")
    parsed = ParseResult(
        adapter_id="table.csv", adapter_version="1.0.0", status="parsed",
        source_sha256=("b" * 64,), outputs=(output,),
        metadata={"row_count": 12}, warnings=("units not declared",),
    )
    payload = to_dict(parsed)
    assert payload["outputs"][0]["path"] == "derived/table.csv"
    assert payload["source_sha256"] == ["b" * 64]
    json.dumps(payload)


def test_adapter_and_operation_descriptors_are_explicit():
    adapter = AdapterDescriptor(
        adapter_id="xdi.reader", adapter_version="1.0.0",
        supported_format_ids=("xdi",), capabilities=("read_xdi",),
    )
    operation = OperationDescriptor(
        operation_id="xas.normalize", operation_version="1.0.0",
        input_schema="schemas/dataset.schema.json",
        output_schema="schemas/xanes_normalization.schema.json",
        assumptions=("normalization ranges are author supplied",),
    )
    assert adapter.supported_format_ids == ("xdi",)
    assert operation.deterministic is True


def test_execution_contracts_keep_status_and_assurance_separate():
    capability = CapabilityCheck(adapter_id="reader", available=False, reason="not installed")
    analysis = AnalysisResult(
        run_id="run-1", operation_id="eis.fit", operation_version="1",
        status="partial", input_refs=("artifact-1",),
    )
    task = TaskResult(task_id="task-1", state="partial", result_refs=("run-1",))
    assert capability.available is False
    assert analysis.status == "partial"
    assert task.state == "partial"


def test_output_artifact_rejects_invalid_hash():
    with pytest.raises(ValueError):
        OutputArtifact(path="derived/out.csv", sha256="not-a-hash")


def test_parse_result_rejects_invalid_status():
    with pytest.raises(ValueError):
        ParseResult(adapter_id="reader", adapter_version="1", status="complete")
