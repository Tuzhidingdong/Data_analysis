# Data Analysis Skill for Scientific Research

A script-first scientific data ingestion, structuring, quality-control and analysis framework.

The project is designed to work with researcher-supplied experimental, computational and machine-learning data. It is independent of manuscript generation: it prepares trustworthy, traceable data and analysis outputs that can later be consumed by a scientist or by scientific-paper-agent.

## Core principles

1. **Scripts before LLMs.** File discovery, hashing, format identification, decoding, table extraction, unit conversion, numerical calculations, statistics, signal processing, fitting and plotting are deterministic operations whenever a suitable programmatic route exists.
2. **LLM for scientific reasoning.** Models receive compact, source-linked evidence packages and help compare results, identify patterns, formulate interpretations and explain uncertainty. They do not fabricate missing values or silently replace numerical computation.
3. **Preserve originals.** Source files are immutable. Every parse, conversion, cleaning operation and analysis writes a new derived artifact with provenance.
4. **Conservative parsing.** An extension is a hint, not proof. Ambiguous formats stop for clarification or a vendor-neutral export rather than guessed binary decoding.
5. **Traceable conclusions.** Every reported result links to input artifacts, selected observations, method, parameters, software versions and generated outputs.
6. **Upgradeable by design.** Formats, readers, analysis operations and schemas are registered independently. Optional dependencies and specialist adapters are loaded only when needed.
7. **No silent scientific decisions.** Readability, data quality, analysis eligibility and scientific interpretation are independent states.

## Execution model

| Layer | Primary implementation | Responsibility |
|---|---|---|
| Intake and inventory | Python / filesystem tools | File listing, hashes, sidecars, duplicate hints, safe path handling |
| Format detection | Signatures + registry rules | Conservative format candidates and confidence |
| Parsing | Specialist CLI / Python readers | Decode data and metadata into structured outputs |
| Standardization | Python | Units, axes, sample/condition/replicate links, canonical datasets |
| QC and numerical analysis | Python / validated libraries | Deterministic checks, calculations, fitting, statistics and plots |
| Scientific synthesis | LLM, when useful | Pattern interpretation, cross-condition comparison, uncertainty and follow-up questions |
| Evidence and provenance | JSON/JSONL + content hashes | Immutable records, analysis lineage and source locators |

A parser or analysis operation must not call an LLM unless it has a clearly documented semantic task that cannot be performed reliably by code. Large arrays are not copied into model prompts.

## Format coverage strategy

The registry is deliberately broad and distinguishes existing candidate routes from planned/unvalidated adapters. It includes general tabular data, spectroscopy, diffraction, microscopy, electrochemistry, thermal analysis, scientific imaging, structure/trajectory data, computational chemistry and molecular simulation, and machine-learning outputs. A registry entry is not a claim that a reader is installed or validated.

See:
- .agents/skills/scientific-data-analysis/SKILL.md
- docs/parsing_strategy.md
- docs/architecture.md
- registries/formats.json
- registries/readers.json

## Quick start

The initial foundation uses Python's standard library and has no mandatory third-party runtime dependencies.

```bash
python -m pip install -e ".[dev]"
python -m data_analysis.inventory --root ./research_project --output ./research_project/metadata/inventory.jsonl
python -m data_analysis.tabular --input ./research_project/example.csv --output-dir ./research_project/derived/example
pytest
```

The inventory command does not modify input files. The tabular adapter is a conservative generic reader, not a substitute for vendor-specific readers.

## Project data layout

Keep this reusable framework repository separate from private research data. A project workspace should use a structure such as:

```text
research_project/
  data/
    original_received/     # immutable supplied bytes
    derived/               # parser outputs, normalized tables and analysis files
  registry/
    artifacts/             # artifact metadata
    datasets/              # dataset/sample/measurement relationships
    decisions/             # quality and inclusion decisions
    analyses/              # analysis-run records
  results/
    tables/
    figures/
    reports/
  metadata/
    inventory.jsonl
    cache/
```

Do not commit experimental datasets, confidential manuscripts, credentials or project-private information to this framework repository.

## Status and validation boundary

This repository begins with the reusable Skill, data contracts, format/reader registries, deterministic inventory and generic delimited-table adapter. Many specialist formats are registered as candidates or planned routes; they must be sample-validated against trusted exports before being promoted to validated. Optional readers are not installed automatically. The project must report unsupported formats, partial decoding and unresolved metadata explicitly.

## License

No license has been selected. Until one is added, default copyright rules apply.
