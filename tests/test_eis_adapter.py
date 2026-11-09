from __future__ import annotations

import hashlib
import json
from pathlib import Path

from data_analysis.adapters.eis import EisAdapter
from data_analysis.eis import parse_eis


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_eis_adapter_matches_legacy_generic_parser(tmp_path: Path):
    source = tmp_path / "sample.csv"
    source.write_text(
        "Freq/Hz,Re(Z)/Ohm,Im(Z)/Ohm\n1000,10,-1\n100,12,-4\n10,15,-2\n",
        encoding="utf-8",
    )
    legacy_dir, adapter_dir = tmp_path / "legacy", tmp_path / "adapter"
    legacy = parse_eis(source, legacy_dir)
    result = EisAdapter().parse(source, adapter_dir, source_artifact_id="ART-EIS-1")

    assert result.status == "parsed"
    assert result.assurance == "unverified"
    assert result.source_artifact_ids == ("ART-EIS-1",)
    assert result.source_sha256 == (legacy["source_sha256"],)
    assert (legacy_dir / "eis_spectrum.csv").read_bytes() == (adapter_dir / "eis_spectrum.csv").read_bytes()
    assert json.loads((legacy_dir / "eis_parse_report.json").read_text()) == json.loads(
        (adapter_dir / "eis_parse_report.json").read_text()
    )
    assert all(item.sha256 == _sha256(adapter_dir / item.path) for item in result.outputs)
    assert result.metadata["frequency_unit_input"] == "Hz"
    assert result.metadata["impedance_unit_input"] == "ohm"


def test_eis_adapter_does_not_require_fitting_extras():
    assert EisAdapter().check_capability().available is True
