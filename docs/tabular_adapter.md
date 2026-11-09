# First Built-in Adapter: Delimited Tables

## Purpose

The first existing parser is now exposed through the shared adapter contracts. This is an additive wrapper: src/data_analysis/tabular.py remains the implementation of record, and the existing da-tabular CLI is unchanged.

## Adapter

- ID: stdlib.delimited-table
- Version: 1.0.0
- Format registry ID: delimited_text
- Dependencies: Python standard library only
- Capability: parse_delimited_table and streaming_numeric_summary
- Assurance: unverified (synthetic unit tests only; no vendor/reference sample validation)

List the registered built-ins after installation:

    da-list-adapters

The registry lists the delimited-table and 1D XRD adapters. Selection is by exact adapter ID; there is no extension-based automatic selection or third-party plugin discovery yet.

Use it from Python:

    from data_analysis.adapters import TabularAdapter

    adapter = TabularAdapter()
    capability = adapter.check_capability()
    if not capability.available:
        raise RuntimeError(capability.reason)

    result = adapter.parse(
        "input.csv",
        "derived/table_parse",
        source_artifact_id="ART-...",
        decimal_comma=False,
    )

The returned ParseResult includes the source artifact ID when supplied, source SHA-256, output file paths and hashes, parser metadata, and warnings. No source row locators are claimed because the legacy parser does not currently emit them.

## Status semantics

- parsed: parser completed without irregular row widths.
- partial: parser completed, but one or more irregular-width rows required padding/overflow columns. The original source remains unchanged; inspect the warning and irregular row sample in dataset.json.
- failed: reserved for a future adapter-level structured failure result. The current wrapper propagates the legacy parser's exceptions and does not fabricate a ParseResult after an exception.

Assurance is deliberately kept at unverified. Synthetic regression tests establish code-path behavior, not vendor-format correctness or scientific validity.

Comma-decimal interpretation remains opt-in. If a comma-decimal candidate is detected but not enabled, the adapter emits an explicit warning. Units, column semantics, sample identity and scientific meaning are never inferred.

## Compatibility test

The adapter test runs the legacy parser and adapter against the same fixture in separate output directories and compares normalized table bytes and dataset JSON. This is a test specification; until a runner executes it, parity is not reported as verified.
