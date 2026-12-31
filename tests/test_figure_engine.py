from __future__ import annotations

import json
from pathlib import Path

import pytest


def _matplotlib():
    return pytest.importorskip("matplotlib")


def _profile_and_font():
    from data_analysis.figure_style import FigureStyleError, load_style_profile, resolve_font_family
    profile = load_style_profile()
    try:
        font = resolve_font_family(profile)
    except FigureStyleError:
        pytest.skip("Arial or explicitly authorized Liberation Sans is not installed")
    return profile, font


def test_style_context_restores_global_rcparams():
    mpl = _matplotlib()
    from data_analysis.figure_style import publication_style
    profile, _ = _profile_and_font()
    before_svg = mpl.rcParams["svg.fonttype"]
    with publication_style(profile) as font_info:
        assert mpl.rcParams["svg.fonttype"] == "none"
        assert mpl.rcParams["mathtext.fallback"] == "stixsans"
        assert font_info["resolved_font"]
    assert mpl.rcParams["svg.fonttype"] == before_svg


def test_fixed_canvas_draft_export_and_physical_preflight(tmp_path: Path):
    _matplotlib()
    from data_analysis.figure_style import publication_style
    from data_analysis.figure_plotting import create_fixed_figure, export_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    profile, _ = _profile_and_font()
    with publication_style(profile) as font_info:
        fig, ax = create_fixed_figure(8.5, 7.0, profile)
        ax.plot([0, 1, 2], [0, 1, 0], label="sample-A")
        ax.set_xlabel("Potential (V)")
        ax.set_ylabel("Current (mA)")
        style_axes([ax], profile)
        outputs = export_figure(fig, tmp_path / "fixed", profile, mode="draft")
        report = preflight_figure(
            fig, [ax], outputs, profile,
            axis_metadata=[{
                "x": {"label": "Potential (V)", "unit": "V"},
                "y": {"label": "Current (mA)", "unit": "mA"},
            }],
            font_info=font_info,
            export_mode="draft",
        )
        assert set(outputs) == {"tiff", "svg"}
        from PIL import Image
        with Image.open(outputs["tiff"]["path"]) as image:
            width_px, height_px = image.size
            assert image.mode == "RGB"
            assert image.tag_v2.get(259) == 5
            assert image.info.get("dpi") and all(abs(v - 300) <= 0.1 for v in image.info["dpi"])
        actual_width_cm = width_px / 300 * 2.54
        actual_height_cm = height_px / 300 * 2.54
        assert abs(actual_width_cm - 8.5) <= 0.05
        assert abs(actual_height_cm - 7.0) <= 0.05
        assert any(item["id"] == "physical_size_tiff" and item["status"] == "PASS"
                   for item in report["checks"])
        assert any(item["id"] == "effective_ppi_tiff" and item["status"] == "PASS"
                   for item in report["checks"])
        assert any(item["id"] == "svg_editable_text" and item["status"] == "PASS"
                   for item in report["checks"])
        assert not any("tight" in str(item).lower() for item in report["issues"])
        assert not any("tight" in str(item).lower() for item in report["issues"])
        import matplotlib.pyplot as plt
        plt.close(fig)


def test_single_panel_minimum_axes_area_threshold_is_unchanged():
    _matplotlib()
    import matplotlib.pyplot as plt

    from data_analysis.figure_preflight import preflight_figure

    profile, font_info = _profile_and_font()
    fig = plt.figure(figsize=(8.5 / 2.54, 7.0 / 2.54), constrained_layout=True)
    ax = fig.add_axes([0.1, 0.1, 0.2, 0.2])
    ax.plot([0, 1], [0, 1])
    report = preflight_figure(
        fig, [ax], {}, profile,
        axis_metadata=[{
            "x": {"label": "Position", "unit": "mm"},
            "y": {"label": "Response", "unit": "a.u."},
        }],
        font_info=font_info,
    )
    area = next(item for item in report["checks"] if item["id"] == "axes_area_0")
    assert area["status"] == "WARN"
    assert area["panel_grid_rows"] == 1
    assert area["panel_grid_columns"] == 1
    plt.close(fig)


def test_palette_registry_is_stable_across_figures_and_run_scoped(tmp_path: Path):
    from data_analysis.figure_plotting import PaletteRegistry
    palette = ["#0072B2", "#D55E00", "#009E73", "#CC79A7"]
    registry_path = tmp_path / "analysis_run_1" / "palette_registry.json"
    first = PaletteRegistry(registry_path, "RUN-1", palette)
    sample_a = first.color_for("sample-A")
    sample_b = first.color_for("sample-B")
    second = PaletteRegistry(registry_path, "RUN-1", palette)
    assert second.color_for("sample-A") == sample_a
    assert second.color_for("sample-B") == sample_b
    assert json.loads(registry_path.read_text(encoding="utf-8"))["sample_colors"]["sample-A"] == sample_a
    with pytest.raises(ValueError, match="different Analysis Run"):
        PaletteRegistry(registry_path, "RUN-2", palette)
    with pytest.raises(ValueError, match="palette definition changed"):
        PaletteRegistry(registry_path, "RUN-1", ["#111111", "#222222"])


def test_dual_axis_binds_spines_ticks_and_labels_to_series_colours():
    _matplotlib()
    from data_analysis.figure_plotting import plot_dual_axis
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    right, lines = plot_dual_axis(
        ax, [1, 2, 3], [2, 3, 4], [10, 20, 30],
        left_label="Capacity (mAh g-1)", right_label="Efficiency (%)",
        left_color="#0072B2", right_color="#D55E00",
    )
    assert lines[0].get_color() == "#0072B2"
    assert lines[1].get_color() == "#D55E00"
    from data_analysis.figure_plotting import configure_legend
    profile, _ = _profile_and_font()
    handles, labels = configure_legend([ax, right], "standalone", profile)
    assert labels == ["Capacity (mAh g-1)", "Efficiency (%)"]
    assert ax.spines["left"].get_edgecolor() == (0.0, 0.4470588235294118, 0.6980392156862745, 1.0)
    assert right.spines["right"].get_edgecolor() == (0.8352941176470589, 0.3686274509803922, 0.0, 1.0)
    plt.close(fig)


def test_legend_collision_uses_rendered_curve_path():
    _matplotlib()
    from data_analysis.figure_style import publication_style
    from data_analysis.figure_plotting import create_fixed_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    profile, _ = _profile_and_font()
    import matplotlib.pyplot as plt
    with publication_style(profile) as font_info:
        fig, ax = create_fixed_figure(8.5, 7.0, profile)
        ax.plot([0, 1], [1, 0], label="diagonal-series")
        ax.set_xlabel("x (dimensionless)")
        ax.set_ylabel("y (dimensionless)")
        ax.legend(loc="upper left", frameon=False)
        style_axes([ax], profile)
        report = preflight_figure(
            fig, [ax], {}, profile,
            axis_metadata=[{
                "x": {"label": "x", "unit": "dimensionless"},
                "y": {"label": "y", "unit": "dimensionless"},
            }],
            font_info=font_info,
        )
        assert any(item["id"].startswith("legend_curve_overlap") for item in report["issues"])
        plt.close(fig)


def test_publication_exports_vector_files_and_lzw_tiff(tmp_path: Path):
    _matplotlib()
    pytest.importorskip("PIL")
    from data_analysis.figure_style import publication_style
    from data_analysis.figure_plotting import create_fixed_figure, export_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    profile, _ = _profile_and_font()
    with publication_style(profile) as font_info:
        fig, ax = create_fixed_figure(8.5, 7.0, profile)
        ax.plot([0, 1, 2], [0, 1, 0])
        ax.set_xlabel("Potential (V)")
        ax.set_ylabel("Current (mA)")
        style_axes([ax], profile)
        outputs = export_figure(fig, tmp_path / "publication", profile, mode="publication")
        assert set(outputs) == {"tiff", "svg"}
        import matplotlib.pyplot as plt
        from PIL import Image
        with Image.open(outputs["tiff"]["path"]) as image:
            assert image.tag_v2.get(259) == 5
            assert image.info.get("icc_profile")
            assert image.mode == "RGB"
            assert image.info.get("dpi") and all(abs(v - 600) <= 0.1 for v in image.info["dpi"])
            assert image.size == (
                int(8.5 / 2.54 * 600),
                int(7.0 / 2.54 * 600),
            )
        svg = Path(outputs["svg"]["path"]).read_text(encoding="utf-8")
        assert "<text" in svg and "<path" in svg
        report = preflight_figure(
            fig, [ax], outputs, profile,
            axis_metadata=[{
                "x": {"label": "Potential (V)", "unit": "V"},
                "y": {"label": "Current (mA)", "unit": "mA"},
            }],
            font_info=font_info, export_mode="publication",
        )
        assert not any(item["id"] == "tiff_lzw_tiff" and item["status"] == "FAIL"
                       for item in report["checks"])
        plt.close(fig)


def test_content_aware_width_selection_uses_one_third_half_and_full_widths():
    from data_analysis.figure_style import load_style_profile
    from data_analysis.figure_plotting import resolve_figure_width

    profile = load_style_profile()
    compact = resolve_figure_width(
        profile, series_count=1, panel_count=1, legend_mode="none",
        axis_labels=["Cycle", "Voltage (V)"],
    )
    routine = resolve_figure_width(
        profile, series_count=4, panel_count=1, legend_mode="inside",
        axis_labels=["Cycle", "End-of-step voltage (V)"],
    )
    dense = resolve_figure_width(
        profile, series_count=12, panel_count=1, legend_mode="inside",
        axis_labels=["Discharge capacity (mAh)", "Voltage (V)"],
    )
    assert (compact["width_class"], compact["width_cm"]) == ("one_third", 5.5)
    assert (routine["width_class"], routine["width_cm"]) == ("half", 8.5)
    assert (dense["width_class"], dense["width_cm"]) == ("full", 17.6)
    assert compact["selection_reason"] and routine["selection_reason"] and dense["selection_reason"]


def test_dimensionless_axis_labels_omit_unit_placeholders():
    from data_analysis.figure_labels import format_axis_label

    assert format_axis_label("Cycle (-)", "-") == "Cycle"
    assert format_axis_label("Cycle", "dimensionless") == "Cycle"
    assert format_axis_label("Voltage", "V") == "Voltage (V)"
    assert format_axis_label("Coulombic efficiency", "%") == "Coulombic efficiency (%)"


def test_default_canvas_width_is_half_column_and_has_full_width_option():
    from data_analysis.figure_style import load_style_profile
    profile = load_style_profile()
    assert profile["canvas"]["default_width"] == "half"
    assert profile["canvas"]["width_cm"]["half"] == 8.5
    assert profile["canvas"]["width_cm"]["one_third"] == 5.5
    assert profile["canvas"]["width_cm"]["full"] == 17.6
    assert profile["canvas"]["width_cm"]["single"] == 8.5
    assert profile["canvas"]["width_cm"]["double"] == 17.6


def test_standalone_legend_exports_only_tiff_and_svg(tmp_path: Path):
    _matplotlib()
    from data_analysis.figure_style import publication_style
    from data_analysis.figure_plotting import export_standalone_legend
    import matplotlib.pyplot as plt
    profile, _ = _profile_and_font()
    with publication_style(profile):
        fig, ax = plt.subplots()
        line, = ax.plot([0, 1], [0, 1], label="sample-A")
        paths = export_standalone_legend([line], ["sample-A"], tmp_path, "legend", profile)
        assert {Path(path).suffix for path in paths} == {".tiff", ".svg"}
        assert (tmp_path / "legend.tiff").is_file()
        assert (tmp_path / "legend.svg").is_file()
        assert not (tmp_path / "legend.pdf").exists()
        assert not (tmp_path / "legend.png").exists()
        plt.close(fig)


def test_raster_resolution_accepts_pixel_rounding_but_rejects_under_resolution():
    from data_analysis.figure_preflight import _raster_resolution_check

    width_in = 17.6 / 2.54
    height_in = 10.0 / 2.54
    rounded_target = _raster_resolution_check(
        4157, 2362, width_in, height_in, (600.0, 600.0), 600, 600
    )
    assert rounded_target["effective_ppi"] < 600
    assert rounded_target["status"] == "PASS"
    assert rounded_target["pixel_grid_valid"] is True

    one_pixel_short = _raster_resolution_check(
        4156, 2362, width_in, height_in, (600.0, 600.0), 600, 600
    )
    assert one_pixel_short["status"] == "FAIL"
    assert one_pixel_short["pixel_grid_valid"] is False

    false_dpi_metadata = _raster_resolution_check(
        4157, 2362, width_in, height_in, (599.0, 599.0), 600, 600
    )
    assert false_dpi_metadata["status"] == "FAIL"
    assert false_dpi_metadata["dpi_metadata_valid"] is False


def test_missing_error_bar_semantics_warns_and_keeps_raw_points():
    from data_analysis.figure_plotting import resolve_error_bar_policy
    result = resolve_error_bar_policy({"error_bars_requested": True})
    assert result["draw_error_bars"] is False
    assert result["status"] == "WARN"
    assert result["warnings"] == ["raw_points_only_no_error_bar_defined"]
    with pytest.raises(ValueError, match="no source uncertainty columns"):
        resolve_error_bar_policy({"error_bar_type": "standard_deviation"})


def test_aggregation_is_blocked_until_replicate_independence_is_explicit():
    from data_analysis.figure_plotting import resolve_replicate_policy
    unresolved = resolve_replicate_policy({"aggregation": "mean", "replicate_independence": None})
    assert unresolved["aggregation_enabled"] is False
    assert unresolved["status"] == "WARN"
    approved = resolve_replicate_policy({"aggregation": "mean", "replicate_independence": True})
    assert approved["aggregation_enabled"] is True
    assert approved["status"] == "PASS"


def test_manifest_static_preflight_rechecks_source_style_assets_and_dimensions(tmp_path: Path):
    _matplotlib()
    from data_analysis.figure_style import default_style_path, publication_style
    from data_analysis.figure_plotting import create_fixed_figure, export_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure, preflight_manifest, write_preflight_report
    from data_analysis.figure_manifest import build_figure_manifest, write_json_atomic
    profile_path = default_style_path()
    profile, _ = _profile_and_font()
    source = tmp_path / "canonical.csv"
    source.write_text("x,y\n0,1\n1,2\n2,1\n", encoding="utf-8")
    with publication_style(profile) as font_info:
        fig, ax = create_fixed_figure(8.5, 7.0, profile)
        ax.plot([0, 1, 2], [1, 2, 1])
        ax.set_xlabel("Potential (V)")
        ax.set_ylabel("Current (mA)")
        style_axes([ax], profile)
        outputs = export_figure(fig, tmp_path / "draft", profile, mode="draft")
        dynamic = preflight_figure(
            fig, [ax], outputs, profile,
            axis_metadata=[{
                "x": {"label": "Potential (V)", "unit": "V"},
                "y": {"label": "Current (mA)", "unit": "mA"},
            }],
            font_info=font_info,
            export_mode="draft",
        )
        manifest = build_figure_manifest(
            figure_id="FIG-STATIC-PREFLIGHT",
            operation_id="test.plot",
            operation_version="1.0.0",
            source_path=source,
            dataset_id="DATASET-1",
            analysis_run_id="RUN-1",
            plot_plan={
                "preset_id": "test.line.v1",
                "width_class": "half",
                "width_cm": 8.5,
                "width_selection_reason": "routine single-panel figure",
            },
            axis_metadata=[{
                "x": {"label": "Potential (V)", "unit": "V"},
                "y": {"label": "Current (mA)", "unit": "mA"},
            }],
            style_profile=profile,
            style_profile_path=profile_path,
            figure_size_cm=(8.5, 7.0),
            export_mode="draft",
            outputs=outputs,
            preflight_report=dynamic,
            font_info=font_info,
        )
        write_preflight_report(tmp_path / "preflight_report.json", dynamic)
        manifest_path = write_json_atomic(tmp_path / "figure_manifest.json", manifest)
        static = preflight_manifest(manifest_path)
        assert static["status"] == "PASS", static["issues"]
        assert static["summary"]["failure_count"] == 0
        import matplotlib.pyplot as plt
        plt.close(fig)


def test_missing_axis_units_are_a_hard_preflight_failure(tmp_path: Path):
    _matplotlib()
    from data_analysis.figure_style import publication_style
    from data_analysis.figure_plotting import create_fixed_figure, style_axes
    from data_analysis.figure_preflight import preflight_figure
    profile, _ = _profile_and_font()
    import matplotlib.pyplot as plt
    with publication_style(profile) as font_info:
        fig, ax = create_fixed_figure(8.5, 7.0, profile)
        ax.plot([0, 1, 2], [1, 2, 3])
        style_axes([ax], profile)
        report = preflight_figure(
            fig, [ax], {}, profile,
            axis_metadata=[{
                "x": {"label": "Potential (V)", "unit": "V"},
                "y": {"label": "Response", "unit": ""},
            }],
            font_info=font_info,
        )
        assert report["status"] == "FAIL"
        assert any(item["id"] == "axis_units" and item["status"] == "FAIL"
                   for item in report["issues"])
        plt.close(fig)

def test_figure_text_helpers_normalize_case_and_format_unit_mathtext():
    from data_analysis.figure_labels import (
        format_axis_label,
        format_unit_mathtext,
        normalize_sentence_case,
    )

    assert normalize_sentence_case("time (s)") == "Time (s)"
    assert normalize_sentence_case("bare water") == "Bare water"
    assert normalize_sentence_case("phase diagram") == "Phase diagram"
    assert normalize_sentence_case("everyday response") == "Everyday response"
    assert normalize_sentence_case("x₁ coordinate") == "x₁ coordinate"
    for token in ("pH", "pKa", "pKb", "pI", "mRNA", "d-spacing", "k-space",
                  "i-V", "m/z", "eV", "g(r)", "c/c_0", "ln(x)", "log(x)",
                  "exp(x)", "x", "y", "z", "t", "r", "q", "k", "p", "n",
                  "2θ", "α-Phase", r"$\mathrm{H_2O}$"):
        assert normalize_sentence_case(token) == token

    assert format_unit_mathtext("mAh g-1") == r"$\mathrm{mAh\ g^{-1}}$"
    assert format_unit_mathtext("mA cm-2") == r"$\mathrm{mA\ cm^{-2}}$"
    assert format_unit_mathtext("cm-1") == r"$\mathrm{cm^{-1}}$"
    assert format_unit_mathtext("s-1") == r"$\mathrm{s^{-1}}$"
    assert format_unit_mathtext("m2/g") == r"$\mathrm{m^{2}\ g^{-1}}$"
    assert format_unit_mathtext("eV/A") == "eV Å$^{-1}$"
    assert format_axis_label("potential", "mA cm-2", format_unit=True) == (
        r"Potential ($\mathrm{mA\ cm^{-2}}$)"
    )

def test_format_axis_label_does_not_match_unit_inside_word():
    from data_analysis.figure_labels import format_axis_label

    assert format_axis_label("Voltage", "V") == "Voltage (V)"
    assert format_axis_label("Current", "mA") == "Current (mA)"
    assert format_axis_label("x", "V") == "x (V)"



def test_normalize_sentence_case_changes_only_the_first_line():
    from data_analysis.figure_labels import normalize_sentence_case

    assert normalize_sentence_case("fitted\nSlope") == "Fitted\nSlope"
    assert normalize_sentence_case("zero sign\nFlips") == "Zero sign\nFlips"
    assert normalize_sentence_case("fitted\nzero sign") == "Fitted\nzero sign"
    assert normalize_sentence_case("\nzero sign") == "\nzero sign"
