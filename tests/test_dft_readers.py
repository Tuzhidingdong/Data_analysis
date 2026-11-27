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

    monkeypatch.setattr("data_analysis.dft_readers.shutil.which", lambda name: "cp2klint" if name == "cp2klint" else None)
    monkeypatch.setattr("data_analysis.dft_readers.subprocess.run", fake_run)
    result = read_dft_file(source)
    assert result["status"] == "validated"
    assert result["reader_id"] == "cp2k-input-tools"
    assert result["data"]["syntax_valid"] is True
    assert captured["kwargs"]["shell"] is False
    assert captured["command"][0] == "cp2klint"


def test_cp2k_output_reader_returns_parse_failed_when_no_blocks_are_recognized(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "cp2k.out", "CP2K version 2025.2\\nPROGRAM STARTED AT fixture\\nENERGY|\\n")
    fake_package = SimpleNamespace(__version__="0.5.0")
    fake_program_info_matcher = lambda content: None
    fake_blocks = SimpleNamespace(
        match_program_info=fake_program_info_matcher,
        builtin_matchers=[fake_program_info_matcher],
    )
    fake_parser = SimpleNamespace(parse_iter_blocks=lambda *args, **kwargs: [])
    modules = {
        "cp2k_output_tools": fake_package,
        "cp2k_output_tools.parser": fake_parser,
        "cp2k_output_tools.blocks": fake_blocks,
    }
    monkeypatch.setattr("data_analysis.dft_readers._module_available", lambda _: True)
    monkeypatch.setattr(
        "data_analysis.dft_readers.importlib.import_module",
        lambda name: modules[name],
    )
    result = read_dft_file(source)
    assert result["status"] == "parse_failed"
    assert result["reader_id"] == "cp2k-output-tools"
    assert "no recognized output blocks" in result["error"]


def test_cp2k_output_reader_returns_json_safe_parsed_blocks(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "cp2k.out", "CP2K version 2025.2\\nPROGRAM STARTED AT fixture\\nENERGY|")
    block = SimpleNamespace(data={"energies": {"total": [-1.0]}}, spans=[(0, 10), (20, 30)])
    fake_program_info_matcher = lambda content: None
    fake_blocks = SimpleNamespace(
        match_program_info=fake_program_info_matcher,
        builtin_matchers=[fake_program_info_matcher],
    )
    fake_parser = SimpleNamespace(parse_iter_blocks=lambda *args, **kwargs: [block])
    fake_package = SimpleNamespace(__version__="0.5.0")
    modules = {
        "cp2k_output_tools": fake_package,
        "cp2k_output_tools.parser": fake_parser,
        "cp2k_output_tools.blocks": fake_blocks,
    }
    monkeypatch.setattr("data_analysis.dft_readers._module_available", lambda _: True)
    monkeypatch.setattr(
        "data_analysis.dft_readers.importlib.import_module",
        lambda name: modules[name],
    )
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["reader_version"] == "0.5.0"
    assert result["data"]["blocks"][0]["data"]["energies"]["total"] == [-1.0]
    assert result["data"]["blocks"][0]["spans"] == [[0, 10], [20, 30]]
    json.dumps(result)


def test_cp2k_output_reader_bounds_program_info_endpos_and_uses_block_api(monkeypatch, tmp_path: Path):
    source = _write(
        tmp_path / "cp2k.out",
        " CP2K| version string: CP2K version 2025.2\\n PROGRAM STARTED AT fixture\\n ENERGY|",
    )
    content_length = len(source.read_text(encoding="utf-8"))
    captured = {}

    class FakeBlock:
        data = {"program_info": {"started_by": "fixture"}}
        spans = [(0, content_length)]

    def program_info_matcher(content, start=0, end=None, as_tree_obj=False):
        captured["end"] = end
        assert end == len(content), "adapter must pass a string-bounded endpos"
        return FakeBlock()

    fake_blocks = SimpleNamespace(
        match_program_info=program_info_matcher,
        builtin_matchers=[program_info_matcher],
    )

    def parse_iter_blocks(content, *, matchers, key_mangling):
        captured["key_mangling"] = key_mangling
        return [match for matcher in matchers if (match := matcher(content)) is not None]

    fake_parser = SimpleNamespace(parse_iter_blocks=parse_iter_blocks)
    fake_package = SimpleNamespace(__version__="0.5.0")
    modules = {
        "cp2k_output_tools": fake_package,
        "cp2k_output_tools.parser": fake_parser,
        "cp2k_output_tools.blocks": fake_blocks,
    }
    monkeypatch.setattr("data_analysis.dft_readers._module_available", lambda _: True)
    monkeypatch.setattr(
        "data_analysis.dft_readers.importlib.import_module",
        lambda name: modules[name],
    )

    result = read_dft_file(source)

    assert result["status"] == "parsed"
    assert captured["end"] == content_length
    assert captured["key_mangling"] is True
    assert result["data"]["block_count"] == 1
    assert result["data"]["blocks"][0]["data"]["program_info"]["started_by"] == "fixture"
    assert result["data"]["blocks"][0]["spans"] == [[0, content_length]]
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
    result = read_dft_file(source, pdos_sigma_hartree=0.03)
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


def test_cube_reader_delegates_to_ase_without_guessing_field_role(monkeypatch, tmp_path: Path):
    source = _write(tmp_path / "field.cube",
        "cube fixture\ncomment\n1 0 0 0\n2 1 0 0\n2 0 1 0\n2 0 0 1\n1 1 0 0 0\n0.1 0.2\n")
    fake_cube = SimpleNamespace(read_cube_data=lambda path: ([[[0.1,0.2]]], _FakeAtoms()))
    fake_package = SimpleNamespace(__version__="3.22.1")

    def fake_import_module(name: str):
        if name == "ase":
            return fake_package
        if name == "ase.io.cube":
            return fake_cube
        raise AssertionError(f"unexpected optional import: {name}")

    monkeypatch.setattr(dft_readers, "_module_available", lambda name: True)
    # Replace only this module's import facade; do not patch the shared importlib
    # module through a dotted string target.
    monkeypatch.setattr(dft_readers, "importlib", SimpleNamespace(import_module=fake_import_module))
    monkeypatch.setattr(dft_readers, "_version", lambda package, fallback=None: "3.22.1")
    result = read_dft_file(source)
    assert result["status"] == "parsed"
    assert result["reader_id"] == "ase"
    assert result["data"]["field_role"] is None
    assert result["data"]["chemical_symbols"] == ["H"]


def test_registered_dft_operations_are_discoverable_and_callable(tmp_path: Path):
    source = _write(
        tmp_path / "forces.csv",
        "displacement_id,atom_index,force_x,force_y,force_z,unit\n"
        "d0,0,1,2,3,eV/angstrom\n",
    )
    ids = {item["operation_id"] for item in list_dft_operations()}
    assert {"dft.artifact.read", "dft.provenance.package", "dft.normalized_result.package", "dft.analysis_run.persist"} <= ids
    result = run_dft_operation("dft.artifact.read", path=source)
    assert result["status"] == "parsed"
    assert result["operation_id"] == "dft.artifact.read"
    assert result["operation_version"] == "1.0.0"
    unsupported = run_dft_operation("dft.not_registered")
    assert unsupported["status"] == "unsupported_operation"
