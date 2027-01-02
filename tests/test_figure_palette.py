from __future__ import annotations

import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_default_and_classic_profiles_validate_against_schema():
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((ROOT / "schemas" / "figure_style.schema.json").read_text(encoding="utf-8"))
    for filename in ("default_v1.json", "classic_v1.json"):
        profile = json.loads(
            (ROOT / "configs" / "figure_styles" / filename).read_text(encoding="utf-8")
        )
        jsonschema.validate(instance=profile, schema=schema)


def test_loader_selects_airy_default_and_classic_palette():
    from data_analysis.figure_style import load_style_profile, style_profile_path

    airy = load_style_profile()
    assert airy["profile_version"] == "1.1.0"
    assert airy["palette"]["categorical"] == [
        "#4C9BE8", "#E06C75", "#4DB6AC", "#9B89D9",
        "#F0A35E", "#8BC37A", "#D87CAC", "#6C7A89",
    ]
    assert load_style_profile(preset="airy")["palette"] == airy["palette"]

    classic = load_style_profile(preset="classic")
    assert classic["profile_id"] == "data_analysis_classic"
    assert classic["profile_version"] == "1.0.0"
    assert classic["palette"]["categorical"] == [
        "#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00",
        "#56B4E9", "#000000", "#7A68A6", "#8C564B", "#5B8E7D",
    ]
    assert classic["palette"]["sequential"] == ["#F2F2F2", "#7AA6C2", "#004B76"]
    assert classic["palette"]["diverging"] == ["#0072B2", "#F7F7F7", "#D55E00"]
    assert load_style_profile(preset="okabe_ito")["palette"] == classic["palette"]
    assert style_profile_path("classic").name == "classic_v1.json"
    assert style_profile_path("default").name == "default_v1.json"


def test_loader_rejects_conflicting_paths_and_unknown_presets(tmp_path: Path):
    from data_analysis.figure_style import FigureStyleError, load_style_profile, style_profile_path

    with pytest.raises(ValueError, match="either path or preset"):
        load_style_profile(tmp_path / "profile.json", preset="classic")
    with pytest.raises(FigureStyleError, match="unknown figure style preset"):
        load_style_profile(preset="unknown")
    with pytest.raises(FigureStyleError, match="unknown figure style preset"):
        style_profile_path("unknown")


def test_palette_fill_pair_uses_configured_fills_and_classic_white_mix():
    from data_analysis.figure_style import get_palette_fill_pair, load_style_profile

    airy = load_style_profile()
    assert get_palette_fill_pair(airy, 0) == ("#CBE4FA", "#4C9BE8")
    assert get_palette_fill_pair(airy, 9) == ("#F7D1D4", "#E06C75")

    classic = load_style_profile(preset="classic")
    fill, edge = get_palette_fill_pair(classic, 0)
    assert (fill, edge) == ("#B8D8E9", "#0072B2")
    assert fill != edge


def test_sequential_colormap_starts_at_pure_white():
    pytest.importorskip("matplotlib")
    from data_analysis.figure_style import build_sequential_colormap, load_style_profile

    airy = load_style_profile()
    default_map = build_sequential_colormap(airy)
    teal_map = build_sequential_colormap(airy, "airy_teal")
    rose_map = build_sequential_colormap(airy, "airy_rose")
    assert default_map(0.0)[:3] == (1.0, 1.0, 1.0)
    assert teal_map(0.0)[:3] == (1.0, 1.0, 1.0)
    assert rose_map(0.0)[:3] == (1.0, 1.0, 1.0)
    assert teal_map(1.0)[:3] == pytest.approx((42 / 255, 123 / 255, 120 / 255))
    from data_analysis.figure_style import FigureStyleError
    with pytest.raises(FigureStyleError, match="sequential_maps"):
        build_sequential_colormap(airy, "missing_map")
