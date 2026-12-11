from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

from data_analysis.dft_electronic_properties import (
    parse_multiwfn_bond_order_output,
    validate_cp2k_gth_molden,
)
from data_analysis.cp2k_cube import parse_cube_file
from data_analysis.dft_operations import run_dft_operation
from data_analysis.register import register_inputs

BOHR_TO_ANGSTROM = 0.529177210903


def _cube_text(
    values: np.ndarray,
    *,
    vectors_angstrom=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    origin_angstrom=(0.0, 0.0, 0.0),
) -> str:
    values = np.asarray(values, dtype=float)
    vectors_bohr = np.asarray(vectors_angstrom, dtype=float) / BOHR_TO_ANGSTROM
    origin_bohr = np.asarray(origin_angstrom, dtype=float) / BOHR_TO_ANGSTROM
    lines = [
        "Synthetic scalar volumetric field",
        "Generated for generic unit tests",
        f"1 {origin_bohr[0]:.16g} {origin_bohr[1]:.16g} {origin_bohr[2]:.16g}",
    ]
    for count, vector in zip(values.shape, vectors_bohr):
        lines.append(f"{count} {vector[0]:.16g} {vector[1]:.16g} {vector[2]:.16g}")
    lines.append("1 0.0 0.0 0.0 0.0")
    flat = values.ravel(order="C")
    lines.extend(
        " ".join(f"{value:.16e}" for value in flat[start:start + 6])
        for start in range(0, flat.size, 6)
    )
    return "\n".join(lines) + "\n"


def _register_cube(
    project: Path,
    incoming: Path,
    name: str,
    values: np.ndarray,
    *,
    quantity: str = "electron_density",
    origin_angstrom=(0.0, 0.0, 0.0),
    provenance: dict | None = None,
) -> str:
    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / name
    source.write_text(
        _cube_text(values, origin_angstrom=origin_angstrom),
        encoding="ascii",
    )
    metadata = {
        "field_quantity": quantity,
        "field_unit": "e/angstrom^3",
        **(provenance or {}),
    }
    manifest = register_inputs(
        project,
        source,
        source_class="computational_output",
        format_id="gaussian_cube",
        provenance=metadata,
    )
    return manifest["artifact_ids"][0]


def _register_text_artifact(
    project: Path,
    incoming: Path,
    name: str,
    content: str,
    *,
    format_id: str = "cp2k_output",
    provenance: dict | None = None,
) -> str:
    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / name
    source.write_text(content, encoding="utf-8")
    manifest = register_inputs(
        project,
        source,
        source_class="computational_output",
        format_id=format_id,
        provenance=provenance or {},
    )
    return manifest["artifact_ids"][0]


def _molden_text(*, oxygen_q: float = 6.0, occupied: tuple[float, ...] = (2, 2, 2, 2)) -> str:
    mo_records = []
    for index, value in enumerate(occupied, start=1):
        mo_records.extend([
            "Sym= A",
            f"Ene= {-1.0 / index:.6f}",
            "Spin= Alpha",
            f"Occup= {value:.6f}",
        ])
    return "\n".join([
        "[Molden Format]",
        "[Atoms] Angs",
        f"O 1 {oxygen_q:.6f} 0.000000 0.000000 0.000000",
        "H 2 1.000000 0.000000 0.000000 0.950000",
        "H 3 1.000000 0.900000 0.000000 -0.300000",
        "[GTO]",
        "1 0",
        "s 1 1.00",
        "1.000000 1.000000",
        "[MO]",
        *mo_records,
        "",
    ])


def _register_molden(project: Path, tmp_path: Path, *, oxygen_q: float = 6.0) -> tuple[str, Path]:
    incoming = tmp_path / "molden-input"
    incoming.mkdir(parents=True, exist_ok=True)
    source = incoming / "wavefunction.molden"
    source.write_text(_molden_text(oxygen_q=oxygen_q), encoding="utf-8")
    manifest = register_inputs(
        project,
        source,
        source_class="computational_output",
        format_id="molden",
        provenance={
            "pseudopotential_family": "GTH-PBE",
            "effective_core_charges": {"O": "q6", "H": "q1"},
        },
    )
    return manifest["artifact_ids"][0], source


def _molden_handoff(artifact_id: str, source: Path) -> dict:
    return {
        "artifact_id": artifact_id,
        "path": str(source),
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "pseudopotential_family": "GTH-PBE",
        "effective_core_charges": {"O": "q6", "H": "q1"},
    }


def _condensed_inputs(project: Path, tmp_path: Path, *, mismatch: bool = False) -> dict:
    ids = [
        _register_text_artifact(project, tmp_path / state, f"{state}.out", "&END\\n")
        for state in ("neutral", "cation", "anion")
    ]
    neutral = [
        {"atom_index": 1, "element": "O", "net_charge": 0.20},
        {"atom_index": 2, "element": "H", "net_charge": -0.10},
        {"atom_index": 3, "element": "H", "net_charge": -0.10},
    ]
    cation = [
        {"atom_index": 1, "element": "O", "net_charge": 0.35},
        {"atom_index": 2, "element": "H", "net_charge": -0.05},
        {"atom_index": 3, "element": "N" if mismatch else "H", "net_charge": -0.05},
    ]
    anion = [
        {"atom_index": 1, "element": "O", "net_charge": 0.00},
        {"atom_index": 2, "element": "H", "net_charge": -0.10},
        {"atom_index": 3, "element": "H", "net_charge": -0.10},
    ]
    states = {}
    for key, rows, artifact_id in zip(
        ("neutral_n", "cation_n_minus_1", "anion_n_plus_1"),
        (neutral, cation, anion),
        ids,
    ):
        states[key] = {
            "artifact_id": artifact_id,
            "population_method": "cp2k_hirshfeld",
            "atom_charges": rows,
        }
    return {"project_root": project, "fukui_states": states}


def test_real_space_fukui_cube_formulas_integrals_and_boundary_warning(tmp_path: Path):
    project = tmp_path / "project"
    neutral = np.ones((2, 2, 2), dtype=float)
    cation = np.full((2, 2, 2), 0.875, dtype=float)
    anion = np.full((2, 2, 2), 1.125, dtype=float)
    ids = {
        "neutral_n": _register_cube(
            project, tmp_path / "n", "neutral.cube", neutral,
            provenance={"r_space_total_charge_abs": 2.0e-3},
        ),
        "cation_n_minus_1": _register_cube(project, tmp_path / "nm1", "cation.cube", cation),
        "anion_n_plus_1": _register_cube(project, tmp_path / "np1", "anion.cube", anion),
    }

    result = run_dft_operation(
        "dft.fukui.analysis",
        project_root=project,
        fukui_states={key: {"artifact_id": value} for key, value in ids.items()},
    )
    assert result["status"] == "completed"
    payload = result["result"]["real_space_cube"]
    assert payload["integrated_fukui_e"]["fukui_plus"] == pytest.approx(1.0)
    assert payload["integrated_fukui_e"]["fukui_minus"] == pytest.approx(1.0)
    assert payload["integrated_fukui_e"]["fukui_zero"] == pytest.approx(1.0)
    assert payload["boundary_charge_leakage_warnings"][0]["state"] == "neutral_n"

    outputs = {Path(item["relative_path"]).name: item for item in result["output_artifacts"]}
    assert {"fukui_plus.cube", "fukui_minus.cube", "fukui_zero.cube", "fukui_cube_summary.json"} == set(outputs)
    assert all(item["sha256"] for item in outputs.values())
    expected_field = np.full((2, 2, 2), 0.125, dtype=float)
    for filename in ("fukui_plus.cube", "fukui_minus.cube", "fukui_zero.cube"):
        parsed = parse_cube_file(
            project / outputs[filename]["relative_path"],
            field_role="fukui_function",
            field_name=filename,
            field_unit="e/angstrom^3",
        )
        np.testing.assert_allclose(parsed.values, expected_field, rtol=0.0, atol=2.0e-14)
    for descriptor in outputs.values():
        assert set(descriptor["artifact"]["parent_artifact_ids"]) == set(ids.values())


def test_real_space_fukui_accepts_two_states_and_blocks_tot_density(tmp_path: Path):
    project = tmp_path / "project"
    neutral = _register_cube(project, tmp_path / "n", "neutral.cube", np.ones((2, 2, 2)))
    cation = _register_cube(project, tmp_path / "nm1", "cation.cube", np.full((2, 2, 2), 0.875))
    result = run_dft_operation(
        "dft.fukui.analysis",
        project_root=project,
        fukui_states={
            "neutral_n": {"artifact_id": neutral},
            "cation_n_minus_1": {"artifact_id": cation},
        },
    )
    names = {Path(item["relative_path"]).name for item in result["output_artifacts"]}
    assert "fukui_minus.cube" in names
    assert "fukui_plus.cube" not in names
    assert "fukui_zero.cube" not in names

    total_id = _register_cube(
        project, tmp_path / "total", "TOT_DENSITY_CUBE.cube",
        np.ones((2, 2, 2)), quantity="total_charge_density",
    )
    with pytest.raises(ValueError, match="TOT_DENSITY_CUBE/total_charge_density"):
        run_dft_operation(
            "dft.fukui.analysis",
            project_root=project,
            fukui_states={
                "neutral_n": {"artifact_id": neutral},
                "anion_n_plus_1": {"artifact_id": total_id},
            },
        )


def test_real_space_fukui_blocks_origin_mismatch(tmp_path: Path):
    project = tmp_path / "project"
    neutral = _register_cube(project, tmp_path / "n", "neutral.cube", np.ones((2, 2, 2)))
    anion = _register_cube(
        project, tmp_path / "np1", "anion.cube", np.full((2, 2, 2), 1.125),
        origin_angstrom=(0.01, 0.0, 0.0),
    )
    with pytest.raises(ValueError, match="Cube grids are not exactly compatible"):
        run_dft_operation(
            "dft.fukui.analysis",
            project_root=project,
            fukui_states={
                "neutral_n": {"artifact_id": neutral},
                "anion_n_plus_1": {"artifact_id": anion},
            },
        )


def test_condensed_fukui_sign_convention_determinism_and_atom_identity(tmp_path: Path):
    project = tmp_path / "project"
    parameters = _condensed_inputs(project, tmp_path)
    first = run_dft_operation("dft.fukui.analysis", **parameters)
    second = run_dft_operation("dft.fukui.analysis", **parameters)
    first_outputs = {Path(x["relative_path"]).name: x for x in first["output_artifacts"]}
    second_outputs = {Path(x["relative_path"]).name: x for x in second["output_artifacts"]}
    assert first_outputs["condensed_fukui.csv"]["sha256"] == second_outputs["condensed_fukui.csv"]["sha256"]
    assert first_outputs["fukui_summary.json"]["sha256"] == second_outputs["fukui_summary.json"]["sha256"]
    summary_path = project / first_outputs["fukui_summary.json"]["relative_path"]
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["charge_sign_convention"] == "net_charge_q = Z - N_elec"
    assert summary["top_fukui_plus_sites"][0]["atom_index"] == 1
    assert summary["top_fukui_minus_sites"][0]["atom_index"] == 1
    with (project / first_outputs["condensed_fukui.csv"]["relative_path"]).open(
        "r", encoding="utf-8", newline=""
    ) as stream:
        rows = list(__import__("csv").DictReader(stream))
    assert float(rows[0]["fukui_plus"]) == pytest.approx(0.20)
    assert float(rows[0]["fukui_minus"]) == pytest.approx(0.15)
    assert float(rows[0]["fukui_zero"]) == pytest.approx(0.175)

    mismatch = _condensed_inputs(project, tmp_path / "mismatch", mismatch=True)
    with pytest.raises(ValueError, match="atom indices/elements differ"):
        run_dft_operation("dft.fukui.analysis", **mismatch)


def test_cp2k_gth_molden_audit_reconciles_q_values_and_mo_occupations(tmp_path: Path):
    molden = tmp_path / "synthetic.molden"
    molden.write_text(_molden_text(), encoding="utf-8")
    report = validate_cp2k_gth_molden(
        molden,
        effective_core_charges={"O": "q6", "H": "q1"},
        pseudopotential_family="GTH-PBE",
    )
    assert report["gth_valence_only"] is True
    assert report["electron_count_mismatch"] is False
    assert report["mo_occupied_electrons"] == pytest.approx(8.0)
    assert report["recommended_primary_charge_method"] == "CP2K_NATIVE_HIRSHFELD"
    assert report["cm5_adch_trust_status"] == "UNVERIFIED_GTH_VALENCE_ONLY"

    bad = tmp_path / "wrong-q.molden"
    bad.write_text(_molden_text(oxygen_q=8.0, occupied=(2, 2, 2, 1)), encoding="utf-8")
    bad_report = validate_cp2k_gth_molden(
        bad,
        effective_core_charges={"O": "q6", "H": "q1"},
        pseudopotential_family="GTH-PBE",
    )
    assert bad_report["effective_charge_mismatches"]
    assert bad_report["electron_count_mismatch"] is True
    assert bad_report["status"] == "blocked"

    incomplete_map = validate_cp2k_gth_molden(
        molden,
        effective_core_charges={"O": "q6"},
        pseudopotential_family="GTH-PBE",
    )
    assert incomplete_map["status"] == "blocked"
    assert any(
        item.get("error") == "effective_core_charges has no entry for this element"
        for item in incomplete_map["effective_charge_mismatches"]
    )


def test_multiwfn_parser_accepts_pairwise_mayer_and_fuzzy_rows():
    output = "\n".join([
        "Mayer bond order analysis",
        "# 1: 1(O ) 2(H ) 0.87654321",
        "# 2: 1(O ) 3(H ) 0.76543210",
    ])
    rows = parse_multiwfn_bond_order_output(output)
    assert rows[0]["atom_i"] == 1
    assert rows[0]["element_i"] == "O"
    assert rows[0]["atom_j"] == 2
    assert rows[0]["bond_order"] == pytest.approx(0.87654321)


def test_multiwfn_parser_accepts_open_shell_alpha_beta_total_rows():
    output = "\\n".join([
        "Mayer bond order analysis",
        "# 1: 1(C ) 2(O ) Alpha: 0.280000 Beta: 0.279000 Total: 0.559000",
        "# 2: 1(C ) 3(O ) 0.345000",
    ])
    rows = parse_multiwfn_bond_order_output(output)
    assert len(rows) == 2
    open_shell = rows[0]
    assert (open_shell["atom_i"], open_shell["atom_j"]) == (1, 2)
    assert open_shell["bond_order"] == pytest.approx(0.559)
    assert open_shell["total_bond_order"] == pytest.approx(0.559)
    assert open_shell["alpha_bond_order"] == pytest.approx(0.280)
    assert open_shell["beta_bond_order"] == pytest.approx(0.279)
    closed_shell = rows[1]
    assert closed_shell["bond_order"] == pytest.approx(0.345)
    assert "alpha_bond_order" not in closed_shell
    assert "beta_bond_order" not in closed_shell


def test_multiwfn_bond_order_mocks_binary_and_registers_molden_lineage(tmp_path: Path, monkeypatch):
    import data_analysis.dft_electronic_properties as electronic

    project = tmp_path / "project"
    artifact_id, source = _register_molden(project, tmp_path)
    sequences = {
        "mayer": "# 1: 1(O ) 2(H ) 0.850000\n",
        "fuzzy": "# 1: 1(O ) 2(H ) 0.790000\n",
    }

    def fake_run(_path, method, _executable, _timeout):
        return {"status": "success", "returncode": 0, "stdout": sequences[method], "stderr": ""}

    monkeypatch.setattr(electronic, "_run_multiwfn_bond_order", fake_run)
    result = run_dft_operation(
        "dft.multiwfn.bond_order",
        project_root=project,
        molden_artifact_id=artifact_id,
        molden=_molden_handoff(artifact_id, source),
        multiwfn_path="mock-Multiwfn",
        atom_pairs=[[1, 2]],
        request_cm5=True,
        expected_total_charge=0.0,
    )
    assert result["status"] == "completed"
    summary = result["result"]
    assert summary["source_molden"]["sha256"] == _molden_handoff(artifact_id, source)["sha256"]
    assert summary["gth_molden_preflight"]["gth_valence_only"] is True
    assert summary["cm5_adch_trust_status"] == "UNVERIFIED_GTH_VALENCE_ONLY"
    assert summary["recommended_primary_charge_method"] == "CP2K_NATIVE_HIRSHFELD"
    outputs = {Path(item["relative_path"]).name: item for item in result["output_artifacts"]}
    assert {"bond_orders.csv", "bond_orders_summary.json"} == set(outputs)
    csv_text = (project / outputs["bond_orders.csv"]["relative_path"]).read_text(encoding="utf-8")
    assert "0.85" in csv_text
    for output in outputs.values():
        assert artifact_id in output["artifact"]["parent_artifact_ids"]
        assert output["sha256"]


def test_multiwfn_cm5_adch_charge_gate_rejects_nonconservation_and_element_mismatch(
    tmp_path: Path, monkeypatch
):
    import data_analysis.dft_electronic_properties as electronic

    project = tmp_path / "project"
    artifact_id, source = _register_molden(project, tmp_path)

    def fake_run(_path, _method, _executable, _timeout):
        return {"status": "success", "returncode": 0, "stdout": "# 1: 1(O ) 2(H ) 0.8\n", "stderr": ""}

    monkeypatch.setattr(electronic, "_run_multiwfn_bond_order", fake_run)
    base = {
        "project_root": project,
        "molden_artifact_id": artifact_id,
        "molden": _molden_handoff(artifact_id, source),
        "multiwfn_path": "mock-Multiwfn",
        "request_cm5": True,
        "expected_total_charge": 0.0,
    }
    bad_total = [
        {"atom_index": 1, "element": "O", "net_charge": 0.06},
        {"atom_index": 2, "element": "H", "net_charge": 0.0},
        {"atom_index": 3, "element": "H", "net_charge": 0.0},
    ]
    with pytest.raises(ValueError, match="total charge conservation failed"):
        run_dft_operation("dft.multiwfn.bond_order", **base, cm5_charges=bad_total)
    wrong_element = [
        {"atom_index": 1, "element": "N", "net_charge": 0.0},
        {"atom_index": 2, "element": "H", "net_charge": 0.0},
        {"atom_index": 3, "element": "H", "net_charge": 0.0},
    ]
    with pytest.raises(ValueError, match="element/atom-index classification mismatch"):
        run_dft_operation("dft.multiwfn.bond_order", **base, cm5_charges=wrong_element)



def test_multiwfn_bond_order_registers_contract_path_and_sha_without_artifact_id(
    tmp_path: Path, monkeypatch
):
    import data_analysis.dft_electronic_properties as electronic

    project = tmp_path / "project"
    source = tmp_path / "handoff.molden"
    source.write_text(_molden_text(), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    def fake_run(_path, method, _executable, _timeout):
        value = "0.81" if method == "mayer" else "0.77"
        return {
            "status": "success",
            "returncode": 0,
            "stdout": f"# 1: 1(O ) 2(H ) {value}\n",
            "stderr": "",
        }

    monkeypatch.setattr(electronic, "_run_multiwfn_bond_order", fake_run)
    result = run_dft_operation(
        "dft.multiwfn.bond_order",
        project_root=project,
        molden={
            "path": str(source),
            "sha256": digest,
            "pseudopotential_family": "GTH-PBE",
            "effective_core_charges": {"O": "q6", "H": "q1"},
        },
        multiwfn_path="mock-Multiwfn",
        atom_pairs=[[1, 2]],
    )
    assert result["status"] == "completed"
    source_artifact_id = result["evidence"]["source_artifact_ids"][0]
    record_path = project / "registry" / "artifacts" / f"{source_artifact_id}.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["format_id"] == "molden"
    assert record["sha256"] == digest



def test_multiwfn_runner_receives_supported_mayer_and_fuzzy_menu_sequences(
    tmp_path: Path, monkeypatch
):
    from types import SimpleNamespace

    import data_analysis.chem_scitoolkit_operations as operations
    import data_analysis.dft_electronic_properties as electronic

    calls = []

    class FakeRunner:
        def __init__(self, executable):
            self.executable_path = executable or "mock-multiwfn"

        def run_commands(self, *, input_file, commands, timeout_sec):
            calls.append({
                "input_file": Path(input_file),
                "commands": list(commands),
                "timeout_sec": timeout_sec,
            })
            return {
                "status": "success",
                "returncode": 0,
                "stdout": "# 1: 1(O ) 2(H ) 0.8\n",
                "stderr": "",
            }

    monkeypatch.setattr(
        operations,
        "_load_chem_scitoolkit",
        lambda: {"multiwfn": SimpleNamespace(MultiwfnRunner=FakeRunner)},
    )
    molden = tmp_path / "synthetic.molden"
    molden.write_text(_molden_text(), encoding="utf-8")

    mayer = electronic._run_multiwfn_bond_order(molden, "mayer", "mock", 12.5)
    fuzzy = electronic._run_multiwfn_bond_order(molden, "fuzzy", "mock", 12.5)

    assert mayer["status"] == fuzzy["status"] == "success"
    assert calls[0]["commands"] == ["9", "1", "n", "0"]
    assert calls[1]["commands"] == ["9", "7", "n", "0"]
    assert calls[0]["timeout_sec"] == calls[1]["timeout_sec"] == 13


def test_multiwfn_parser_accepts_open_shell_alpha_beta_total_rows():
    output = "\n".join([
        "Open-shell pairwise bond-order analysis",
        "# 1: 1(C ) 2(H ) Alpha: 0.280000 Beta: 0.279000 Total: 0.559000",
        "# 2: 1(C ) 3(H ) Alpha: 0.410000 Beta: 0.390000 Total: 0.800000",
        "# 3: 2(H ) 3(H ) 0.125000",
    ])
    rows = parse_multiwfn_bond_order_output(output)
    assert len(rows) == 3
    first = rows[0]
    assert (first["atom_i"], first["element_i"], first["atom_j"], first["element_j"]) == (
        1, "C", 2, "H"
    )
    assert first["bond_order"] == pytest.approx(0.559000)
    assert first["total_bond_order"] == pytest.approx(0.559000)
    assert first["alpha_bond_order"] == pytest.approx(0.280000)
    assert first["beta_bond_order"] == pytest.approx(0.279000)
    assert rows[2]["bond_order"] == pytest.approx(0.125000)
    assert "alpha_bond_order" not in rows[2]
