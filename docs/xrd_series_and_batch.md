# XRD batch workflows and in-situ series tracking

## Batch multi-sample workflow

`run_batch_xrd_workflow(samples, output_dir, sample_runner=...)` requires an explicit
sample list. Every sample mapping must contain `sample_id`, `pattern_path`,
`wavelength_angstrom`, `geometry`, and `parameters`. Use an empty mapping for
`parameters` when no custom settings are needed. The workflow never derives a sample
identity or wavelength from a filename.

Sample IDs are case-insensitively unique and restricted to path-safe identifiers. IDs
containing whitespace, `..`, `/`, or `\` are rejected. Each sample runner receives a
copy of its validated sample specification and a dedicated `output_dir/sample_id`
folder. A runner exception is recorded as `failed`; a returned `BLOCKED` state remains
`BLOCKED`; processing continues for other samples. Batch summary states are
`completed`, `partial`, and `failed`; a batch in which every sample is blocked
remains `BLOCKED`. Without a configured runner, the sample is explicitly `BLOCKED`
rather than reported as analyzed.

The batch output directory must not already exist. The root contains
`batch_manifest.json` and `batch_summary.csv`; sample products are confined to their
own named subdirectories. Source pattern hashes, the relative output directory,
status, metrics, warnings, errors, and `scientific_qc: "not_assessed"` are retained.
No prior directory or standardized output is overwritten.

## In-situ / ordered series analysis

`analyze_xrd_series` accepts an explicit ordered frame list. Every frame provides a
unique `frame_id`, a numeric `state_value`, and either `pattern_path` or both
`x_values` and `y_values`. The caller must explicitly provide one shared
`state_variable` and `state_unit`, plus a positive `wavelength_angstrom`. A frame-level
wavelength, when present, must match the sequence declaration. No temperature, time,
potential, sample identity, or wavelength is inferred from a path or filename.

The caller also supplies one or more labelled `roi_windows`. For real, noisy
in-situ diffraction data, explicitly set `peak_prominence_threshold` to a
noise-appropriate positive value. Its default of `0.0` intentionally performs no
noise rejection and can classify background fluctuations as peak-present. For each
frame and ROI, the report records the local maximum 2theta, Bragg-law d-spacing, peak-position shift
and relative d-spacing change from the first frame, raw window integral, and apparent
FWHM. Peak appearance/disappearance screening compares adjacent local maxima and
emits only `candidate_event` records; these are not confirmed phase transitions.

When `instrument_profile_calibrated` is false, only apparent FWHM relative changes are
reported. Conversion to absolute crystallite size or microstrain is prohibited. The
window integral uses supplied intensities without background subtraction or
normalization. Every report retains input SHA-256 values, parameters, warnings,
limitations, and `scientific_qc: "not_assessed"`. Existing output directories are
rejected rather than reused.

**In-situ series analysis may be upgraded to `real_sample` status only after
acceptance has been completed against real instrument data.** Synthetic tests establish
software behavior, not instrument validity or scientific QC.

## Optional heatmap export

`plot_xrd_series_heatmap` consumes the in-memory result returned by
`analyze_xrd_series`. It exports a 600-DPI white-background PNG, vector SVG,
`source_data.csv`, and `figure_manifest.json`, using the shared `figure_style` profile.
If Matplotlib is unavailable, it returns `BLOCKED` without creating the output path.
The heatmap uses piecewise-linear interpolation onto the first frame's points inside
the common 2theta overlap; the interpolation method and source hashes are recorded in
the manifest.


## Unified CLI

The `da-xrd batch` command reads a JSON object with an explicit `samples` array and
a configured built-in `workflow`. The currently supported built-in workflow is
`phase-search`, configured as
`{"workflow":{"type":"phase-search","cif_database_dir":"..."},"samples":[...]}`.
The sample records retain the same required fields documented above. Without a
supported workflow configuration the command returns `BLOCKED` and exit code 2;
it does not claim that samples were analyzed.

The `da-xrd series` command reads an explicit frame-list JSON and a separate ROI
JSON file, and requires `--wavelength-angstrom`, `--state-variable`, and
`--state-unit`. Its JSON output includes the in-memory plotting data. Pass that
serialized result to `da-xrd series-heatmap --series-result-json ...` to export the
heatmap. The heatmap uses the state variable as its vertical axis only when the
values are strictly increasing or strictly decreasing. Repeated values or a
direction reversal switch the vertical axis to frame index, with the state values
shown as tick labels and recorded in `figure_manifest.json`.

`da-xrd integrate-2d` and `da-xrd integrate-2d-series` expose the pyFAI/FabIO
adapters. Supply either an existing `.poni` file or a calibration JSON containing
complete explicit geometry. Missing optional dependencies return `BLOCKED` with
exit code 2; geometry and wavelength are never inferred.
