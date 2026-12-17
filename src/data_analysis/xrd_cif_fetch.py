"""Conservative online CIF retrieval for explicitly declared XRD element systems.

The COD adapter uses only the Python standard library. Every returned entry is
re-filtered locally so that its complete composition is a subset of the caller's
allowed element set. Downloaded structures remain candidate references; no
scientific phase validation is performed here.
"""
from __future__ import annotations

import hashlib
from itertools import combinations
import json
import math
import os
import re
import shutil
import time
from http.client import RemoteDisconnected
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

COD_BASE_URL = "https://www.crystallography.net/cod"
MP_BASE_URL = "https://api.materialsproject.org"
USER_AGENT = "Data-analysis-XRD-CIF-fetch/1.0 (+https://github.com/Tuzhidingdong/Data_analysis)"
_ELEMENT_SYMBOLS = (
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
    "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce "
    "Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At "
    "Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn "
    "Nh Fl Mc Lv Ts Og"
).split()
_ELEMENT_LOOKUP = {symbol.casefold(): symbol for symbol in _ELEMENT_SYMBOLS}
_FETCHER = Callable[..., bytes | str | Mapping[str, Any] | Sequence[Any]]


class _NetworkFailure(Exception):
    """Internal marker for a network failure that must not leave an output directory."""


class _RetryableNetworkFailure(_NetworkFailure):
    """Transient transport failure eligible for retry and optional COD fallback."""


def _elements(values: Sequence[str] | None, label: str, *, required: bool = False) -> list[str] | None:
    if values is None:
        if required:
            raise ValueError(f"{label} must be explicitly provided and non-empty")
        return None
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{label} must be a sequence of IUPAC element symbols, not a string")
    try:
        items = list(values)
    except TypeError as exc:
        raise ValueError(f"{label} must be a sequence of IUPAC element symbols") from exc
    if not items:
        if required:
            raise ValueError(f"{label} must be explicitly provided and non-empty")
        return []
    normalized: list[str] = []
    for item in items:
        if not isinstance(item, str) or item.strip().casefold() not in _ELEMENT_LOOKUP:
            raise ValueError(f"{label} contains an invalid IUPAC element symbol: {item!r}")
        symbol = _ELEMENT_LOOKUP[item.strip().casefold()]
        if symbol not in normalized:
            normalized.append(symbol)
    return normalized


def _formula_counts(formula: str) -> dict[str, float]:
    """Parse a conventional chemical formula, including nested () or [] groups."""
    if not isinstance(formula, str) or not formula.strip():
        raise ValueError("chemical formula is missing")
    stripped = formula.strip().strip("'\"")
    stripped = re.sub(r"^\s*-\s*|\s*-\s*$", "", stripped).strip()
    compact = re.sub(r"\s+", "", stripped)
    compact = compact.replace("[", "(").replace("]", ")").replace("·", ".")
    if "." in compact:
        raise ValueError(f"hydrate/adduct formula is not supported for strict parsing: {formula!r}")
    tokens = re.findall(r"[A-Z][a-z]?|\(|\)|\d+(?:\.\d+)?", compact)
    if "".join(tokens) != compact:
        raise ValueError(f"unsupported chemical formula syntax: {formula!r}")

    def parse_group(index: int, nested: bool = False) -> tuple[dict[str, float], int]:
        counts: dict[str, float] = {}
        while index < len(tokens):
            token = tokens[index]
            if token == ")":
                if not nested:
                    raise ValueError(f"unbalanced chemical formula: {formula!r}")
                return counts, index + 1
            if token == "(":
                subgroup, index = parse_group(index + 1, nested=True)
                multiplier = 1.0
                if index < len(tokens) and re.fullmatch(r"\d+(?:\.\d+)?", tokens[index]):
                    multiplier = float(tokens[index])
                    index += 1
                if multiplier <= 0:
                    raise ValueError(f"invalid stoichiometry in formula: {formula!r}")
                for symbol, amount in subgroup.items():
                    counts[symbol] = counts.get(symbol, 0.0) + amount * multiplier
                continue
            if re.fullmatch(r"\d+(?:\.\d+)?", token):
                raise ValueError(f"unexpected stoichiometric number in formula: {formula!r}")
            symbol = _ELEMENT_LOOKUP.get(token.casefold())
            if symbol is None:
                raise ValueError(f"unknown element symbol in formula: {token!r}")
            index += 1
            multiplier = 1.0
            if index < len(tokens) and re.fullmatch(r"\d+(?:\.\d+)?", tokens[index]):
                multiplier = float(tokens[index])
                index += 1
            if multiplier <= 0:
                raise ValueError(f"invalid stoichiometry in formula: {formula!r}")
            counts[symbol] = counts.get(symbol, 0.0) + multiplier
        if nested:
            raise ValueError(f"unbalanced chemical formula: {formula!r}")
        return counts, index

    counts, end = parse_group(0)
    if end != len(tokens) or not counts:
        raise ValueError(f"could not parse chemical formula: {formula!r}")
    return counts


def _normalized_formula(counts: Mapping[str, float]) -> str:
    if "C" in counts:
        order = ["C"] + (["H"] if "H" in counts else [])
        order.extend(sorted(symbol for symbol in counts if symbol not in {"C", "H"}))
    else:
        order = sorted(counts)
    parts = []
    for symbol in order:
        amount = counts[symbol]
        rendered = str(int(amount)) if math.isclose(amount, round(amount)) else format(amount, ".8g")
        parts.append(symbol + ("" if rendered == "1" else rendered))
    return "".join(parts)


def _first(record: Mapping[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        value = record.get(name)
        if value not in (None, "", ".", "?"):
            return value
    return None


def _space_group(value: Any) -> tuple[str | None, str]:
    if value is None:
        return None, ""
    display = " ".join(str(value).strip().strip("'\"").split())
    if not display or display.casefold() in {"unknown", "none", "?"}:
        return None, ""
    return display, re.sub(r"\s+", "", display.casefold())


def _r_factor(record: Mapping[str, Any]) -> float | None:
    value = _first(record, (
        "r_factor", "R_factor", "Rfactor", "R", "r_obs", "R_obs",
        "r_factor_obs", "R_factor_obs", "residual_factor",
    ))
    if value is None:
        return None
    try:
        number = float(str(value).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _cod_entry(record: Mapping[str, Any]) -> dict[str, Any] | None:
    raw_id = _first(record, ("file", "cod_id", "id"))
    raw_formula = _first(record, (
        "formula", "calcformula", "formula_sum", "chemical_formula_sum", "sum", "formula_reduced",
    ))
    if raw_id is None or raw_formula is None:
        return None
    cod_id = str(raw_id).strip()
    if not re.fullmatch(r"\d{1,12}", cod_id):
        return None
    formula = str(raw_formula).strip().strip("'\"")
    try:
        counts = _formula_counts(formula)
    except ValueError:
        return None
    space_group, normalized_space_group = _space_group(_first(record, (
        "spacegroup", "space_group", "sg", "space_group_name_H-M_alt",
        "symmetry_space_group_name_H-M",
    )))
    mineral_name = _first(record, ("mineral_name", "mineral", "commonname", "chemname", "name"))
    return {
        "cod_id": cod_id,
        "formula": formula,
        "normalized_formula": _normalized_formula(counts),
        "elements": set(counts),
        "space_group": space_group,
        "normalized_space_group": normalized_space_group,
        "mineral_name": str(mineral_name).strip() if mineral_name is not None else None,
        "r_factor": _r_factor(record),
        "completeness": sum(value is not None for value in (
            space_group, mineral_name, _r_factor(record),
            _first(record, ("a", "cell_length_a")),
            _first(record, ("b", "cell_length_b")),
            _first(record, ("c", "cell_length_c")),
        )),
    }


def _fetch_body(
    url: str,
    *,
    timeout_s: float,
    fetcher: _FETCHER | None,
    headers: Mapping[str, str] | None = None,
) -> bytes:
    request_headers = {"User-Agent": USER_AGENT, **(dict(headers) if headers else {})}
    try:
        if fetcher is not None:
            response = fetcher(url, timeout=timeout_s, headers=request_headers)
            if hasattr(response, "read"):
                response = response.read()
            if isinstance(response, bytes):
                return response
            if isinstance(response, str):
                return response.encode("utf-8")
            if isinstance(response, (dict, list)):
                return json.dumps(response, ensure_ascii=False).encode("utf-8")
            raise TypeError("fetcher must return bytes, text, JSON data, or a readable response")
        request = Request(url, headers=request_headers)
        with urlopen(request, timeout=timeout_s) as response:
            return response.read()
    except HTTPError as exc:
        message = f"request failed for {url}: HTTP {exc.code} {exc.reason}"
        if exc.code in {429, 502, 503, 504}:
            raise _RetryableNetworkFailure(message) from exc
        raise _NetworkFailure(message) from exc
    except (URLError, RemoteDisconnected, ConnectionResetError, TimeoutError, OSError) as exc:
        raise _RetryableNetworkFailure(f"request failed for {url}: {exc}") from exc


def _fetch_body_with_retries(
    url: str,
    *,
    timeout_s: float,
    fetcher: _FETCHER | None,
    retries: int,
    backoff_s: float,
    headers: Mapping[str, str] | None = None,
) -> bytes:
    """Fetch a body, retrying only transient transport failures."""
    for attempt in range(retries + 1):
        try:
            return _fetch_body(
                url, timeout_s=timeout_s, fetcher=fetcher, headers=headers
            )
        except _RetryableNetworkFailure:
            if attempt >= retries:
                raise
            delay = backoff_s * (2 ** attempt)
            if delay:
                time.sleep(delay)
    raise AssertionError("retry loop ended without a response or exception")


def _fetch_cod_body(
    url: str,
    *,
    timeout_s: float,
    fetcher: _FETCHER | None,
    retries: int,
    backoff_s: float,
    allow_http_fallback: bool,
) -> tuple[bytes, str, bool]:
    """Fetch COD content and optionally retry HTTPS failures over HTTP."""
    scheme = urlsplit(url).scheme.lower()
    try:
        body = _fetch_body_with_retries(
            url, timeout_s=timeout_s, fetcher=fetcher,
            retries=retries, backoff_s=backoff_s,
        )
        return body, scheme, False
    except _RetryableNetworkFailure as https_error:
        if not allow_http_fallback or scheme != "https":
            raise
        fallback_url = urlsplit(url)._replace(scheme="http").geturl()
        try:
            body = _fetch_body_with_retries(
                fallback_url, timeout_s=timeout_s, fetcher=fetcher,
                retries=retries, backoff_s=backoff_s,
            )
        except _NetworkFailure as fallback_error:
            raise _RetryableNetworkFailure(
                f"HTTPS request failed after retries ({url}: {https_error}); "
                f"HTTP fallback also failed ({fallback_url}: {fallback_error})"
            ) from fallback_error
        return body, "http_fallback", True


def _json_body(body: bytes, label: str) -> Any:
    try:
        return json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} endpoint returned invalid JSON: {exc}") from exc


def _result_rows(payload: Any) -> list[Mapping[str, Any]]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("data", payload.get("results", payload.get("entries", [])))
        if isinstance(rows, dict):
            rows = [rows]
    else:
        rows = []
    return [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []


def _cod_query_urls(
    allowed_elements: Sequence[str],
    include_elements: Sequence[str],
    exclude_elements: Sequence[str],
    cod_base_url: str = COD_BASE_URL,
) -> list[str]:
    """Build bounded COD queries for every permitted exact element subset.

    COD uses el1..el8 to require elements and strictmin/strictmax to constrain
    the number of distinct elements. Its nel1..nel4 parameters are element
    exclusions, not element-count fields.
    """
    required = set(include_elements)
    excluded = set(exclude_elements)
    optional = [
        element for element in allowed_elements
        if element not in required and element not in excluded
    ]
    subset_count = (2 ** len(optional)) - (0 if required else 1)
    if subset_count > 32:
        raise ValueError(
            f"COD exact-subset search would generate {subset_count} queries (limit 32); "
            "add --include-elements or shrink --allowed-elements"
        )
    if subset_count < 1:
        raise ValueError("COD exact-subset search has no non-empty permitted element subsets")

    query_urls: list[str] = []
    for optional_count in range(len(optional) + 1):
        for extra_elements in combinations(optional, optional_count):
            selected = required.union(extra_elements)
            if not selected:
                continue
            elements = [
                element for element in allowed_elements
                if element in selected
            ]
            element_count = len(elements)
            params = [
                (f"el{index}", element)
                for index, element in enumerate(elements, start=1)
            ]
            params.extend((
                ("strictmin", str(element_count)),
                ("strictmax", str(element_count)),
                ("format", "json"),
            ))
            query_urls.append(f"{cod_base_url}/result?{urlencode(params)}")
    return query_urls


def _candidate_entries(
    rows: Sequence[Mapping[str, Any]],
    *,
    allowed: set[str],
    include: set[str],
    exclude: set[str],
) -> tuple[list[dict[str, Any]], int]:
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = _cod_entry(row)
        if entry is not None:
            by_id.setdefault(entry["cod_id"], entry)
    filtered = [
        entry for entry in by_id.values()
        if entry["elements"] <= allowed
        and include <= entry["elements"]
        and not (exclude & entry["elements"])
    ]
    return filtered, len(by_id)


def _select_candidates(
    candidates: Sequence[dict[str, Any]],
    *,
    max_cifs: int,
    max_per_phase: int,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in candidates:
        key = (entry["normalized_formula"], entry["normalized_space_group"])
        grouped.setdefault(key, []).append(entry)
    selected: list[dict[str, Any]] = []
    for key in sorted(grouped):
        ranked = sorted(
            grouped[key],
            key=lambda entry: (
                0 if entry["space_group"] else 1,
                entry["r_factor"] if entry["r_factor"] is not None else math.inf,
                -entry["completeness"],
                entry["cod_id"],
            ),
        )
        selected.extend(ranked[:max_per_phase])
        if len(selected) >= max_cifs:
            break
    return selected[:max_cifs]


def _safe_formula(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9.+-]+", "_", value).strip("_") or "unknown"


def _blocked(source: str, reason_code: str, reason: str) -> dict[str, Any]:
    return {
        "status": "BLOCKED",
        "operation_id": "xrd.cif.fetch",
        "engine": source,
        "dependency": "network access" if reason_code == "network_unavailable" else "MP_API_KEY",
        "install_extra": "none",
        "reason": reason,
        "reason_code": reason_code,
        "dependency_install": "No package installation is required; resolve the network or credential prerequisite and retry.",
        "scientific_qc": "not_assessed",
    }


def _preflight_output(output_dir: str | Path) -> Path:
    target = Path(output_dir).expanduser().resolve()
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"refusing to overwrite existing XRD CIF output path: {target}")
    return target


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _formula_for_mp(record: Mapping[str, Any]) -> str | None:
    value = _first(record, ("formula_pretty", "formula", "formula_reduced"))
    return str(value).strip() if value is not None else None


def _mp_rows(payload: Any) -> list[Mapping[str, Any]]:
    return _result_rows(payload)


def _mp_record_metadata(record: Mapping[str, Any]) -> dict[str, Any] | None:
    material_id = _first(record, ("material_id", "id"))
    formula = _formula_for_mp(record)
    if material_id is None or formula is None:
        return None
    try:
        counts = _formula_counts(formula)
    except ValueError:
        return None
    space_group_payload = record.get("symmetry") or record.get("spacegroup") or {}
    if isinstance(space_group_payload, Mapping):
        group = _first(space_group_payload, ("symbol", "number", "international"))
    else:
        group = space_group_payload
    space_group, normalized_group = _space_group(group)
    return {
        "material_id": str(material_id),
        "formula": formula,
        "normalized_formula": _normalized_formula(counts),
        "elements": set(counts),
        "space_group": space_group,
        "normalized_space_group": normalized_group,
        "mineral_name": None,
    }


def _mp_structure_to_cif(payload: Any, metadata: Mapping[str, Any]) -> str:
    if isinstance(payload, dict) and isinstance(payload.get("cif"), str):
        cif = payload["cif"]
        if re.search(r"(?m)^\s*data_\S+", cif):
            return cif
    data = payload
    if isinstance(data, dict) and isinstance(data.get("data"), list) and data["data"]:
        data = data["data"][0]
    if isinstance(data, dict) and isinstance(data.get("attributes"), dict):
        data = data["attributes"]
    structure = data.get("structure", data) if isinstance(data, dict) else {}
    if not isinstance(structure, dict):
        raise ValueError("Materials Project structure response has no serialized structure")
    lattice = structure.get("lattice", {})
    if not isinstance(lattice, dict):
        raise ValueError("Materials Project structure has no lattice metadata")
    parameters = lattice.get("parameters")
    if isinstance(parameters, list) and len(parameters) >= 6:
        a, b, c, alpha, beta, gamma = parameters[:6]
    else:
        a, b, c = (lattice.get(key) for key in ("a", "b", "c"))
        alpha, beta, gamma = (lattice.get(key) for key in ("alpha", "beta", "gamma"))
    if any(value is None for value in (a, b, c, alpha, beta, gamma)):
        raise ValueError("Materials Project lattice parameters are incomplete")
    sites = structure.get("sites", [])
    if not isinstance(sites, list) or not sites:
        raise ValueError("Materials Project structure contains no atomic sites")
    lines = [
        f"data_{metadata['material_id']}",
        "_audit_creation_method 'Materials Project API export; symmetry not revalidated'",
        f"_chemical_formula_sum '{metadata['formula']}'",
        f"_cell_length_a {a}", f"_cell_length_b {b}", f"_cell_length_c {c}",
        f"_cell_angle_alpha {alpha}", f"_cell_angle_beta {beta}", f"_cell_angle_gamma {gamma}",
        f"_space_group_name_H-M_alt '{metadata['space_group'] or 'P 1'}'",
        "loop_",
        "_atom_site_label",
        "_atom_site_type_symbol",
        "_atom_site_fract_x",
        "_atom_site_fract_y",
        "_atom_site_fract_z",
        "_atom_site_occupancy",
    ]
    site_index = 0
    for site in sites:
        if not isinstance(site, dict):
            continue
        abc = site.get("abc") or site.get("frac_coords")
        species = site.get("species", [])
        if not isinstance(abc, (list, tuple)) or len(abc) != 3:
            raise ValueError("Materials Project site has no fractional coordinates")
        if not isinstance(species, list) or not species:
            raise ValueError("Materials Project site has no species")
        for component in species:
            if not isinstance(component, dict):
                continue
            element = component.get("element")
            occupancy = component.get("occu", component.get("occupancy", 1.0))
            if not isinstance(element, str) or element not in _ELEMENT_LOOKUP.values():
                raise ValueError("Materials Project site has an invalid element symbol")
            site_index += 1
            lines.append(
                f"{element}{site_index} {element} {abc[0]} {abc[1]} {abc[2]} {occupancy}"
            )
    if site_index == 0:
        raise ValueError("Materials Project structure contains no exportable species")
    return "\n".join(lines) + "\n"


def _fetch_mp_candidates(
    *,
    allowed_elements: list[str],
    include_elements: list[str],
    exclude_elements: list[str],
    max_cifs: int,
    max_per_phase: int,
    timeout_s: float,
    fetcher: _FETCHER | None,
    api_key: str,
    retries: int,
    backoff_s: float,
) -> tuple[list[dict[str, Any]], str]:
    chemsys = "-".join(sorted(allowed_elements))
    query_url = (
        f"{MP_BASE_URL}/materials/summary/?"
        + urlencode({
            "chemsys": chemsys,
            "_fields": "material_id,formula_pretty,symmetry",
            "_limit": max(max_cifs * 10, max_cifs),
        })
    )
    payload = _json_body(
        _fetch_body_with_retries(
            query_url, timeout_s=timeout_s, fetcher=fetcher,
            headers={"X-API-KEY": api_key}, retries=retries, backoff_s=backoff_s,
        ),
        "Materials Project summary",
    )
    allowed = set(allowed_elements)
    include = set(include_elements)
    exclude = set(exclude_elements)
    candidates = []
    for row in _mp_rows(payload):
        entry = _mp_record_metadata(row)
        if (
            entry is not None
            and entry["elements"] <= allowed
            and include <= entry["elements"]
            and not (exclude & entry["elements"])
        ):
            candidates.append(entry)
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for entry in candidates:
        key = (entry["normalized_formula"], entry["normalized_space_group"])
        grouped.setdefault(key, []).append(entry)
    selected: list[dict[str, Any]] = []
    for key in sorted(grouped):
        ranked = sorted(grouped[key], key=lambda item: item["material_id"])
        selected.extend(ranked[:max_per_phase])
        if len(selected) >= max_cifs:
            break
    return selected[:max_cifs], query_url


def _validate_cod_base_url(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("cod_base_url must be a non-empty HTTP or HTTPS URL")
    parsed = urlsplit(value.strip())
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("cod_base_url must use http:// or https:// and contain no credentials, query, or fragment")
    return value.strip().rstrip("/")


def fetch_cifs_online(
    output_dir: str | Path,
    *,
    allowed_elements: Sequence[str],
    include_elements: Sequence[str] | None = None,
    exclude_elements: Sequence[str] | None = None,
    source: str = "cod",
    max_cifs: int = 50,
    max_per_phase: int = 2,
    timeout_s: float = 30.0,
    fetcher: _FETCHER | None = None,
    api_key: str | None = None,
    retries: int = 3,
    backoff_s: float = 0.5,
    cod_base_url: str = COD_BASE_URL,
    allow_http_fallback: bool = False,
) -> dict[str, Any]:
    """Fetch bounded CIF candidates with transient retries and optional COD HTTP fallback.

    The offline-test hook is called as fetcher(url, timeout=..., headers=...).
    It may return bytes, text, decoded JSON data, or a readable response object.
    The output directory must not already exist. Network and credential BLOCKED
    results are returned before creating that directory. retries counts retries
    after the initial request; exponential backoff starts at backoff_s.
    """
    allowed = _elements(allowed_elements, "allowed_elements", required=True)
    include = _elements(include_elements, "include_elements") or []
    exclude = _elements(exclude_elements, "exclude_elements") or []
    assert allowed is not None
    if not isinstance(source, str) or source not in {"cod", "mp"}:
        raise ValueError("source must be 'cod' or 'mp'")
    if source == "cod" and len(allowed) > 8:
        raise ValueError("COD element-search adapter supports at most eight allowed elements")
    if not isinstance(max_cifs, int) or isinstance(max_cifs, bool) or max_cifs < 1:
        raise ValueError("max_cifs must be a positive integer")
    if not isinstance(max_per_phase, int) or isinstance(max_per_phase, bool) or max_per_phase < 1:
        raise ValueError("max_per_phase must be a positive integer")
    if not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool) or not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be finite and positive")
    if not isinstance(retries, int) or isinstance(retries, bool) or retries < 0:
        raise ValueError("retries must be a non-negative integer")
    if not isinstance(backoff_s, (int, float)) or isinstance(backoff_s, bool) or not math.isfinite(backoff_s) or backoff_s < 0:
        raise ValueError("backoff_s must be finite and non-negative")
    if not isinstance(allow_http_fallback, bool):
        raise ValueError("allow_http_fallback must be a boolean")
    cod_base = _validate_cod_base_url(cod_base_url)
    if not set(include) <= set(allowed):
        raise ValueError("include_elements must be a subset of allowed_elements")
    if not set(exclude) <= set(allowed):
        raise ValueError("exclude_elements must be a subset of allowed_elements")
    if set(include) & set(exclude):
        raise ValueError("include_elements and exclude_elements must not overlap")
    target = _preflight_output(output_dir)

    if source == "mp":
        token = api_key or os.environ.get("MP_API_KEY")
        if not token or not token.strip():
            return _blocked(
                source,
                "credentials_missing",
                "Materials Project access requires MP_API_KEY or the api_key argument; no output was created.",
            )
        try:
            candidates, query_url = _fetch_mp_candidates(
                allowed_elements=allowed,
                include_elements=include,
                exclude_elements=exclude,
                max_cifs=max_cifs,
                max_per_phase=max_per_phase,
                timeout_s=float(timeout_s),
                fetcher=fetcher,
                api_key=token.strip(),
                retries=retries,
                backoff_s=float(backoff_s),
            )
        except _NetworkFailure as exc:
            return _blocked(source, "network_unavailable", str(exc))
        except (ValueError, TypeError) as exc:
            return _blocked(source, "network_unavailable", f"Materials Project response could not be read: {exc}")
        target.mkdir(parents=True)
        downloaded: list[dict[str, Any]] = []
        failures: list[dict[str, str]] = []
        network_failure_count = 0
        for entry in candidates:
            material_id = entry["material_id"]
            structure_url = f"{MP_BASE_URL}/materials/{material_id}/structure"
            try:
                payload = _json_body(
                    _fetch_body_with_retries(
                        structure_url, timeout_s=float(timeout_s), fetcher=fetcher,
                        headers={"X-API-KEY": token.strip()},
                        retries=retries, backoff_s=float(backoff_s),
                    ),
                    "Materials Project structure",
                )
                cif_text = _mp_structure_to_cif(payload, entry)
                encoded = cif_text.encode("utf-8")
                filename = f"{_safe_formula(material_id)}_{_safe_formula(entry['normalized_formula'])}.cif"
                _write_cif(target, filename, encoded)
                downloaded.append({
                    "cod_id": None,
                    "material_id": material_id,
                    "formula": entry["formula"],
                    "space_group": entry["space_group"],
                    "mineral_name": None,
                    "path": filename,
                    "sha256": _sha256(encoded),
                })
            except _NetworkFailure as exc:
                network_failure_count += 1
                failures.append({"material_id": material_id, "reason": str(exc)})
            except (ValueError, TypeError, OSError) as exc:
                failures.append({"material_id": material_id, "reason": str(exc)})
        if candidates and not downloaded and failures and network_failure_count == len(failures):
            shutil.rmtree(target, ignore_errors=True)
            return _blocked(source, "network_unavailable", "All Materials Project structure downloads failed; no output was retained.")
        manifest = _manifest(
            source=source, license_name="Materials Project Terms of Use",
            query_url=query_url, allowed=allowed, include=include, exclude=exclude,
            before=len(candidates), after=len(candidates), selected=len(candidates),
            downloaded=downloaded, skipped=[], failures=failures,
            transport_used="https",
        )
        if failures:
            manifest["warnings"].append("One or more Materials Project structure downloads failed.")
        _write_manifest(target, manifest)
        status = "partial" if failures else "completed"
        return {"status": status, "operation_id": "xrd.cif.fetch", **manifest, "output_dir": str(target)}

    query_urls = _cod_query_urls(allowed, include, exclude, cod_base)
    all_rows: list[Mapping[str, Any]] = []
    failed_queries: list[dict[str, str]] = []
    query_errors_were_network: list[bool] = []
    successful_queries = 0
    transport_used = urlsplit(cod_base).scheme.lower()
    fallback_used = False
    for query_url in query_urls:
        try:
            body, request_transport, used_fallback = _fetch_cod_body(
                query_url, timeout_s=float(timeout_s), fetcher=fetcher,
                retries=retries, backoff_s=float(backoff_s),
                allow_http_fallback=allow_http_fallback,
            )
            payload = _json_body(body, "COD search")
        except (_NetworkFailure, ValueError, TypeError) as exc:
            failed_queries.append({"url": query_url, "reason": str(exc)})
            query_errors_were_network.append(isinstance(exc, _NetworkFailure))
            continue
        successful_queries += 1
        all_rows.extend(_result_rows(payload))
        if used_fallback:
            fallback_used = True
        transport_used = request_transport

    if successful_queries == 0:
        all_network = bool(query_errors_were_network) and all(query_errors_were_network)
        reason_code = "network_unavailable" if all_network else "response_invalid"
        reason = (
            "All COD element-subset queries failed because the network was unavailable; no output was created."
            if all_network else
            "All COD element-subset queries failed because responses could not be read; no output was created."
        )
        if failed_queries:
            reason += " " + "; ".join(item["reason"] for item in failed_queries[:3])
        return _blocked(source, reason_code, reason)

    candidates, unique_count = _candidate_entries(
        all_rows, allowed=set(allowed), include=set(include), exclude=set(exclude)
    )
    selected = _select_candidates(candidates, max_cifs=max_cifs, max_per_phase=max_per_phase)
    target.mkdir(parents=True)
    downloaded = []
    skipped = []
    failures = []
    network_failure_count = 0
    for entry in selected:
        cod_id = entry["cod_id"]
        filename = f"{cod_id}_{_safe_formula(entry['normalized_formula'])}.cif"
        cif_url = f"{cod_base}/{cod_id}.cif"
        try:
            encoded, request_transport, used_fallback = _fetch_cod_body(
                cif_url, timeout_s=float(timeout_s), fetcher=fetcher,
                retries=retries, backoff_s=float(backoff_s),
                allow_http_fallback=allow_http_fallback,
            )
            if used_fallback:
                fallback_used = True
            transport_used = request_transport
            cif_text = encoded.decode("utf-8-sig")
            if not cif_text.strip() or not re.search(r"(?m)^\\s*data_\\S+", cif_text):
                skipped.append({"cod_id": cod_id, "reason": "CIF content is empty or has no data_ block"})
                continue
            _write_cif(target, filename, encoded)
            downloaded.append({
                "cod_id": cod_id,
                "formula": entry["formula"],
                "space_group": entry["space_group"],
                "mineral_name": entry["mineral_name"],
                "path": filename,
                "sha256": _sha256(encoded),
            })
        except _NetworkFailure as exc:
            network_failure_count += 1
            failures.append({"cod_id": cod_id, "reason": str(exc)})
        except (UnicodeDecodeError, OSError, ValueError) as exc:
            failures.append({"cod_id": cod_id, "reason": str(exc)})

    if selected and not downloaded and failures and network_failure_count == len(failures):
        shutil.rmtree(target, ignore_errors=True)
        return _blocked(source, "network_unavailable", "All selected COD CIF downloads failed; no output was retained.")

    manifest = _manifest(
        source=source,
        license_name="CC0",
        query_url=query_urls,
        allowed=allowed, include=include, exclude=exclude,
        before=len(all_rows), after=len(candidates), selected=len(selected),
        downloaded=downloaded, skipped=skipped, failures=failures,
        unique_records=unique_count,
        failed_queries=failed_queries,
        transport_used="http_fallback" if fallback_used else transport_used,
    )
    if failed_queries:
        manifest["warnings"].append(
            "One or more COD element-subset queries failed; only successful query subsets were used."
        )
    if fallback_used:
        manifest["warnings"].append(
            "使用了非加密 HTTP 回退，已通过 SHA-256 记录下载字节"
        )
    if failures:
        manifest["warnings"].append("One or more CIF downloads failed; inspect the failures list.")
    if skipped:
        manifest["warnings"].append("One or more downloaded records did not contain a valid CIF data_ block.")
    status = "partial" if failed_queries or failures or skipped else "completed"
    _write_manifest(target, manifest)
    return {"status": status, "operation_id": "xrd.cif.fetch", **manifest, "output_dir": str(target)}


def _write_cif(target: Path, filename: str, content: bytes) -> None:
    path = target / filename
    with path.open("xb") as stream:
        stream.write(content)


def _manifest(
    *,
    source: str,
    license_name: str,
    query_url: str | list[str],
    allowed: list[str],
    include: list[str],
    exclude: list[str],
    before: int,
    after: int,
    selected: int,
    downloaded: list[dict[str, Any]],
    skipped: list[dict[str, str]],
    failures: list[dict[str, str]],
    unique_records: int | None = None,
    failed_queries: list[dict[str, str]] | None = None,
    transport_used: str = "https",
) -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "source": source,
        "license": license_name,
        "query_url": query_url,
        "transport_used": transport_used,
        "failed_queries": failed_queries or [],
        "element_constraints": {
            "allowed_elements": allowed,
            "include_elements": include or None,
            "exclude_elements": exclude or None,
            "strict_composition_subset": True,
        },
        "counts": {
            "records_returned_before_deduplication": before,
            "unique_records": unique_records if unique_records is not None else after,
            "records_after_strict_element_filter": after,
            "selected_for_download": selected,
            "downloaded": len(downloaded),
        },
        "downloaded_cifs": downloaded,
        "skipped": skipped,
        "failures": failures,
        "warnings": [],
        "scientific_qc": "not_assessed",
    }


def _write_manifest(target: Path, manifest: Mapping[str, Any]) -> None:
    path = target / "fetch_manifest.json"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
