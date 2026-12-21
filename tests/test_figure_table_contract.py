from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from data_analysis.figure_table_contract import (
    build_figure_contract_entry,
    export_figure_table_contract,
    format_shared_metric,
)


def _preflight(status: str = "PASS") -> dict:
    return {
        "schema_version": "1.0.0",
        "status": status,
        "checks": [{"id": "synthetic_check", "status": status, "message": "fixture"}],
        "summary": {"pass_count": 1 if status == "PASS" else 0, "warning_count": 0, "failure_count": 0},
    }


def _entry(**overrides):
    values = {
        "figure_id": "FIG-SYNTHETIC-1",
        "file_path": r"figures\synthetic_panel.png",
        "preflight_report": _preflight(),
        "coordinate_system": "cartesian",
        "panels": ["panel-a"],
        "displayed_values": {"peak": {"value": 1.25, "unit": "a.u."}},
    }
    values.update(overrides)
    return build_figure_contract_entry(**values)


def test_build_figure_contract_entry_hashes_preflight_and_normalises_paths():
    report = _preflight()
    entry = build_figure_contract_entry(
        "FIG-1", r"figures\synthetic.png", preflight_report=report,
        displayed_values={"maximum": 2.5},
    )
    expected = hashlib.sha256(
        json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert entry["file_path"] == "figures/synthetic.png"
    assert entry["preflight_passed"] is True
    assert entry["preflight_sha256"] == expected
    assert len(entry["preflight_sha256"]) == 64


def test_failed_preflight_is_recorded_as_not_passed():
    entry = build_figure_contract_entry(
        "FIG-FAILED", "figures/failed.png", preflight_report=_preflight("FAIL")
    )
    assert entry["preflight_passed"] is False


@pytest.mark.parametrize("bad_status", ["", "unknown", "NOT_CHECKED"])
def test_unknown_preflight_status_fails_closed(bad_status):
    with pytest.raises(ValueError, match="preflight status"):
        build_figure_contract_entry(
            "FIG-1", "figure.png", preflight_report={"status": bad_status}
        )


def test_export_validates_schema_and_writes_utf8_contract(tmp_path: Path):
    pytest.importorskip("jsonschema")
    from jsonschema import validate

    entry = _entry()
    output = tmp_path / "figure_table_contract.json"
    payload = export_figure_table_contract(
        [entry],
        [{"table_id": "TABLE-1", "file_path": r"tables\summary.csv", "row_count": 3}],
        si_counts={"figures": 2, "tables": 1},
        output_path=output,
    )
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "figure_table_contract.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validate(payload, schema)
    written = output.read_text(encoding="utf-8")
    assert written.endswith("\n")
    assert json.loads(written) == payload
    assert payload["counts"] == {
        "figure_count": 1, "table_count": 1, "si": {"figures": 2, "tables": 1}
    }
    assert payload["tables"][0]["file_path"] == "tables/summary.csv"


@pytest.mark.parametrize(
    "mutator, message",
    [
        (lambda entry: entry.pop("preflight_passed"), "preflight_passed"),
        (lambda entry: entry.pop("displayed_values"), "displayed_values"),
        (lambda entry: entry.update(displayed_values=["not", "an", "object"]), "displayed_values"),
        (lambda entry: entry.update(preflight_passed="yes"), "preflight_passed"),
    ],
)
def test_export_rejects_incomplete_or_mistyped_figure_entries(mutator, message):
    entry = _entry()
    mutator(entry)
    with pytest.raises(ValueError, match=message):
        export_figure_table_contract([entry], [], output_path=Path("unused_contract.json"))


def test_export_rejects_invalid_si_counts(tmp_path: Path):
    with pytest.raises(ValueError, match="non-negative integers"):
        export_figure_table_contract(
            [_entry()], [], si_counts={"figures": True}, output_path=tmp_path / "x.json"
        )


def test_render_atomic_structure_metadata_links_color_key_and_legend_panel():
    pytest.importorskip("matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from data_analysis.molecular_render import render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax, ["C", "O"], [[0.0, 0.0, 0.0], [1.2, 0.0, 0.0]], panel_id="panel-a"
    )
    entry = build_figure_contract_entry(
        "FIG-MOLECULE", "figures/molecule.png", preflight_report=_preflight(),
        panels=["panel-a"], entity_colors=metadata,
    )
    assert "Atom colors:" in entry["atom_color_key"]
    assert entry["entity_colors"]["C"]
    assert entry["entity_colors"]["O"]
    assert entry["atom_legend_panel"] == "panel-a"
    plt.close(fig)


def test_render_metadata_infers_single_panel_when_panel_id_is_not_supplied():
    pytest.importorskip("matplotlib")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from data_analysis.molecular_render import render_atomic_structure

    fig, ax = plt.subplots()
    metadata = render_atomic_structure(
        ax, ["H", "C"], [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]
    )
    entry = _entry(entity_colors=metadata)
    assert entry["atom_legend_panel"] == "panel-a"
    plt.close(fig)


@pytest.mark.parametrize(
    "value, kwargs, expected",
    [
        (1.005, {}, "1.01"),
        (12.345, {"decimals": 1, "suffix": "%"}, "12.3%"),
        (0.123456, {"decimals": 3, "unit": "m"}, "0.123 m"),
        (-2.5, {"decimals": 0, "unit": "a.u."}, "-3 a.u."),
    ],
)
def test_format_shared_metric_uses_one_rounding_rule(value, kwargs, expected):
    assert format_shared_metric(value, **kwargs) == expected


@pytest.mark.parametrize("value", [float("nan"), float("inf"), True, "not numeric"])
def test_format_shared_metric_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        format_shared_metric(value)


def test_export_defaults_to_figure_table_contract_json(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    export_figure_table_contract([_entry()], [])
    assert (tmp_path / "figure_table_contract.json").is_file()
