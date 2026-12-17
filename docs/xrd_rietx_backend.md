# rietx XRD refinement backend

## Positioning

GSAS-II remains the primary, integrated refinement backend for the XRD workflow.
The optional \`rietx\` adapter is an independent engine path for reproducibility
checks and cross-engine comparison; it does not replace GSAS-II, silently select
a different engine, or change the main package's Python compatibility floor.

\`rietx\` requires Python 3.11 or newer. The main Data_analysis package remains
compatible with its existing Python 3.10+ requirement because this adapter
imports \`rietx\` lazily and does not add it as a mandatory project dependency.

## Runtime isolation

There are two supported execution paths:

1. **Dedicated interpreter (recommended).** Create a separate Python 3.11+
   environment, install \`rietx\` there, and pass its interpreter explicitly as
   \`rietx_python\`. The adapter first runs a read-only probe that checks both
   \`sys.version_info >= (3, 11)\` and \`import rietx\`. No output directory or work
   directory is created unless that probe succeeds.
2. **Current interpreter.** When \`rietx_python\` is omitted, the adapter checks
   that the current interpreter is Python 3.11+ and attempts a lazy import. It
   returns a standard \`BLOCKED\` result when the version or import check fails.

Example isolated environment setup (Linux/macOS):

\`\`\`bash
python3.11 -m venv .venv-rietx
. .venv-rietx/bin/activate
python -m pip install --upgrade pip
python -m pip install rietx
\`\`\`

On Windows, create the environment with \`py -3.11 -m venv .venv-rietx\` and
use \`.venv-rietx\\Scripts\\python.exe\` as \`rietx_python\`. Keep the optional
environment separate from the application's normal environment.

A typical programmatic invocation is:

\`\`\`python
from data_analysis.xrd_backends.rietx_adapter import run_rietx_refinement

result = run_rietx_refinement(
    {
        "observed_profile_path": "derived/scan.xy",
        "phases": [{"phase_name": "quartz", "cif_path": "phases/quartz.cif"}],
        "wavelength_angstrom": 1.5406,
        "geometry": "bragg_brentano",
        "goniometer_radius_mm": 217.5,
        "method": "rietveld",
    },
    "derived/rietx-check",
    rietx_python=".venv-rietx/bin/python",
)
\`\`\`

The wavelength and geometry are mandatory inputs; the adapter never invents a
Cu K-alpha wavelength or infers the sample geometry. Bragg-Brentano geometry
also requires an explicit instrument-specific `goniometer_radius_mm`; it is
not guessed from a generic laboratory default. Every rietx project,
history, refined CIF, calculated profile, and intermediate artifact is confined
to \`output_dir/rietx_work\`. The standardized \`refinement_report.json\` is written
at \`output_dir\`, matching the report-directory convention used by the main
refinement workflow. A non-empty output directory is rejected before runtime
probing or file creation.

The standardized \`calculated_profile.csv\` has the same five columns as the
GSAS-II adapter:

- \`two_theta_deg\`
- \`y_obs\`
- \`y_calc\`
- \`y_bkg\`
- \`y_diff\`

A blocked dependency or unsupported Python version returns the common machine
readable \`BLOCKED\` payload and has no filesystem side effects. A \`runner\`
injection point is provided for fully offline unit tests; it is not a production
runtime-selection mechanism.

## Cross-engine comparison

\`compare_refinement_runs(primary_report_or_dir, secondary_report_or_dir, output_dir)\`
compares already-produced refinement reports. It does not rerun either engine
and does not attempt to harmonize physical models. The comparison covers:

- relative differences for all six unit-cell parameters per matched phase;
- absolute differences in crystalline QPA mass fractions, expressed in
  percentage points;
- absolute \`Rwp\` and GoF differences (the configured \`rwp_diff_threshold\`
  applies to the \`Rwp\` difference);
- overlap and engine-specific differences in warning/error diagnostic codes.

It writes \`cross_validation_report.json\` and \`cross_validation_summary.csv\`,
including SHA-256 hashes for the input reports and referenced QPA, diagnostic,
and refined-structure artifacts when present. The default discrepancy thresholds
are 0.5% for relative cell differences, 3 percentage points for QPA, and
3 percentage points for \`Rwp\`.

## Scientific boundary

Cross-engine consistency is supporting reproducibility evidence, not proof that
the chosen phase model, structural constraints, preferred-orientation model,
instrument profile, or QPA assumptions are correct. Both engines may share the
same incorrect assumptions or omit the same phase. Crystalline-only QPA also
does not quantify an amorphous fraction without an appropriate internal
standard.

Accordingly, neither successful convergence nor an agreement result of
\`consistent\` automatically changes \`scientific_qc\`. Both the rietx refinement
report and the cross-validation report deliberately retain
\`scientific_qc: "not_assessed"\` until a separate, documented scientific review
is completed.
