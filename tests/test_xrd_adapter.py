from __future__ import annotations

import hashlib
import json
from pathlib import Path

from data_analysis.adapters.xrd import XrdAdapter
from data_analysis.core.contracts import to_dict
from data_analysis.xrd import parse_xrd_file


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_xrd_adapter_matches_legacy_xy_outputs(tmp_path: Path):
    source = tmp_path / "sample.xy"
    source.write_text("two_theta,intensity\n10,2\n11,5\n12,3\n", encoding="utf-8")
    legacy_dir, adapter_dir = tmp_path / "legacy", tmp_path / "adapter"

    legacy = parse_xrd_file(source, legacy_dir)
    result = XrdAdapter().parse(source, adapter_dir, source_artifact_id="ART-XRD-1")

    assert result.status == "parsed"
    assert result.assurance == "unverified"
    assert result.source_artifact_ids == ("ART-XRD-1",)
    assert result.source_sha256 == (legacy["source_sha256"],)
    assert (legacy_dir / "scan_001.csv").read_bytes() == (adapter_dir / "scan_001.csv").read_bytes()
    assert json.loads((legacy_dir / "xrd_scans.json").read_text()) == json.loads(
        (adapter_dir / "xrd_scans.json").read_text()
    )
    assert all(item.sha256 == _sha256(adapter_dir / item.path) for item in result.outputs)
    assert result.source_locators[0]["point_count"] == 3
    json.dumps(to_dict(result))


def test_xrd_adapter_handles_xrdml_and_preserves_scan_metadata(tmp_path: Path):
    source = tmp_path / "sample.xrdml"
    source.write_text(
        """<?xml version="1.0"?>
<xrdMeasurements xmlns="http://www.xrdml.com/XRDMeasurement/1.5">
 <xrdMeasurement>
  <usedWavelength><kAlpha1>1.5406</kAlpha1></usedWavelength>
  <scan mode="continuous"><dataPoints>
   <positions axis="2Theta"><startPosition>10</startPosition><endPosition>12</endPosition></positions>
   <intensities>10 20 15</intensities>
  </dataPoints></scan>
 </xrdMeasurement>
</xrdMeasurements>
""",
        encoding="utf-8",
    )
    result = XrdAdapter().parse(source, tmp_path / "derived")
    assert result.status == "parsed"
    assert result.metadata["format_id"] == "panalytical_xrdml"
    assert result.metadata["scans"][0]["wavelength_angstrom"] == 1.5406
    assert (tmp_path / "derived" / "scan_001.csv").is_file()


def test_xrd_adapter_marks_skipped_malformed_rows_partial(tmp_path: Path):
    source = tmp_path / "malformed.xy"
    source.write_text("10 1\n11 2\ninvalid row value\n12 1\n", encoding="utf-8")
    result = XrdAdapter().parse(source, tmp_path / "derived", has_header=False)
    assert result.status == "partial"
    assert result.metadata["malformed_rows"]
    assert result.warnings


def test_xrd_adapter_capability_is_dependency_free():
    capability = XrdAdapter().check_capability()
    assert capability.available is True
