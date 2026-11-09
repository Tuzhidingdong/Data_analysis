# Built-in Adapter Coverage

The first compatibility layer currently exposes four existing parsers through a common `ParseResult` contract. All four adapters use explicit IDs; the framework does not infer an adapter from a filename extension or install optional software automatically.

| Adapter ID | Input format IDs | Parser reused | Extra dependencies for parsing | Scope boundary |
|---|---|---|---|---|
| `stdlib.delimited-table` | `delimited_text` | `parse_delimited_table` | None | Generic delimited tables; no vendor semantics or unit inference |
| `stdlib.xrd-1d` | `panalytical_xrdml`, `generic_xrd_xy` | `parse_xrd_file` | None | 1D XRDML and generic XY only |
| `stdlib.xdi` | `xdi` | `write_xdi_outputs` | None | XDI parsing/export only; XANES normalization remains a separate operation |
| `stdlib.eis-table` | `gamry_dta`, `generic_eis_table` | `parse_eis` | None for parsing | Recognized ASCII Gamry EIS object and generic EIS tables; fitting/plots are separate |

All descriptors currently report `unverified` assurance. Their compatibility tests use synthetic fixtures and compare wrapper output to the existing direct parser. Until a CI runner executes those tests, they are test specifications rather than passing evidence. Even after synthetic tests pass, no adapter should be called vendor-verified without representative reference files.

## Discover and select

    da-list-adapters

    from data_analysis.core.adapters import get_adapter

    adapter = get_adapter("stdlib.eis-table")
    capability = adapter.check_capability()
    if not capability.available:
        raise RuntimeError(capability.reason)

    result = adapter.parse(
        "sample.csv",
        "research_project/data/derived/eis/sample",
        source_artifact_id="ART-...",
    )

Adapter selection is explicit. The caller supplies format-specific parameters when metadata is not sufficient. A failed or ambiguous parse is surfaced as an exception by these first wrappers; a later task-runner layer will normalize failures into TaskResult diagnostics without masking the original exception.

## Parsing is not analysis

The adapter only establishes a consistent boundary around parsing and output provenance. The following remain separate, explicit operations:

- XRD peak detection and any future profile/phase analysis.
- XANES normalization; the edge reference and pre-/post-edge windows remain user supplied.
- EIS screening metrics, plots and equivalent-circuit fitting; model topology and initial guesses remain explicit.
- Battery cycling calculations and grouped statistics.

This separation allows workflow scheduling and caching to be added without silently triggering a scientific operation.
