# 003-FIX-A3 — RDF near-edge numerical root-cause report

## Scope and disposition

- Repository: `Tuzhidingdong/Data_analysis`
- Work branch: `fix/md-rdf-self-pair-20261129`
- A2 baseline: `c633f2eb85a426a4ab7b99a41d7d27db0d4f641d`
- A3 code HEAD (includes exact JSON diagnostic output): `6a96cf2e9daaaaddfc9524856ae69bb7fb631ae8`
- Changed code file only: `tests/test_md_real_numerics.py`
- No production RDF/MSD source, Pipeline, B1 reader, Evidence Package branch, or PR #14 was modified.
- No PR was created, updated, or merged.

The evidence points to a numerical precision-semantics difference between the independent ASE reference and the pinned MDAnalysis RDF distance path at a histogram edge. This is not evidence of a pair-exclusion or RDF-normalization defect. The A3 tests preserve the ASE oracle and move the main numerical-conformance fixture away from bin edges; the original coordinates remain as a separate near-edge characterization test.

**Important verification boundary:** direct numerical probing available during this online run used MDAnalysis 2.10.0, not the specified Windows MDAnalysis 2.11.0 environment. The exact 2.11.0 test is authored below but still requires the authorized Windows tester run before A3 can be marked fully verified.

## Numerical root-cause evidence

For the original second-frame positions read by MDAnalysis XYZReader:

- Atom 0 x coordinate: `1.100000023841858`
- Atom 2 x coordinate: `6.099999904632568`
- ASE-style double-precision subtraction of those float32 values: `4.9999998807907104 Å`
- MDAnalysis `capped_distance(..., box=None, backend="serial")`: `5.0 Å`
- MDAnalysis `capped_distance(..., box=[12,12,12,90,90,90], backend="serial")`: `5.000000149011612 Å`

The two ordered pairs `(0,2)` and `(2,0)` therefore land on opposite sides of the `5.0 Å` edge:

| Path | Pair distance | Zero-based bin |
|---|---:|---:|
| ASE minimum-image on parsed coordinates (double precision) | 4.9999998807907104 Å | 4 |
| MDAnalysis Cartesian distance, no PBC box | 5.0 Å | 5 (right-edge value) |
| MDAnalysis `capped_distance`, with current box | 5.000000149011612 Å | 5 |

The `capped_distance` values above were reproduced with MDAnalysis 2.10.0 in the current execution environment. The A3 edge test asserts the exact values against the target Windows environment; the Windows 2.11.0 result is pending that run.

## Same-call pair and histogram trace

The A3 helper monkeypatches the exact `MDAnalysis.analysis.rdf.distances.capped_distance` function called by `InterRDF._single_frame`. It records the actual call inputs and outputs and does not substitute a second implementation for the production trace. It captures, per frame:

- MDAnalysis positions, dtype, and high-precision coordinate representations;
- box dimensions and exact ordered pair indices/distances returned by the RDF distance call;
- the same coordinates with `box=None` for Cartesian comparison;
- raw NumPy histogram counts before self-pair exclusion;
- histogram counts after excluding the diagonal pairs;
- the InterRDF result edges, cumulative volume, raw aggregate counts, and normalized RDF.

For the reproduced MDAnalysis 2.10.0 probe:

| Frame | Raw counts before excluding diagonal self-pairs | Counts after exclusion |
|---|---|---|
| 0 | `[3, 0, 2, 2, 0, 2]` | `[0, 0, 2, 2, 0, 2]` |
| 1 | `[3, 2, 0, 2, 0, 2]` | `[0, 2, 0, 2, 0, 2]` |
| Aggregate | `[6, 2, 2, 4, 0, 4]` | `[0, 2, 2, 4, 0, 4]` |

Each frame has exactly three diagonal pairs `(0,0)`, `(1,1)`, `(2,2)` and six retained ordered off-diagonal pairs `(0,1)`, `(0,2)`, `(1,0)`, `(1,2)`, `(2,0)`, `(2,1)`. The aggregate post-exclusion NumPy histogram equals the actual `InterRDF.results.count` array. The cumulative volume for two 12 Å cubic frames is 3456 Å³, corresponding to mean volume 1728 Å³ per frame. The existing independent denominator assertions remain intact.

This exactly accounts for the A2 bin-4/bin-5 discrepancy: only the two ordered `(0,2)/(2,0)` pairs move from bin 4 in the ASE oracle to bin 5 in the MDAnalysis box-aware kernel. Self-pair exclusions, the number of retained pairs, and the normalization denominator are unchanged.

## A3 code change

1. The primary identical-selection numerical regression now uses distances 2.25, 3.25, and 5.5 Å, safely away from the integer histogram edges. It still compares the real InterRDF RDF against the independent ASE minimum-image reference, preserves the exact three self-pair exclusions and six ordered pairs, and retains the normalization and provenance checks.
2. The original A2 coordinates are retained in a separate near-edge precision test. That test captures the exact InterRDF distance call, independently computes the ASE reference, compares box-aware and no-box MDAnalysis distances, asserts that the two resulting NumPy histograms differ only at the 5 Å edge, and prints the full numeric trace for the acceptance report.
3. No RDF production logic, tolerance, reference implementation, self-pair policy, or MSD logic was changed.

## Commands and verification status

| Verification | Result |
|---|---|
| Direct distance-kernel probe in available environment | Reproduced with MDAnalysis 2.10.0; not the required Windows 2.11.0 |
| `python -m pytest tests/test_md_real_numerics.py -q -rs` on exact A3 SHA | Not run in Windows 2.11.0 yet |
| identical-selection RDF contract test | Not run on exact A3 SHA yet |
| `python -m compileall -q src tests` | Not run on exact A3 SHA yet |
| GitHub Actions | Not a usable numerical gate: current workflow installs `.[dev,eis]`, not the optional MD extra. The A3 push runs also failed before the runner started (runner ID 0, no runner name, no execution steps); no pytest result was produced. |

Relevant GitHub Actions run for the A3 code HEAD:
- https://github.com/Tuzhidingdong/Data_analysis/actions/runs/46262845597

Relevant MDAnalysis 2.11.0 documentation:
- InterRDF source: https://docs.mdanalysis.org/2.11.0/_modules/MDAnalysis/analysis/rdf.html
- Distance API and float32 internal coordinate conversion: https://docs.mdanalysis.org/2.11.0/documentation_pages/lib/distances.html

## Required next gate

Run the exact A3 HEAD `a5c5cd135ba4c6f39e8ef258c22a892908b72fa5` in the existing Windows test environment with MDAnalysis 2.11.0, ASE 3.30.0, NumPy 2.5.5, Python 3.12.4, and the same verified CST commit `9fdc9d8010b854fd0a79daf912738150d4044f05`.

The Windows tester must run:

```powershell
python -m pytest tests/test_md_real_numerics.py -q -rs
python -m pytest tests/test_md_postprocessing.py::test_rdf_records_self_pair_exclusion_for_identical_selections -q -rs
python -m compileall -q src tests
```

Do not edit or commit code during that run. Preserve raw stdout/stderr and exit codes, exact package/source versions, all pytest node IDs, the captured near-edge distance/histogram values, pre/post worktree status, and the exact checked-out SHA. If the near-edge assertions differ under MDAnalysis 2.11.0, stop and report the actual data; do not relax assertions or change expected values. Do not integrate A3 into PR #14 until this exact-SHA Windows gate passes and the report is reviewed.
