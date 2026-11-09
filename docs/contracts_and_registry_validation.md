# Contracts and Registry Validation

## Purpose

This is the first additive M1 implementation slice. It introduces shared execution records and a standard-library registry validator without moving or rewriting existing modality modules.

## Shared contracts

Implemented in src/data_analysis/core/contracts.py:

- AdapterDescriptor — supported format IDs, dependencies, capabilities, assurance and limitations.
- CapabilityCheck — whether an adapter's optional dependency/executable is available, with a reason/version.
- OutputArtifact — derived output path and SHA-256.
- ParseResult — parse status, assurance, source identities/hashes, outputs, metadata, source locators, warnings, undecoded fields and diagnostics.
- OperationDescriptor — operation identity/version, schemas, capabilities, parameters and assumptions.
- AnalysisResult — run status, inputs, configuration, software, outputs, metrics and QC findings.
- TaskResult — task state, timing, exit code, result references and failure detail.

The dataclasses are dependency-light and serialize through to_dict. They describe execution and provenance only; they do not determine data quality, scientific validity, analysis eligibility or manuscript use.

## Registry validation

Implemented in src/data_analysis/core/registry.py:

- Checks required top-level and item fields.
- Checks non-empty and unique format/reader/operation IDs.
- Checks declared status values and common list/boolean field types.
- Reports unresolved reader candidates and capability labels as warnings, not fatal errors. Some entries intentionally name external tools or broader capabilities rather than IDs in the local format registry.
- Does not install optional dependencies or import third-party readers.

Formal Draft 2020-12 JSON Schema documents are provided for all three registries under schemas/. The built-in validator currently uses a standard-library structural subset and does not claim full JSON Schema Draft 2020-12 evaluation. This avoids adding a mandatory validator dependency; a full schema engine can be added to the development extra if later required.

Run from a source checkout:

    python -m data_analysis.core.registry

Or after installation:

    da-validate-registries

The command emits a JSON report and returns non-zero when structural errors are found.

## Compatibility and limitations

- Existing CLI commands and modality implementations remain unchanged.
- No plugin discovery or adapter execution is implemented yet.
- No general workflow runtime is implemented.
- The contracts are a first version and will be revised against the first real adapter wrapper.
- No scientific analysis was run as part of registry validation.
