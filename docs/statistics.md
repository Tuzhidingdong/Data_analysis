# Descriptive statistics adapter

`da-describe` calculates streaming descriptive statistics for explicitly selected numeric columns and groups. It is a deterministic operation and does not call an LLM.

## Example

```bash
da-describe --input project/data/derived/measurements/table.csv \
  --output-dir project/results/statistics \
  --value-columns "capacity,conductivity" \
  --group-columns "condition,temperature" \
  --replicate-column replicate_id --replicate-kind independent \
  --units-json project/metadata/units.json
```

If independent experimental replicates have not been established, omit `--replicate-kind independent` or declare `technical`. The default is `unknown`; row-level values are not silently treated as independent replicates.

## Outputs

- `descriptive_statistics.csv`: one row per group and variable.
- `statistics_summary.json`: source hash, grouping, units, observation-level summaries, replicate-level summaries where explicitly authorized, and warnings.

The implementation uses Welford's streaming algorithm for means and sample variances. It reports count, missing/invalid values, mean, sample standard deviation, standard error, minimum and maximum. It does not currently perform hypothesis tests, confidence intervals, multiple-comparison correction, outlier exclusions or distribution fitting.

## Replicate policy

Observation-level summaries describe rows. If the user explicitly declares a replicate column to represent independent experimental units, the adapter first calculates a mean within each replicate and then summarizes those replicate means. This is an explicit data-design declaration, not an inferred fact. Technical or unknown replicate IDs are counted but never promoted to independent n.
