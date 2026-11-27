from __future__ import annotations

import hashlib
import json
from pathlib import Path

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
