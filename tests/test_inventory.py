from __future__ import annotations

import json
from pathlib import Path

from data_analysis.inventory import detect_format, inventory_directory, write_jsonl

def test_content_signatures_override_ambiguous_extensions(tmp_path: Path):
    source = tmp_path / "scan.raw"
    source.write_bytes(b"RAW4.00 instrument signature")
    result = detect_format(source)
    assert result["format_id"] == "bruker_xrd_raw"
    assert result["confidence"] == "content_signature"

def test_ambiguous_raw_spc_prj_are_not_guessed(tmp_path: Path):
    for name in ["unknown.raw", "unknown.spc", "unknown.prj"]:
        path = tmp_path / name
        path.write_bytes(b"not a known signature")
        assert detect_format(path)["confidence"] == "ambiguous"

def test_inventory_hash_duplicate_and_symlink_policy(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (root / "b.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "hidden").write_text("skip", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    try:
        (root / "external").symlink_to(outside)
    except (OSError, NotImplementedError):
        pass
    records = inventory_directory(root)
    by_name = {Path(x["relative_path"]).name: x for x in records}
    assert "hidden" not in by_name
    assert by_name["a.csv"]["sha256"] == by_name["b.csv"]["sha256"]
    assert by_name["a.csv"]["exact_duplicate_group"] == by_name["b.csv"]["exact_duplicate_group"]
    if "external" in by_name:
        assert by_name["external"]["status"] == "SYMLINK_NOT_FOLLOWED"

def test_jsonl_output_is_stable(tmp_path: Path):
    output = tmp_path / "inventory.jsonl"
    write_jsonl([{"b":2,"a":1}], output)
    loaded = json.loads(output.read_text(encoding="utf-8"))
    assert loaded == {"a":1,"b":2}


def test_cp2k_ener_inventory_detection_uses_header_without_parsing_rows(tmp_path: Path):
    source = tmp_path / "trajectory.ener"
    source.write_text(
        "# Step Nr. Time[fs] Kin.[a.u.] Temp[K] Pot.[a.u.] Cons Qty[a.u.]\n"
        "this row is deliberately not numeric\n",
        encoding="utf-8",
    )

    result = detect_format(source)

    assert result["format_id"] == "cp2k_energy_trajectory"
    assert result["method"] == "cp2k_energy_column_header"


def test_xyz_trajectory_detection_delegates_to_ase_iread(tmp_path: Path, monkeypatch):
    import sys
    import types

    source = tmp_path / "positions.xyz"
    source.write_text("ASE owns frame decoding\n", encoding="utf-8")
    calls = []

    def fake_iread(filename, *, index):
        calls.append((filename, index))
        return iter(([1, 2], [3, 4]))

    ase = types.ModuleType("ase")
    ase.__path__ = []
    ase_io = types.ModuleType("ase.io")
    ase_io.iread = fake_iread
    monkeypatch.setitem(sys.modules, "ase", ase)
    monkeypatch.setitem(sys.modules, "ase.io", ase_io)

    result = detect_format(source)

    assert result["format_id"] == "xyz_trajectory"
    assert calls == [(str(source), slice(0, 2))]


def test_xyz_trajectory_detection_falls_back_when_ase_is_unavailable(tmp_path: Path, monkeypatch):
    import sys

    source = tmp_path / "positions.xyz"
    source.write_text("ASE is not installed\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "ase", None)
    monkeypatch.setitem(sys.modules, "ase.io", None)

    result = detect_format(source)

    assert result["format_id"] == "xyz"
    assert result["confidence"] == "extension_candidate"


def test_xyz_trajectory_detection_rejects_unequal_frames_and_reader_errors(tmp_path: Path, monkeypatch):
    import sys
    import types

    source = tmp_path / "positions.xyz"
    source.write_text("ASE validates both frames\n", encoding="utf-8")
    ase = types.ModuleType("ase")
    ase.__path__ = []
    ase_io = types.ModuleType("ase.io")
    ase_io.iread = lambda filename, *, index: iter(([1, 2], [3]))
    monkeypatch.setitem(sys.modules, "ase", ase)
    monkeypatch.setitem(sys.modules, "ase.io", ase_io)

    assert detect_format(source)["format_id"] == "xyz"

    def broken_iread(*args, **kwargs):
        raise ValueError("invalid XYZ")

    ase_io.iread = broken_iread
    assert detect_format(source)["format_id"] == "xyz"
