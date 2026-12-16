# Optional ReacNetGenerator and Phonopy analysis

This module adds two independent, optional analysis adapters. It does not modify
the existing ORCA/LAMMPS readers or engine post-processing behavior.

## Install

Install only the engine required by the project:

```bash
python -m pip install -e ".[reacnet]"
python -m pip install -e ".[phonopy]"
```

If an optional package (or the ReacNetGenerator semantic readers) is unavailable,
the adapter returns a machine-readable `BLOCKED` result containing the dependency,
the matching extra, and an install command. It does not silently fall back to a
different engine.

## ReacNetGenerator

The adapter accepts a LAMMPS trajectory dump or a ReaxFF bond-order file. Supply
the atom names in the same order as LAMMPS atom types:

```python
from data_analysis.optional_engine_analysis import analyze_reacnet

result = analyze_reacnet(
    "bonds.reaxc",
    "derived/reacnet",
    atom_names=["C", "H", "O"],
    input_type="bond",  # "dump" for a LAMMPS dump
    run_hmm=False,
    step_interval=1,
)
```

The adapter uses ReacNetGenerator's published `ReacNetGenerator` class interface
and its maintained `read_species` / `read_reactions` readers. The species file is
a frame-resolved count table, not a list of plain-text labels. Both single- and
multi-reactant reaction artifacts are read when present. All ReacNetGenerator
outputs and temporary files are directed to `derived/reacnet/reacnet_artifacts/`,
separate from the input.

HMM filtering defaults to off. The ReacNetGenerator reader documentation notes
that the species file may not be accurate when HMM filtering is enabled; enable it
only as an explicit analysis choice. Reaction occurrence counts inherit the
engine's frame-sampling and filtering semantics.

## Phonopy

The adapter accepts a Phonopy YAML file that already contains the required force
data, or a structure/settings YAML together with an explicitly supplied `FORCE_SETS` file:

```python
from data_analysis.optional_engine_analysis import analyze_phonopy

result = analyze_phonopy(
    "phonopy_params.yaml",
    "derived/phonopy",
    force_sets="FORCE_SETS",  # omit only when force data is embedded in this YAML
    mesh=(20, 20, 20),
    temperature_min=0,
    temperature_max=1000,
    temperature_step=10,
)
```

The adapter never searches the process working directory for default `FORCE_SETS` or `FORCE_CONSTANTS`; supply `force_sets` explicitly unless the YAML itself embeds force data. PyYAML is used in a streaming token pass to verify embedded force data without materializing large force-constant arrays.\n\nThe result contains total DOS and harmonic thermal properties: zero-point energy,
Helmholtz free energy, entropy, and heat capacity versus temperature. The
thermodynamic quantities use Phonopy's standard units: free energy and ZPE in
kJ/mol, entropy and heat capacity in J/K/mol. Phonopy's molar basis is the
primitive cell, which is not necessarily one formula unit; divide by the number
of formula units in the primitive cell when formula-unit-normalized values are
needed. DOS frequency and density are reported in THz and states/THz per
primitive cell, respectively.

These are harmonic constant-volume results. Their physical reliability depends
on the structure, displacement-force data, force constants, mesh, and the
validity of the harmonic approximation. The adapter supports Phonopy 2.x–4.x;
the optional extra is capped below v5 while the Python API is being restructured.

## Standardized outputs

Both adapters write the same two top-level output names to the requested
directory:

- `source_data.csv`: normalized long-form records with explicit quantities and
  units, suitable for downstream plotting and auditing.
- `analysis_summary.json`: schema/operation versions, input and generated
  artifact SHA-256 hashes, software version, parameters, normalized records,
  and limitations.

Outputs are never overwritten. Choose a fresh output directory for each run.
Raw input files are read-only from the adapter's perspective.

## CLI

```bash
da-optional-engines reacnet --input bonds.reaxc --input-type bond \
  --atom-names C H O --output-dir derived/reacnet

da-optional-engines phonopy --yaml phonopy_params.yaml \
  --force-sets FORCE_SETS --output-dir derived/phonopy
```

The Python functions expose additional mesh and temperature controls for Phonopy,
and HMM / frame-step controls for ReacNetGenerator. The CLI currently uses those
function defaults.

## Validation boundary

Offline mocks validate adapter dispatch, normalized records, missing-dependency
behavior, data-shape checks, path isolation, and output no-overwrite behavior.
No real ReaxFF trajectory or force-constant dataset is claimed as sample-validated.
