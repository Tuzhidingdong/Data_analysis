from __future__ import annotations

import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from data_analysis.dft_provenance import create_dft_analysis_run
from data_analysis.evidence import build_evidence_package

def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_evidence_package_accepts_compact_dft_analysis_run(tmp_path: Path):
    run = create_dft_analysis_run(
        operation_id="dft.provenance.package",
        operation_version="1.0.0",
        input_artifacts=[{"artifact_id":"ART-IN","sha256":_sha("input"),"role":"cp2k_output"}],
        output_artifacts=[{"artifact_id":"ART-OUT","sha256":_sha("output"),"role":"normalized_result"}],
        parameters={"run_type":"ENERGY_FORCE"},
        software={"cp2k":"2025.2","data-analysis":"0.1.0"},
        parser_id="cp2k-output-tools",
        parser_version="0.5.0",
        units={"energy":"hartree","force":"hartree/bohr"},
        warnings=["synthetic warning"],
        assumptions=["synthetic fixture"],
        qc_status="passed_with_warnings",
        structure_artifact_id="ART-STRUCT",
        structure_sha256=_sha("structure"),
        approved_model_sha256=_sha("approved-model"),
        upstream_job_reference="opaque-job-17",
        source_locators=[{"artifact_id":"ART-IN","record":"final_energy"}],
    )
    path=tmp_path/"analysis_run.json"
    path.write_text(json.dumps(run),encoding="utf-8")
    package=build_evidence_package(dft_analysis_runs=[path],question="Summarize DFT provenance")
    assert package["dft_report_count"]==1
    report=package["dft_reports"][0]
    assert report["analysis_run_id"]==run["analysis_run_id"]
    assert report["input_hashes"]["ART-IN"]==_sha("input")
    assert report["output_hashes"]["ART-OUT"]==_sha("output")
    assert report["parser_version"]=="0.5.0"
    assert report["units"]["force"]=="hartree/bohr"
    assert report["structure_artifact_id"]=="ART-STRUCT"
    assert report["structure_sha256"]==_sha("structure")
    assert report["approved_model_sha256"]==_sha("approved-model")
    assert report["upstream_job_reference"]=="opaque-job-17"
    assert report["source_locators"][0]["record"]=="final_energy"
    assert report["warnings"]==["synthetic warning"]
    assert report["assumptions"]==["synthetic fixture"]
    assert "normalized_result" not in report
    assert "raw_rows" not in report



def test_combined_dft_md_evidence_is_written_and_validates_as_a_real_instance(tmp_path: Path):
    dft_run = create_dft_analysis_run(
        operation_id="dft.provenance.package",
        operation_version="1.0.0",
        input_artifacts=[{"artifact_id": "ART-DFT-IN", "sha256": _sha("dft-input"), "role": "cp2k_output"}],
        output_artifacts=[{"artifact_id": "ART-DFT-OUT", "sha256": _sha("dft-output"), "role": "normalized_result"}],
        parameters={"run_type": "ENERGY_FORCE"},
        software={"cp2k": "2025.2", "data-analysis": "0.3.0"},
        parser_id="cp2k-output-tools",
        parser_version="0.5.0",
        units={"energy": "hartree"},
        warnings=["synthetic DFT fixture"],
        assumptions=["Synthetic report for contract validation only."],
        qc_status="not_assessed",
    )
    dft_path = tmp_path / "dft_analysis_run.json"
    dft_path.write_text(json.dumps(dft_run), encoding="utf-8")

    md_run = {
        "schema_version": "1.0.0",
        "analysis_run_id": "MD-RUN-SYNTH-001",
        "operation_id": "md.rdf",
        "operation_version": "1.0.0",
        "input_artifact_ids": ["ART-MD-IN"],
        "input_hashes": {"ART-MD-IN": _sha("md-input")},
        "output_artifact_ids": ["ART-MD-OUT"],
        "output_hashes": {"ART-MD-OUT": _sha("md-output")},
        "parameters": {"selection_a": "index 0", "selection_b": "index 1"},
        "software": {"MDAnalysis": "2.x", "data-analysis": "0.3.0"},
        "status": "completed",
        "warnings": [],
        "metadata": {"time_step_ps": 1.0, "units": {"length": "angstrom", "time": "ps"}},
        "md_provenance": {
            "qc_status": "not_assessed",
            "units": {"length": "angstrom", "time": "ps"},
            "time_step_ps": 1.0,
            "frame_stride": 1,
            "cell_dimensions_angstrom": [10.0, 10.0, 10.0, 90.0, 90.0, 90.0],
            "cell_mode": "orthorhombic",
            "pbc": [True, True, True],
            "source_artifacts": [
                {"artifact_id": "ART-MD-IN", "sha256": _sha("md-input"), "format_id": "xyz", "role": "trajectory"}
            ],
            "limitations": ["Synthetic contract fixture; no scientific QC is implied."],
        },
    }
    md_path = tmp_path / "md_analysis_run.json"
    md_path.write_text(json.dumps(md_run), encoding="utf-8")

    package = build_evidence_package(
        dft_analysis_runs=[dft_path],
        md_analysis_runs=[md_path],
        question="Validate DFT and MD provenance handoff",
    )
    instance_path = tmp_path / "evidence_package.json"
    instance_path.write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    instance = json.loads(instance_path.read_text(encoding="utf-8"))
    schema = json.loads(
        (Path(__file__).parents[1] / "schemas" / "evidence_package.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(instance)

    assert instance["schema_version"] == "1.1.0"
    assert instance["dft_report_count"] == len(instance["dft_reports"]) == 1
    assert instance["md_analysis_run_count"] == len(instance["md_analysis_runs"]) == 1
    assert instance["dft_reports"][0]["output_hashes"]["ART-DFT-OUT"] == _sha("dft-output")
    assert instance["md_analysis_runs"][0]["output_hashes"]["ART-MD-OUT"] == _sha("md-output")
    assert instance["md_analysis_runs"][0]["qc_status"] == "not_assessed"
