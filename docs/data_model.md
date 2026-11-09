# Canonical data model

The model keeps file custody separate from scientific entities. A physical file is an Artifact; one Dataset may span multiple artifacts and multiple Observations.

## Entities

- **Artifact**: immutable received/generated file, content hash, format, custody and parse metadata.
- **Dataset**: logical group of related observations; links one or more artifacts.
- **Sample**: experimental/material sample or computational structure identity.
- **Experiment/Run**: one measurement or calculation execution.
- **Condition**: controlled variable/value/unit set attached to a run or sample.
- **Observation**: one measurement, calculated property, image-derived value, prediction or time/trajectory point.
- **AnalysisRun**: a reproducible transformation/calculation with explicit inputs, parameters and outputs.
- **Decision**: append-only author or pre-approved rule decision for quality, sample/condition/replicate mapping, eligibility, grouping, exclusion or use.

## Link rules

1. Artifact-to-dataset and artifact-to-observation links are explicit.
2. A dataset may span multiple files; one file may contain multiple datasets.
3. Replicate IDs and independence are distinct. Independence remains unknown until supported by study design or author input.
4. Observations retain source artifact IDs and exact source locators (row/column, sheet/cell, scan/spectrum/frame, image ROI, trajectory frame/timestep or log line range).
5. Derived observations identify the producing AnalysisRun and parent observations.
6. Decisions never overwrite source records. A new decision supersedes a prior decision by ID while preserving history.
7. Numeric arrays and high-volume records remain in files such as CSV, Parquet, HDF5 or NumPy; metadata records contain references, shapes and selected locators rather than huge embedded arrays.

## Core contracts

- `schemas/artifact.schema.json`
- `schemas/dataset.schema.json`
- `schemas/observation.schema.json`
- `schemas/analysis_run.schema.json`
- `schemas/decision.schema.json`

Schema validation is structural validation only; it is not scientific validation.
