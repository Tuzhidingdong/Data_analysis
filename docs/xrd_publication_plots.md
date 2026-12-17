# XRD publication plots

\`data_analysis.xrd_plotting\` supplies two standalone publication-figure functions for the XRD subsystem. It is a presentation layer only: it does not execute a refinement, alter refinement results, identify phases, or perform scientific acceptance.

## Outputs and style

Both functions create four files in the requested output directory:

- \`xrd_rietveld_fit.png\` or \`xrd_phase_comparison.png\`: white-background PNG at 600 DPI;
- the same-named SVG vector companion, with editable SVG text where supported by Matplotlib;
- \`source_data.csv\`: UTF-8 exact plotting values, unit-bearing headers and 17-significant-digit floating-point formatting;
- \`figure_manifest.json\`: input and output SHA-256 digests, axis quantities/units, plot preset, font resolution, physical canvas, export settings, warnings and assumptions.

Typography is 8 pt sans serif. The module uses \`figure_style.load_style_profile\` and \`figure_style.publication_style\`, keeping Matplotlib rcParams changes local to the render. Arial is preferred; the project-authorised Liberation Sans and task-authorised DejaVu Sans alternatives are resolved explicitly. Colours follow the Okabe–Ito colour-vision-friendly palette already represented in the project figure style.

No-overwrite is intentional. If any expected image, CSV or manifest already exists, the function raises \`FileExistsError\` before rendering. Use a new output directory for each render. If Matplotlib is unavailable, the function returns the standard \`BLOCKED\` dependency result and does not create the output directory.

## Rietveld profile

\`plot_rietveld_fit(profile_csv, output_dir, *, refinement_report_json=None,
bragg_positions=None, title=None, wavelength_angstrom=None, two_theta_range=None)\` expects the five-column profile written by the GSAS-II adapter:

\`two_theta_deg,y_obs,y_calc,y_bkg,y_diff\`

The angle axis must be strictly increasing and finite. The display range, when supplied, is an explicit crop in degrees. The figure shows hollow observed points, the calculated profile, dashed background, a separate colour-coded Bragg-tick strip, and a residual panel calculated as \`Y_obs - Y_calc\`. The supplied \`y_diff\` column is also retained independently in source data; it is not silently substituted for the displayed residual.

\`bragg_positions\` can be a mapping from phase name to a list of two-theta positions, a sequence of phase records (\`phase_name\` plus \`positions\`/\`two_theta_deg\`), or a record containing \`phase_name\` and \`peaks\`. Positions are caller-supplied; no reflection positions are guessed from the refinement report.

An optional report may provide \`Rwp\`, \`Rexp\`, and/or \`GoF\` values at the top level or in a \`fit_statistics\`, \`refinement_metrics\`, \`statistics\`, or \`metrics\` object. Only present values are shown. Percent signs are emitted only for explicitly percentage-named report fields such as \`rwp_pct\`. Wavelength is shown only when supplied by the caller or explicitly present in the report.

Example:

\`\`\`python
from data_analysis.xrd_plotting import plot_rietveld_fit

result = plot_rietveld_fit(
    "refinement/calculated_profile.csv",
    "figures/rietveld-run-01",
    refinement_report_json="refinement/refinement_report.json",
    bragg_positions={
        "phase-alpha": [21.2, 30.4, 35.8],
        "phase-beta": [24.1, 33.0, 41.6],
    },
    wavelength_angstrom=1.5406,
    two_theta_range=(10.0, 80.0),
)
\`\`\`

## Experimental pattern and candidate references

\`plot_phase_comparison(pattern_path_or_dict, simulated_patterns, output_dir,
*, wavelength_angstrom, title=None, two_theta_range=None)\` accepts either:

- a numeric CSV/table with identifiable two-theta and intensity columns (or a headerless two-column numeric file); or
- a mapping with \`x_values\`/\`y_values\`, or one explicit \`scans\` entry containing \`axis_values\`/\`signal_values\`.

\`simulated_patterns\` accepts a sequence of candidate records or a mapping keyed by phase name. Each candidate contains \`peaks\` (peak records with \`two_theta_deg\` and \`relative_intensity\`/\`intensity\`) or parallel position/intensity arrays. A positions-only candidate is drawn as equal-height sticks. Candidate intensities are normalised independently for the display; raw relative intensities are retained in \`source_data.csv\`.

Unmatched experimental peaks are taken from an input mapping's \`unmatched_peaks\` when supplied. Otherwise, local maxima in the unmodified experimental signal are screened against all candidate sticks using the declared 0.15° two-theta tolerance. This is a transparent visual screening convention, not an identification threshold; noisy local maxima can therefore be marked and require human review. The plot, manifest and result explicitly state **candidate reference only, not confirmed**.

Example:

\`\`\`python
from data_analysis.xrd_backends.pymatgen_sim import simulate_pattern
from data_analysis.xrd_plotting import plot_phase_comparison

candidate_a = simulate_pattern("references/phase-a.cif", wavelength_angstrom=1.5406)
candidate_b = simulate_pattern("references/phase-b.cif", wavelength_angstrom=1.5406)

result = plot_phase_comparison(
    "sample/pattern.csv",
    [candidate_a, candidate_b],
    "figures/phase-review-01",
    wavelength_angstrom=1.5406,
)
\`\`\`

## Provenance and scientific boundaries

The CSV stores the actual profile arrays and distinct Bragg/candidate arrays as typed long-form rows, so arrays of different lengths are not padded or truncated. Headers include physical units and numeric values retain 17 significant digits. The manifest contains SHA-256 values for input files (or canonical in-memory input payloads) and the PNG, SVG and CSV outputs. A manifest cannot contain its own SHA-256 without a recursive hash; this is explicitly recorded.

These standalone functions do not assume a project root or registered parent Artifact ID. Consequently, the generated \`source_data.csv\` is contract-shaped and hash-linked from its figure manifest, but is not automatically entered into the project Artifact registry. When the output is part of a managed project \`data/derived\` workflow, register it through the normal Artifact/AnalysisRun pipeline with the originating Artifact IDs. This distinction avoids inventing parent Artifact identities.

A fit that converged is not necessarily scientifically valid. Refinement indicators are displayed only when supplied in the report. The phase-comparison graphic does not confirm phase identity. Instrument calibration, preferred orientation, sample displacement, profile adequacy, phase completeness and expert scientific QC remain outside this plotting layer.
