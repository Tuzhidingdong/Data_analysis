# Data_analysis Agent Rules

## Mission
This repository defines a reusable, script-first scientific data ingestion and analysis Skill. Work only with researcher-supplied data and calculations that have already been performed. Do not invent measurements, run new experiments, or silently change the scientific meaning of a dataset.

## Non-negotiable execution rules
1. Use deterministic scripts for file discovery, hashing, copying, file-signature checks, parsing, conversions, numerical calculations, statistics, signal processing, fitting, plotting and mechanical validation whenever a reliable programmatic route exists.
2. Do not spend LLM tokens reading large numeric files, arrays, spectra, trajectories, image pixels or repetitive logs when a reader or script can extract them.
3. Before choosing a reader, inspect registries/formats.json and registries/readers.json. Prefer an installed, registered, validated reader. Use optional tools only when required; do not install a broad toolchain automatically.
4. Never guess binary layouts, instrument variants, units, axes, sample identities, calibration, replicate independence or experimental conditions. Use explicit unresolved/ambiguous states.
5. Preserve directly supplied files byte-for-byte in an immutable original_received area. Never overwrite, rename, normalize or resave a source artifact. For an explicit Data_manager Handoff v1.0.0, preserve upstream bytes in place and register only a read-only external reference after path, size and SHA-256 verification; never copy or mutate managed originals.
6. All parsed, converted, cleaned, fitted, filtered and plotted products are new derived artifacts. Record parent IDs, method, parameters, reader/software versions, timestamp, hashes and limitations.
7. A successful parse does not imply acceptable quality, analysis eligibility, scientific validity or manuscript inclusion.
8. Never delete or silently exclude bad, failed, duplicated, suspicious, outlier or unused data. Exclusion requires an author decision or a pre-approved documented study rule.
9. A cache hit is a performance optimization, not scientific validation or approval.
10. Do not invent missing values, fill silently, infer units from magnitude, or infer sample/replicate relationships from filenames alone.
11. LLM inputs should be compact evidence packages: tables of derived statistics, selected ranges, comparison matrices, warnings, artifact IDs and source locators. Keep large arrays outside the prompt.
12. LLMs may summarize patterns, compare conditions, explain plausible mechanisms, identify contradictions and suggest follow-up analyses. They must distinguish observation, calculation and interpretation, and state uncertainty.
13. Do not route ordinary file operations or deterministic processing through a model worker. If no parser exists, ask for a vendor-neutral export or a narrowly scoped parser-development task.
14. Research data, confidential documents and credentials do not belong in this framework repository.

## Publication figure and numerics gates

`docs/publication_figure_and_numerics_gates.md` is normative for every publication-level figure. The default pre- and post-render gate set is implemented in `data_analysis.figure_publication_gates` and exported from the `data_analysis` package:

- before drawing: signed net boundary flux (`signed_cumulative_flux`), analytic capacity ceiling (`capacity_upper_bound`, `capacity_gate`), diffusion-operator M-matrix signs (`m_matrix_sign_report`) and multi-parameter collinearity control (`fixed_exponent_control`);
- before drawing: `data_sanity_gate` rejects empty plot series and near-zero sign-flipping noise (declare intentional zero series explicitly with `allow_zero_keys`);
- after rendering, before export or handoff: `axes_bounds_gate`, `zero_overlap_gate`, `canvas_clip_gate` and `figure_text_integrity_gate`;
- for composite figures: use `panel_label_consistency_gate(homogeneous_grid=True)` for homogeneous grids and `palette_semantic_lock_gate` to preserve entity-color meaning across panels.

All post-render visual gates are hard: a single label collision or a 1 px canvas overflow blocks export. A numerical gate failure blocks the figure and is reported with the raw values. When an input is unavailable, mark the figure unresolved; never mark it passed, interpolate the missing value or round a result to fit.

## Intake order
1. Resolve the active project root from the user-selected workspace; never assume a fixed project path.
2. Inventory the complete requested scope and hash files before parsing.
3. Register source artifacts and retain directory, sidecar and duplicate relationships.
4. Classify format using content signatures plus the format registry. Extension-only results remain candidates.
5. Select an adapter only when tool and format capabilities match. Record confidence and assurance.
6. Parse into a structured dataset, retaining source locators and original values.
7. Validate schema, dimensions, axes, units, sample identity, conditions, replicates and metadata completeness.
8. Run only the requested or scientifically necessary deterministic analyses.
9. Produce an evidence package and ask the LLM for interpretation only when it adds value.
10. Deliver outputs, provenance, unresolved questions and the exact scope processed.

## Scientific interpretation boundaries
- Supplied observations: values directly decoded from supplied files.
- Derived results: deterministic outputs of declared operations.
- Literature facts: external claims with separate references.
- Interpretation: scientific explanation or hypothesis, not a measured value.
Never collapse these categories.

## Change and failure handling
- Reprocess only changed sources or explicitly invalidated outputs.
- Cache identity must include source hash, adapter/tool version, configuration and schema version.
- Stop ambiguous or corrupted parsing with a machine-readable status such as AMBIGUOUS_FORMAT, UNSUPPORTED_FORMAT, CORRUPT_INPUT, INSUFFICIENT_METADATA or AUTHOR_DECISION_REQUIRED.
- Preserve partial outputs, warnings and non-zero tool exit codes. Never report a partial parse as complete.

## Molecular structure figures

Use the shared `data_analysis.molecular_render` renderer for atomic/molecular structure diagrams. Keep the CPK palette and covalent-radius table domain-neutral; use MIC whenever a periodic cell is supplied, and never draw bonds beyond `max_bond_length`. Preserve the enforced bond < atom < label z-order, dark outlines for high-luminance atoms, and the returned `atom_color_key`/element metadata. Select multi-column `width_ratios` from projected structure bounds rather than equal-width defaults. Matplotlib and NumPy remain lazily imported.


## Figure/table handoff contract (mandatory)

When the requested figure and table set is complete, export
figure_table_contract.json with
data_analysis.figure_table_contract.build_figure_contract_entry and
export_figure_table_contract before handing work to a writing agent. Validate
it against schemas/figure_table_contract.schema.json. The contract is a
read-only writing-side input: do not ask writing agents to infer values from
pixels, alter asset paths, change panel/entity semantics, or regenerate source
numbers. Preserve each preflight state and SHA-256, use project-relative POSIX
paths, and pass molecular-render metadata through unchanged. Figure annotations
and exported tables must share format_shared_metric.


## Mechanism / atomic-figure visual script (mandatory)

Before drawing a mechanism schematic or atomic-structure illustration, first record:
(1) one-sentence core conclusion; (2) foreground focus assigned `primary` / `focus`;
(3) background-noise objects assigned `background` / `context`; and
(4) the selected layout template plus no more than five short labels, each at most
six words. Apply role-locked visual hierarchy and run the schematic clarity gate.
For complex large 3D systems, use an external 3D rendered backdrop with
`compose_structure_with_backdrop`; never pile 2D scatter points into a pseudo-3D scene.

## Figure text typography and publication hard gates

For all generated figures, use Sentence case for ordinary English axis labels,
titles and legend entries. Preserve recognized scientific notation and symbols
(\`pH\`, \`pKa\`, \`d-spacing\`, \`i-V\`, \`m/z\`, \`eV\`, Greek letters, numeric
starts and single-letter variables). Never ship replacement/question-mark
corruption or a missing font glyph. Unit exponents, ionic charges and chemical
formulae must use standard Matplotlib mathtext with braced superscripts or
subscripts (for example, \`$\\mathrm{mA\\ cm^{-2}}$\`,
\`$\\mathrm{Zn^{2+}}$\`, \`$\\mathrm{H_3PO_4}$\`). Do not use bare Unicode
sub/superscripts or unsupported macros such as \`\\text{}\`, \`\\AA\` and
\`\\degree\`. Run \`figure_text_integrity_gate\` through \`preflight_figure\`;
figure-specific exceptions must be explicit and narrowly scoped.
