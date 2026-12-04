from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from data_analysis.battery import (
    CAPACITY_TO_MAH,
    ENERGY_TO_MWH,
    _build_parser,
    analyze_battery_steps,
)

def _write(path: Path, rows: list[dict]):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def test_cli_help_and_unit_errors_are_gbk_encodable():
    parser = _build_parser()
    help_text = parser.format_help()

    # argparse must not inject the Unicode micro-sign aliases into --help.
    help_text.encode("gbk")
    assert "CAPACITY_UNIT" in help_text
    assert "ENERGY_UNIT" in help_text
    assert "uAh" in help_text
    assert "uWh" in help_text

    actions = {action.dest: action for action in parser._actions}
    # Keep accepting the canonical Unicode aliases and preserve the exact input.
    assert actions["capacity_unit"].type("µAh") == "µAh"
    assert actions["energy_unit"].type("µWh") == "µWh"

    # Invalid-unit diagnostics must also remain safe for GBK terminals.
    with pytest.raises(argparse.ArgumentTypeError) as capacity_error:
        actions["capacity_unit"].type("kAh")
    str(capacity_error.value).encode("gbk")
    with pytest.raises(argparse.ArgumentTypeError) as energy_error:
        actions["energy_unit"].type("kWh")
    str(energy_error.value).encode("gbk")

    assert "µAh" in CAPACITY_TO_MAH
    assert "µWh" in ENERGY_TO_MWH

    # Exercise the real CLI process with GBK stdio, as on redirected Windows output.
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "gbk"
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from data_analysis.battery import main; "
            "sys.argv = ['da-battery-metrics', '--help']; main()",
        ],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("gbk", errors="replace")
    result.stdout.decode("gbk")


def test_cycle_metrics_from_cumulative_step_time_series(tmp_path: Path):
    source = tmp_path / "cycling.csv"
    _write(source, [
        {"cycle":"1","mode":"CC Charge","capacity":"10.0","energy":"35"},
        {"cycle":"1","mode":"CC Charge","capacity":"50.0","energy":"180"},
        {"cycle":"1","mode":"CC Discharge","capacity":"48.0","energy":"165"},
        {"cycle":"1","mode":"CC Discharge","capacity":"49.0","energy":"168"},
        {"cycle":"2","mode":"Charge","capacity":"52.0","energy":"185"},
        {"cycle":"2","mode":"Charge","capacity":"51.0","energy":"184"},
        {"cycle":"2","mode":"Discharge","capacity":"48.0","energy":"166"},
    ])
    report = analyze_battery_steps(
        source, tmp_path / "derived",
        cycle_column="cycle", mode_column="mode", capacity_column="capacity",
        charge_labels=["charge", "cc charge"], discharge_labels=["discharge", "cc discharge"],
        capacity_unit="mAh", energy_column="energy", energy_unit="mWh",
    )
    assert report["cycle_count"] == 2
    assert report["cycle_metrics"][0]["charge_capacity_mAh"] == 50.0
    assert report["cycle_metrics"][0]["discharge_capacity_mAh"] == 49.0
    assert report["cycle_metrics"][0]["coulombic_efficiency_percent"] == 98.0
    assert report["cycle_metrics"][1]["coulombic_efficiency_percent"] == pytest.approx(48/51*100)
    assert report["cycle_metrics"][0]["energy_efficiency_percent"] == pytest.approx(168/180*100)
    assert report["source_sha256"]

def test_segment_sums_require_explicit_additive_declaration(tmp_path: Path):
    source = tmp_path / "segments.csv"
    _write(source, [
        {"cycle":"1","mode":"Charge","segment":"CC","capacity":"20"},
        {"cycle":"1","mode":"Charge","segment":"CC","capacity":"40"},
        {"cycle":"1","mode":"Charge","segment":"CV","capacity":"5"},
        {"cycle":"1","mode":"Discharge","segment":"Discharge","capacity":"43"},
    ])
    kwargs = dict(cycle_column="cycle", mode_column="mode", capacity_column="capacity",
                  charge_labels=["charge"], discharge_labels=["discharge"], capacity_unit="mAh",
                  segment_column="segment")
    with pytest.raises(ValueError):
        analyze_battery_steps(source, tmp_path / "refused", **kwargs)
    report = analyze_battery_steps(source, tmp_path / "out", segments_additive=True, **kwargs)
    assert report["cycle_metrics"][0]["charge_capacity_mAh"] == 45.0
    assert report["cycle_metrics"][0]["discharge_capacity_mAh"] == 43.0

def test_incomplete_cycle_does_not_invent_efficiency(tmp_path: Path):
    source = tmp_path / "partial.csv"
    _write(source, [
        {"cycle":"1","mode":"Charge","capacity":"20"},
        {"cycle":"2","mode":"Discharge","capacity":"18"},
    ])
    report = analyze_battery_steps(
        source, tmp_path / "out",
        cycle_column="cycle", mode_column="mode", capacity_column="capacity",
        charge_labels=["charge"], discharge_labels=["discharge"], capacity_unit="mAh",
    )
    assert report["incomplete_cycle_count"] == 2
    assert report["cycle_metrics"][0]["coulombic_efficiency_percent"] is None
    assert report["status"] == "partial"

def test_unknown_modes_are_counted_or_can_be_strict(tmp_path: Path):
    source = tmp_path / "modes.csv"
    _write(source, [
        {"cycle":"1","mode":"Rest","capacity":"0"},
        {"cycle":"1","mode":"Charge","capacity":"20"},
        {"cycle":"1","mode":"Discharge","capacity":"18"},
    ])
    kwargs = dict(cycle_column="cycle", mode_column="mode", capacity_column="capacity",
                  charge_labels=["charge"], discharge_labels=["discharge"], capacity_unit="mAh")
    report = analyze_battery_steps(source, tmp_path / "out", **kwargs)
    assert report["unknown_mode_counts"] == {"Rest": 1}
    with pytest.raises(ValueError):
        analyze_battery_steps(source, tmp_path / "strict", strict_modes=True, **kwargs)

def test_multiple_segments_and_unit_conversion(tmp_path: Path):
    source = tmp_path / "units.csv"
    _write(source, [
        {"cycle":"1","mode":"Charge","segment":"a","capacity":"0.05"},
        {"cycle":"1","mode":"Discharge","segment":"b","capacity":"45"},
    ])
    report = analyze_battery_steps(
        source, tmp_path / "out",
        cycle_column="cycle", mode_column="mode", capacity_column="capacity",
        charge_labels=["charge"], discharge_labels=["discharge"],
        capacity_unit="Ah", segment_column="segment", segments_additive=True,
    )
    assert report["cycle_metrics"][0]["charge_capacity_mAh"] == 50.0
    assert report["cycle_metrics"][0]["discharge_capacity_mAh"] == 45000.0
    assert "COULOMBIC_EFFICIENCY_ABOVE_100_PERCENT" in report["cycle_metrics"][0]["quality_flags"]

def test_refuses_output_under_raw_source_and_bad_units(tmp_path: Path):
    source = tmp_path / "cycle.csv"
    _write(source, [{"cycle":"1","mode":"Charge","capacity":"2"}])
    kwargs = dict(cycle_column="cycle", mode_column="mode", capacity_column="capacity",
                  charge_labels=["charge"], discharge_labels=["discharge"], capacity_unit="mAh")
    with pytest.raises(ValueError):
        analyze_battery_steps(source, tmp_path / "original_received" / "out", **kwargs)
    with pytest.raises(ValueError):
        analyze_battery_steps(source, tmp_path / "out", **{**kwargs,"capacity_unit":"kAh"})

def test_extra_table_fields_fail_instead_of_being_dropped(tmp_path: Path):
    source = tmp_path / "extra.csv"
    source.write_text("cycle,mode,capacity\n1,Charge,20,unexpected\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unassigned extra fields"):
        analyze_battery_steps(
            source, tmp_path / "out",
            cycle_column="cycle", mode_column="mode", capacity_column="capacity",
            charge_labels=["charge"], discharge_labels=["discharge"], capacity_unit="mAh",
        )
