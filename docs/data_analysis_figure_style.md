# Data_analysis Figure Style

Version: 1.0.0  
Profile: configs/figure_styles/default_v1.json

This is the executable visual profile for plots produced by Data_analysis. It borrows the physical-layout, typography, raster-resolution, and preflight discipline of Photoshop_agents while keeping Matplotlib output native and deterministic. It is not a journal-specific profile.

## 1. Physical canvas

Default reference widths:
- one-third column: 5.5 cm;
- single column: 8.5 cm;
- intermediate width: 12.0 cm;
- double column: 17.6 cm.

Domain presets choose the height according to data density and panel count. The canvas frame is immutable after figure creation. Layout engines may reposition or shrink Axes inside the frame, but may not change the exported physical width or height.

bbox_inches="tight" is prohibited for standard exports. Every saved file is checked against the configured physical dimensions, with a maximum raster-size deviation of ±0.05 cm. Constrained layout is required, followed by layout-overflow and minimum-Axes-area checks. If labels cannot fit, the result must warn or fail; the renderer must not silently enlarge or crop the canvas.

## 2. Typography

- Preferred typeface: Arial.
- Explicitly authorized metric-compatible alternative: Liberation Sans. The actual resolved font path and family must be recorded.
- Axis labels, tick labels, legends, and ordinary annotations: 7 pt, black.
- Panel labels: Arial Bold, 10–12 pt (11 pt project default).
- Math text uses the same custom sans-serif family as ordinary text; do not permit an unnoticed DejaVu/Computer Modern substitution.
- PDF embeds TrueType fonts (pdf.fonttype=42); SVG retains editable text nodes (svg.fonttype=none).
- A missing authorized font is a hard error. Matplotlib's default font fallback is not accepted.

The resolved font must be present in the Manifest. A downstream workstation still needs that font installed to edit text consistently.

## 3. Lines, markers, axes, and colour

- White background; black axis and text elements.
- Default line width 0.8 pt, axis/tick line width 0.6 pt, marker size 3 pt.
- No chart title inside a figure by default; use the manuscript caption for the title.
- Grid lines off by default. A subtle grid may be enabled by an explicit plot preset.
- Use the categorical, sequential, or diverging palette appropriate to the data type. Avoid rainbow/jet and low-contrast yellow-on-white combinations.
- Sample colour is keyed to stable sample_id, not series order. One palette_registry.json is maintained per Analysis Run; an existing sample keeps its colour when other series are added or omitted.

## 4. Legend contract

legend_mode is one of:
- inside: show a figure-local legend when the plot is intended to stand alone;
- none: omit the legend for multi-panel composition;
- standalone: export a separate SVG legend asset in draft mode, or PDF + SVG in publication mode, for Photoshop_agents to compose with panels.

The mode is stored in the Plot Plan and Manifest. Repeated panel legends should be suppressed when a shared legend is supplied.

## 5. Export profiles

### Draft

Default for exploration, analysis iterations, and Agent debugging:
- 300 DPI PNG preview only;
- complete Manifest and Preflight report saved beside the image;
- no unnecessary PDF/SVG/TIFF rendering.

### Publication

Explicitly requested for handoff to Photoshop_agents or manuscript production:
- vector PDF and SVG;
- 600 DPI RGB TIFF with LZW compression;
- PNG preview/export;
- all dimensions, raster pixel counts, DPI/effective PPI, compression, font configuration, and SHA-256 hashes are verified.

Raster PPI is evaluated at final physical placement. Changing DPI metadata or upsampling pixels does not create real image detail. Native vector charts should remain vector through the handoff whenever possible.

## 6. Preflight

Preflight runs after a real canvas draw and after export. It checks:
- authorized font resolution and math-text configuration;
- immutable physical canvas and no tight-crop export;
- rendered text/decorations staying within the canvas;
- usable Axes area after constrained layout;
- non-empty axis quantity/unit metadata;
- output existence and SHA-256, actual PNG/TIFF pixels, physical-size error, effective PPI, and TIFF LZW tag;
- legend/annotation overlap with the actual rendered line path. An overlap exceeding 5% of a series' rendered path length is WARN.

A geometry warning is evidence for review, not permission for an Agent to change scientific layout silently. Automatic changes to axis ranges, data, curve order, or scientific annotations are prohibited.

## 7. Agent-facing output and run determinism

Full Manifest and Preflight JSON files stay on disk. The operation response contains only figure ID, overall status, preview path, Manifest/report paths, and FAIL/WARN/NEEDS_AUTHOR_INPUT deltas. A clean run returns an empty issue list.

Domain presets supply standard semantics so the Agent normally passes only dataset/sample selectors and optional overlays. The preset fills in verified column names, units, axis meanings, transformations, labels, and error-bar policy. Custom Plot Plans are required only for genuinely custom figures.

## 8. Photoshop_agents handoff

Data_analysis owns scientific data selection, transformations, plotting, axes, series and native vector/raster export. Photoshop_agents owns multi-panel composition, panel labels, verified scale bars, PSD editability, and final layout preflight. Neither library imports the other's runtime. Both exchange image/vector assets, stable IDs, and provenance metadata.
