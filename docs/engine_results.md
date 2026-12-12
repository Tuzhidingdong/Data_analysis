# ORCA and LAMMPS result intake (MVP)

The result consumer requires an explicit engine selector. It never infers an engine
from a filename and never routes an unknown engine to CP2K.

```bash
da-engine-results --engine-name orca --output calculation.out --summary orca_summary.json --output-dir derived/orca
da-engine-results --engine-name lammps --output log.lammps --summary lammps_summary.json --output-dir derived/lammps
```

The API is `data_analysis.engine_results.parse_engine_result(engine_name, output_path, summary)`
or `consume_engine_artifacts(...)`. It writes a normalized JSON report and CSV table,
refusing to overwrite either output.

## Current bounded parsing scope

- ORCA: final single-point energies, normal termination, geometry-optimization
  convergence marker, frequency rows expressed as `cm**-1`, imaginary-frequency
  count/check, and source SHA-256. Producer summary fields for task type,
  thermochemistry, convergence, frequency metadata, engine version and provenance
  are retained without rewriting them.
- LAMMPS: complete thermo rows after a `Step ...` header, step range/count,
  Temp/Press/PotEng/TotEng/Etot descriptive statistics, ensemble and optional
  RDF/MSD artifact references. Compile-package and potential-file metadata are
  preserved; supplied SHA-256 values are validated.
- Missing values remain unavailable; no fabricated frequency, energy, convergence
  or provenance values are inserted.

## Contract alignment boundary

This is an initial independent consumer. Before claiming byte-for-byte/schema-level
compatibility with Computation--pipeline, map its current
`orca_reporting.py`, `lammps_reporting.py`, and `project_result_intake.py`
producer schemas and add captured producer fixtures. Producer-specific summary
fields are retained where currently recognized, but unknown fields are not treated
as validated semantic inputs. This MVP does not claim to parse ORCA thermochemistry
blocks or RDF/MSD numerical files; it links their summary metadata/artifacts only.

## Offline tests

Run `python -m pytest tests/test_engine_results.py`. Fixtures are synthetic and
contain no network dependency.
