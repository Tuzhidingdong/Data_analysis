# Built-in XRD Adapter

## Supported routes

Adapter ID: `stdlib.xrd-1d`  
Version: `1.0.0`  
Dependencies: Python standard library  
Declared format IDs: `panalytical_xrdml`, `generic_xrd_xy`

It wraps the existing `data_analysis.xrd.parse_xrd_file` implementation. It does not change the legacy `da-xrd` CLI, numerical routines or output format.

Python usage:

    from data_analysis.core.adapters import get_adapter

    adapter = get_adapter("stdlib.xrd-1d")
    capability = adapter.check_capability()
    if not capability.available:
        raise RuntimeError(capability.reason)

    result = adapter.parse(
        "sample.xrdml",
        "research_project/data/derived/xrd/sample",
        source_artifact_id="ART-...",
    )

The result records source hash, optional source artifact ID, output hashes, scan metadata, scan-level source locators and warnings. Generic XY rows rejected by the current parser are represented as malformed_rows and cause ParseResult.status to be partial.

## Scientific and format boundaries

- XRDML currently covers 1D position-versus-intensity/count scans; 2D area-detector frames are outside scope.
- Generic XY requires at least three valid points and a strictly increasing x-axis. The parser does not sort data.
- The XRDML parser does not perform phase identification, background subtraction or profile fitting.
- Counts are not silently represented as attenuation-corrected intensity. The parser retains raw counts and only applies attenuation correction when the relevant factor is present.
- This adapter does not claim Bruker RAW/BRML or Rigaku RAS/RASX support. Vendor-specific files require a separate validated reader route.
- Assurance remains unverified until reference and real instrument samples are compared.

## Compatibility check

`tests/test_xrd_adapter.py` compares the wrapper's generated scan CSV and XRD scan report with direct calls to the legacy parser, and checks source/output hashes and partial status. This test has been added but must not be described as passed until CI actually executes it.
