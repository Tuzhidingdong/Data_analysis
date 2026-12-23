# Data_analysis Figure Style

Version: 1.0.2  
Profile: configs/figure_styles/default_v1.json

This is the executable visual profile for plots produced by Data_analysis. It borrows the physical-layout, typography, raster-resolution, and preflight discipline of Photoshop_agents while keeping Matplotlib output native and deterministic. It is not a journal-specific profile.

## 1. Physical canvas

Reference widths are defined against a 17.6 cm full-page/double-column canvas:
- one-third width: 5.5 cm;
- half width (single-column): 8.5 cm;
- intermediate width: 12.0 cm;
- full width (double-column): 17.6 cm.

The profile default is half width, not full width. New plots should normally call `resolve_figure_width(profile, width_class="auto", ...)` and record the returned `width_class`, `width_cm` and `selection_reason` in the Plot Plan and Manifest. Never hard-code 17.6 cm as a universal default.

Automatic selection is content-aware:
- one-third width for one compact panel, at most two series, short axis labels and no annotations or inside legend;
- half width for routine figures with at most four series and up to two panels;
- full width only when series count, panel count, long labels, dense legends or annotations exceed the half-width limits.
- intermediate width remains available when explicitly requested.

Raw data-point count alone must never enlarge a figure; thousands of points in one curve do not justify full width. Width can always be explicitly selected when the scientific composition requires it. `create_fixed_figure(width_cm, height_cm, profile)` converts centimetres to Matplotlib inches using `cm / 2.54`. The canvas frame is immutable after creation. Layout engines may reposition or shrink Axes inside the frame, but may not change the exported physical width or height.

bbox_inches="tight" is prohibited for standard exports. Every saved file is checked against the configured physical dimensions, with a maximum raster-size deviation of ±0.05 cm. Constrained layout is required, followed by layout-overflow and minimum-Axes-area checks. If labels cannot fit, the result must warn or fail; the renderer must not silently enlarge or crop the canvas.

## 2. Axis quantities and units

- Render a unit only when the quantity has a real display unit.
- Dimensionless units may remain recorded in metadata as `-`, `1` or `dimensionless`, but must not be printed as `(-)`, `(1)` or `(dimensionless)`.
- Use `format_axis_label` or `apply_axis_metadata` from the shared figure helpers. For example, render `Cycle`, not `Cycle (-)`; render `Voltage (V)` and `Capacity (mAh)`.
- Percent is displayed as `(%)`; it is not replaced with a dash.
- Dynamic and static Preflight fail when a dimensionless placeholder is visible on an axis.

## 3. Typography

- Preferred typeface: Arial.
- Explicitly authorized metric-compatible alternative: Liberation Sans. The actual resolved font path and family must be recorded.
- Axis labels, tick labels, legends, and ordinary annotations: 7 pt, black.
- Panel labels: Arial Bold, 10–12 pt (11 pt project default).
- Math text uses the same custom sans-serif family as ordinary text, with `mathtext.fallback="stixsans"` as the sans-serif fallback for missing mathematical glyphs; do not permit an unnoticed DejaVu/Computer Modern substitution.
- Prefer standard Matplotlib mathtext for subscripts, superscripts, and units (for example, `$\mathrm{mA\ cm^{-2}}# Data_analysis Figure Style

Version: 1.0.2  
Profile: configs/figure_styles/default_v1.json

This is the executable visual profile for plots produced by Data_analysis. It borrows the physical-layout, typography, raster-resolution, and preflight discipline of Photoshop_agents while keeping Matplotlib output native and deterministic. It is not a journal-specific profile.

## 1. Physical canvas

Reference widths are defined against a 17.6 cm full-page/double-column canvas:
- one-third width: 5.5 cm;
- half width (single-column): 8.5 cm;
- intermediate width: 12.0 cm;
- full width (double-column): 17.6 cm.

The profile default is half width, not full width. New plots should normally call `resolve_figure_width(profile, width_class="auto", ...)` and record the returned `width_class`, `width_cm` and `selection_reason` in the Plot Plan and Manifest. Never hard-code 17.6 cm as a universal default.

Automatic selection is content-aware:
- one-third width for one compact panel, at most two series, short axis labels and no annotations or inside legend;
- half width for routine figures with at most four series and up to two panels;
- full width only when series count, panel count, long labels, dense legends or annotations exceed the half-width limits.
- intermediate width remains available when explicitly requested.

Raw data-point count alone must never enlarge a figure; thousands of points in one curve do not justify full width. Width can always be explicitly selected when the scientific composition requires it. `create_fixed_figure(width_cm, height_cm, profile)` converts centimetres to Matplotlib inches using `cm / 2.54`. The canvas frame is immutable after creation. Layout engines may reposition or shrink Axes inside the frame, but may not change the exported physical width or height.

bbox_inches="tight" is prohibited for standard exports. Every saved file is checked against the configured physical dimensions, with a maximum raster-size deviation of ±0.05 cm. Constrained layout is required, followed by layout-overflow and minimum-Axes-area checks. If labels cannot fit, the result must warn or fail; the renderer must not silently enlarge or crop the canvas.

## 2. Axis quantities and units

- Render a unit only when the quantity has a real display unit.
- Dimensionless units may remain recorded in metadata as `-`, `1` or `dimensionless`, but must not be printed as `(-)`, `(1)` or `(dimensionless)`.
- Use `format_axis_label` or `apply_axis_metadata` from the shared figure helpers. For example, render `Cycle`, not `Cycle (-)`; render `Voltage (V)` and `Capacity (mAh)`.
- Percent is displayed as `(%)`; it is not replaced with a dash.
- Dynamic and static Preflight fail when a dimensionless placeholder is visible on an axis.

## 3. Typography

- Preferred typeface: Arial.
- Explicitly authorized metric-compatible alternative: Liberation Sans. The actual resolved font path and family must be recorded.
- Axis labels, tick labels, legends, and ordinary annotations: 7 pt, black.
- Panel labels: Arial Bold, 10–12 pt (11 pt project default).
 and `$\mathrm{H_3PO_4}# Data_analysis Figure Style

Version: 1.0.2  
Profile: configs/figure_styles/default_v1.json

This is the executable visual profile for plots produced by Data_analysis. It borrows the physical-layout, typography, raster-resolution, and preflight discipline of Photoshop_agents while keeping Matplotlib output native and deterministic. It is not a journal-specific profile.

## 1. Physical canvas

Reference widths are defined against a 17.6 cm full-page/double-column canvas:
- one-third width: 5.5 cm;
- half width (single-column): 8.5 cm;
- intermediate width: 12.0 cm;
- full width (double-column): 17.6 cm.

The profile default is half width, not full width. New plots should normally call `resolve_figure_width(profile, width_class="auto", ...)` and record the returned `width_class`, `width_cm` and `selection_reason` in the Plot Plan and Manifest. Never hard-code 17.6 cm as a universal default.

Automatic selection is content-aware:
- one-third width for one compact panel, at most two series, short axis labels and no annotations or inside legend;
- half width for routine figures with at most four series and up to two panels;
- full width only when series count, panel count, long labels, dense legends or annotations exceed the half-width limits.
- intermediate width remains available when explicitly requested.

Raw data-point count alone must never enlarge a figure; thousands of points in one curve do not justify full width. Width can always be explicitly selected when the scientific composition requires it. `create_fixed_figure(width_cm, height_cm, profile)` converts centimetres to Matplotlib inches using `cm / 2.54`. The canvas frame is immutable after creation. Layout engines may reposition or shrink Axes inside the frame, but may not change the exported physical width or height.

bbox_inches="tight" is prohibited for standard exports. Every saved file is checked against the configured physical dimensions, with a maximum raster-size deviation of ±0.05 cm. Constrained layout is required, followed by layout-overflow and minimum-Axes-area checks. If labels cannot fit, the result must warn or fail; the renderer must not silently enlarge or crop the canvas.

## 2. Axis quantities and units

- Render a unit only when the quantity has a real display unit.
- Dimensionless units may remain recorded in metadata as `-`, `1` or `dimensionless`, but must not be printed as `(-)`, `(1)` or `(dimensionless)`.
- Use `format_axis_label` or `apply_axis_metadata` from the shared figure helpers. For example, render `Cycle`, not `Cycle (-)`; render `Voltage (V)` and `Capacity (mAh)`.
- Percent is displayed as `(%)`; it is not replaced with a dash.
- Dynamic and static Preflight fail when a dimensionless placeholder is visible on an axis.

## 3. Typography

- Preferred typeface: Arial.
- Explicitly authorized metric-compatible alternative: Liberation Sans. The actual resolved font path and family must be recorded.
- Axis labels, tick labels, legends, and ordinary annotations: 7 pt, black.
- Panel labels: Arial Bold, 10–12 pt (11 pt project default).
). Avoid bare Unicode subscript/superscript characters, which may be absent from an otherwise authorized sans-serif font.
- SVG retains editable text nodes (svg.fonttype=none); TIFF is exported as RGB with an embedded sRGB ICC profile.
- A missing authorized font is a hard error. Matplotlib's default font fallback is not accepted.

The resolved font must be present in the Manifest. A downstream workstation still needs that font installed to edit text consistently.

## 4. Lines, markers, axes, and colour

- White background; black axis and text elements.
- Default line width 0.8 pt, axis/tick line width 0.6 pt, marker size 3 pt.
- No chart title inside a figure by default; use the manuscript caption for the title.
- Grid lines off by default. A subtle grid may be enabled by an explicit plot preset.
- Use the categorical, sequential, or diverging palette appropriate to the data type. Avoid rainbow/jet and low-contrast yellow-on-white combinations.
- Sample colour is keyed to stable sample_id, not series order. One palette_registry.json is maintained per Analysis Run; an existing sample keeps its colour when other series are added or omitted.

## 5. Legend contract

legend_mode is one of:
- inside: show a figure-local legend when the plot is intended to stand alone;
- none: omit the legend for multi-panel composition;
- standalone: export a separate TIFF + SVG legend asset in either mode for Photoshop_agents to compose with panels.

The mode is stored in the Plot Plan and Manifest. Repeated panel legends should be suppressed when a shared legend is supplied.

## 6. Export profiles

### Draft

Default for exploration, analysis iterations, and Agent debugging:
- 300 DPI RGB TIFF plus SVG;
- complete Manifest and Preflight report saved beside the figure;
- no additional PDF or PNG files.

### Publication

Explicitly requested for handoff to Photoshop_agents or manuscript production:
- SVG vector artwork with editable text;
- 600 DPI RGB TIFF with sRGB ICC profile and LZW compression;
- no additional PDF or PNG files;
- dimensions, raster pixel grid, DPI metadata, TIFF compression, font configuration, and SHA-256 hashes are verified.

Raster resolution is checked against both the embedded DPI metadata and the exact integer pixel grid expected from the requested physical canvas and target DPI. Sub-pixel rounding of the canvas-to-pixel conversion is accepted; a lower pixel grid or lower DPI metadata still fails. Raster PPI is evaluated at final physical placement. Changing DPI metadata or upsampling pixels does not create real image detail. Native vector charts should remain vector through the handoff whenever possible.

## 7. Preflight

Preflight runs after a real canvas draw and after export. It checks:
- authorized font resolution and math-text configuration;
- immutable physical canvas and no tight-crop export;
- rendered text/decorations staying within the canvas;
- usable Axes area after constrained layout;
- non-empty axis quantity/unit metadata;
- exactly one TIFF and one SVG, output hashes, TIFF pixels/physical size/DPI/ICC/RGB/LZW, SVG text and vector content;
- legend/annotation overlap with the actual rendered line path. An overlap exceeding 5% of a series' rendered path length is WARN.

A geometry warning is evidence for review, not permission for an Agent to change scientific layout silently. Automatic changes to axis ranges, data, curve order, or scientific annotations are prohibited.

## 8. Agent-facing output and run determinism

Full Manifest and Preflight JSON files stay on disk. The operation response contains only figure ID, overall status, TIFF preview path, Manifest/report paths, and FAIL/WARN/NEEDS_AUTHOR_INPUT deltas. A clean run returns an empty issue list.

Domain presets supply standard semantics so the Agent normally passes only dataset/sample selectors and optional overlays. The preset fills in verified column names, units, axis meanings, transformations, labels, and error-bar policy. Custom Plot Plans are required only for genuinely custom figures.

## 9. Photoshop_agents handoff

Data_analysis owns scientific data selection, transformations, plotting, axes, series and native vector/raster export. Photoshop_agents owns multi-panel composition, panel labels, verified scale bars, PSD editability, and final layout preflight. Neither library imports the other's runtime. Both exchange image/vector assets, stable IDs, and provenance metadata.
