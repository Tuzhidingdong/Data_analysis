# Battery cycling analysis adapter

## Scope

The first battery adapter operates on an already parsed, normalized delimited table. It does not claim to decode Neware, LAND, Arbin, MACCOR, BioLogic or Gamry binary/project formats. Those remain separate reader adapters.

Supported input model: one row per recorded step/time point, with explicit cycle ID, charge/discharge mode label and a capacity value that is cumulative within the declared segment.

## Endpoint rule

For each (cycle, direction, segment), the adapter takes the capacity from the final physical row in the input file's order. It does not use the maximum value, sort by time, integrate current, or backfill a missing endpoint. If a segment column is supplied, summing segment endpoints requires the explicit `segments_additive=True` declaration. This protects against silently adding segments that are actually cumulative or otherwise non-additive.

When no segment column is supplied, the input must represent one cumulative capacity stream per cycle and direction. If the instrument export resets capacity across multiple charge/discharge substeps, provide a segment column and verify additivity.

## Example

```bash
da-battery-metrics --input project/data/derived/cycling/table.csv \
  --output-dir project/results/battery_metrics \
  --cycle-column "Cycle" --mode-column "Step Type" \
  --capacity-column "Capacity" --capacity-unit mAh \
  --charge-labels "CC Charge,CV Charge,Charge" \
  --discharge-labels "CC Discharge,Discharge"
```

The mode labels are explicit user mappings. Unmapped modes such as Rest are counted and reported; `--strict-modes` can make them fatal.

## Outputs

- `segment_endpoints.csv`: final endpoint selected for each segment, including source row number and original capacity/energy text.
- `cycle_metrics.csv`: charge/discharge capacities, coulombic efficiency and optional energy efficiency by cycle.
- `battery_metrics.json`: input hash, artifact reference, configuration, counts, warnings, flags, calculations and limitations.

Capacities are normalized to mAh and energy to mWh. No automatic unit inference is performed. Missing charge/discharge endpoints yield null efficiency, never an estimated value. Coulombic efficiency above 100% is flagged, not clipped or silently rejected.

## Not yet supported

- Direct decoding of vendor-specific binary/project formats.
- Current-time integration and time-series capacity reconstruction.
- Automatic step taxonomy inference and multi-step sequence interpretation.
- Voltage-window, rate-capability, retention and cycle-segmentation inference.
- Equivalent-circuit fitting for EIS.
- Independent-replicate statistics and cell-to-cell uncertainty.

These require additional, separate and tested analysis operations.


## Neware raw NDC data

See [Neware NDAX/NDC reader](neware_analysis.md) for pinned OpenReadout installation, supported versions, companion requirements and integrity checks. Do not interpret missing logged-only capacity values as zero.
