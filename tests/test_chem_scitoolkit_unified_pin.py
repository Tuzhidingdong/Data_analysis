from __future__ import annotations

import json
from importlib.metadata import distribution

from my_sci_toolkit.simulation.cp2k import (
    CP2KInputBuilder,
    read_cp2k_energy_file,
    read_cp2k_energy_trajectory,
)
from my_sci_toolkit.md.analysis import calculate_diffusion_coefficient


EXPECTED_SHA = "2f5a65d62529ba1477a185dd6d13c9a233fbdf06"


def test_unified_cp2k_builder_and_named_energy_reader_import_from_same_distribution():
    assert callable(CP2KInputBuilder)
    assert callable(read_cp2k_energy_file)
    assert callable(read_cp2k_energy_trajectory)
    assert callable(calculate_diffusion_coefficient)
    metadata = distribution("chem-scitoolkit")
    direct_url = json.loads(metadata.read_text("direct_url.json"))
    assert direct_url["vcs_info"]["commit_id"] == EXPECTED_SHA


def test_legacy_cp2k_energy_tuple_api_retains_original_semantics(tmp_path):
    path = tmp_path / "small.ener"
    path.write_text(
        "0 0.0 0.01 300.0 -10.0 -9.9 0.1\n"
        "2 1.0 0.02 310.0 -10.1 -10.0 0.2\n",
        encoding="utf-8",
    )
    time_ps, temperature_k, conserved_quantity_au = read_cp2k_energy_trajectory(path)
    assert time_ps.tolist() == [0.0, 0.001]
    assert temperature_k.tolist() == [300.0, 310.0]
    assert conserved_quantity_au.tolist() == [-9.9, -10.0]
    table = read_cp2k_energy_file(path)
    assert list(table.columns) == [
        "step", "time_fs", "kinetic_energy_au", "temperature_k",
        "potential_energy_au", "conserved_quantity_au", "used_time_s",
    ]
