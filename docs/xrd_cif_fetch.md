# Online XRD CIF retrieval

The da-xrd cif-fetch command retrieves a bounded set of crystallographic CIF candidates for an explicitly declared chemical element system. COD is the default source and does not require an API key. Materials Project is optional and requires MP_API_KEY (or an explicitly supplied API key through the Python API).

## Safety and scope

- --allowed-elements is mandatory and must contain one or more valid IUPAC element symbols. A query without an element boundary is rejected; the operation never downloads the whole database.
- The COD adapter enumerates every non-empty permitted exact element subset S where include_elements is a subset of S and S is a subset of allowed_elements minus exclude_elements. Each query requires every element in S with el1 through elk and sets strictmin=k and strictmax=k, so COD returns entries with exactly k distinct elements. COD's nel1 through nel4 parameters mean excluded element symbols, not element-count fields, and are not used as count constraints. The adapter refuses more than 32 subset queries before making a request. Every result is still parsed locally and retained only when its complete element set is a subset of allowed_elements; this second-stage filter excludes supersets such as KMnO4 when K is not allowed.
- Optional --include-elements requires every listed element to occur in a candidate. Optional --exclude-elements rejects a candidate containing any listed element. Both lists must be subsets of the declared allowed set.
- COD records are deduplicated by COD ID, then grouped by normalized formula and normalized space-group symbol. Within each group, the selector prefers a record with a space group, a lower available R-factor, and more complete metadata. Each group is bounded by --max-per-phase; the total is bounded by --max-cifs.
- The output path must not already exist. CIF and manifest files are created with exclusive writes; existing data are never overwritten.
- A network failure during search returns status BLOCKED with reason_code network_unavailable and no output directory. Missing Materials Project credentials returns credentials_missing before any network or filesystem activity. If all selected CIF downloads fail at the network layer, the newly created output directory is removed and a network BLOCKED result is returned.

## CLI

    da-xrd cif-fetch --output-dir derived/xrd/cif_cache/run_001 --allowed-elements Mn O H

Optional constraints and bounds:

    da-xrd cif-fetch --output-dir derived/xrd/cif_cache/run_002 --allowed-elements Mn O H --include-elements Mn --exclude-elements H --max-cifs 30 --max-per-phase 1

Optional Materials Project source:

    MP_API_KEY=... da-xrd cif-fetch --source mp --output-dir derived/xrd/mp_cache/run_001 --allowed-elements Mn O H

The CLI returns exit code 0 for a completed manifest and exit code 2 for a BLOCKED result. Invalid parameters and output-path collisions are reported as command errors.

## Output and provenance

A successful run writes one or more exclusive CIF files and fetch_manifest.json. Each downloaded COD entry records its COD ID, source formula, space group, mineral name when available, relative path and SHA-256. The manifest also records:

- schema version, source and source licence declaration;
- query URL(s) and the explicit allowed/include/exclude element constraints;
- raw, unique, strictly filtered, selected and downloaded record counts;
- skipped records, download failures and warnings;
- scientific_qc: "not_assessed".

COD is marked CC0 in the manifest. Materials Project results are marked with the Materials Project terms-of-use label and retain their material IDs.

## Python API and offline tests

    from data_analysis.xrd_cif_fetch import fetch_cifs_online

    result = fetch_cifs_online(
        "derived/xrd/cif_cache/run_001",
        allowed_elements=["Mn", "O", "H"],
        source="cod",
        max_cifs=50,
        max_per_phase=2,
    )

For deterministic tests, inject a fetcher(url, timeout=..., headers=...) callable. It may return response bytes, text, decoded JSON data, or a readable response object. CI uses this hook and does not contact COD or Materials Project.

An online CIF is a traceable candidate reference, not a confirmed phase. Preserve the COD/material ID and SHA-256 through CIF indexing, simulation, phase search and refinement. Review unmatched experimental peaks and keep scientific QC at not_assessed until a separate human scientific review has been documented.
