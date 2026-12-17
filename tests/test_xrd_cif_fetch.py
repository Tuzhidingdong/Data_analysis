from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.error import URLError

import pytest

from data_analysis.xrd_cif_fetch import fetch_cifs_online


def _cod_rows() -> list[dict[str, str]]:
    return [
        {"file": "1000001", "formula": "Mn O", "spacegroup": "P 1", "R": "0.04"},
        {"file": "1000002", "formula": "MnO", "spacegroup": "P 1", "R": "0.01"},
        {"file": "1000003", "formula": "Mn3 O4", "spacegroup": "P 1", "R": "0.02"},
        {"file": "1000004", "formula": "Mn O O H", "spacegroup": "P 21/m", "R": "0.03"},
        {"file": "1000005", "formula": "K Mn O4", "spacegroup": "P 1", "R": "0.001"},
        {"file": "1000006", "formula": "MnO", "spacegroup": "P 21", "R": "0.005"},
    ]


def _fake_cod_fetcher(url: str, *, timeout: float, headers: dict[str, str]):
    assert timeout == 4.0
    assert "Data-analysis-XRD-CIF-fetch" in headers["User-Agent"]
    if "/result?" in url:
        return _cod_rows()
    cod_id = url.rsplit("/", maxsplit=1)[-1].removesuffix(".cif")
    return f"data_cod_{cod_id}\n_audit_creation_method 'offline test'\n".encode("utf-8")


def test_cod_strictly_filters_superset_elements_and_selects_best_duplicate_per_phase(
    tmp_path: Path,
):
    output = tmp_path / "cod-cache"
    result = fetch_cifs_online(
        output,
        allowed_elements=["Mn", "O", "H"],
        include_elements=["Mn"],
        source="cod",
        max_cifs=20,
        max_per_phase=1,
        timeout_s=4.0,
        fetcher=_fake_cod_fetcher,
    )

    assert result["status"] == "completed"
    assert result["source"] == "cod"
    assert result["license"] == "CC0"
    records = result["downloaded_cifs"]
    assert {item["formula"] for item in records} == {"MnO", "Mn3 O4", "Mn O O H"}
    ids = {item["cod_id"] for item in records}
    assert "1000005" not in ids
    assert "1000001" not in ids
    assert "1000002" in ids
    assert len([item for item in records if item["formula"] in {"MnO", "Mn O"}]) == 2
    assert len(list(output.glob("*.cif"))) == len(records)

    manifest = json.loads((output / "fetch_manifest.json").read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "1.0.0"
    assert manifest["scientific_qc"] == "not_assessed"
    assert manifest["element_constraints"]["strict_composition_subset"] is True
    assert manifest["counts"]["records_after_strict_element_filter"] == 5
    for item in manifest["downloaded_cifs"]:
        content = (output / item["path"]).read_bytes()
        assert hashlib.sha256(content).hexdigest() == item["sha256"]
        assert content.startswith(b"data_")


def test_network_failure_is_blocked_without_creating_output_directory(tmp_path: Path):
    output = tmp_path / "not-created"

    def unavailable(_url: str, **_kwargs):
        raise URLError("offline")

    result = fetch_cifs_online(
        output, allowed_elements=["Mn", "O"], fetcher=unavailable
    )

    assert result["status"] == "BLOCKED"
    assert result["reason_code"] == "network_unavailable"
    assert not output.exists()


def test_mp_without_api_key_is_blocked_without_side_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("MP_API_KEY", raising=False)
    output = tmp_path / "mp-cache"
    result = fetch_cifs_online(output, allowed_elements=["Mn", "O"], source="mp")
    assert result["status"] == "BLOCKED"
    assert result["reason_code"] == "credentials_missing"
    assert not output.exists()


def test_existing_output_directory_is_never_overwritten(tmp_path: Path):
    output = tmp_path / "already-there"
    output.mkdir()
    sentinel = output / "keep.txt"
    sentinel.write_text("original", encoding="utf-8")

    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        fetch_cifs_online(
            output,
            allowed_elements=["Mn", "O"],
            fetcher=_fake_cod_fetcher,
        )
    assert sentinel.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"allowed_elements": []}, "non-empty"),
        ({"allowed_elements": ["Mn", "Xx"]}, "invalid IUPAC"),
        ({"allowed_elements": "Mn O"}, "not a string"),
        ({"allowed_elements": ["Mn"], "include_elements": ["O"]}, "subset"),
        ({"allowed_elements": ["Mn"], "include_elements": ["Mn"], "exclude_elements": ["Mn"]}, "must not overlap"),
    ],
)
def test_element_constraints_are_validated(kwargs, message: str, tmp_path: Path):
    with pytest.raises(ValueError, match=message):
        fetch_cifs_online(tmp_path / "out", **kwargs)


def test_all_cod_cif_network_failures_remove_created_output_directory(tmp_path: Path):
    def cif_failure(url: str, **_kwargs):
        if "/result?" in url:
            return _cod_rows()[:1]
        raise URLError("download unavailable")

    output = tmp_path / "failed-download"
    result = fetch_cifs_online(
        output, allowed_elements=["Mn", "O"], fetcher=cif_failure
    )
    assert result["status"] == "BLOCKED"
    assert result["reason_code"] == "network_unavailable"
    assert not output.exists()


def test_cod_query_urls_cover_only_exact_permitted_element_subsets(tmp_path: Path):
    query_urls: list[str] = []

    def capture_queries(url: str, **_kwargs):
        if "/result?" in url:
            query_urls.append(url)
            return []
        raise AssertionError(f"unexpected CIF download: {url}")

    output = tmp_path / "subset-query-cache"
    result = fetch_cifs_online(
        output,
        allowed_elements=["Mn", "O", "H"],
        include_elements=["Mn"],
        source="cod",
        timeout_s=4.0,
        fetcher=capture_queries,
    )

    assert result["status"] == "completed"
    assert len(query_urls) == 4
    queried_subsets = set()
    for url in query_urls:
        query = parse_qs(urlsplit(url).query)
        element_keys = sorted(
            (key for key in query if key.startswith("el")),
            key=lambda key: int(key[2:]),
        )
        elements = tuple(query[key][0] for key in element_keys)
        element_count = len(elements)
        assert query["strictmin"] == [str(element_count)]
        assert query["strictmax"] == [str(element_count)]
        assert query["format"] == ["json"]
        assert not any(key.startswith("nel") for key in query)
        queried_subsets.add(frozenset(elements))

    assert queried_subsets == {
        frozenset({"Mn"}),
        frozenset({"Mn", "O"}),
        frozenset({"Mn", "H"}),
        frozenset({"Mn", "O", "H"}),
    }
    assert all(parse_qs(urlsplit(url).query)["el1"] == ["Mn"] for url in query_urls)
    assert not any(
        parse_qs(urlsplit(url).query)["el1"] in (["O"], ["H"])
        for url in query_urls
    )


def test_cod_hyphen_wrapped_formulae_and_calcformula_are_parsed_and_downloaded(
    tmp_path: Path,
):
    rows = [
        {"file": "2000001", "formula": "- Mn O -", "spacegroup": "P 1"},
        {"file": "2000002", "formula": "- Mn3 O4 -", "spacegroup": "P 1"},
        {"file": "2000003", "formula": "- H Mn O2 -", "spacegroup": "P 21/m"},
        {"file": "2000004", "calcformula": "- Mn2 O3 -", "spacegroup": "C 2/m"},
        {"file": "2000005", "formula": "- K Mn O4 -", "spacegroup": "P 1"},
    ]

    def real_format_fetcher(url: str, **_kwargs):
        if "/result?" in url:
            return rows
        cod_id = url.rsplit("/", maxsplit=1)[-1].removesuffix(".cif")
        return f"data_cod_{cod_id}\n".encode("utf-8")

    output = tmp_path / "real-formula-cache"
    result = fetch_cifs_online(
        output,
        allowed_elements=["Mn", "O", "H"],
        include_elements=["Mn"],
        max_per_phase=2,
        fetcher=real_format_fetcher,
    )

    assert result["status"] == "completed"
    downloaded = result["downloaded_cifs"]
    assert {item["cod_id"] for item in downloaded} == {
        "2000001", "2000002", "2000003", "2000004",
    }
    assert {item["formula"] for item in downloaded} == {
        "- Mn O -", "- Mn3 O4 -", "- H Mn O2 -", "- Mn2 O3 -",
    }
    assert all((output / item["path"]).read_text(encoding="utf-8").startswith("data_") for item in downloaded)
    assert len(list(output.glob("*.cif"))) == 4


def test_cod_exact_subset_query_count_above_32_fails_closed_before_network(
    tmp_path: Path,
):
    called = False

    def should_not_fetch(_url: str, **_kwargs):
        nonlocal called
        called = True
        raise AssertionError("query cap must be checked before network access")

    output = tmp_path / "too-many-subsets"
    with pytest.raises(ValueError, match=r"63 queries.*limit 32.*--include-elements.*--allowed-elements"):
        fetch_cifs_online(
            output,
            allowed_elements=["Mn", "O", "H", "C", "N", "S"],
            source="cod",
            fetcher=should_not_fetch,
        )

    assert not called
    assert not output.exists()
