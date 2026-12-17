# 2D XRD integration with pyFAI and FabIO

The optional \`xrd-2d\` extra installs pyFAI and FabIO without changing the
dependency-free core installation:

\`python -m pip install -e '.[xrd-2d]'\`

The adapter reads area-detector frames through FabIO and uses pyFAI for
azimuthal integration into a 1D profile. The output includes a headerless
two-column XY profile for downstream XRD parsing, a unit-labelled CSV table
with an optional uncertainty column, and a JSON provenance report.

## Calibration is mandatory

Supply exactly one of:

- An existing pyFAI \`.poni\` calibration file through \`poni_file\`.
- A complete explicit geometry mapping through \`calibration\`, containing
  \`dist\`, \`poni1\`, \`poni2\`, \`wavelength\`, and \`detector\`.

For an explicit geometry mapping, the distance, PONI coordinates and
wavelength use pyFAI's native metre units. The distance and wavelength must be
positive; PONI coordinates must be finite. A detector identifier or
explicit detector object/configuration is required. The adapter does not infer
sample-detector distance, beam centre, detector model, or Cu Kα wavelength.
Missing or invalid calibration is rejected before an engine is invoked.

## Corrections and azimuth selection

Optional \`mask_file\`, \`dark_file\`, and \`flat_file\` inputs provide detector
bad-pixel/beamstop masking, dark-current correction, and flat-field correction.
Their source paths and SHA-256 values are recorded in the integration report.

\`polarization_factor\` is passed explicitly to pyFAI and must be between -1 and
+1. \`azimuth_range=(chi_min_deg, chi_max_deg)\` selects an azimuthal sector in
degrees (with bounds in the -180 to +180 range). Sector integration is useful
for inspecting texture or preferred-orientation effects that may be averaged
away by full-ring integration. A sector result is not a substitute for a
validated texture model.

The radial unit must be explicitly valid: \`2th_deg\`, \`q_A^-1\`, or \`q_nm^-1\`.
The default is \`2th_deg\`; no wavelength or radial conversion is guessed.

## Output and validation boundary

Output directories must be absent or empty. Existing non-empty directories
are rejected. Batch processing places each frame in a separate directory whose
name combines a sanitized file stem and a path-derived digest. Files are
created exclusively; pre-existing outputs are never replaced.

Every integration report records the raw-frame SHA-256, available calibration
and correction-file SHA-256 values, effective geometry and wavelength,
pyFAI/FabIO versions, output-product hashes, and
\`scientific_qc: "not_assessed"\`. The report intentionally does not hash itself;
its \`output_files_sha256\` field covers the XY and CSV products.

\`real_sample: "not_provided"\` is the acceptance boundary for the current
offline fixtures. Mocked frames and injected runners test software contracts,
not scientific accuracy. Acceptance requires validation against real 2D
detector standard/reference sample data, including verified geometry,
wavelength, masks/corrections and expected integrated profiles.
