from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_analysis.cp2k_pdos import HARTREE_TO_EV, Cp2kPdosParseError, parse_cp2k_pdos
from data_analysis.dft_operations import run_dft_operation
from data_analysis.dft_pdos_plot import _resolve_energy_reference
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
    result = parse_cp2k_pdos_from_text("H.pdos", content)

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
            STATE_RESOLVED + "       3   0.300000        0.000000  0.20000000  0.10000000\n",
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


def test_caller_task_family_assertion_remains_distinct_from_input_evidence(tmp_path: Path):
    from data_analysis.artifact_store import load_artifact_record, resolve_artifact_path
    from data_analysis.dft_pdos_plot import _resolve_calculation_family

    unknown_input = GROUND_STATE_INPUT.replace("RUN_TYPE ENERGY", "RUN_TYPE MD")
    project_root = tmp_path / "project"
    project, pdos_ids = _register_file_set(
        project_root,
        tmp_path / "incoming",
        {
            "test_project.inp": unknown_input,
            "test_project-ALPHA_k1-1_0.pdos": STATE_RESOLVED,
        },
    )
    assert len(pdos_ids) == 1
    record = load_artifact_record(project_root, pdos_ids[0])
    source_path = resolve_artifact_path(project_root, pdos_ids[0])
    family, evidence, input_id = _resolve_calculation_family(
        project_root, record, source_path, "ground_state_dft"
    )
    assert family == "ground_state_dft"
    assert evidence["evidence_type"] == "caller_assertion_over_inconclusive_input"
    assert evidence["calculation_family"] == "ground_state_dft"
    assert evidence["underlying_input_evidence"]["calculation_family"] == "unknown"
    assert input_id is not None


def test_modular_set_include_cp2k_input_with_format_overrides_unlocks_pdos_gate(
    tmp_path: Path, monkeypatch
):
    from data_analysis.dft_pdos_plot import _run_cp2k_pdos_plot_impl
    from data_analysis.inventory import inventory_directory

    project = tmp_path / "project"
    incoming = tmp_path / "incoming"
    (incoming / "settings").mkdir(parents=True)
    (incoming / "settings" / "force_eval.inc").write_text(
        "&FORCE_EVAL\n  METHOD QS\n  &DFT\n  &END DFT\n&END FORCE_EVAL\n",
        encoding="utf-8",
    )
    (incoming / "test_project.inp").write_text(
        "@SET project_name test_project\n"
        "&GLOBAL\n  PROJECT \${project_name}\n  RUN_TYPE ENERGY\n&END GLOBAL\n"
        "@INCLUDE 'settings/force_eval.inc'\n",
        encoding="utf-8",
    )
    (incoming / "test_project-ALPHA_k1-1_0.pdos").write_text(
        STATE_RESOLVED,
        encoding="utf-8",
    )

    manifest = register_inputs(
        project,
        incoming,
        source_class="computational_output",
        format_overrides={"test_project.inp": "cp2k_input"},
    )
    pdos_ids = _registered_pdos_ids(project, manifest)
    assert len(pdos_ids) == 1

    input_record = next(
        json.loads(path.read_text(encoding="utf-8"))
        for path in (project / "registry" / "artifacts").glob("*.json")
        if json.loads(path.read_text(encoding="utf-8")).get("format_id") == "cp2k_input"
    )
    evidence = input_record["format"]["calculation_family_evidence"]
    assert evidence["calculation_family"] == "ground_state_dft"
    assert evidence["project_name"] == "test_project"
    assert len(evidence["included_source_files"]) == 1
    assert evidence["included_source_files"][0]["sha256"]

    inventory = inventory_directory(
        project,
        registry_path=Path(__file__).parents[1] / "registries" / "formats.json",
    )
    inventoried_input = next(
        item for item in inventory
        if item["relative_path"] == input_record["stored_relative_path"]
    )
    assert inventoried_input["format"]["calculation_family_evidence"]["calculation_family"] == "ground_state_dft"

    def stop_after_family_gate(*args, **kwargs):
        raise RuntimeError("modular CP2K input passed the dft.pdos.plot task-family gate")

    import data_analysis.dft_pdos_plot as pdos_plot
    monkeypatch.setattr(pdos_plot, "_resolve_energy_reference", stop_after_family_gate)
    with pytest.raises(RuntimeError, match="passed the dft.pdos.plot task-family gate"):
        _run_cp2k_pdos_plot_impl(
            project_root=project,
            artifact_ids=pdos_ids,
            projection_selectors=["s"],
            energy_reference="absolute",
            _output_dir=tmp_path / "unused-pdos-output",
            _journal_path="registry/operations/test-modular-pdos.json",
        )


def test_modular_cp2k_include_refuses_unregistered_files_and_path_escape(tmp_path: Path):
    from data_analysis.inventory import _cp2k_task_family_evidence

    batch_root = tmp_path / "batch"
    batch_root.mkdir()
    outside = tmp_path / "outside.inc"
    outside.write_text("&FORCE_EVAL\n&DFT\n&END DFT\n&END FORCE_EVAL\n", encoding="utf-8")
    deck = batch_root / "project.inp"
    deck.write_text(
        "@SET project_name project\n"
        "&GLOBAL\n PROJECT \${project_name}\n RUN_TYPE ENERGY\n&END GLOBAL\n"
        "@INCLUDE '../outside.inc'\n",
        encoding="utf-8",
    )
    verified_files = {
        "project.inp": {
            "path": str(deck),
            "sha256": __import__("hashlib").sha256(deck.read_bytes()).hexdigest(),
            "artifact_id": "ART-INPUT",
        }
    }
    evidence = _cp2k_task_family_evidence(
        deck,
        batch_root=batch_root,
        batch_files=verified_files,
    )
    assert evidence["calculation_family"] == "unknown"
    assert evidence["reason"] == "cp2k_input_include_path_untrusted"
