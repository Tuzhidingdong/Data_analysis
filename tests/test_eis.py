from __future__ import annotations
import csv
import hashlib
import json
import math
from pathlib import Path
import pytest
from data_analysis.eis import analyze_eis, fit_randles, parse_eis

def _write_xy(path: Path, rows, header=("Freq/Hz", "Re(Z)/Ohm", "Im(Z)/Ohm")):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)

def test_parse_generic_csv_and_preserve_source_order(tmp_path: Path):
    source = tmp_path / "sample.csv"
    _write_xy(source, [(1000, 10, -1), (100, 12, -4), (10, 15, -2)])
    result = parse_eis(source, tmp_path / "parsed")
    assert result["point_count"] == 3 and result["frequency_order"] == "decreasing"
    with (tmp_path / "parsed" / "eis_spectrum.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [float(row["frequency_hz"]) for row in rows] == [1000, 100, 10]
    assert float(rows[0]["z_imag_ohm"]) == -1 and float(rows[0]["minus_z_imag_ohm"]) == 1

def test_parse_gamry_dta_and_negative_imaginary_sign(tmp_path: Path):
    source = tmp_path / "sample.DTA"
    source.write_text(
        "EXPLAIN\tSome instrument metadata\nDATE\t2026-01-01\nZCURVE\t3\n"
        "Pt\tFreq/Hz\tZreal/Ohm\t-Zimag/Ohm\tZmod/Ohm\n"
        "0\t1000\t10\t1\t10.05\n1\t100\t12\t4\t12.65\n2\t10\t15\t2\t15.13\n",
        encoding="utf-8",
    )
    result = parse_eis(source, tmp_path / "parsed", frequency_column="Freq/Hz",
                       z_real_column="Zreal/Ohm", z_imag_column="-Zimag/Ohm")
    assert result["format_id"] == "gamry_dta"
    assert result["imaginary_convention_input"] == "negative_imaginary"
    with (tmp_path / "parsed" / "eis_spectrum.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert float(rows[0]["z_imag_ohm"]) == -1 and float(rows[0]["minus_z_imag_ohm"]) == 1

def test_headerless_input_requires_explicit_mapping_and_sign(tmp_path: Path):
    source = tmp_path / "data.xy"
    source.write_text("1000 10 1\n100 12 4\n10 15 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="explicit imaginary_convention"):
        parse_eis(source, tmp_path / "out", has_header=False, frequency_column=0, z_real_column=1, z_imag_column=2)
    result = parse_eis(
        source, tmp_path / "out2", has_header=False, frequency_column=0,
        z_real_column=1, z_imag_column=2, frequency_unit="Hz",
        impedance_unit="ohm", imaginary_convention="negative_imaginary",
    )
    assert result["point_count"] == 3

def test_parser_rejects_nonpositive_frequency_and_nonempty_output(tmp_path: Path):
    source = tmp_path / "bad.csv"
    _write_xy(source, [(100, 1, -1), (0, 2, -2), (10, 3, -3)])
    with pytest.raises(ValueError, match="positive"):
        parse_eis(source, tmp_path / "out")
    _write_xy(source, [(100, 1, -1), (10, 2, -2), (1, 3, -3)])
    output = tmp_path / "full"
    output.mkdir()
    (output / "keep").write_text("x")
    with pytest.raises(FileExistsError):
        parse_eis(source, output)

def test_eis_metrics_return_measured_endpoints_and_relaxation_screen(tmp_path: Path):
    source = tmp_path / "canonical.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["frequency_hz", "z_real_ohm", "z_imag_ohm"])
        writer.writerows([(1000, 5, -1), (100, 8, -5), (10, 12, -2), (1, 14, -0.2)])
    result = analyze_eis(source, tmp_path / "metrics")
    assert result["high_frequency_point"]["frequency_hz"] == 1000
    assert result["low_frequency_point"]["frequency_hz"] == 1
    assert result["most_negative_imaginary_point"]["frequency_hz"] == 100
    assert result["most_negative_imaginary_point"]["characteristic_time_constant_s"] == pytest.approx(1 / (2 * math.pi * 100))

def _randles_spectrum(path: Path, rs=5.0, rct=40.0, cdl=2e-4):
    rows = []
    for frequency in [100000, 50000, 20000, 10000, 5000, 2000, 1000, 500, 200, 100, 50, 20, 10, 5]:
        omega = 2 * math.pi * frequency
        zc = 1 / (1j * omega * cdl)
        zp = 1 / (1 / rct + 1 / zc)
        z = rs + zp
        rows.append((frequency, z.real, z.imag))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["frequency_hz", "z_real_ohm", "z_imag_ohm"])
        writer.writerows(rows)

def test_randles_rc_fit_recovers_synthetic_parameters(tmp_path: Path):
    pytest.importorskip("scipy")
    source = tmp_path / "spectrum.csv"
    _randles_spectrum(source)
    result = fit_randles(source, tmp_path / "fit", circuit="randles_rc",
                         initial_guess={"Rs": 4.0, "Rct": 30.0, "Cdl": 1e-4})
    assert result["success"] is True
    assert result["fitted_parameters"]["Rs"] == pytest.approx(5.0, rel=1e-3)
    assert result["fitted_parameters"]["Rct"] == pytest.approx(40.0, rel=1e-3)
    assert result["fitted_parameters"]["Cdl"] == pytest.approx(2e-4, rel=1e-3)

def test_randles_fit_rejects_automatic_or_unknown_circuit(tmp_path: Path):
    with pytest.raises(ValueError, match="supported explicit circuits"):
        fit_randles(tmp_path / "missing.csv", tmp_path / "fit", circuit="auto",
                    initial_guess={"Rs": 1, "Rct": 1, "Cdl": 1})

def test_impedance_units_are_explicitly_converted_to_ohm(tmp_path: Path):
    source = tmp_path / "milliohm.csv"
    _write_xy(source, [(100, 1000, -200), (10, 2000, -400), (1, 3000, -600)],
              header=("Freq/Hz", "Re(Z)/mOhm", "Im(Z)/mOhm"))
    report = parse_eis(source, tmp_path / "parsed")
    assert report["impedance_unit_input"] == "mohm"
    with (tmp_path / "parsed" / "eis_spectrum.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert float(rows[0]["z_real_ohm"]) == pytest.approx(1.0)
    assert float(rows[0]["z_imag_ohm"]) == pytest.approx(-0.2)

def test_generic_eis_without_impedance_units_requires_user_declaration(tmp_path: Path):
    source = tmp_path / "unitless.csv"
    _write_xy(source, [(100, 1, -1), (10, 2, -2), (1, 3, -3)],
              header=("Freq/Hz", "Re(Z)", "Im(Z)"))
    with pytest.raises(ValueError, match="impedance unit is not declared"):
        parse_eis(source, tmp_path / "bad")
    report = parse_eis(source, tmp_path / "good", impedance_unit="ohm")
    assert report["impedance_unit_input"] == "ohm"

def test_eis_plot_outputs_nyquist_and_bode_files(tmp_path: Path):
    pytest.importorskip("matplotlib")
    from data_analysis.eis import plot_eis
    from data_analysis.figure_style import FigureStyleError, load_style_profile, resolve_font_family
    try:
        resolve_font_family(load_style_profile())
    except FigureStyleError:
        pytest.skip("Arial or the explicitly authorized Liberation Sans font is not installed")
    source = tmp_path / "canonical.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["frequency_hz", "z_real_ohm", "z_imag_ohm"])
        writer.writerows([(1000, 5, -1), (100, 8, -5), (10, 12, -2)])
    report = plot_eis(source, tmp_path / "plots")
    assert set(report["plot_files"]) == {
        "nyquist/figure.tiff", "nyquist/figure.svg",
        "bode/figure.tiff", "bode/figure.svg",
    }
    assert all((tmp_path / "plots" / name).is_file() for name in report["plot_files"])
    assert not list((tmp_path / "plots").rglob("*.png"))
    assert not list((tmp_path / "plots").rglob("*.pdf"))
    for figure_name in ("nyquist", "bode"):
        figure_dir = tmp_path / "plots" / figure_name
        manifest = json.loads((figure_dir / "figure_manifest.json").read_text(encoding="utf-8"))
        preflight = json.loads((figure_dir / "preflight_report.json").read_text(encoding="utf-8"))
        assert set(manifest["outputs"]) == {"tiff", "svg"}
        assert preflight["status"] != "FAIL"
    assert len(report["source_data_artifacts"]) == 2
    assert len(report["figure_artifacts"]) == 4
    assert len(report["outputs"]) == 6
    assert len(report["outputs"]) == 6
    assert len(report["figure_artifacts"]) == 4
    assert all(len(item["figure_artifacts"]) == 2 for item in report["figure_summaries"])
    artifact_root = tmp_path / "registry" / "artifacts"
    for figure in report["figure_summaries"]:
        assert len(figure["figure_artifacts"]) == 2
        for artifact in figure["figure_artifacts"]:
            record = json.loads(
                (artifact_root / f"{artifact['artifact_id']}.json").read_text(encoding="utf-8")
            )
            assert record["provenance"]["source_data_artifact_id"] == figure["source_data_artifact_id"]
            assert record["provenance"]["source_data_sha256"] == figure["source_data_sha256"]
            stored_figure = tmp_path / record["stored_relative_path"]
            assert stored_figure.is_file()
            assert hashlib.sha256(stored_figure.read_bytes()).hexdigest() == record["sha256"]
    assert report["evidence"]["source_artifact_id"]
    assert len(report["evidence"]["source_data_artifact_ids"]) == 2
    assert all(item["source_data_artifact_id"] for item in report["figure_summaries"])
    nyquist_summary = next(
        item for item in report["source_data_artifacts"]
        if "nyquist" in Path(item["path"]).name
    )
    bode_summary = next(
        item for item in report["source_data_artifacts"]
        if "bode" in Path(item["path"]).name
    )
    nyquist_path = tmp_path / nyquist_summary["path"]
    with nyquist_path.open("r", encoding="utf-8", newline="") as stream:
        nyquist = list(csv.DictReader(stream))
    assert [float(row["Z_real_ohm [ohm]"]) for row in nyquist] == [5.0, 8.0, 12.0]
    assert [float(row["minus_Z_imag_ohm [ohm]"]) for row in nyquist] == [1.0, 5.0, 2.0]
    bode_path = tmp_path / bode_summary["path"]
    with bode_path.open("r", encoding="utf-8", newline="") as stream:
        bode = list(csv.DictReader(stream))
    assert [float(row["frequency_hz [Hz]"]) for row in bode] == [10.0, 100.0, 1000.0]
    assert [float(row["impedance_modulus_ohm [ohm]"]) for row in bode] == pytest.approx([
        math.hypot(12, -2), math.hypot(8, -5), math.hypot(5, -1)
    ])
    assert [float(row["phase_degree [degree]"]) for row in bode] == pytest.approx([
        math.degrees(math.atan2(-2, 12)), math.degrees(math.atan2(-5, 8)), math.degrees(math.atan2(-1, 5))
    ])

def test_frequency_unit_is_detected_or_explicitly_declared_and_converted(tmp_path: Path):
    source = tmp_path / "kilohertz.csv"
    _write_xy(source, [(100, 1, -0.1), (10, 2, -0.2), (1, 3, -0.3)],
              header=("Freq/kHz", "Re(Z)/Ohm", "Im(Z)/Ohm"))
    report = parse_eis(source, tmp_path / "parsed")
    assert report["frequency_unit_input"] == "kHz"
    assert report["frequency_max_hz"] == pytest.approx(100000)

def test_frequency_without_unit_label_requires_explicit_unit(tmp_path: Path):
    source = tmp_path / "no_frequency_unit.csv"
    _write_xy(source, [(100, 1, -0.1), (10, 2, -0.2), (1, 3, -0.3)],
              header=("Frequency", "Re(Z)/Ohm", "Im(Z)/Ohm"))
    with pytest.raises(ValueError, match="frequency unit is not declared"):
        parse_eis(source, tmp_path / "bad")
    report = parse_eis(source, tmp_path / "good", frequency_unit="Hz")
    assert report["frequency_unit_input"] == "Hz"
