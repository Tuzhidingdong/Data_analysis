from __future__ import annotations

import importlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from data_analysis import dft_readers
from data_analysis.dft_readers import list_dft_readers, read_dft_file
from data_analysis.dft_operations import list_dft_operations, run_dft_operation


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_force_table_reader_parses_explicit_columns_and_unit(tmp_path: Path):
    source = _write(
        tmp_path / "forces.csv",
        "displacement_id,atom_index,force_x,force_y,force_z,unit\n"
        "d0,0,0.1,-0.2,0.3,eV/angstrom\n"
        "d1,1,0.4,0.5,-0.6,eV/angstrom\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["reader_id"] == "python-csv"
    assert result["data"]["row_count"] == 2
    assert result["data"]["units"] == {"force": "eV/angstrom"}
    assert result["data"]["records"][1]["force_z"] == pytest.approx(-0.6)
    assert result["source_sha256"] and len(result["source_sha256"]) == 64


def test_force_table_missing_unit_is_warning_not_guessed(tmp_path: Path):
    source = _write(
        tmp_path / "forces.tsv",
        "displacement_id\tatom_index\tforce_x\tforce_y\tforce_z\n"
        "d0\t0\t1\t2\t3\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["data"]["units"] == {}
    assert any("unit is not declared" in item for item in result["warnings"])


def test_force_table_malformed_record_is_parse_failed(tmp_path: Path):
    source = _write(
        tmp_path / "forces.csv",
        "displacement_id,atom_index,force_x,force_y,force_z\n"
        "d0,0,not-a-number,2,3\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parse_failed"
    assert "invalid force record" in result["error"]


def test_missing_source_is_not_reported_as_unsupported_format(tmp_path: Path):
    result = read_dft_file(tmp_path / "missing.inp")
    assert result["status"] == "source_unavailable"
    assert "does not exist" in result["error"]


def test_unknown_content_is_unsupported_not_guessed(tmp_path: Path):
    source = _write(tmp_path / "mystery.out", "this is an unrelated report\nENERGY is mentioned only in prose")
    result = read_dft_file(source)
    assert result["status"] == "unsupported_format"
    assert result["format_id"] == "unknown"


def test_cp2k_input_reader_missing_tool_is_distinct_from_parse_failure(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "cp2k.inp", "&GLOBAL\n PROJECT synthetic\n&END GLOBAL\n&FORCE_EVAL\n&END FORCE_EVAL\n")
    monkeypatch.setattr("data_analysis.dft_readers.shutil.which", lambda _: None)
    monkeypatch.setattr("data_analysis.dft_readers._module_available", lambda _: False)
    availability = list_dft_readers("cp2k_input")
    assert availability[0]["registered_status"] == "candidate"
    assert availability[0]["available"] is False
    result = read_dft_file(source)
    assert result["format_id"] == "cp2k_input"
    assert result["status"] == "reader_unavailable"


def test_cp2k_input_python_reader_returns_structured_tree(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "cp2k.inp", "&GLOBAL\n&END GLOBAL\n&FORCE_EVAL\n&END FORCE_EVAL\n")
    calls = {}

    class FakeParser:
        def __init__(self, base_dir):
            calls["base_dir"] = base_dir

        def parse(self, stream):
            calls["content"] = stream.read()
            return {"global": {"run_type": "ENERGY"}, "force_eval": {}}

    fake_module = SimpleNamespace(CP2KInputParser=FakeParser)
    monkeypatch.setattr("data_analysis.dft_readers._module_available", lambda name: True)
    monkeypatch.setattr(
        "data_analysis.dft_readers.importlib.import_module",
        lambda name: fake_module,
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["data"]["parsed_tree"]["global"]["run_type"] == "ENERGY"
    assert calls["base_dir"] == str(source.parent)
    assert "&FORCE_EVAL" in calls["content"]


def test_cp2k_input_cli_success_is_shell_free(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "cp2k.inp", "&GLOBAL\n&END GLOBAL\n&FORCE_EVAL\n&END FORCE_EVAL\n")
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, 0, "All done! Happy calculating!\n", "")

    monkeypatch.setattr("data_analysis.dft_readers._module_available", lambda _: False)
    monkeypatch.setattr("data_analysis.dft_readers.shutil.which", lambda name: "cp2klint" if name == "cp2klint" else None)
    monkeypatch.setattr("data_analysis.dft_readers.subprocess.run", fake_run)
    result = read_dft_file(source)
    assert result["status"] == "validated"
    assert result["reader_id"] == "cp2k-input-tools"
    assert result["data"]["syntax_valid"] is True
    assert captured["kwargs"]["shell"] is False
    assert captured["command"][0] == "cp2klint"



def test_pdos_reader_uses_registered_native_reader_and_preserves_source_columns(tmp_path: Path):
    source = _write(
        tmp_path / "ALPHA_k1-1_0.pdos",
        "# Projected DOS for atomic kind H at iteration step i = 1\n"
        "# E(Fermi) = 0.100000 a.u. = 2.721139 eV\n"
        "#          MO Energy[a.u.]      Occupation      Total       s\n"
        "1 -0.500000 2.000000 1.00000000 1.00000000\n"
        "2 0.200000 0.000000 0.50000000 0.50000000\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["reader_id"] == "cp2k-pdos-native"
    assert result["data"]["energy_unit"] == "eV"
    assert result["data"]["spin_channel"] == "ALPHA"
    assert result["data"]["projections"][1]["column_label"] == "s"
    assert result["data"]["projections"][1]["source_locator"]["column_index_1based"] == 5


def test_cp2k_output_default_reader_is_stdlib_and_parses_scf_records(tmp_path: Path):
    source = _write(
        tmp_path / "cp2k.out",
        "CP2K| version string: CP2K version 2025.2\n"
        "PROGRAM STARTED AT fixture\n"
        "SCF WAVEFUNCTION OPTIMIZATION\n"
        "Step Update method Time Convergence Total energy Change\n"
        "1 Broy./Diag. 0.1 0.2 0.3 -10.0 -1.0\n"
        "2 Broy./Diag. 0.1 0.1 0.2 -10.1 -0.1\n"
        "*** SCF run converged in 2 steps ***\n"
        "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -10.1\n"
        "PROGRAM ENDED AT fixture\n",
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["reader_id"] == "stdlib-cp2k-out"
    assert result["data"]["scf_segments"][0]["iterations"][1]["total_energy"] == pytest.approx(-10.1)
    json.dumps(result)


def test_pdos_reader_uses_registered_cli_and_returns_units(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "H.pdos", "# Projected DOS for atomic kind H at iteration step i = 1\n")
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        return subprocess.CompletedProcess(
            command, 0,
            "Energy_[eV] s p\n-1.0 0.1 0.2\n0.0 0.3 0.4\n",
            "sigma diagnostic\n",
        )

    monkeypatch.setattr("data_analysis.dft_readers.shutil.which", lambda name: "cp2k_pdos" if name == "cp2k_pdos" else None)
    monkeypatch.setattr("data_analysis.dft_readers.subprocess.run", fake_run)
    result = read_dft_file(source, reader_id="cp2k-output-tools", pdos_sigma_hartree=0.03)
    assert result["status"] == "parsed"
    assert result["reader_id"] == "cp2k-output-tools"
    assert result["data"]["energy_unit"] == "eV"
    assert result["data"]["broadening"]["sigma_hartree"] == pytest.approx(0.03)
    assert captured["command"][0] == "cp2k_pdos"


class _FakeAtoms:
    def __len__(self):
        return 1

    def get_chemical_symbols(self):
        return ["H"]


def test_cube_generic_reader_requires_artifact_volume_operation(monkeypatch, tmp_path: Path):
    source = _write(
        tmp_path / "field.cube",
        "cube fixture\ncomment\n1 0 0 0\n2 1 0 0\n2 0 1 0\n2 0 0 1\n1 1 0 0 0\n0.1 0.2\n",
    )
    monkeypatch.setattr(dft_readers, "_module_available", lambda name: True)
    result = read_dft_file(source)
    assert result["status"] == "unsupported_format"
    assert "dft.cube.read" in result["error"]


def test_registered_dft_operations_are_discoverable_and_callable(tmp_path: Path):
    source = _write(
        tmp_path / "forces.csv",
        "displacement_id,atom_index,force_x,force_y,force_z,unit\n"
        "d0,0,1,2,3,eV/angstrom\n",
    )
    operations = {item["operation_id"]: item for item in list_dft_operations()}
    required_visualizations = {
        "dft.cube.read",
        "dft.cube.slice.plot",
        "dft.pdos.plot",
        "dft.scf.convergence.plot",
    }
    assert required_visualizations <= operations.keys()
    assert all(operations[item]["status"] == "implemented" for item in required_visualizations)
    assert {"dft.artifact.read", "dft.provenance.package", "dft.normalized_result.package",
            "dft.analysis_run.persist"} <= operations.keys()
    result = run_dft_operation("dft.artifact.read", path=source)
    assert result["status"] == "parsed"
    assert result["operation_id"] == "dft.artifact.read"
    assert result["operation_version"] == "1.0.0"
    unsupported = run_dft_operation("dft.not_registered")
    assert unsupported["status"] == "unsupported_operation"
def test_cp2k_output_tools_is_an_explicit_alternate_reader(monkeypatch, tmp_path: Path):
    source = _write(
        tmp_path / "demo.out",
        "CP2K| version string: CP2K version 2025.2\n"
        "GLOBAL| Run type ENERGY\n"
        "PROGRAM STARTED AT fixture\n"
        "SCF WAVEFUNCTION OPTIMIZATION\n"
        "Step Update method Time Convergence Total energy Change\n"
        "1 Broy./Diag. 0.1 0.2 0.3 -10.0 -1.0\n"
        "*** SCF run converged in 1 steps ***\n"
        "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -10.0\n"
        "PROGRAM ENDED AT fixture\n",
    )

    def match_program_info(text, *, end=None):
        return None

    fake_package = SimpleNamespace(__version__="0.5.0")
    fake_parser = SimpleNamespace(
        parse_iter_blocks=lambda content, *, matchers, key_mangling: [
            SimpleNamespace(data={"run_type": "ENERGY"}, spans=[(0, len(content))])
        ]
    )
    fake_blocks = SimpleNamespace(
        match_program_info=match_program_info,
        builtin_matchers=[match_program_info],
    )

    real_import_module = dft_readers.importlib.import_module

    def fake_import(name, package=None):
        fake_modules = {
            "cp2k_output_tools": fake_package,
            "cp2k_output_tools.parser": fake_parser,
            "cp2k_output_tools.blocks": fake_blocks,
        }
        if name in fake_modules:
            return fake_modules[name]
        return real_import_module(name, package=package)

    monkeypatch.setattr(dft_readers, "_module_available", lambda name: name == "cp2k_output_tools")
    monkeypatch.setattr(dft_readers.importlib, "import_module", fake_import)

    default_result = read_dft_file(source)
    assert default_result["status"] == "parsed"
    assert default_result["reader_id"] == "stdlib-cp2k-out"

    alternate_result = read_dft_file(source, reader_id="cp2k-output-tools")
    assert alternate_result["status"] == "parsed"
    assert alternate_result["reader_id"] == "cp2k-output-tools"
    assert alternate_result["reader_version"] == "0.5.0"
    assert alternate_result["data"]["blocks"][0]["data"] == {"run_type": "ENERGY"}


def test_dft_cli_exposes_independent_visualization_subcommands(monkeypatch, capsys):
    import sys
    from data_analysis import dft_cli

    commands = {
        "pdos-plot": "--projection",
        "plot-scf": "--dpi",
        "cube-read": "--field-role",
        "cube-slice": "--coordinate-angstrom",
    }
    for command, expected_option in commands.items():
        monkeypatch.setattr(sys, "argv", ["data-analysis-dft", command, "--help"])
        with pytest.raises(SystemExit) as exited:
            dft_cli.main()
        assert exited.value.code == 0
        output = capsys.readouterr().out
        assert expected_option in output

    operation_ids = {item["operation_id"] for item in list_dft_operations()}
    assert {
        "dft.pdos.plot",
        "dft.scf.convergence.plot",
        "dft.cube.read",
        "dft.cube.slice.plot",
    } <= operation_ids
