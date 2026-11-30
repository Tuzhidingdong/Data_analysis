from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis.cp2k_pdos import HARTREE_TO_EV, Cp2kPdosParseError, parse_cp2k_pdos
from data_analysis.dft_operations import run_dft_operation
from data_analysis.dft_pdos_plot import _resolve_energy_reference
from data_analysis.figure_preflight import preflight_manifest
from data_analysis.dft_readers import read_dft_file
from data_analysis.register import register_inputs


STATE_RESOLVED = """# Projected DOS for atomic kind H at iteration step i = 1
# E(Fermi) = 0.100000 a.u. = 2.721139 eV
# E(HOCO)  = 0.000000 a.u. = 0.000000 eV
#          MO Energy[a.u.]      Occupation      Total       s
       1  -0.500000        2.000000  1.00000000  1.00000000
       2   0.200000        0.000000  0.50000000  0.50000000
"""

BROADENED_CURVE = """# Projected DOS for atom list 1 at iteration step i = 1
# E(Fermi) = 0.200000 a.u. = 5.442277 eV
# E(HOCO)  = 0.100000 a.u. = 2.721139 eV
# Energy zero: AUTO -> FERMI
# Broadening: Gaussian, width 0.100000 eV
# Energy[eV]  total  s  p
-5.00000000  0.10000000  0.04000000  0.06000000
 0.00000000  1.00000000  0.40000000  0.60000000
 5.00000000  0.20000000  0.10000000  0.10000000
"""


def _write(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_state_resolved_cp2k_layout_preserves_mo_weights_spin_scope_and_source():
    source = Path("ALPHA_k1-1_0.pdos")
    result = parse_cp2k_pdos_from_text(source.name, STATE_RESOLVED)

    assert result["format_variant"] == "state_resolved"
    assert result["spin_channel"] == "ALPHA"
    assert result["scope"]["type"] == "atomic_kind"
    assert result["scope"]["kind_name"] == "H"
    assert result["scope"]["kind_index"] == 1
    assert result["energy_unit"] == "eV"
    assert result["energy_reference"] == "absolute"
    assert result["energy_values_ev"] == pytest.approx([-0.5 * HARTREE_TO_EV, 0.2 * HARTREE_TO_EV])
    assert result["state_records"][0]["mo_index"] == 1
    assert result["state_records"][0]["occupation"] == pytest.approx(2.0)
    assert result["projections"][0]["column_label"] == "Total"
    assert result["projections"][1]["column_label"] == "s"
    assert result["projections"][1]["values"] == pytest.approx([1.0, 0.5])
    assert result["projections"][1]["projection_unit"] == "dimensionless"
    assert result["projections"][1]["source_locator"]["column_index_1based"] == 5
    assert result["source_rows"]["count"] == 2
    assert result["fermi_energy"]["value_ev"] == pytest.approx(2.721139)


def test_cp2k_2026_curve_layout_preserves_list_scope_and_fermi_zero():
    result = parse_cp2k_pdos_from_text("project-BETA_list1-1_0.pdos", BROADENED_CURVE)

    assert result["format_variant"] == "broadened_curve"
    assert result["spin_channel"] == "BETA"
    assert result["scope"]["type"] == "atom_list"
    assert result["scope"]["list_index"] == 1
    assert result["scope"]["list_atom_count"] is None
    assert result["energy_reference"] == "E_minus_Efermi"
    assert result["energy_values_ev"] == pytest.approx([-5.0, 0.0, 5.0])
    assert result["projections"][0]["column_label"] == "total"
    assert result["projections"][1]["values"] == pytest.approx([0.04, 0.4, 0.1])
    assert result["projections"][1]["projection_unit"] == "states/eV"
    assert result["projections"][2]["source_locator"]["column_index_1based"] == 4




def test_curve_atom_list_header_must_match_filename_scope():
    mismatched_name = "project-BETA_list2-1_0.pdos"
    with pytest.raises(Cp2kPdosParseError, match="filename list index"):
        parse_cp2k_pdos_from_text(mismatched_name, BROADENED_CURVE)


def test_traditional_list_header_retains_atom_count_and_checks_filename():
    content = BROADENED_CURVE.replace(
        "Projected DOS for atom list 1 at iteration step i = 1",
        "Projected DOS for list 1 of 2 atoms, at iteration step i = 1",
    )
    result = parse_cp2k_pdos_from_text("project-BETA_list1-1_0.pdos", content)
    assert result["scope"]["list_index"] == 1
    assert result["scope"]["list_atom_count"] == 2


def test_cp2k_curve_auto_absolute_label_is_recognized_as_absolute():
    content = BROADENED_CURVE.replace("AUTO -> FERMI", "AUTO -> ABSOLUTE")
    result = parse_cp2k_pdos_from_text("project-BETA_list1-1_0.pdos", content)

    assert result["energy_reference"] == "absolute"
    assert result["energy_reference_assurance"] == "explicit_absolute"
    assert result["energy_zero_label"] == "AUTO -> ABSOLUTE"

def test_curve_hartree_density_is_normalized_reciprocally_to_states_per_ev():
    content = BROADENED_CURVE.replace("Energy[eV]", "Energy[a.u.]")
    content = content.replace("-5.00000000", "-0.183746")
    content = content.replace(" 0.00000000", " 0.00000000")
    content = content.replace(" 5.00000000", " 0.183746")
    content = content.replace("  0.10000000  0.04000000  0.06000000", f"  {HARTREE_TO_EV:.8f}  {HARTREE_TO_EV * 0.4:.8f}  {HARTREE_TO_EV * 0.6:.8f}")
    content = content.replace("  1.00000000  0.40000000  0.60000000", f"  {HARTREE_TO_EV * 2:.8f}  {HARTREE_TO_EV * 0.8:.8f}  {HARTREE_TO_EV * 1.2:.8f}")
    content = content.replace("  0.20000000  0.10000000  0.10000000", f"  {HARTREE_TO_EV * 0.5:.8f}  {HARTREE_TO_EV * 0.25:.8f}  {HARTREE_TO_EV * 0.25:.8f}")
    result = parse_cp2k_pdos_from_text("project-ALPHA_k1-1_0.pdos", content)

    assert result["energy_unit_source"] == "Hartree"
    assert result["energy_values_ev"] == pytest.approx([-5.0, 0.0, 5.0], abs=2e-4)
    assert result["projections"][1]["projection_unit"] == "states/eV"
    assert result["projections"][1]["normalization_scale"] == pytest.approx(1.0 / HARTREE_TO_EV)
    assert result["projections"][1]["values"][1] == pytest.approx(0.8)


def test_missing_energy_unit_is_preserved_as_unknown_and_never_guessed():
    content = STATE_RESOLVED.replace("MO Energy[a.u.]", "MO Energy")
    result = parse_cp2k_pdos_from_text("H.pdos", content)

    assert result["energy_unit"] == "unknown"
    assert result["energy_values_ev"] is None
    assert result["energy_values_source"] == pytest.approx([-0.5, 0.2])
    assert result["state_records"][0]["energy_ev"] is None
    assert result["state_records"][0]["energy_source_unit"] == "unknown"
    assert any("unit is missing" in warning for warning in result["warnings"])


def test_reader_routes_cp2k_pdos_to_builtin_native_parser(tmp_path: Path):
    source = _write(tmp_path / "ALPHA_k1-1_0.pdos", STATE_RESOLVED)
    result = read_dft_file(source)

    assert result["status"] == "parsed"
    assert result["format_id"] == "cp2k_pdos"
    assert result["reader_id"] == "cp2k-pdos-native"
    assert result["data"]["format_variant"] == "state_resolved"
    assert result["source_sha256"] == result["data"]["source_sha256"]


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        (
            "broken.pdos",
            BROADENED_CURVE.replace("  0.40000000  0.60000000", "  0.40000000"),
            "numeric columns",
        ),
        (
            "broken.pdos",
            BROADENED_CURVE.replace("0.40000000", "nan"),
            "non-finite",
        ),
        (
            "broken.pdos",
            BROADENED_CURVE.replace(" 5.00000000", " -5.00000000"),
            "strictly increasing",
        ),
        (
            "broken.pdos",
            STATE_RESOLVED + "#          MO Energy[a.u.] Occupation Total s\n3 0.300000 0.000000 0.1 0.1\n",
            "multiple PDOS data blocks",
        ),
        (
            "broken.pdos",
            "# Projected DOS for atomic kind H at iteration step i = 1\n# MO Energy[a.u.] Occupation Total s\n1 -0.5 2.0 1.0 1.0\n",
            "fewer than two",
        ),
    ],
)
def test_malformed_or_ambiguous_pdos_fails_closed(tmp_path: Path, filename: str, content: str, message: str):
    source = _write(tmp_path / filename, content)
    with pytest.raises(Cp2kPdosParseError, match=message):
        parse_cp2k_pdos(source)


def parse_cp2k_pdos_from_text(filename: str, content: str) -> dict:
    # Keep fixtures in memory-like temporary files so the public file parser remains the tested API.
    import tempfile

    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / filename
        source.write_text(content, encoding="utf-8")
        return parse_cp2k_pdos(source)



def test_auto_alignment_refuses_different_unknown_curve_energy_zeros():
    first = {
        "energy_reference": "unknown",
        "energy_zero_label": "AUTO -> HOCO",
        "fermi_energy": {"value_ev": 2.0},
        "hoco_energy": {"value_ev": 1.0},
    }
    second = {
        "energy_reference": "unknown",
        "energy_zero_label": "AUTO -> ABSOLUTE",
        "fermi_energy": {"value_ev": 3.0},
        "hoco_energy": {"value_ev": 1.5},
    }
    with pytest.raises(ValueError, match="incompatible or unknown energy zeros"):
        _resolve_energy_reference([first, second], "auto")


def test_auto_alignment_preserves_identical_hoco_zero_when_it_cannot_be_converted():
    first = {
        "energy_reference": "unknown",
        "energy_zero_label": "AUTO -> HOCO",
        "fermi_energy": None,
        "hoco_energy": None,
    }
    second = dict(first)
    reference, explanation = _resolve_energy_reference([first, second], "auto")
    assert reference == "source"
    assert "same source energy reference" in explanation


def test_broadened_curve_artifact_runs_through_normalization_and_plotting(tmp_path: Path):
    pytest.importorskip("matplotlib")
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    source = _write(incoming / "project-BETA_list1_curve-1_0.pdos", BROADENED_CURVE)
    project = tmp_path / "project"
    intake = register_inputs(project, source, source_class="computational_output")
    artifact_id = intake["artifact_ids"][0]

    result = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=[artifact_id],
        projection_selectors=["p"],
        energy_reference="auto",
        export_mode="draft",
    )

    assert result["status"] == "completed"
    summary = result["result"]
    normalized_path = project / summary["normalized_dataset_artifact"]["path"]
    normalized = json.loads(normalized_path.read_text(encoding="utf-8"))
    assert normalized["energy"]["reference"] == "E_minus_Efermi"
    assert normalized["projections"][0]["format_variant"] == "broadened_curve"
    assert normalized["projections"][0]["energy_values_ev"] == pytest.approx([-5.0, 0.0, 5.0])
    assert normalized["projections"][0]["values"] == pytest.approx([0.06, 0.6, 0.1])
    assert normalized["projections"][0]["projection_unit"] == "states/eV"

    manifest_path = project / summary["manifest_artifact"]["path"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["required_output_formats"] == ["png", "svg"]
    assert {Path(item["path"]).suffix for item in manifest["outputs"].values()} == {".png", ".svg"}
    assert manifest["preflight"]["fermi_lines"][0]["x"] == pytest.approx(0.0)

    analysis = json.loads(Path(summary["analysis_run_path"]).read_text(encoding="utf-8"))
    assert analysis["input_artifact_ids"] == [artifact_id]
    assert len(analysis["output_artifact_ids"]) == 5
    assert analysis["dft_provenance"]["qc_status"] == "not_assessed"

def test_pdos_plot_operation_registers_figure_manifest_preflight_and_analysis_run(tmp_path: Path):
    pytest.importorskip("matplotlib")
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    alpha_source = _write(incoming / "project-ALPHA_k1-1_0.pdos", STATE_RESOLVED)
    beta_source = _write(incoming / "project-BETA_k1-1_0.pdos", STATE_RESOLVED)
    project = tmp_path / "project"
    alpha_manifest = register_inputs(project, alpha_source, source_class="computational_output")
    beta_manifest = register_inputs(project, beta_source, source_class="computational_output")
    alpha_id = alpha_manifest["artifact_ids"][0]
    beta_id = beta_manifest["artifact_ids"][0]
    artifact_ids = [alpha_id, beta_id]

    result = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=artifact_ids,
        projection_selectors=["s"],
        spin_channels=["ALPHA"],
        energy_reference="auto",
        export_mode="draft",
    )

    assert result["status"] == "completed"
    summary = result["result"]
    assert summary["status"] in {"PASS", "WARN"}
    assert summary["analysis_run_id"]
    assert summary["preview_path"].endswith(".png")
    assert len(summary["figure_artifacts"]) == 2

    manifest_path = project / summary["manifest_artifact"]["path"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["operation_id"] == "dft.pdos.plot"
    assert manifest["plot_plan"]["energy_reference"] == "E_minus_Efermi"
    assert manifest["plot_plan"]["spin_channels"] == ["ALPHA"]
    assert manifest["plot_plan"]["excluded_artifact_ids"] == [beta_id]
    assert manifest["source_artifacts"][0]["sha256"]
    assert manifest["required_output_formats"] == ["png", "svg"]
    assert manifest["physical_canvas"]["layout_engine"] == "constrained"
    assert manifest["plot_plan"]["width_selection_reason"]
    assert {Path(item["path"]).suffix for item in manifest["outputs"].values()} == {".png", ".svg"}

    analysis_path = Path(summary["analysis_run_path"])
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    assert analysis["input_artifact_ids"] == [alpha_id]
    assert len(analysis["output_artifact_ids"]) == 5
    assert analysis["dft_provenance"]["qc_status"] == "not_assessed"

    preflight_path = project / summary["preflight_artifact"]["path"]
    preflight = json.loads(preflight_path.read_text(encoding="utf-8"))
    assert preflight["status"] in {"PASS", "WARN"}
    assert preflight["summary"]["failure_count"] == 0
    durable_preflight = preflight_manifest(manifest_path)
    assert durable_preflight["status"] in {"PASS", "WARN"}
    assert durable_preflight["summary"]["failure_count"] == 0

    combined = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=artifact_ids,
        projection_selectors=["s"],
        energy_reference="auto",
        export_mode="draft",
    )
    assert combined["status"] == "completed"
    combined_manifest_path = project / combined["result"]["manifest_artifact"]["path"]
    combined_manifest = json.loads(combined_manifest_path.read_text(encoding="utf-8"))
    assert {item["spin_channel"] for item in combined_manifest["series"]} == {"ALPHA", "BETA"}
    combined_analysis = json.loads(Path(combined["result"]["analysis_run_path"]).read_text(encoding="utf-8"))
    assert combined_analysis["input_artifact_ids"] == artifact_ids
