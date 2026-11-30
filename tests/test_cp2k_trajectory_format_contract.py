from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from data_analysis import cp2k_md_metadata as md


def _input(format_line: str = "") -> str:
    return f"""&GLOBAL
  PROJECT format_contract
  RUN_TYPE MD
&END GLOBAL
&FORCE_EVAL
  &SUBSYS
    &CELL
      ABC [angstrom] 10.0 10.0 10.0
      PERIODIC XYZ
    &END CELL
    &KIND H
      ELEMENT H
    &END KIND
  &END SUBSYS
&END FORCE_EVAL
&MOTION
  &MD
    TIMESTEP [fs] 0.5
    ENSEMBLE NVE
  &END MD
  &PRINT
    &TRAJECTORY
      {format_line}
      UNIT angstrom
    &END TRAJECTORY
  &END PRINT
&END MOTION
"""


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _resolve(tmp_path: Path, format_line: str):
    input_path = tmp_path / "job.inp"
    input_path.write_text(_input(format_line), encoding="utf-8")
    xyz_path = tmp_path / "positions.xyz"
    xyz_path.write_text("1\nframe 0\nH 0 0 0\n1\nframe 2\nH 0.1 0 0\n", encoding="utf-8")
    ref = "JOB-42"
    descriptors = [
        {"artifact_id": "ART-INP", "sha256": _sha(input_path), "format_id": "cp2k_input",
         "role": "input", "path": str(input_path), "job_reference": ref},
        {"artifact_id": "ART-XYZ", "sha256": _sha(xyz_path), "format_id": "xyz_trajectory",
         "role": "position_trajectory", "path": str(xyz_path), "job_reference": ref},
    ]
    return input_path, descriptors


@pytest.mark.parametrize("format_name", ["PDB", "DCD", "ATOMIC"])
def test_explicit_non_xmol_format_cannot_be_silently_read_as_xyz(tmp_path: Path, format_name: str):
    _, descriptors = _resolve(tmp_path, f"FORMAT {format_name}")
    with pytest.raises(md.CP2KMetadataError) as error:
        md.resolve_cp2k_md_metadata(
            tmp_path, descriptors, trajectory_artifact_id="ART-XYZ",
            upstream_job_reference="JOB-42", operation_id="md.rdf",
        )
    assert error.value.code == "CP2K_TRAJECTORY_FORMAT_MISMATCH"


def test_missing_format_is_explicitly_defaulted_to_xmol_and_xyz_is_accepted(tmp_path: Path):
    input_path, descriptors = _resolve(tmp_path, "")
    parsed = md._parse_cp2k_text(input_path, source_kind="input")
    assert parsed["trajectory_format"] == "XMOL"
    assert parsed["trajectory_format_status"] == "defaulted"
    context = md.resolve_cp2k_md_metadata(
        tmp_path, descriptors, trajectory_artifact_id="ART-XYZ",
        upstream_job_reference="JOB-42", operation_id="md.rdf",
    )
    assert context["frame_count"] == 2
    assert context["trajectory_artifact_id"] == "ART-XYZ"


def test_verified_same_job_conversion_requires_source_hash_and_parent_lineage(tmp_path: Path, monkeypatch):
    source = tmp_path / "positions.pdb"
    source.write_text("source", encoding="utf-8")
    source_sha = _sha(source)
    target = {
        "artifact_id": "ART-XYZ", "sha256": "b" * 64, "format_id": "xyz_trajectory",
        "role": "position_trajectory", "path": str(tmp_path / "positions.xyz"),
        "parent_artifact_ids": ["ART-PDB"],
        "record_provenance": {"conversion_provenance": {
            "status": "verified", "source_artifact_id": "ART-PDB",
            "source_sha256": source_sha, "source_format": "PDB",
            "target_format": "xyz_trajectory", "tool": "ASE", "tool_version": "3.0",
        }},
    }
    source_member = {"artifact_id": "ART-PDB", "sha256": source_sha, "format_id": "pdb", "job_reference": "JOB-42"}
    monkeypatch.setattr(md, "load_artifact_record", lambda root, aid: {"sha256": source_sha, "format_id": "pdb"})
    monkeypatch.setattr(md, "resolve_artifact_path", lambda root, aid: source)
    assert md._verified_converted_xyz(tmp_path, target, [source_member], source_format="PDB") is True
    assert md._verified_converted_xyz(tmp_path, target, [], source_format="PDB") is False


def test_explicit_xyz_format_is_parsed_as_declared_not_defaulted(tmp_path: Path):
    input_path, descriptors = _resolve(tmp_path, "FORMAT XYZ")
    parsed = md._parse_cp2k_text(input_path, source_kind="input")
    assert parsed["trajectory_format"] == "XYZ"
    assert parsed["trajectory_format_status"] == "extracted"
    context = md.resolve_cp2k_md_metadata(
        tmp_path, descriptors, trajectory_artifact_id="ART-XYZ",
        upstream_job_reference="JOB-42", operation_id="md.rdf",
    )
    assert context["frame_count"] == 2
