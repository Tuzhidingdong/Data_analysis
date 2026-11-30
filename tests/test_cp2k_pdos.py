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
from data_analysis.inventory import detect_format


STATE_RESOLVED = """# Projected DOS for atomic kind H at iteration step i = 1
# E(Fermi) = 0.100000 a.u. = 2.721139 eV
# E(HOCO)  = 0.000000 a.u. = 0.000000 eV
#          MO Energy[a.u.]      Occupation      Total       s
       1  -0.500000        2.000000  1.00000000  1.00000000
       2   0.200000        0.000000  0.50000000  0.50000000
"""

STATE_RESOLVED_EIGENVALUE = """# Projected DOS for atomic kind CU at iteration step i = 1
# E(Fermi) = -0.050049 a.u.
# MO Eigenvalue [a.u.] Occupation s p d f
1 -0.369641 1.000000 0.8 0.1 0.1 0.0
2 -0.200000 1.000000 0.7 0.2 0.1 0.0
3  0.100000 0.000000 0.1 0.2 0.5 0.2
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


def test_state_resolved_cp2k_eigenvalue_header_without_total_column_preserves_units_and_values():
    result = parse_cp2k_pdos_from_text("aimd-ALPHA_k1-1.pdos", STATE_RESOLVED_EIGENVALUE)

    assert result["format_variant"] == "state_resolved"
    assert result["energy_unit"] == "eV"
    assert result["energy_values_ev"] == pytest.approx(
        [-0.369641 * HARTREE_TO_EV, -0.2 * HARTREE_TO_EV, 0.1 * HARTREE_TO_EV]
    )
    assert result["state_records"][0]["mo_index"] == 1
    assert result["state_records"][0]["occupation"] == pytest.approx(1.0)
    assert [item["column_label"] for item in result["projections"]] == ["s", "p", "d", "f"]
    assert [item["source_locator"]["column_index_1based"] for item in result["projections"]] == [4, 5, 6, 7]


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
    assert result["data"]["calculation_family"] == "unknown"
    assert result["data"]["energy_reference"] == "unknown"
    assert result["data"]["energy_values_ev"] is None
    assert result["data"]["energy_values_candidate_ev"] is not None
    assert result["source_sha256"] == result["data"]["source_sha256"]


def test_reader_routes_cp2k_mo_eigenvalue_header_without_total_to_builtin_native_parser(tmp_path: Path):
    source = _write(tmp_path / "aimd-ALPHA_k1-1.pdos", STATE_RESOLVED_EIGENVALUE)
    result = read_dft_file(source)

    assert result["status"] == "parsed"
    assert result["reader_id"] == "cp2k-pdos-native"
    assert result["data"]["format_variant"] == "state_resolved"
    assert result["data"]["energy_unit"] == "eV"
    assert result["data"]["energy_values_ev"] is None
    assert result["data"]["energy_values_candidate_ev"] == pytest.approx(
        [-0.369641 * HARTREE_TO_EV, -0.2 * HARTREE_TO_EV, 0.1 * HARTREE_TO_EV]
    )
    assert [item["column_label"] for item in result["data"]["projections"]] == ["s", "p", "d", "f"]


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
        return parse_cp2k_pdos(
            source,
            calculation_family="ground_state_dft",
            task_family_evidence={"evidence_type": "synthetic_test_fixture", "source_file_name": filename},
        )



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
        calculation_family="ground_state_dft",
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
        calculation_family="ground_state_dft",
        calculation_reference_id="fixture-calc",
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
        calculation_family="ground_state_dft",
        calculation_reference_id="fixture-calc",
    )
    assert combined["status"] == "completed"
    combined_manifest_path = project / combined["result"]["manifest_artifact"]["path"]
    combined_manifest = json.loads(combined_manifest_path.read_text(encoding="utf-8"))
    assert {item["spin_channel"] for item in combined_manifest["series"]} == {"ALPHA", "BETA"}
    combined_analysis = json.loads(Path(combined["result"]["analysis_run_path"]).read_text(encoding="utf-8"))
    assert combined_analysis["input_artifact_ids"] == artifact_ids


GROUND_STATE_INPUT = """&GLOBAL
  PROJECT test_project
  RUN_TYPE ENERGY
&END GLOBAL
&FORCE_EVAL
  METHOD QS
  &DFT
  &END DFT
&END FORCE_EVAL
"""

XAS_TDP_INPUT = """&GLOBAL
  PROJECT xas_project
  RUN_TYPE ENERGY
&END GLOBAL
&FORCE_EVAL
  METHOD QS
  &DFT
    &XAS_TDP
      N_EXCITED 5
    &END XAS_TDP
  &END DFT
&END FORCE_EVAL
"""


def _registered_pdos_ids(project: Path, manifest: dict) -> list[str]:
    ids = []
    for artifact_id in manifest["artifact_ids"]:
        record_path = project / "registry" / "artifacts" / f"{artifact_id}.json"
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if record.get("format_id") == "cp2k_pdos":
            ids.append(artifact_id)
    return ids


def _register_file_set(project: Path, incoming: Path, files: dict[str, str]) -> tuple[dict, list[str]]:
    incoming.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        _write(incoming / name, content)
    manifest = register_inputs(project, incoming, source_class="computational_output")
    return manifest, _registered_pdos_ids(project, manifest)


def _state_fixture_with_columns(labels: str, row1: str, row2: str) -> str:
    return (
        "# Projected DOS for atomic kind H at iteration step i = 1\n"
        "# E(Fermi) = 0.100000 a.u. = 2.721139 eV\n"
        f"#          MO Energy[a.u.]      Occupation      {labels}\n"
        f"{row1}\n{row2}\n"
    )


def test_task_family_inventory_distinguishes_ground_state_xas_and_unknown(tmp_path: Path):
    ground = _write(tmp_path / "ground.inp", GROUND_STATE_INPUT)
    xas = _write(tmp_path / "xas.inp", XAS_TDP_INPUT)
    unknown_text = GROUND_STATE_INPUT.replace("RUN_TYPE ENERGY", "RUN_TYPE MD")
    unknown = _write(tmp_path / "unknown.inp", unknown_text)

    ground_evidence = detect_format(ground)["calculation_family_evidence"]
    xas_evidence = detect_format(xas)["calculation_family_evidence"]
    unknown_evidence = detect_format(unknown)["calculation_family_evidence"]

    assert ground_evidence["calculation_family"] == "ground_state_dft"
    assert ground_evidence["source_sha256"]
    assert ground_evidence["source_locator"]["line_number"] == 3
    assert xas_evidence["calculation_family"] == "xas_tdp"
    assert xas_evidence["source_locator"]["section"] == "XAS_TDP"
    assert unknown_evidence["calculation_family"] == "unknown"


def test_unknown_task_family_never_exposes_candidate_energy_as_ks_axis(tmp_path: Path):
    source = _write(tmp_path / "unclassified.pdos", STATE_RESOLVED)
    result = parse_cp2k_pdos(source)

    assert result["calculation_family"] == "unknown"
    assert result["source_energy_reference"] == "absolute"
    assert result["energy_reference"] == "unknown"
    assert result["energy_values_candidate_ev"] is not None
    assert result["energy_values_ev"] is None
    assert all(item["energy_ev"] is None for item in result["state_records"])


def test_resource_byte_limit_is_checked_before_opening_or_materializing_file(tmp_path: Path, monkeypatch):
    source = _write(tmp_path / "large.pdos", STATE_RESOLVED + ("x" * 4096))

    def forbidden_open(*args, **kwargs):
        raise AssertionError("parser opened/materialized a file already known to exceed max_source_bytes")

    monkeypatch.setattr(Path, "open", forbidden_open)
    with pytest.raises(Cp2kPdosParseError, match="configured limit"):
        parse_cp2k_pdos(source, max_source_bytes=128)



@pytest.mark.parametrize(
    ("content", "limits", "message"),
    [
        (STATE_RESOLVED, {"max_line_bytes": 16}, "line 1 exceeds"),
        (STATE_RESOLVED, {"max_header_lines": 2}, "header exceeds"),
        (STATE_RESOLVED, {"max_columns": 3}, "columns"),
        (
            STATE_RESOLVED + "       3   0.300000        0.000000  0.20000000  0.10000000\\n",
            {"max_rows": 2},
            "row safety limit",
        ),
    ],
)
def test_incremental_parser_enforces_line_header_column_and_row_caps(
    tmp_path: Path, content: str, limits: dict, message: str
):
    source = _write(tmp_path / "bounded.pdos", content)
    with pytest.raises(Cp2kPdosParseError, match=message):
        parse_cp2k_pdos(source, **limits)


def test_plot_uses_linked_xas_tdp_input_evidence_to_fail_closed(tmp_path: Path):
    project = tmp_path / "project"
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "xas_project.inp": XAS_TDP_INPUT,
            "xas_project-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    assert len(pdos_ids) == 1

    with pytest.raises(ValueError, match="XAS_TDP"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=pdos_ids,
            projection_selectors=["s"],
            energy_reference="absolute",
        )


def test_plot_refuses_unknown_task_family_without_explicit_evidence(tmp_path: Path):
    source = _write(tmp_path / "unlinked.pdos", STATE_RESOLVED)
    project = tmp_path / "project"
    manifest = register_inputs(project, source, source_class="computational_output")

    with pytest.raises(ValueError, match="task family is unknown"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=manifest["artifact_ids"],
            projection_selectors=["s"],
        )


def test_same_calculation_absolute_axis_alignment_is_allowed_from_one_linked_input(tmp_path: Path):
    project = tmp_path / "project"
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "test_project.inp": GROUND_STATE_INPUT,
            "test_project-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
            "test_project-BETA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    assert len(pdos_ids) == 2
    result = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=pdos_ids,
        projection_selectors=["s"],
        energy_reference="absolute",
    )
    payload = json.loads((project / result["result"]["manifest_artifact"]["path"]).read_text(encoding="utf-8"))
    assert payload["plot_plan"]["energy_alignment_decision"]["mode"] == "same_verified_calculation_input"
    assert len(set(payload["plot_plan"]["energy_alignment_decision"]["calculation_reference_ids"])) == 1

    input_ids = []
    for artifact_id in manifest["artifact_ids"]:
        record = json.loads((project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8"))
        if record.get("format_id") == "cp2k_input":
            input_ids.append(artifact_id)
    assert len(input_ids) == 1

    normalized_id = result["result"]["normalized_dataset_artifact"]["artifact_id"]
    normalized_record = json.loads(
        (project / "registry" / "artifacts" / f"{normalized_id}.json").read_text(encoding="utf-8")
    )
    assert input_ids[0] in normalized_record["parent_artifact_ids"]

    analysis = json.loads(Path(result["result"]["analysis_run_path"]).read_text(encoding="utf-8"))
    assert set(analysis["input_artifact_ids"]) == set(pdos_ids + input_ids)


def test_different_calculation_absolute_axes_require_alignment_provenance_or_opt_in(tmp_path: Path):
    project = tmp_path / "project"
    calc1 = GROUND_STATE_INPUT.replace("test_project", "calc_one")
    calc2 = GROUND_STATE_INPUT.replace("test_project", "calc_two")
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "calc_one.inp": calc1,
            "calc_one-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
            "calc_two.inp": calc2,
            "calc_two-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    assert len(pdos_ids) == 2
    common = {
        "project_root": project,
        "artifact_ids": pdos_ids,
        "projection_selectors": ["s"],
        "energy_reference": "absolute",
    }
    with pytest.raises(ValueError, match="different or unidentified calculations"):
        run_dft_operation("dft.pdos.plot", **common)

    result = run_dft_operation(
        "dft.pdos.plot",
        **common,
        potential_alignment_provenance={
            "method": "vacuum_level_alignment",
            "description": "Synthetic test provenance for an explicitly aligned pair.",
            "evidence_locator": "tests/fixtures/alignment/test-evidence.json",
        },
    )
    payload = json.loads((project / result["result"]["manifest_artifact"]["path"]).read_text(encoding="utf-8"))
    assert payload["plot_plan"]["energy_alignment_decision"]["mode"] == "caller_supplied_potential_alignment_provenance"
    assert payload["plot_plan"]["energy_alignment_decision"]["provenance"]["method"] == "vacuum_level_alignment"



def test_caller_calculation_reference_id_does_not_authorize_absolute_axis_overlay(tmp_path: Path):
    project = tmp_path / "project"
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "calc_one-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
            "calc_two-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    common = {
        "project_root": project,
        "artifact_ids": pdos_ids,
        "projection_selectors": ["s"],
        "energy_reference": "absolute",
        "calculation_family": "ground_state_dft",
        "calculation_reference_id": "caller-claims-same-calculation",
    }
    with pytest.raises(ValueError, match="different or unidentified calculations"):
        run_dft_operation("dft.pdos.plot", **common)

    result = run_dft_operation(
        "dft.pdos.plot",
        **common,
        allow_unaligned_absolute=True,
    )
    manifest_path = project / result["result"]["manifest_artifact"]["path"]
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    decision = payload["plot_plan"]["energy_alignment_decision"]
    assert decision["mode"] == "explicit_unaligned_absolute_opt_in"
    assert decision["calculation_reference_ids"] == [None, None]
    assert decision["caller_calculation_reference_ids"] == [
        "caller-claims-same-calculation",
        "caller-claims-same-calculation",
    ]


def test_unresolved_linked_cp2k_include_cannot_be_overridden_by_caller_assertion(tmp_path: Path):
    project = tmp_path / "project"
    input_with_include = GROUND_STATE_INPUT + "\n@INCLUDE 'external.inc'\n"
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "test_project.inp": input_with_include,
            "test_project-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    evidence = detect_format(
        next((tmp_path / "incoming").glob("test_project.inp"))
    )["calculation_family_evidence"]
    assert evidence["calculation_family"] == "unknown"
    assert evidence["reason"] == "cp2k_input_contains_unresolved_include"

    with pytest.raises(ValueError, match="caller calculation_family assertions cannot override it"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=pdos_ids,
            projection_selectors=["s"],
            energy_reference="absolute",
            calculation_family="ground_state_dft",
        )


def test_unreadable_linked_cp2k_input_cannot_be_overridden_by_caller_assertion(
    tmp_path: Path, monkeypatch
):
    import data_analysis.dft_pdos_plot as pdos_plot

    project = tmp_path / "project"
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "test_project.inp": GROUND_STATE_INPUT,
            "test_project-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    input_ids = []
    for artifact_id in manifest["artifact_ids"]:
        record = json.loads(
            (project / "registry" / "artifacts" / f"{artifact_id}.json").read_text(encoding="utf-8")
        )
        if record.get("format_id") == "cp2k_input":
            input_ids.append(artifact_id)
    assert len(input_ids) == 1
    input_artifact_id = input_ids[0]

    original_resolve = pdos_plot.resolve_artifact_path

    def fail_linked_input(root, artifact_id):
        if artifact_id == input_artifact_id:
            raise FileNotFoundError("injected missing linked CP2K input")
        return original_resolve(root, artifact_id)

    monkeypatch.setattr(pdos_plot, "resolve_artifact_path", fail_linked_input)
    with pytest.raises(ValueError, match="linked_cp2k_input_unreadable"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=pdos_ids,
            projection_selectors=["s"],
            energy_reference="absolute",
            calculation_family="ground_state_dft",
        )


def test_caller_task_family_assertion_is_distinct_from_registered_input_evidence(tmp_path: Path):
    project = tmp_path / "project"
    unknown_input = GROUND_STATE_INPUT.replace("RUN_TYPE ENERGY", "RUN_TYPE MD")
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "test_project.inp": unknown_input,
            "test_project-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    result = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=pdos_ids,
        projection_selectors=["s"],
        energy_reference="absolute",
        calculation_family="ground_state_dft",
    )
    normalized_path = project / result["result"]["normalized_dataset_artifact"]["path"]
    normalized = json.loads(normalized_path.read_text(encoding="utf-8"))
    family_evidence = normalized["source_artifacts"][0]["calculation_family_evidence"]
    assert family_evidence["evidence_type"] == "caller_assertion_over_inconclusive_input"
    assert family_evidence["calculation_family"] == "ground_state_dft"
    assert family_evidence["underlying_input_evidence"]["calculation_family"] == "unknown"
    assert family_evidence["underlying_input_evidence"]["evidence_type"] == "registered_cp2k_input_artifact"


def test_implicit_default_projection_uses_intersection_of_available_columns(tmp_path: Path):
    first = _state_fixture_with_columns(
        "Total s p",
        "1 -0.5 2.0 1.0 0.8 0.2",
        "2  0.2 0.0 0.5 0.4 0.1",
    )
    second = _state_fixture_with_columns(
        "Total s d",
        "1 -0.5 2.0 1.0 0.7 0.3",
        "2  0.2 0.0 0.5 0.2 0.3",
    )
    project = tmp_path / "project"
    manifest, pdos_ids = _register_file_set(
        project,
        tmp_path / "incoming",
        {
            "same-ALPHA_k1-1_0.pdos": first,
            "same-BETA_k1-1_0.pdos": second,
        },
    )
    result = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=pdos_ids,
        energy_reference="auto",
        calculation_family="ground_state_dft",
        calculation_reference_id="synthetic-shared-calculation",
    )
    payload = json.loads((project / result["result"]["manifest_artifact"]["path"]).read_text(encoding="utf-8"))
    assert payload["plot_plan"]["projection_selectors"] == ["s"]
    assert {item["projection"] for item in payload["series"]} == {"s"}


def _make_explicit_plot_project(tmp_path: Path) -> tuple[Path, str]:
    project = tmp_path / "project"
    source = _write(tmp_path / "input.pdos", STATE_RESOLVED)
    manifest = register_inputs(project, source, source_class="computational_output")
    return project, manifest["artifact_ids"][0]


@pytest.mark.parametrize("fail_after", [1, 3])
def test_failure_after_artifact_registration_keeps_every_registered_file_and_journals_state(
    tmp_path: Path, monkeypatch, fail_after: int
):
    import data_analysis.dft_pdos_plot as pdos_plot

    project, artifact_id = _make_explicit_plot_project(tmp_path)
    original = pdos_plot.register_derived_artifact
    calls = 0

    def register_then_fail(*args, **kwargs):
        nonlocal calls
        result = original(*args, **kwargs)
        calls += 1
        if calls == fail_after:
            raise RuntimeError("injected Artifact registration failure")
        return result

    monkeypatch.setattr(pdos_plot, "register_derived_artifact", register_then_fail)
    with pytest.raises(RuntimeError, match="injected Artifact"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=[artifact_id],
            projection_selectors=["s"],
            calculation_family="ground_state_dft",
        )

    journal_paths = list((project / "registry" / "operations").glob("pdos-*.json"))
    assert len(journal_paths) == 1
    journal = json.loads(journal_paths[0].read_text(encoding="utf-8"))
    assert journal["status"] == "partial_failed"
    assert len(journal["registered_artifacts"]) == fail_after
    for item in journal["registered_artifacts"]:
        target = project / item["relative_path"]
        assert target.is_file()
        assert item["hash_matches"] is True


def test_analysis_run_persistence_failure_keeps_registered_outputs_recoverable(tmp_path: Path, monkeypatch):
    import data_analysis.dft_pdos_plot as pdos_plot

    project, artifact_id = _make_explicit_plot_project(tmp_path)

    def fail_analysis_run(**kwargs):
        raise RuntimeError("injected Analysis Run persistence failure")

    monkeypatch.setattr(pdos_plot, "create_dft_analysis_run_from_project", fail_analysis_run)
    with pytest.raises(RuntimeError, match="Analysis Run persistence"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=[artifact_id],
            projection_selectors=["s"],
            calculation_family="ground_state_dft",
        )

    journal_path = next((project / "registry" / "operations").glob("pdos-*.json"))
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    assert journal["status"] == "partial_failed"
    assert len(journal["registered_artifacts"]) == 5
    assert all((project / item["relative_path"]).is_file() for item in journal["registered_artifacts"])


def test_export_failure_cleans_unregistered_staging_directory_and_allows_retry(tmp_path: Path, monkeypatch):
    import data_analysis.dft_pdos_plot as pdos_plot

    project, artifact_id = _make_explicit_plot_project(tmp_path)
    original_export = pdos_plot.export_figure

    def fail_export(*args, **kwargs):
        raise RuntimeError("injected export failure")

    monkeypatch.setattr(pdos_plot, "export_figure", fail_export)
    with pytest.raises(RuntimeError, match="export failure"):
        run_dft_operation(
            "dft.pdos.plot",
            project_root=project,
            artifact_ids=[artifact_id],
            projection_selectors=["s"],
            calculation_family="ground_state_dft",
        )

    journal_path = next((project / "registry" / "operations").glob("pdos-*.json"))
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    assert journal["status"] == "failed_cleaned"
    assert journal["registered_artifacts"] == []
    assert not (project / journal["output_directory"]).exists()

    monkeypatch.setattr(pdos_plot, "export_figure", original_export)
    retry = run_dft_operation(
        "dft.pdos.plot",
        project_root=project,
        artifact_ids=[artifact_id],
        projection_selectors=["s"],
        calculation_family="ground_state_dft",
    )
    assert retry["status"] == "completed"
    assert retry["result"]["operation_journal_status"] == "committed"
