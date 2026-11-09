from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from data_analysis.openreadout import (
    OpenReadoutUnavailable,
    run_openreadout,
    run_openreadout_batch,
)

def test_missing_openreadout_is_explicit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    source = tmp_path / "sample.raw"
    source.write_bytes(b"test")
    monkeypatch.setattr("data_analysis.openreadout.shutil.which", lambda _: None)
    with pytest.raises(OpenReadoutUnavailable):
        run_openreadout(source)

def test_single_call_is_shell_free_and_preserves_exit_code(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    source = tmp_path / "sample.raw"
    source.write_bytes(b"test")
    captured = {}
    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(args, 6, json.dumps({"ok": False, "error": "unsupported"}), "warning")
    monkeypatch.setattr("data_analysis.openreadout.shutil.which", lambda _: "openreadout")
    monkeypatch.setattr("data_analysis.openreadout.subprocess.run", fake_run)
    result = run_openreadout(source, strict=True)
    assert result["returncode"] == 6
    assert result["ok"] is False
    assert captured["kwargs"]["shell"] is False
    assert captured["args"][-2:] == ["--strict", "--json"]

def test_batch_jsonl_and_missing_result_count(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    files = [tmp_path / "a.raw", tmp_path / "b.raw"]
    for path in files:
        path.write_bytes(b"test")
    def fake_run(args, **kwargs):
        output = json.dumps({"ok": True, "name": "a"}) + "\n"
        return subprocess.CompletedProcess(args, 0, output, "")
    monkeypatch.setattr("data_analysis.openreadout.shutil.which", lambda _: "openreadout")
    monkeypatch.setattr("data_analysis.openreadout.subprocess.run", fake_run)
    result = run_openreadout_batch(files)
    assert result["requested_files"] == 2
    assert result["reported_files"] == 1
    assert result["missing_reports"] == 1
    assert result["ok"] is False

def test_batch_rejects_invalid_action_and_empty_input():
    with pytest.raises(ValueError):
        run_openreadout_batch([], action="info")
    with pytest.raises(ValueError):
        run_openreadout_batch(["not-used"], action="remove")

def test_jsonl_malformed_row_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    source = tmp_path / "a.raw"
    source.write_bytes(b"test")
    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "not-json\n", "")
    monkeypatch.setattr("data_analysis.openreadout.shutil.which", lambda _: "openreadout")
    monkeypatch.setattr("data_analysis.openreadout.subprocess.run", fake_run)
    result = run_openreadout_batch([source])
    assert result["ok"] is False
    assert result["parse_errors"]
