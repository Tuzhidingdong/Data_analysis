from __future__ import annotations

import hashlib
import json
from pathlib import Path

from data_analysis.adapters.xas import XasAdapter
from data_analysis.xas import write_xdi_outputs


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _xdi(path: Path) -> None:
    path.write_text(
        "# XDI/1.0\n# Element.symbol: Fe\n# Element.edge: K\n"
        "# Column.1: energy eV\n# Column.2: mu\n#///\n# sample\n#---\n"
        "# energy mu\n7000 0.1\n7001 0.2\n7002 0.4\n7003 0.5\n",
        encoding="utf-8",
    )


def test_xas_adapter_matches_legacy_xdi_outputs(tmp_path: Path):
    source = tmp_path / "fe.xdi"
    _xdi(source)
    legacy_dir, adapter_dir = tmp_path / "legacy", tmp_path / "adapter"
    legacy = write_xdi_outputs(source, legacy_dir)
    result = XasAdapter().parse(source, adapter_dir, source_artifact_id="ART-XAS-1")

    assert result.status == "parsed"
    assert result.assurance == "unverified"
    assert result.source_artifact_ids == ("ART-XAS-1",)
    assert result.source_sha256 == (legacy["source_sha256"],)
    assert (legacy_dir / "spectrum.csv").read_bytes() == (adapter_dir / "spectrum.csv").read_bytes()
    assert json.loads((legacy_dir / "xdi_metadata.json").read_text()) == json.loads(
        (adapter_dir / "xdi_metadata.json").read_text()
    )
    assert all(item.sha256 == _sha256(adapter_dir / item.path) for item in result.outputs)
    assert result.metadata["column_labels"] == ["energy", "mu"]


def test_xas_adapter_capability_is_dependency_free():
    assert XasAdapter().check_capability().available is True
