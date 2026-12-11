from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from data_analysis.dft_operations import list_dft_operations, run_dft_operation
from data_analysis.dft_publication_plots import assert_comparison_completeness


def _assert_exports(result: dict, basename: str) -> dict[str, Path]:
    if result.get("status") != "completed":
        report = result.get("visual_qa_report", {})
        failed_checks = [
            {
                "id": check.get("id"),
                "count": check.get("count"),
                "message": check.get("message"),
                "items": check.get("items", [])[:8],
            }
            for check in report.get("checks", [])
            if check.get("status") == "FAIL"
        ]
        pytest.fail(
            f"{result.get('operation_id')} publication Visual QA failed: "
            + json.dumps(failed_checks, ensure_ascii=False, sort_keys=True),
            pytrace=False,
        )
    outputs = {key: Path(value) for key, value in result["outputs"].items()}
    assert outputs["png"].name == f"{basename}.png"
    assert outputs["pdf"].name == f"{basename}.pdf"
    assert outputs["source_data_csv"].is_file()
    assert outputs["png"].is_file() and outputs["png"].stat().st_size > 100
    assert outputs["pdf"].read_bytes().startswith(b"%PDF-")
    report = json.loads(outputs["visual_qa_report"].read_text(encoding="utf-8"))
    assert report["schema"] == "visual_qa_report.v1.0.0"
    assert report["schema_version"] == "1.0.0"
    assert report["passed"] is True
    assert report["status"] == "PASS"
    hard_fail_checks = [
        {
            "id": item.get("id"),
            "status": item.get("status"),
            "count": item.get("count"),
            "message": item.get("message"),
            "items": item.get("items", [])[:5],
        }
        for item in report["checks"]
        if item.get("status") == "FAIL"
    ]
    assert not hard_fail_checks, json.dumps(hard_fail_checks, ensure_ascii=False, sort_keys=True)
    assert report["summary"]["failure_count"] == 0
    assert report["summary"]["collision_count"] == 0
    assert report["summary"]["clipping_count"] == 0
    assert report["summary"]["warning_count"] == sum(
        item.get("status") == "WARN" for item in report["checks"]
    )
    from PIL import Image
    with Image.open(outputs["png"]) as image:
        assert image.format == "PNG"
        assert all(abs(float(value) - 300) <= 1 for value in image.info["dpi"][:2])
    return outputs


def _reaction_series(system: str, shift: float = 0.0) -> dict:
    return {
        "system": system,
        "nodes": [
            {"id": "reactant", "label": "Reactant", "step_x": 0, "energy_ev": 0.0 + shift},
            {"id": "shared", "label": "Shared intermediate", "step_x": 1, "energy_ev": -0.65 + shift},
            {"id": "route_a", "label": "Route A", "step_x": 2, "energy_ev": -0.28 + shift},
            {"id": "route_b", "label": "Route B", "step_x": 2, "energy_ev": -0.42 + shift},
            {"id": "desorbed", "label": "Desorbed product", "step_x": 3, "energy_ev": -0.05 + shift},
        ],
        "edges": [
            {"source": "reactant", "target": "shared", "branch_style": "solid"},
            {"source": "shared", "target": "route_a", "branch_style": "dashed", "branch_label": "competing A"},
            {"source": "shared", "target": "route_b", "branch_style": "solid", "branch_label": "competing B"},
            {"source": "route_a", "target": "desorbed", "branch_style": "dashed", "branch_label": "desorption A"},
            {"source": "route_b", "target": "desorbed", "branch_style": "solid", "branch_label": "desorption B"},
        ],
    }


def test_reaction_pathway_uses_explicit_branching_dag_and_exports(tmp_path: Path):
    result = run_dft_operation(
        "dft.plot.reaction_pathway",
        series=[_reaction_series("System A"), _reaction_series("System B", 0.08)],
        output_dir=tmp_path / "reaction",
    )
    outputs = _assert_exports(result, "reaction_pathway")
    diagnostics = result["plot_diagnostics"]
    assert diagnostics["edge_rendering"] == "explicit_DAG_edges_only"
    assert diagnostics["node_count"] == 10
    assert diagnostics["edge_count"] == 10
    with outputs["source_data_csv"].open(encoding="utf-8-sig", newline="") as stream:
        records = list(csv.DictReader(stream))
    edges = [item for item in records if item["record_type"] == "edge"]
    assert len(edges) == 10
    assert sum(item["edge_source"] == "shared" for item in edges) == 4
    assert {item["branch_style"] for item in edges} == {"solid", "dashed"}
    assert sum(item["edge_target"] == "desorbed" for item in edges) == 4
    line_check = next(
        item for item in result["visual_qa_report"]["checks"]
        if item["id"] == "text_line_overlap"
    )
    assert line_check["status"] == "PASS"


def test_reaction_pathway_labels_use_real_newlines_and_clear_all_connection_lines(
    tmp_path: Path, monkeypatch,
):
    import matplotlib.pyplot as plt
    from matplotlib.text import Annotation

    import data_analysis.dft_publication_plots as plots

    original_export = plots._export_figure
    annotation_text: list[str] = []

    def capture_figure(fig, **kwargs):
        annotation_text.extend(
            artist.get_text()
            for artist in fig.findobj(match=lambda item: isinstance(item, Annotation))
        )
        return original_export(fig, **kwargs)

    monkeypatch.setattr(plots, "_export_figure", capture_figure)
    result = run_dft_operation(
        "dft.plot.reaction_pathway",
        series=[_reaction_series("Synthetic A"), _reaction_series("Synthetic B", 0.08)],
        output_dir=tmp_path / "reaction-label-geometry",
    )
    assert annotation_text
    assert all("\\n" not in value for value in annotation_text)
    assert any("\n" in value for value in annotation_text)
    line_check = next(
        item for item in result["visual_qa_report"]["checks"]
        if item["id"] == "text_line_overlap"
    )
    assert line_check["status"] == "PASS"
    plt.close("all")


def test_reaction_pathway_rejects_cycles_and_unknown_edges(tmp_path: Path):
    cyclic = _reaction_series("System A")
    cyclic["edges"].append({"source": "desorbed", "target": "reactant"})
    with pytest.raises(ValueError, match="step_x"):
        run_dft_operation("dft.plot.reaction_pathway", series=[cyclic], output_dir=tmp_path)
    unknown = _reaction_series("System A")
    unknown["edges"][0]["target"] = "missing"
    with pytest.raises(ValueError, match="unknown node"):
        run_dft_operation("dft.plot.reaction_pathway", series=[unknown], output_dir=tmp_path)

def test_reaction_pathway_rejects_edges_crossing_unrelated_plateaus_and_aligns_branches(tmp_path: Path):
    valid = _reaction_series("Aligned branches")
    result = run_dft_operation(
        "dft.plot.reaction_pathway", series=[valid], output_dir=tmp_path / "aligned",
    )
    diagnostics = result["plot_diagnostics"]
    assert diagnostics["edge_route_validation"] == "no_unrelated_plateau_intersections"
    assert diagnostics["branch_step_alignment"]["Aligned branches:shared"] == [2.0]
    assert diagnostics["checked_edge_count"] == len(valid["edges"])

    crossing = {
        "system": "Crossing case",
        "nodes": [
            {"id": "start", "label": "Start", "step_x": 0, "energy_ev": 0.0},
            {"id": "unrelated", "label": "Unrelated plateau", "step_x": 1.5, "energy_ev": 0.0},
            {"id": "finish", "label": "Finish", "step_x": 3, "energy_ev": 0.0},
        ],
        "edges": [
            {"source": "start", "target": "finish", "branch_style": "solid"},
        ],
    }
    with pytest.raises(ValueError, match="crosses unrelated energy plateau"):
        run_dft_operation(
            "dft.plot.reaction_pathway", series=[crossing], output_dir=tmp_path / "crossing",
        )


def _comparison_records() -> list[dict]:
    return [
        {"system": "System A", "category": "bond_order", "value": 0.81, "bond_label": "Bond X–Y"},
        {"system": "System B", "category": "bond_order", "value": 0.72, "bond_label": "Bond X–Y"},
        {"system": "System A", "category": "charge_transfer", "value": -0.18, "metric_label": "Charge transfer"},
        {"system": "System B", "category": "charge_transfer", "value": 0.12, "metric_label": "Charge transfer"},
    ]


def test_comparison_completeness_fails_closed_for_missing_system_and_nonfinite_values():
    records = _comparison_records()
    with pytest.raises(ValueError, match="incomplete"):
        assert_comparison_completeness(
            records[:-1], expected_systems=["System A", "System B"],
            expected_categories=["bond_order", "charge_transfer"],
        )
    with pytest.raises(ValueError, match="finite"):
        assert_comparison_completeness(
            [*records[:-1], {**records[-1], "value": float("nan")}],
            expected_systems=["System A", "System B"],
            expected_categories=["bond_order", "charge_transfer"],
        )
    with pytest.raises(ValueError, match="semantic label"):
        assert_comparison_completeness(
            [{key: value for key, value in item.items() if key != "bond_label"}
             if item["category"] == "bond_order" else item for item in records],
            expected_systems=["System A", "System B"],
            expected_categories=["bond_order", "charge_transfer"],
        )


def test_group_comparison_preserves_source_labels_and_symmetric_zero_line(tmp_path: Path):
    result = run_dft_operation(
        "dft.plot.group_comparison",
        records=_comparison_records(),
        expected_systems=["System A", "System B"],
        expected_categories=["bond_order", "charge_transfer"],
        chart_type="symmetric_bar",
        output_dir=tmp_path / "comparison",
    )
    outputs = _assert_exports(result, "group_comparison")
    assert result["plot_diagnostics"]["expected_pair_count"] == 4
    assert result["plot_diagnostics"]["headroom_fraction"] >= 0.18
    with outputs["source_data_csv"].open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == len(_comparison_records())
    labels = {(row["category"], row["plot_label"]) for row in rows}
    assert labels == {
        ("bond_order", "Bond X–Y"),
        ("charge_transfer", "Charge transfer"),
    }
    assert {(row["system"], row["value"]) for row in rows} == {
        ("System A", "0.81"), ("System B", "0.72"),
        ("System A", "-0.18"), ("System B", "0.12"),
    }


def test_pdos_dband_spin_orientation_fermi_alignment_and_annotation_lanes(tmp_path: Path):
    series = [
        {
            "system": "System A",
            "energy_ev": [2, 3, 4, 5, 6, 7], "fermi_energy_ev": 5.0,
            "alpha": [0.1, 0.3, 0.7, 1.0, 0.5, 0.2],
            "beta": [0.2, 0.4, 0.6, 0.8, 0.4, 0.1],
            "d_band_centers": {"total": 3.95, "alpha": 4.08, "beta": 3.82},
        },
        {
            "system": "System B",
            "energy_ev": [8, 9, 10, 11, 12, 13], "fermi_energy_ev": 11.0,
            "alpha": [0.2, 0.4, 0.6, 0.9, 0.4, 0.1],
            "beta": [0.1, 0.3, 0.5, 0.7, 0.3, 0.1],
            "d_band_centers": {"total": 10.15, "alpha": 10.26, "beta": 10.03},
        },
    ]
    result = run_dft_operation(
        "dft.plot.pdos_dband", series=series,
        output_dir=tmp_path / "pdos",
    )
    outputs = _assert_exports(result, "pdos_dband")
    with outputs["source_data_csv"].open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    expected_relative_grid = [-3, -2, -1, 0, 1, 2]
    for system in ("System A", "System B"):
        observed = [float(row["energy_minus_fermi_ev"]) for row in rows if row["system"] == system]
        assert observed == pytest.approx(expected_relative_grid)
    assert [float(rows[0]["d_band_center_total_ev"]), float(rows[6]["d_band_center_total_ev"])] == pytest.approx([-1.05, -0.85])
    diagnostics = result["plot_diagnostics"]
    assert diagnostics["fermi_level_ev"] == 0.0
    assert diagnostics["layout"] == "vertical"
    assert diagnostics["panel_axes_count"] == len(series)
    assert diagnostics["panels_share_x_axis"] is True
    assert diagnostics["fermi_reference_line_count"] == len(series)
    assert diagnostics["fermi_reference_line_x_by_system"] == {
        "System A": 0.0, "System B": 0.0,
    }
    assert diagnostics["fermi_reference_legend_label"] == r"$E-E_F=0$ eV"
    assert diagnostics["spin_convention"] == {"alpha": "positive", "beta": "negative"}
    assert diagnostics["annotation_collision_count"] == 0
    assert diagnostics["fermi_energy_ev_by_system"] == {"System A": 5.0, "System B": 11.0}
    assert set(diagnostics["d_band_centers_marked"]) == {"System A", "System B"}


def test_cdd_planar_converts_units_aligns_interface_and_unifies_orientation(tmp_path: Path):
    bohr_z = [8 / 0.529177210903, 9 / 0.529177210903, 10 / 0.529177210903, 11 / 0.529177210903, 12 / 0.529177210903]
    angstrom_z_reversed = [22, 21, 20, 19, 18]
    result = run_dft_operation(
        "dft.plot.cdd_planar",
        series=[
            {
                "system": "Bohr input", "z": bohr_z,
                "delta_rho": [-0.2, -0.1, 0.3, 0.1, -0.05],
                "delta_q": [0.0, -0.1, 0.0, 0.1, 0.0],
                "axis_unit": "bohr", "interface_z_ref": 10 / 0.529177210903, "flip_axis": False,
            },
            {
                "system": "Angstrom reversed input", "z": angstrom_z_reversed,
                "delta_rho": [-0.05, 0.1, 0.3, -0.1, -0.2],
                "delta_q": [0.0, 0.1, 0.0, -0.1, 0.0],
                "axis_unit": "angstrom", "interface_z_ref": 20.0, "flip_axis": True,
            },
        ],
        output_dir=tmp_path / "cdd",
    )
    outputs = _assert_exports(result, "cdd_planar")
    diagnostics = result["plot_diagnostics"]
    assert diagnostics["axis_unit_output"] == "angstrom"
    assert diagnostics["interface_zero_angstrom"] == 0.0
    assert diagnostics["shared_symmetric_xlim_angstrom"][0] == -diagnostics["shared_symmetric_xlim_angstrom"][1]
    rho_limits = [item["delta_rho"] for item in diagnostics["panel_y_limits"].values()]
    charge_limits = [item["cumulative_delta_q"] for item in diagnostics["panel_y_limits"].values()]
    assert all(limit == rho_limits[0] for limit in rho_limits)
    assert all(limit == charge_limits[0] for limit in charge_limits)
    assert rho_limits[0] == pytest.approx(diagnostics["global_symmetric_y_limits"]["delta_rho"])
    assert charge_limits[0] == pytest.approx(diagnostics["global_symmetric_y_limits"]["cumulative_delta_q"])
    assert set(diagnostics["positive_side_response"]) == {"Bohr input", "Angstrom reversed input"}
    assert all(
        item["max_abs_delta_rho"] > diagnostics["epsilon_tol"]
        for item in diagnostics["positive_side_response"].values()
    )
    orientation = diagnostics["orientation"]
    assert orientation["Bohr input"]["z_rel_min_angstrom"] == pytest.approx(-2.0)
    assert orientation["Bohr input"]["z_rel_max_angstrom"] == pytest.approx(2.0)
    assert orientation["Angstrom reversed input"]["z_rel_min_angstrom"] == pytest.approx(-2.0)
    assert orientation["Angstrom reversed input"]["z_rel_max_angstrom"] == pytest.approx(2.0)
    with outputs["source_data_csv"].open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for system in ("Bohr input", "Angstrom reversed input"):
        coords = sorted(float(row["z_rel_angstrom"]) for row in rows if row["system"] == system)
        assert coords == pytest.approx([-2, -1, 0, 1, 2])


def test_cdd_planar_rejects_no_adsorbate_side_density_response(tmp_path: Path):
    negative_side_only = {
        "system": "Negative-side-only response",
        "z": [-2, -1, 0, 1, 2],
        "delta_rho": [-0.2, -0.1, 0.0, 0.0, 0.0],
        "delta_q": [0.0, 0.1, 0.2, 0.3, 0.4],
        "axis_unit": "angstrom",
        "interface_z_ref": 0.0,
        "flip_axis": False,
    }
    with pytest.raises(ValueError, match=r"\+z' side.*interface_z_ref.*flip_axis"):
        run_dft_operation(
            "dft.plot.cdd_planar", series=[negative_side_only],
            output_dir=tmp_path / "negative-side",
        )


def test_cdd_planar_requires_explicit_axis_unit(tmp_path: Path):
    profile = {
        "system": "Unit missing", "z": [-1, 0, 1], "delta_rho": [0, 1, 0],
        "delta_q": [0, 0.5, 1], "interface_z_ref": 0.0, "flip_axis": False,
    }
    with pytest.raises(ValueError, match="axis_unit"):
        run_dft_operation("dft.plot.cdd_planar", series=[profile], output_dir=tmp_path)


def test_all_four_publication_plot_operations_are_registered():
    ids = {item["operation_id"] for item in list_dft_operations()}
    assert {
        "dft.plot.reaction_pathway",
        "dft.plot.group_comparison",
        "dft.plot.pdos_dband",
        "dft.plot.cdd_planar",
    }.issubset(ids)


def test_visual_qa_delegates_to_pr_d1_gate_with_exact_vector_and_report_contract(
    tmp_path: Path, monkeypatch
):
    import sys
    import types

    calls = {}
    fake_preflight = types.ModuleType("data_analysis.figure_preflight")

    def run_visual_qa_gate(
        fig, png_path, *, vector_path=None, min_dpi=300,
        min_font_size_pt=7.0, strict=True, report_path=None,
    ):
        calls.update({
            "fig": fig, "png_path": Path(png_path), "vector_path": Path(vector_path),
            "min_dpi": min_dpi, "min_font_size_pt": min_font_size_pt,
            "strict": strict, "report_path": Path(report_path),
        })
        return {
            "schema": "visual_qa_report.v1.0.0",
            "schema_version": "1.0.0",
            "passed": True,
            "status": "PASS",
            "strict": strict,
            "thresholds": {
                "minimum_dpi": float(min_dpi),
                "minimum_font_size_pt": float(min_font_size_pt),
                "canvas_tolerance_px": 1.0,
                "text_overlap_iou": 0.0,
                "text_overlap_area_px2": 2.0,
            },
            "summary": {
                "check_count": 0, "pass_count": 0, "warning_count": 0,
                "failure_count": 0, "collision_count": 0, "clipping_count": 0,
                "failure_ids": [],
            },
            "checks": [],
        }

    fake_preflight.run_visual_qa_gate = run_visual_qa_gate
    monkeypatch.setitem(sys.modules, "data_analysis.figure_preflight", fake_preflight)

    result = run_dft_operation(
        "dft.plot.reaction_pathway",
        series=[_reaction_series("System A")],
        output_dir=tmp_path / "pr-d1-delegation",
    )
    outputs = _assert_exports(result, "reaction_pathway")
    assert calls["png_path"] == outputs["png"]
    assert calls["vector_path"] == outputs["pdf"]
    assert calls["report_path"] == outputs["visual_qa_report"]
    assert calls["min_dpi"] == 300
    assert calls["strict"] is True
    persisted = json.loads(outputs["visual_qa_report"].read_text(encoding="utf-8"))
    assert persisted["schema"] == "visual_qa_report.v1.0.0"


def test_reaction_pathway_uses_real_two_line_labels_without_line_intersections(
    tmp_path: Path, monkeypatch
):
    import data_analysis.dft_publication_plots as publication_plots

    captured_text = []
    original_export = publication_plots._export_figure

    def capture_figure_text(fig, **kwargs):
        captured_text.extend(
            artist.get_text() for axis in fig.axes for artist in axis.texts
        )
        return original_export(fig, **kwargs)

    monkeypatch.setattr(publication_plots, "_export_figure", capture_figure_text)
    result = publication_plots.plot_reaction_pathway(
        series=[_reaction_series("Synthetic path")],
        output_dir=tmp_path / "reaction-label-geometry",
    )
    outputs = _assert_exports(result, "reaction_pathway")
    node_labels = [text for text in captured_text if " eV" in text]
    assert node_labels
    assert all("\\n" not in text for text in node_labels)
    assert all("\n" in text for text in node_labels)
    report = json.loads(outputs["visual_qa_report"].read_text(encoding="utf-8"))
    line_check = next(
        item for item in report["checks"] if item["id"] == "text_line_overlap"
    )
    assert line_check["status"] == "PASS"
    assert line_check["count"] == 0


def test_group_comparison_3x3_defaults_pass_strict_visual_qa(tmp_path: Path):
    systems = ["Synthetic A", "Synthetic B", "Synthetic C"]
    categories = ["Metric A", "Metric B", "Metric C"]
    values = [
        [0.82, -0.34, 0.15],
        [-0.61, 0.47, -0.12],
        [0.28, -0.73, 0.56],
    ]
    records = [
        {"system": system, "category": category, "value": values[i][j]}
        for i, system in enumerate(systems)
        for j, category in enumerate(categories)
    ]
    for chart_type in ("symmetric_bar", "grouped_bar"):
        result = run_dft_operation(
            "dft.plot.group_comparison",
            records=records,
            expected_systems=systems,
            expected_categories=categories,
            chart_type=chart_type,
            output_dir=tmp_path / chart_type,
        )
        outputs = _assert_exports(result, "group_comparison")
        report = json.loads(outputs["visual_qa_report"].read_text(encoding="utf-8"))
        assert report["passed"] is True
        assert next(
            item for item in report["checks"] if item["id"] == "legend_text_overlap"
        )["status"] == "PASS"


@pytest.mark.parametrize("chart_type", ["symmetric_bar", "grouped_bar"])
def test_group_comparison_three_by_three_signed_values_passes_strict_visual_qa(
    tmp_path: Path, chart_type: str,
):
    records = [
        {"system": system, "category": category, "value": value}
        for system, values in {
            "Synthetic A": [-1.2, 0.8, -0.4],
            "Synthetic B": [0.7, -1.1, 1.5],
            "Synthetic C": [-0.9, 1.2, -0.6],
        }.items()
        for category, value in zip(("Metric 1", "Metric 2", "Metric 3"), values)
    ]
    result = run_dft_operation(
        "dft.plot.group_comparison",
        records=records,
        expected_systems=["Synthetic A", "Synthetic B", "Synthetic C"],
        expected_categories=["Metric 1", "Metric 2", "Metric 3"],
        chart_type=chart_type,
        output_dir=tmp_path / chart_type,
    )
    assert result["visual_qa_report"]["passed"] is True
    assert result["status"] == "completed"
    assert next(
        item for item in result["visual_qa_report"]["checks"]
        if item["id"] == "legend_text_overlap"
    )["status"] == "PASS"



@pytest.mark.parametrize("chart_type", ["grouped_bar", "symmetric_bar"])
def test_group_comparison_long_scientific_labels_pass_strict_visual_qa(
    tmp_path: Path, chart_type: str,
):
    systems = ["Synthetic A", "Synthetic B", "Synthetic C"]
    categories = [
        "Long scientific descriptor for calculated interaction energy",
        "Extended electronic response metric across the comparison set",
        "Normalized structural relaxation indicator for the sampled states",
    ]
    values = {
        "Synthetic A": [0.82, -0.34, 0.15],
        "Synthetic B": [-0.61, 0.47, -0.12],
        "Synthetic C": [0.28, -0.73, 0.56],
    }
    records = [
        {"system": system, "category": category, "metric_label": category, "value": values[system][index]}
        for system in systems
        for index, category in enumerate(categories)
    ]
    result = run_dft_operation(
        "dft.plot.group_comparison",
        records=records,
        expected_systems=systems,
        expected_categories=categories,
        chart_type=chart_type,
        output_dir=tmp_path / f"long-labels-{chart_type}",
    )
    _assert_exports(result, "group_comparison")
    checks = result["visual_qa_report"]["checks"]
    assert next(item for item in checks if item["id"] == "tick_tick_overlap")["status"] == "PASS"
    assert next(item for item in checks if item["id"] == "legend_text_overlap")["status"] == "PASS"
