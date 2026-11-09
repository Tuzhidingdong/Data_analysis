# XDI parsing and XANES normalization

## XDI parser

The native parser reads the XDI text header, metadata key/value records, optional comment section, column labels and whitespace-delimited numeric table. It preserves metadata and source hash, checks constant row width and finite values, and requires a strictly increasing abscissa. It does not infer absorption channels from column order: the normalization step requires an explicit mu-column mapping.

XDI is designed to hold a single spectrum and its relevant metadata. An XDI file is not necessarily raw detector output; record whether the supplied spectrum was processed, averaged or channel-combined according to available metadata and provenance.

Command:
da-xas parse --input Fe_K.xdi --output-dir derived/xas

## XANES normalization

The normalization operation uses linear least-squares fits over explicitly supplied pre-edge and post-edge windows. It computes the edge step by evaluating both fitted lines at E0, then applies:

mu_normalized(E) = [mu(E) - mu_pre(E)] / [mu_post(E0) - mu_pre(E0)]

E0 must be supplied explicitly or estimated as the maximum central first derivative inside a user-supplied search interval. No smoothing is performed before derivative estimation. At least three points are required in each fitting window. The edge step must be positive and above the configured numerical floor.

Windows and E0 are specified in eV. If the input energy column is in keV, specify --energy-unit keV; the axis is converted to eV before fitting. Input values are not silently guessed from magnitude.

Example:
da-xas normalize --input derived/xas/spectrum.csv --output-dir results/xanes --energy-column energy --mu-column mu --pre-edge-range 7080,7110 --post-edge-range 7200,7250 --edge-search-range 7140,7180 --energy-unit eV

Outputs include raw mu, pre-edge fit, post-edge fit and normalized values, plus E0 method, windows, coefficients, edge step, hashes, warnings and output hashes.

## Limitations

XANES normalization is method- and window-dependent. Different fitting ranges, polynomial orders, acquisition modes and energy calibration can introduce differences. Always inspect raw and normalized spectra together and use consistent settings for comparisons. The current implementation uses linear fits only, does not smooth, and does not do EXAFS background removal, k-weighting, Fourier transforms, path fitting, linear-combination fitting or oxidation-state assignment.

The native XDI parser and normalization code currently have synthetic fixture tests only. A beamline/vendor sample and calibration/reference spectrum are required before declaring real-world validation.
