from __future__ import annotations

from pathlib import Path

import pytest


PRESETS = {
    "angew_toc": (5.5, 5.0),
    "acs_toc": (8.25, 4.45),
    "rsc_toc": (8.0, 4.0),
    "nature_summary": (8.9, 6.0),
}


@pytest.mark.parametrize("preset_name, expected_size", PRESETS.items())
def test_toc_presets_create_and_validate_png(tmp_path: Path, preset_name, expected_size):
    pytest.importorskip("matplotlib")
    pytest.importorskip("PIL")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from data_analysis.figure_presets import create_toc_figure, validate_toc_image

    fig, ax = create_toc_figure(preset_name)
    assert tuple(fig.get_size_inches() * 2.54) == pytest.approx(expected_size)
    assert fig.dpi == 600
    ax.text(0.5, 0.5, "Synthetic graphic", ha="center", va="center")
    path = tmp_path / f"{preset_name}.png"
    fig.savefig(path, format="png", dpi=600)
    report = validate_toc_image(path, preset_name)
    assert report["status"] == "PASS", report
    assert report["size_valid"] is True
    assert report["dpi_valid"] is True
    assert report["minimum_dpi"] == 300
    assert report["actual_size_cm"] == pytest.approx(expected_size, abs=0.1)
    plt.close(fig)


def test_toc_validator_rejects_resolution_below_preset_minimum(tmp_path: Path):
    pytest.importorskip("matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from data_analysis.figure_presets import create_toc_figure, validate_toc_image

    fig, _ = create_toc_figure("acs_toc", dpi=200)
    path = tmp_path / "low_resolution.png"
    fig.savefig(path, format="png", dpi=200)
    report = validate_toc_image(path, "acs_toc")
    assert report["status"] == "FAIL"
    assert report["dpi_valid"] is False
    plt.close(fig)


def test_toc_preset_lookup_rejects_unknown_name():
    from data_analysis.figure_presets import create_toc_figure

    with pytest.raises(ValueError, match="unknown ToC preset"):
        create_toc_figure("not_a_preset")
