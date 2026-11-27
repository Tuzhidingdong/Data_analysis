# DFT remediation progress

**Branch:** `cp2k-dft-artifact-and-evidence-support`  
**Baseline main SHA:** `5684c6a762ac09caf24661c987b2e7a97eb0e2e7`

## Current implementation batch

- **DA-1:** Added content-signature recognition for CP2K input/output, CP2K PDOS, Gaussian cube headers and finite-displacement force tables. Density versus potential is deliberately left unresolved unless supplied as explicit source metadata. Added DFT format-family registry entries.
- **DA-2:** Registered candidate CP2K input/output reader routes and deterministic DFT provenance/result packaging operations. External CP2K parsers remain candidate/unverified until executed against the target variants; no duplicate parser is implemented here.
- **DA-3:** Added `src/data_analysis/dft_provenance.py` to create Analysis Run-compatible DFT lineage records using existing Artifact IDs and SHA-256 values. No new Artifact Store or database is introduced.
- **Architecture decision:** See [DA3_ARCHITECTURE_DECISION.md](DA3_ARCHITECTURE_DECISION.md). The decision is that PR #4 is not a prerequisite for the scoped DFT provenance work.

## Validation boundary

Synthetic tests are included in `tests/test_dft.py`. A GitHub Actions run on this branch is required before any feature can be marked tested. The Git object API commit itself did not yet yield an Actions run in the connector's observable run list; this file is created through the Contents API to produce a normal branch push event for CI.

No production computation or Slurm task was submitted. PR #1–#10 were not modified.
