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

### 1.2 `canvas_clip_gate`

Every label-like artist must stay at least `pad_px` pixels inside all four
canvas edges. The default is 2 px, so a 1 px overflow fails.

- The margin is the smallest distance from the artist bbox to any canvas edge.
- The report records the minimum margin and the tightest artist.
- A fixed canvas plus `bbox_inches='tight'` are incompatible: tight cropping
  hides overflow instead of fixing it. Layout must be adjusted explicitly
  (margins, subplot spacing, font size, tick count).

### 1.3 `panel_label_consistency_gate`

Panel letters (`a`, `b`, `c`, …) must be placed by one rule, not by eye.

- Each letter must lie fully outside the top-left corner of its host axes
  (`inside_tol_px` permits a sub-pixel touch only).
- The offsets `(dx, dy)` measured from `(ax_bbox.x0, ax_bbox.y1)` must have a
  spread no larger than `tol_px` across the panels.
- A letter on a single-panel figure is a hard failure
  (`single_panel_has_letter`): it implies a sibling panel that does not exist.

### 1.4 `text_contrast_gate`

Text drawn inside an axes must remain legible over the rendered background.

- The background is captured from the canvas with the checked texts hidden,
  then WCAG 2.1 contrast is computed against every distinct underlying colour;
  the worst colour must reach `min_contrast` (default 4.5:1).
- Text overlapping a patch with `hatch` must carry a visible bbox backing with
  face alpha at least `min_hatch_backing_alpha` (default 0.7). Hatching alone
  cuts the glyphs and is reported as `missing_hatch_backing`.

## 2. Publication visual details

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

## 3. Pre-plot numerical and physical self-checks

These run before the figure is drawn. They protect against a plot that is
visually perfect and scientifically wrong.

### 3.1 Capacity ceiling and signed conservation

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

### 3.2 PDE sign and dimension gates

- A conservative diffusion discretisation must be an M-matrix: positive
  diagonal, non-positive nearest-neighbour off-diagonals
  (`m_matrix_sign_report`). A positive off-diagonal is local anti-diffusion.
- Every term of a discrete balance must carry the same physical unit. Print the
  unit of each term once and assert it; a factor `1000` (L ↔ m³) or a missing
  `delta` is invisible in a plot but changes the result by orders of magnitude.

### 3.3 Boundary and reaction gating

- When testing a transport mechanism, never pin the reacting boundary cell to
  its bulk value: a strong Dirichlet condition hides the boundary flux that the
  mechanism is supposed to change. Use a half-cell flux and check that the inner
  cell concentration is on the expected side of the bulk value.
- A pore-capacity gate multiplies only the forward (precipitation) term. The
  reverse (dissolution) term keeps its own solid-existence factor so that a
  sealed region can re-dissolve when it becomes undersaturated.
- Separate forward and reverse branches explicitly; one shared gate silently
  disables dissolution after clogging.

### 3.4 Parameter collinearity

- Any multi-parameter power-law fit (threshold and exponent, offset and slope)
  must be accompanied by a fixed-exponent control fit
  (`fixed_exponent_control`). If fixing the exponent moves the threshold by
  more than a few per cent, the parameters are collinear and the threshold is
  not independently interpretable.
- Report both fits, not only the better one.

## 4. Gate inventory

| Function | Purpose |
|---|---|
| `zero_overlap_gate` | label/label and label/data collisions |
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

## 5. Failure policy

Both visual gates are hard: a figure with a single collision or a 1 px overflow
is not exported. Numerical self-check failures block the figure and are
reported with the raw values, never rounded away. When a check cannot be run
because its input is unavailable, the figure is marked unresolved rather than
passed.
