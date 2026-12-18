# XRD parsing and local-peak screening

## Supported parsing routes

1. PANalytical XRDML 1D: native XML parser using the measurement/scan/dataPoints/positions structure. Regular start/end and explicit list positions are handled. Intensities remain distinct from raw counts. Counts with a declared attenuation factor can be accompanied by an attenuation-corrected channel; raw counts with divergence-correction metadata are refused.
2. Generic XY/X-Y exports: whitespace, comma, semicolon or tab-delimited data. Header detection is conservative; specify header and column mapping when needed. The x-axis must be strictly increasing. It is never silently sorted.
3. Bruker RAW1.01/RAW4.00, BRML, Rigaku RAS/RASX: optional OpenReadout Python API route. The adapter calls `openreadout.info(..., view="full")` and `openreadout.File(...).read_trace()` directly; it does not require the separate CLI executable. It refuses ambiguous RAW signatures, incomplete channels and irregular axes. Reader assurance and calibration metadata are retained for review.
   For OpenReadout inputs, every returned trace channel is retained as a separate column in the scan CSV, with channel index/name/unit mapping in `xrd_scans.json`; the full OpenReadout `info --view full --vendor` response is preserved under `reader_info`, including the normalized file record, vendor metadata tree and field-provenance map. Incomplete or inconsistent channel sample arrays are refused rather than silently dropped.

Two-dimensional area-detector frames are not parsed by this 1D adapter. It does not decode proprietary binary layouts itself.

Vendor signatures are classified from a bounded header before any text fallback. Bruker `RAW1.01`/`RAW4.00`, Rigaku `.ras` and Bruker/Rigaku ZIP containers route to OpenReadout. A Rigaku binary `.raw` (`FI 00 00` header, for example an Ultima IV export) is identified explicitly and stops with `UNSUPPORTED_FORMAT`: the installed reader supports Rigaku RAS/RASX, not that RAW variant. Export `.ras`/`.rasx` or a vendor-neutral text format.

## Commands

Parse XRDML:
da-xrd parse --input sample.xrdml --output-dir derived/xrd

Parse a generic XY export with known columns:
da-xrd parse --input sample.xy --output-dir derived/xrd --has-header no --x-column 0 --y-column 1

Screen local maxima:
da-xrd peaks --input derived/xrd/scan_001.csv --output-dir results/peaks --min-prominence 10 --x-axis-kind two_theta --wavelength-angstrom 1.5406

## Peak metrics

The initial operation reports point position, raw intensity, local trough baseline, local prominence, half-prominence width (FWHM screening estimate), a half-prominence-window area and optional Bragg d-spacing. X-axis kind must be explicitly set to two_theta for d-spacing; wavelength is also required. The axis is assumed to be degrees only after that explicit declaration.

No smoothing or global background subtraction is applied. The local prominence baseline is a simple maximum of the left/right local minima in a bounded point window. This is not a fitted diffraction background. The reported area is a screening integral above that local baseline between half-prominence crossings, not a whole-profile integrated intensity.

## Not implemented

- Automated background fitting/subtraction and K-alpha stripping.
- Profile fitting, pseudo-Voigt decomposition and crystallographic phase identification.
- Rietveld refinement, quantitative phase analysis, crystallite size or microstrain.
- 2D detector integration, azimuthal integration or texture analysis.

Each vendor format requires representative reference-file comparisons before it can be called sample-validated. The OpenReadout wrapper tests validate process integration only, not every instrument variant.
