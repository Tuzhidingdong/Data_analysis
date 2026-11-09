from __future__ import annotations

import csv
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
                               min_distance_points=3, wavelength_angstrom=1.5406)
    assert report["peak_count"] == 1
    peak = report["peaks"][0]
    assert peak["two_theta"] == pytest.approx(15.0, abs=0.06)
    assert peak["fwhm_degree"] == pytest.approx(0.424, rel=0.2)
    assert peak["d_spacing_angstrom"] == pytest.approx(5.91, rel=0.02)

def test_peak_detection_does_not_write_inside_original_received(tmp_path: Path):
    source = tmp_path / "peak.csv"
    source.write_text("x,y\n1,1\n2,4\n3,1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        analyze_xrd_peaks(source, tmp_path / "original_received" / "out")
