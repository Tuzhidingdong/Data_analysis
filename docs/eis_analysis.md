# EIS parsing, screening and explicit Randles fitting

## Parsing

The current native reader handles tab-delimited Gamry-style DTA EIS objects and generic CSV, TSV, semicolon, comma or whitespace tables. It identifies a headed table from frequency, real-impedance and imaginary-impedance column labels. If the header is ambiguous, supply a column mapping. Headerless data require explicit column indices and an explicit imaginary sign convention.

The canonical spectrum contains frequency in Hz, signed Im(Z) in ohm, -Im(Z) for the conventional capacitive Nyquist ordinate, modulus and phase. Source row order is preserved. Duplicate frequency values are retained and reported. Frequency and impedance units are converted only when explicitly specified or stated in the data headers. The parser rejects generic frequency labels without a declared Hz/kHz/mHz unit unless the user supplies one; headerless input also requires an explicit frequency unit. The parser does not convert to area-specific impedance.

Gamry documents DTA as tab-delimited ASCII text containing data-object headers; the reader therefore routes by the detected table header and not by extension alone. Actual vendor-supplied DTA files remain necessary for format validation.

## Commands

\`\`\`bash
da-eis parse --input sample.DTA --output-dir derived/eis
da-eis metrics --input derived/eis/eis_spectrum.csv --output-dir results/eis_metrics
\`\`\`

For headerless data:

\`\`\`bash
da-eis parse --input sample.xy --output-dir derived/eis --has-header no \\
  --frequency-column 0 --z-real-column 1 --z-imag-column 2 \\
  --imaginary-convention negative_imaginary --frequency-unit Hz --impedance-unit ohm
\`\`\`

## Screening metrics

The script reports measured highest- and lowest-frequency points, frequency range, impedance modulus and phase ranges, and the frequency of the most-negative imaginary impedance. The plot command creates a Nyquist image and a two-panel Bode magnitude/phase image (PNG, 300 dpi). The associated time constant is a simple single-peak screening estimate tau = 1/(2 pi f_peak). These are not extrapolated high-/low-frequency intercepts and do not prove a unique relaxation process.

No Kramers-Kronig validation, inductance correction, cable compensation, outlier rejection, smoothing or equivalent-circuit selection is performed.

## Equivalent-circuit fitting

Optional fitting dependencies are installed with \`pip install -e ".[eis]"\`. The first release supports only researcher-selected:

- \`randles_rc\`: Rs + (Rct parallel Cdl)
- \`randles_cpe\`: Rs + (Rct parallel CPE)

Example initial-guess JSON for Randles RC:

\`\`\`json
{"Rs": 5.0, "Rct": 40.0, "Cdl": 0.0002}
\`\`\`

\`\`\`bash
da-eis fit --input derived/eis/eis_spectrum.csv --output-dir results/eis_fit \\
  --circuit randles_rc --initial-guess-json metadata/randles_initial_guess.json
\`\`\`

The circuit topology and initial values must be chosen by the researcher. The fitter reports fitted parameters, approximate local-Jacobian standard errors, residuals and a complex RMSE. It does not establish topology uniqueness, parameter identifiability or physical validity. Inspect residual plots and perform independent validation before interpreting parameters.

## Not implemented

- Proprietary binary decoding, all vendor variants and multi-channel/batch acquisition.
- Kramers-Kronig/Lin-KK validation.
- Automated equivalent-circuit selection, distribution of relaxation times and Bayesian uncertainty.
- Area normalization, cell constant correction, cable/inductance compensation or automatic outlier rejection.

Gamry reference: https://www.gamry.com/application-notes/software-scripting/dta-file-type/
