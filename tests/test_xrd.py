from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import pytest

from data_analysis.xrd import analyze_xrd_peaks, parse_xrd_file, parse_xrdml, parse_xy

def test_parse_xy_keeps_axis_order_and_detects_header(tmp_path: Path):
    source = tmp_path / "sample.xy"
    source.write_text("two_theta,intensity\n10,2\n11,3\n12,2\n", encoding="utf-8")
    result = parse_xy(source)
    assert result["x_label"] == "two_theta"
    assert result["point_count"] == 3
    assert result["x_values"] == [10.0, 11.0, 12.0]

def test_parse_xy_refuses_non_monotonic_axis(tmp_path: Path):
    source = tmp_path / "bad.xy"
    source.write_text("10 1\n12 2\n11 3\n", encoding="utf-8")
    with pytest.raises(ValueError, match="strictly increasing"):
        parse_xy(source, has_header=False)

def test_xrdml_parses_positions_intensities_and_wavelength(tmp_path: Path):
    source = tmp_path / "sample.xrdml"
    source.write_text("""<?xml version="1.0"?>
<xrdMeasurements xmlns="http://www.xrdml.com/XRDMeasurement/1.5">
 <xrdMeasurement>
  <usedWavelength><kAlpha1>1.5406</kAlpha1></usedWavelength>
  <scan mode="通常">
   <dataPoints>
    <positions axis="2Theta"><startPosition>10</startPosition><endPosition>12</endPosition></positions>
    <commonCountingTime>1</commonCountingTime>
    <intensities>10 20 15</intensities>
   </dataPoints>
  </scan>
 </xrdMeasurement>
</xrdMeasurements>""", encoding="utf-8")
    result = parse_xrdml(source)
    assert result["scan_count"] == 1
    assert result["scans"][0]["axis_values"] == [10.0, 11.0, 12.0]
    assert result["scans"][0]["signal_values"] == [10.0, 20.0, 15.0]
    assert result["scans"][0]["wavelength_angstrom"] == 1.5406

def test_xrdml_counts_with_attenuation_are_separated(tmp_path: Path):
    source = tmp_path / "counts.xrdml"
    source.write_text("""<xrdMeasurements><xrdMeasurement><scan><dataPoints>
<positions axis="2Theta"><startPosition>10</startPosition><endPosition>12</endPosition></positions>
<counts>10 20 30</counts><commonBeamAttenuationFactor>0.5</commonBeamAttenuationFactor>
</dataPoints></scan></xrdMeasurement></xrdMeasurements>""", encoding="utf-8")
    result = parse_xrdml(source)
    assert result["scans"][0]["signal_values"] == [10, 20, 30]
    assert result["scans"][0]["attenuation_corrected_values"] == [5, 10, 15]

def test_xrd_file_outputs_separate_scan_csv_and_metadata(tmp_path: Path):
    source = tmp_path / "sample.xy"
    source.write_text("10 1\n11 2\n12 1\n", encoding="utf-8")
    report = parse_xrd_file(source, tmp_path / "out", has_header=False)
    assert report["output_scan_count"] == 1
    with (tmp_path / "out" / "scan_001.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert len(rows) == 4

def test_peak_detection_and_bragg_d_spacing(tmp_path: Path):
    source = tmp_path / "peak.csv"
    values = []
    for i in range(201):
        x = 10 + i * 0.05
        y = 2 + 100 * math.exp(-0.5 * ((x - 15) / 0.18) ** 2)
        values.append((x, y))
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["two_theta", "intensity"])
        writer.writerows(values)
    report = analyze_xrd_peaks(source, tmp_path / "peaks", min_prominence=5,
                               min_distance_points=3, wavelength_angstrom=1.5406,
                               x_axis_kind="two_theta")
    assert report["peak_count"] == 1
    peak = report["peaks"][0]
    assert peak["x_position"] == pytest.approx(15.0, abs=0.06)
    assert peak["fwhm_x"] == pytest.approx(0.424, rel=0.2)
    assert peak["d_spacing_angstrom"] == pytest.approx(5.91, rel=0.02)

def test_peak_detection_does_not_write_inside_original_received(tmp_path: Path):
    source = tmp_path / "peak.csv"
    source.write_text("x,y\n1,1\n2,4\n3,1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        analyze_xrd_peaks(source, tmp_path / "original_received" / "out")

def test_peak_parser_accepts_headerless_xy_without_dropping_first_point(tmp_path: Path):
    source = tmp_path / "headerless.xy"
    source.write_text("10 1\n11 5\n12 1\n", encoding="utf-8")
    report = analyze_xrd_peaks(source, tmp_path / "out", min_prominence=1)
    assert report["point_count"] == 3
    assert report["peak_count"] == 1
    assert report["peaks"][0]["x_position"] == 11.0
    assert report["peaks"][0]["d_spacing_angstrom"] is None

def test_xrdml_counts_with_divergence_correction_are_refused(tmp_path: Path):
    source = tmp_path / "counts_divergence.xrdml"
    source.write_text("""<xrdMeasurements><xrdMeasurement><scan><dataPoints>
<positions axis="2Theta"><startPosition>10</startPosition><endPosition>12</endPosition></positions>
<counts>10 20 30</counts><commonBeamDivergenceFactor>1.1</commonBeamDivergenceFactor>
</dataPoints></scan></xrdMeasurement></xrdMeasurements>""", encoding="utf-8")
    with pytest.raises(ValueError, match="divergence correction"):
        parse_xrdml(source)

def test_openreadout_vendor_scan_route_is_complete_and_provenanced(monkeypatch, tmp_path: Path):
    import data_analysis.openreadout as openreadout
    from data_analysis.xrd import parse_xrd_file
    source = tmp_path / "bruker.raw"
    source.write_bytes(b"RAW4.00" + b"reference fixture")
    calls = []
    def fake_run(path, *, action, extra_args=(), timeout_seconds=120, executable=None, strict=False):
        calls.append((action, tuple(extra_args)))
        if action == "info":
            return {"ok": True, "payload": {
                "ok": True, "tool": {"version": "1.2.3"},
                "data": {
                    "file": {
                        "format": {"id": "bruker-raw"},
                        "traces": [{
                            "sweep_count": 1,
                            "channels": [{"index": 0, "name": "intensity"}],
                            "extra": {"range_wavelength_angstrom": 1.5406}
                        }],
                        "assurance": {"level": "validated"},
                        "notes": ["instrument metadata note"],
                        "experiment": {
                            "instrument": {"vendor": "Bruker", "model": "D8"},
                            "measurements": [{
                                "kind": "trace", "indices": [0], "what": "X-ray diffraction",
                                "parameters": {
                                    "wavelength_kalpha1": {"value": 1.5406, "unit": "angstrom"}
                                }
                            }]
                        }
                    },
                    "vendor": {"instrument": {"Model": "D8", "SerialNo": "TEST-0001"}},
                    "provenance": {"experiment.instrument.model": {"source": "InstrumentDescription"}}
                }
            }}
        return {"ok": True, "payload": {"ok": True, "data": {
            "truncated": False, "sample_count": 3, "sweep_sample_count": 3,
            "axis": {"first": 10.0, "step": 1.0, "unit": "degree", "quantity": "2Theta"},
            "channels": [
                {"index": 0, "name": "intensity", "unit": "counts",
                 "samples": [1.0, 2.0, 1.0]},
                {"index": 1, "name": "attenuation_factor", "unit": "fraction",
                 "samples": [1.0, 0.5, 1.0]}
            ]
        }}}
    monkeypatch.setattr(openreadout, "run_openreadout", fake_run)
    report = parse_xrd_file(source, tmp_path / "out")
    assert [call[0] for call in calls] == ["info", "trace"]
    assert calls[0][1] == ("--view", "full", "--vendor")
    assert "--max-samples" in calls[1][1]
    assert report["output_scan_count"] == 1
    assert report["format_id"] == "openreadout_xrd"
    assert report["reader"]["version"] == "1.2.3"
    assert report["reader_info"]["file"]["experiment"]["instrument"]["model"] == "D8"
    assert report["reader_info"]["vendor"]["instrument"]["SerialNo"] == "TEST-0001"
    assert "experiment.instrument.model" in report["reader_info"]["provenance"]
    assert "instrument metadata note" in report["warnings"]
    assert report["scans"][0]["point_count"] == 3
    assert report["scans"][0]["wavelength_angstrom"] == 1.5406
    assert [channel["name"] for channel in report["scans"][0]["channels"]] == [
        "intensity", "attenuation_factor"
    ]
    assert (tmp_path / "out" / "scan_001.csv").exists()
    with (tmp_path / "out" / "scan_001.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["axis_value", "intensity", "attenuation_factor"]
    assert len(rows) == 4
    assert rows[1] == ["10.0", "1.0", "1.0"]
    assert rows[2] == ["11.0", "2.0", "0.5"]
    with (tmp_path / "out" / "xrd_scans.json").open(encoding="utf-8") as stream:
        stored_report = json.load(stream)
    assert stored_report["reader_info"]["file"]["experiment"]["measurements"][0]["parameters"]["wavelength_kalpha1"]["value"] == 1.5406
    assert stored_report["reader_info"]["vendor"]["instrument"]["Model"] == "D8"
    assert stored_report["scans"][0]["channels"][1]["unit"] == "fraction"
