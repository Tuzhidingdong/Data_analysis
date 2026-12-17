from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from data_analysis.xrd_evidence import build_xrd_evidence_package


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return path


def _xrd_fixtures(root: Path) -> dict[str, Path]:
    raw = root / "source" / "sample.xy"
    raw.parent.mkdir(parents=True, exist_ok=True)
    raw.write_text("10 100\n11 120\n12 80\n", encoding="utf-8")
    source_hash = _sha(raw)

    manifest = _write_json(
        root / "source" / "scan_manifest.json",
        {
            "sample_id": "SAMPLE-01",
            "scan_count": 1,
            "source_sha256": source_hash,
            "scans": [{"path": "sample.xy", "sha256": source_hash, "peak_count": 3}],
            "warnings": ["scan-manifest warning"],
            "limitations": ["scan-manifest limitation"],
        },
    )
    phase_search = _write_json(
        root / "reports" / "candidates.json",
        {
            "operation_id": "xrd.phase.search",
            "operation_version": "1.0.0",
            "status": "completed",
            "input": {"path": str(raw), "sha256": source_hash},
            "candidates": [
                {
                    "candidate_id": "candidate_001",
                    "rank": 1,
                    "status": "candidate",
                    "phase_groups": [
                        {
                            "phase_group": "main",
                            "alternatives": [{"phase_name": "ZnO", "formula": "ZnO"}],
                        }
                    ],
                    "supporting_evidence": {"detected_observed_peak_count": 3, "rwp_pct": 12.5},
                    "risk_evidence": {
                        "unmatched_experimental_peaks": [
                            {"two_theta_deg": 31.7, "intensity": 20.0, "is_high_intensity": False}
                        ]
                    },
                }
            ],
            "scientific_qc": "not_assessed",
            "warnings": ["phase-search warning"],
            "limitations": ["phase-search limitation"],
        },
    )
    refinement = _write_json(
        root / "reports" / "refinement_report.json",
        {
            "operation": "xrd.refinement",
            "status": "completed",
            "analysis_run_id": "XRD-RUN-01",
            "engine": "gsas2",
            "method": "rietveld",
            "profile_mode": "balanced",
            "cells_before": {"ZnO": [3.25, 3.25, 5.20, 90, 90, 120]},
            "cells_after": {"ZnO": [3.26, 3.25, 5.21, 90, 90, 120]},
            "scientific_qc": "not_assessed",
            "warnings": ["refinement warning"],
            "limitations": ["refinement limitation"],
        },
    )
    cif_file = root / "reports" / "refined_ZnO.cif"
    cif_file.write_text("data_ZnO\\n_chemical_formula_sum 'Zn O'\\n", encoding="utf-8")
    qpa = _write_json(
        root / "reports" / "qpa_report.json",
        {
            "operation": "xrd.quantitative_phase_analysis",
            "status": "completed",
            "method": "rietveld",
            "normalization_basis": "crystalline_phases_only",
            "amorphous_content_assessed": False,
            "amorphous_weight_fraction": None,
            "internal_standard": None,
            "phases": [
                {
                    "phase_name": "ZnO",
                    "cif_path": str(cif_file),
                    "cif_sha256": _sha(cif_file),
                    "weight_fraction": 100.0,
                    "weight_fraction_esd": 1.2,
                    "space_group": "P63mc",
                    "normalization_basis": "crystalline_phases_only",
                }
            ],
            "warnings": ["qpa warning"],
            "limitations": ["qpa limitation"],
        },
    )
    diagnostics = _write_json(
        root / "reports" / "diagnostics.json",
        {
            "operation": "xrd.refinement_diagnostics",
            "diagnostic_status": "review_required",
            "scientific_qc": "not_assessed",
            "findings": [
                {
                    "severity": "warning",
                    "code": "positive_residual_peaks",
                    "message": "positive residual finding",
                }
            ],
            "warnings": ["diagnostics warning"],
            "limitations": ["diagnostics limitation"],
        },
    )
    figure_manifest = _write_json(
        root / "reports" / "figure_manifest.json",
        {
            "figure_count": 1,
            "figures": [{"figure_id": "xrd-pattern", "kind": "rietveld_overlay"}],
            "warnings": ["figure warning"],
            "limitations": ["figure limitation"],
        },
    )
    return {
        "raw": raw,
        "manifest": manifest,
        "phase_search": phase_search,
        "refinement": refinement,
        "qpa": qpa,
        "diagnostics": diagnostics,
        "figure_manifest": figure_manifest,
    }


def _schema(name: str) -> dict:
    path = Path(__file__).parents[1] / "schemas" / name
    return json.loads(path.read_text(encoding="utf-8"))


def test_builds_schema_valid_xrd_evidence_and_preserves_diagnostics(tmp_path: Path):
    files = _xrd_fixtures(tmp_path)
    output = tmp_path / "evidence"
    package = build_xrd_evidence_package(
        output,
        sample_id="SAMPLE-01",
        scan_manifest=files["manifest"],
        phase_search_json=files["phase_search"],
        refinement_report_json=files["refinement"],
        qpa_report_json=files["qpa"],
        diagnostics_json=files["diagnostics"],
        figure_manifest_json=files["figure_manifest"],
    )

    jsonschema.Draft202012Validator(_schema("evidence_package.schema.json")).validate(
        package
    )
    written = json.loads((output / "xrd_evidence_package.json").read_text(encoding="utf-8"))
    assert written == package
    assert package["xrd_report_count"] == len(package["xrd_reports"]) == 1
    assert package["xrd_reports"][0]["phase_claims"][0]["evidence_level"] == (
        "candidate_screening_only"
    )
    assert package["scientific_qc"] == "not_assessed"
    assert package["xrd_reports"][0]["scientific_qc"] == "not_assessed"

    all_warnings = package["xrd_reports"][0]["warnings"]
    for warning in (
        "scan-manifest warning",
        "phase-search warning",
        "refinement warning",
        "qpa warning",
        "diagnostics warning",
        "figure warning",
        "positive residual finding",
    ):
        assert any(warning in item for item in all_warnings), warning

    all_limitations = package["xrd_reports"][0]["limitations"]
    for limitation in (
        "scan-manifest limitation",
        "phase-search limitation",
        "refinement limitation",
        "qpa limitation",
        "diagnostics limitation",
        "figure limitation",
    ):
        assert any(limitation in item for item in all_limitations), limitation
    assert any(
        "crystalline phases only; amorphous content not assessed" in item
        for item in all_limitations
    )
    assert any(
        "crystalline phases only; amorphous content not assessed" in item
        for item in package["interpretation_rules"]
    )


def test_explicit_xanes_eis_dft_links_include_report_and_source_hashes(tmp_path: Path):
    files = _xrd_fixtures(tmp_path)
    xanes = _write_json(
        tmp_path / "modalities" / "xanes.json",
        {
            "analysis_run_id": "XANES-01",
            "operation_id": "xas.xanes_normalization",
            "source_sha256": "a" * 64,
            "edge_energy_eV": 7112.0,
            "edge_step": 1.1,
            "warnings": ["xanes warning"],
            "limitations": [],
        },
    )
    eis = _write_json(
        tmp_path / "modalities" / "eis.json",
        {
            "analysis_run_id": "EIS-01",
            "operation_id": "eis.screening_metrics",
            "source_sha256": "b" * 64,
            "point_count": 40,
            "frequency_min_hz": 0.1,
            "frequency_max_hz": 100000.0,
            "warnings": ["eis warning"],
        },
    )
    dft = _write_json(
        tmp_path / "modalities" / "dft.json",
        {
            "analysis_run_id": "DFT-01",
            "operation_id": "dft.geometry_optimization",
            "status": "completed",
            "source_sha256": "c" * 64,
            "input_hashes": {"structure": "d" * 64},
            "output_hashes": {"optimized_structure": "e" * 64},
            "software": {"name": "test-engine"},
            "parameters": {"functional": "PBE"},
            "dft_provenance": {
                "lattice_parameters": {"a": 3.24, "b": 3.24, "c": 5.18},
                "formation_energy_eV": -0.42,
            },
            "warnings": [],
            "assumptions": [],
        },
    )
    links = {
        "study_id": "study-01",
        "sample_id": "SAMPLE-01",
        "condition_id": "pristine",
        "records": [
            {"record_id": "xanes-1", "modality": "xanes", "report_json": str(xanes)},
            {"record_id": "eis-1", "modality": "eis", "report_json": str(eis)},
            {"record_id": "dft-1", "modality": "dft", "report_json": str(dft)},
        ],
    }
    output = tmp_path / "linked-evidence"
    package = build_xrd_evidence_package(
        output,
        sample_id="SAMPLE-01",
        scan_manifest=files["manifest"],
        phase_search_json=files["phase_search"],
        refinement_report_json=files["refinement"],
        qpa_report_json=files["qpa"],
        diagnostics_json=files["diagnostics"],
        cross_modal_links=links,
    )

    cross_path = output / "cross_modal_xrd_evidence.json"
    cross = json.loads(cross_path.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator(_schema("cross_modal_evidence.schema.json")).validate(
        cross
    )
    assert cross["manifest_sha256"] == hashlib.sha256(
        json.dumps(links, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert len(cross["source_report_sha256s"]) == 4
    assert all(len(value) == 64 for value in cross["source_report_sha256s"])
    group = cross["groups"][0]
    assert group["sample_id"] == "SAMPLE-01"
    assert group["condition_id"] == "pristine"
    assert group["modalities_present"] == ["dft", "eis", "xanes", "xrd"]
    assert group["cross_modal_match"] is True
    assert group["replicate_alignment_asserted"] is False
    assert "not supplied" in group["replicate_note"]
    dft_summary = next(
        record["summary"]["summary"]
        for record in group["records"]
        if record["modality"] == "dft"
    )
    assert dft_summary["lattice_parameters"]["c"] == 5.18
    assert dft_summary["formation_energy_eV"] == -0.42
    dft_record = next(record for record in group["records"] if record["modality"] == "dft")
    assert {"d" * 64, "e" * 64}.issubset(
        set(dft_record["summary"]["source_hashes"])
    )
    assert package["cross_modal_report_count"] == 1
    assert package["cross_modal_reports"][0]["summary_sha256"] == _sha(cross_path)
    assert package["scientific_qc"] == "not_assessed"


def test_existing_evidence_output_is_never_overwritten(tmp_path: Path):
    files = _xrd_fixtures(tmp_path)
    output = tmp_path / "evidence"
    build_xrd_evidence_package(
        output,
        sample_id="SAMPLE-01",
        scan_manifest=files["manifest"],
        phase_search_json=files["phase_search"],
    )
    original = (output / "xrd_evidence_package.json").read_bytes()
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        build_xrd_evidence_package(
            output,
            sample_id="SAMPLE-01",
            scan_manifest=files["manifest"],
            phase_search_json=files["phase_search"],
        )
    assert (output / "xrd_evidence_package.json").read_bytes() == original


def test_rejects_mismatched_declared_input_sha256(tmp_path: Path):
    files = _xrd_fixtures(tmp_path)
    payload = json.loads(files["phase_search"].read_text(encoding="utf-8"))
    payload["input"]["sha256"] = "0" * 64
    files["phase_search"].write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        build_xrd_evidence_package(
            tmp_path / "evidence",
            sample_id="SAMPLE-01",
            scan_manifest=files["manifest"],
            phase_search_json=files["phase_search"],
        )


def test_skill_has_valid_frontmatter_and_scientific_guardrails():
    skill_path = (
        Path(__file__).parents[1] / ".agents" / "skills" / "xrd-analysis" / "SKILL.md"
    )
    content = skill_path.read_text(encoding="utf-8")
    assert content.startswith("---\n")
    _, frontmatter, body = content.split("---", maxsplit=2)
    metadata = yaml.safe_load(frontmatter)
    assert metadata["name"] == "xrd-analysis"
    assert isinstance(metadata["description"], str) and metadata["description"]
    for phrase in (
        "wavelength",
        "Cu Kα",
        ".instprm",
        ".geq",
        "cif-index",
        "simulate",
        "phase-search",
        "phase-review",
        "fast",
        "balanced",
        "high_accuracy",
        "positive residual",
        "3%",
        "B_{iso}",
        "0.90",
        "preferred orientation",
        "amorphous content not assessed",
        "GSAS-II",
        "rietx",
        "scientific_qc: \"passed\"",
        "candidate_screening_only",
        "overwrite",
    ):
        assert phrase.casefold() in body.casefold(), phrase


def test_cross_modal_rejects_condition_not_matching_the_xrd_scan(tmp_path: Path):
    files = _xrd_fixtures(tmp_path)
    xanes = _write_json(
        tmp_path / "modalities" / "xanes.json",
        {
            "analysis_run_id": "XANES-02",
            "operation_id": "xas.xanes_normalization",
            "source_sha256": "f" * 64,
            "edge_energy_eV": 7112.0,
            "edge_step": 1.0,
        },
    )
    links = {
        "study_id": "study-02",
        "sample_id": "SAMPLE-01",
        "xrd_condition_id": "pristine",
        "records": [
            {
                "record_id": "xanes-cycled",
                "modality": "xanes",
                "condition_id": "cycled",
                "report_json": str(xanes),
            }
        ],
    }
    with pytest.raises(ValueError, match="condition_id does not match"):
        build_xrd_evidence_package(
            tmp_path / "condition-mismatch",
            sample_id="SAMPLE-01",
            scan_manifest=files["manifest"],
            cross_modal_links=links,
        )
