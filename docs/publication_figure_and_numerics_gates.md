# Publication Figure Gates and Pre-Plot Numerical Self-Checks

Version: 1.0.0  
Status: normative for every publication figure produced by Data_analysis  
Implementation: `src/data_analysis/figure_publication_gates.py`

This standard covers the mechanical quality of a finished figure and the
numerical sanity of the data behind it. Scientific validity and provenance are
governed by `universal_academic_figure_standard.md`; journal-specific
typography is governed by `data_analysis_figure_style.md`.

## 1. The hard visual gates

Every exported figure is rendered once and checked in display coordinates.

### 1.1 `zero_overlap_gate`

No visible label-like artist may collide with another label-like artist or with
drawn data.

- Label-like artists: axis labels, tick labels, titles, annotations, legends
  and figure-level text.
- Data elements: line segments, scatter markers and bar rectangles.
- Line segments are tested by segment/rectangle intersection, not by their
  bounding boxes: a diagonal line's bbox covers the whole panel and would
  otherwise reject any text placed beside it.
- Any positive-area intersection fails the gate. The report lists the colliding
  pair with pixel bounding boxes so the layout can be fixed.

### 1.2 `axes_bounds_gate` and renderer-coordinate audit

After `fig.canvas.draw()`, collect visible Text, Annotation, Legend and InsetAxes
extents from the renderer in display-pixel coordinates. Axis titles, axis labels,
tick labels and deliberately external top-left panel letters are classified
separately; other in-axes text/annotations must remain inside their owning
`ax.bbox`. Any overflow is a hard failure with both artist and axes pixel
bounding boxes in the report. An inset legend is not exempt from this check.

### 1.3 `zero_overlap_gate` data-artist coverage

The collision inventory includes line segments, scatter markers, bar rectangles,
ErrorbarContainer cap lines and bar segments, and InsetAxes frames. Error-bar
segments are tested as rendered line geometry rather than omitted because they
are stored inside a container. Inset-frame intersections with labels, legends,
data or the parent axes frame are hard failures; reports identify both sides
and their pixel bounding boxes.

### 1.4 `figure_text_integrity_gate`, `data_sanity_gate` and semantic locks

Visible text is checked for unsubscripted common chemical formulae, ASCII A
used as an angstrom unit, code-style identifiers outside math mode, and legend
entries that have no matching visible data artist on the owning axes.
`allow_formulas` and `allow_identifiers` are explicit per-figure exceptions.
Pre-plot `data_sanity_gate` rejects empty series and high-frequency sign-flipping
values whose absolute range remains below the configured noise threshold;
known intentional zero series must be named in `allow_zero_keys`.

For composite figures, `panel_label_consistency_gate(homogeneous_grid=True)`
rejects an isolated panel letter in an otherwise homogeneous one-theme grid.
`palette_semantic_lock_gate` prevents an entity's color from being reassigned
to a different entity in another panel.

### 1.5 `canvas_clip_gate`

Every label-like artist must stay at least `pad_px` pixels inside all four
canvas edges. The default is 2 px, so a 1 px overflow fails.

- The margin is the smallest distance from the artist bbox to any canvas edge.
- The report records the minimum margin and the tightest artist.
- A fixed canvas plus `bbox_inches='tight'` are incompatible: tight cropping
  hides overflow instead of fixing it. Layout must be adjusted explicitly
  (margins, subplot spacing, font size, tick count).

### 1.6 `panel_label_consistency_gate`

Panel letters (`a`, `b`, `c`, …) must be placed by one rule, not by eye.

- Each letter must lie fully outside the top-left corner of its host axes
  (`inside_tol_px` permits a sub-pixel touch only).
- The offsets `(dx, dy)` measured from `(ax_bbox.x0, ax_bbox.y1)` must have a
  spread no larger than `tol_px` across the panels.
- A letter on a single-panel figure is a hard failure
  (`single_panel_has_letter`): it implies a sibling panel that does not exist.

### 1.7 `text_contrast_gate`

Text drawn inside an axes must remain legible over the rendered background.

- The background is captured from the canvas with the checked texts hidden,
  then WCAG 2.1 contrast is computed against every distinct underlying colour;
  the worst colour must reach `min_contrast` (default 4.5:1).
- Text overlapping a patch with `hatch` must carry a visible bbox backing with
  face alpha at least `min_hatch_backing_alpha` (default 0.7). Hatching alone
  cuts the glyphs and is reported as `missing_hatch_backing`.

## 2. Molecular structure rendering

Use data_analysis.molecular_render for reusable 2D atom/bond diagrams and vector overlays on external 3D renders.

- The default palette="cpk" preserves established CPK colors and compatibility; palette="academic" selects a muted publication palette. Hydrogen stays white with a dark outline in either palette.
- depth_sort=True applies a painter's algorithm using the coordinate normal to the selected projection (for example, y for the xz view), drawing far atoms and bonds before near ones. The bond/atom/label z-order contract remains strict. Optional depth_cueing=True adds restrained distance-dependent fading and size attenuation.
- Supplying focus_indices promotes those atoms to the foreground. Other atoms and bonds between two context atoms are reduced in opacity, size and saturation. Returned metadata records focus_count, context_count and has_visual_hierarchy.
- clean_frame=True removes spines and ticks; scale_bar_angstrom adds a dimensioned lower-right scale bar.
- draw_interaction_bond, draw_focus_halo and draw_curved_transfer_arrow provide reusable forming/breaking/hydrogen-bond, active-centre halo and transfer-arrow annotations. Text annotations carry a light backing for contrast.
- compose_structure_with_backdrop places a PNG rendered externally beneath vector element legends and an optional scale-bar label. Its entity_colors, atom_color_key and atom_legend_panel fields can be passed directly to build_figure_contract_entry; backdrop_path is retained as provenance metadata.

Record the returned atom_color_key and element list with figure metadata. Use compute_projection_width_ratios to size multi-structure columns from projected geometric aspect ratios; min_ratio is a hard lower bound.

## 3. Publication visual details

| Rule | Reason |
|---|---|
| Export 600 DPI PNG plus an editable SVG | raster for review, vector for production |
| No panel letter on a single-panel figure | the letter implies a missing sibling panel |
| Ratios carry no `+` sign (`53×`, never `+53×`) | the sign implies a signed quantity |
| No code-style exponents (`1.5e-08`) in axis labels, ticks or annotations | use `1.5 × 10⁻⁸` |
| Use U+2212 for a negative value and proper subscripts | a hyphen is not a minus sign |
| Text over hatching gets a semi-transparent solid backing | the hatch must not cut the glyphs |
| A column annotation is centred over its target column | left-aligned notes are read as belonging to the wrong column |
| A spatial profile reaches the domain boundary | append the face value of the last cell; a stopping curve is a gap, not a depth profile |

## 4. Pre-plot numerical and physical self-checks

These run before the figure is drawn. They protect against a plot that is
visually perfect and scientifically wrong.

### 4.1 Capacity ceiling and signed conservation

- Hand-check an analytic storage ceiling before trusting any cumulative total.
  For a filling layer the ceiling is
  `delta_end * (phi_0 - phi_min) / molar_volume + liquid_content` in matching
  SI units (`capacity_upper_bound`, `capacity_gate`).
- A cumulative boundary quantity must integrate the **signed** net boundary
  flux. `signed_cumulative_flux(dt, flux)` returns `-sum(dt * flux)` for an
  outward-positive flux; integrating `|J|` first invents uptake whenever the
  boundary alternates between inflow and outflow.
- A total above the analytic ceiling is a hard failure: check units, sign
  convention and whether a source term is non-conservative.

### 4.2 PDE sign and dimension gates

- A conservative diffusion discretisation must be an M-matrix: positive
  diagonal, non-positive nearest-neighbour off-diagonals
  (`m_matrix_sign_report`). A positive off-diagonal is local anti-diffusion.
- Every term of a discrete balance must carry the same physical unit. Print the
  unit of each term once and assert it; a factor `1000` (L ↔ m³) or a missing
  `delta` is invisible in a plot but changes the result by orders of magnitude.

### 4.3 Boundary and reaction gating

- When testing a transport mechanism, never pin the reacting boundary cell to
  its bulk value: a strong Dirichlet condition hides the boundary flux that the
  mechanism is supposed to change. Use a half-cell flux and check that the inner
  cell concentration is on the expected side of the bulk value.
- A pore-capacity gate multiplies only the forward (precipitation) term. The
  reverse (dissolution) term keeps its own solid-existence factor so that a
  sealed region can re-dissolve when it becomes undersaturated.
- Separate forward and reverse branches explicitly; one shared gate silently
  disables dissolution after clogging.

### 4.4 Parameter collinearity

- Any multi-parameter power-law fit (threshold and exponent, offset and slope)
  must be accompanied by a fixed-exponent control fit
  (`fixed_exponent_control`). If fixing the exponent moves the threshold by
  more than a few per cent, the parameters are collinear and the threshold is
  not independently interpretable.
- Report both fits, not only the better one.

## 5. Gate inventory

| Function | Purpose |
|---|---|
| `zero_overlap_gate` | label/label and label/data collisions, including error bars and inset frames |\n| `axes_bounds_gate` | non-axis text/annotation containment within its owning axes |\n| `figure_text_integrity_gate` | chemistry/unit/code formatting and ghost-legend checks |\n| `data_sanity_gate` | empty-series and near-zero oscillatory-noise checks |\n| `palette_semantic_lock_gate` | stable entity-to-color semantics across panels |
| `canvas_clip_gate` | 2 px containment of every label-like artist |
| `panel_label_consistency_gate` | top-left outside placement and uniform offsets of panel letters |
| `text_contrast_gate` | WCAG 2.1 contrast over the rendered background and hatch backing |
| `signed_cumulative_flux` | signed net boundary integral |
| `capacity_upper_bound` | analytic storage ceiling |
| `capacity_gate` | cumulative total versus the ceiling |
| `m_matrix_sign_report` | diffusion-operator sign check |
| `fit_percolation_law` | bounded power-law fit, optional fixed exponent |
| `fixed_exponent_control` | collinearity of threshold and exponent |
| `close_profile_to_boundary` | append the domain-end point to a profile |

## 6. Failure policy

Both visual gates are hard: a figure with a single collision or a 1 px overflow
is not exported. Numerical self-check failures block the figure and are
reported with the raw values, never rounded away. When a check cannot be run
because its input is unavailable, the figure is marked unresolved rather than
passed.


## 7. Cross-repository figure/table writing contract (v1.0.0)

After figure and table production is complete and the final preflight reports are
available, **export figure_table_contract.json before manuscript handoff**.
Use data_analysis.figure_table_contract.build_figure_contract_entry for every
figure and export_figure_table_contract once for the complete figure/table set.
The contract is a read-only input for the writing side: writing agents may read
the paths, panel/entity metadata, displayed values, preflight state and hashes,
but must not rewrite, reinterpret or regenerate scientific values from figure
pixels.

- The v1.0.0 top-level structure is exactly schema_version, figures, tables
  and counts; validate against schemas/figure_table_contract.schema.json.
- Every figure entry records preflight_passed and a canonical-JSON
  preflight_sha256. FAIL remains explicitly false; WARN is recorded as no hard
  preflight failure. Unknown states are rejected.
- Store asset paths as project-relative POSIX paths. Windows separators and
  drive prefixes are normalised before export.
- For molecular diagrams, pass the metadata returned by render_atomic_structure
  through entity_colors; preserve its atom_color_key and legend panel association.
- Use format_shared_metric for both in-figure numeric annotations and table
  exports. It applies decimal half-up rounding so the same source value is not
  displayed differently in the figure and table.
- Supply SI figure/table totals through si_counts. The resulting contract is
  UTF-8 JSON with a terminal newline and is written atomically.


## Mechanism schematic and ToC visual-script standard

Before rendering any mechanism schematic or atomic-structure illustration, write a
four-item visual script and keep it with the figure plan:

1. **Core conclusion:** one sentence stating the single conclusion the image must communicate.
2. **Foreground focus:** name the dominant actor(s), explicitly assigned the `primary` / `focus` role.
3. **Background context:** name what must be visually de-emphasized, explicitly assigned the `background` / `context` role.
4. **Layout and labels:** select one mechanism template and list no more than five short labels; each label is at most six words.

Use the role-locked templates in `data_analysis.mechanism_schematic`: contrast panel,
pathway flow, interface cross-section, or cycle diagram. Keep supporting context low
saturation and preserve at least 30% high-luminance whitespace. Run
`schematic_clarity_gate` through `preflight_figure(..., figure_kind="schematic")`
or `figure_kind="toc"`; ordinary data figures retain the default `figure_kind="data"`.

For complex, large 3D systems, prefer an externally rendered, high-quality 3D
backdrop combined with `compose_structure_with_backdrop`. Do not approximate a
large 3D system by piling up 2D scatter points.

## 1.8 Figure text typography and glyph integrity

The `figure_text_integrity_gate` is a hard publication gate, also run by
`preflight_figure()`. It retains the existing chemistry, ASCII-A, code-identifier
and ghost-legend checks, and additionally enforces:

- Sentence case for ordinary English axis labels, titles, side titles and legend
  entries. It skips numerical tick labels, panel letters, mathtext and recognized
  scientific tokens/variables such as `pH`, `pKa`, `d-spacing`, `i-V`,
  `m/z`, `eV`, `g(r)`, `c/c_0`, `ln(...)`, Greek-letter starts,
  numeric starts and single-letter physical variables.
- No Unicode replacement character, unexpected replacement-like question mark,
  or control character in visible text.
- Every character in ordinary text must exist in the actual font selected by
  `font_manager.findfont(artist.get_fontproperties())`; missing glyphs are
  reported with the character and its `U+XXXX` code point.
- Unit powers, ionic charges and carets must be typeset as superscripts inside
  mathtext, not as plain-text strings such as `g-1`, `cm-2`, `m2/g`,
  `Zn2+` or `10^-3`.
- Mathtext must have paired dollar delimiters, braced multi-character
  subscripts/superscripts and Matplotlib-supported macros. In particular,
  `\text{}`, `\AA` and `\degree` are not accepted.

Use standard Matplotlib mathtext such as
`$\mathrm{mA\ cm^{-2}}$`, `$\mathrm{Zn^{2+}}$` and
`$E_{\mathrm{ads}}$`. The style profile sets
`mathtext.fallback="stixsans"` while retaining Arial/Liberation Sans as the
primary sans-serif family. A figure-specific exception must be supplied
explicitly through the gate's `allow_*` parameters or
`preflight_figure(text_integrity_options=...)`; do not suppress a class of
errors globally.


## 1.9 Data-figure legend and footer-text integrity

Data figures must identify plotted series, entities and conditions with a real
Matplotlib legend created by `ax.legend()` or `fig.legend()`. A shared legend
may be placed outside the axes along the top edge, including a horizontal
multi-column layout, when that improves panel readability.

Do not replace a legend with explanatory prose at the bottom of the canvas.
Do not stack multiline footer notes, repeat the figure caption inside the image,
or use color narration such as `Blue: ...; red: ...` as a pseudo-legend.
The hard `figure_footer_text_dump` check rejects any figure-level text block
over 15 words and color-narrated pseudo-legends; it also checks axes text whose
anchor lies below every visible main axes.

The text-integrity gate also rejects code-style scientific notation such as
`4.4e-16` and internal pipeline placeholders such as `<NA>`, `NaN`,
`None`, `v1`/`v2`, `w5 prior`, `PASS` and `drop study`. Express numeric
powers with Matplotlib mathtext, for example `$4.4 \\times 10^{-16}$`.
Use `allow_identifiers` only for a narrow, figure-specific exception that is
scientifically justified; it must not become a global bypass.
