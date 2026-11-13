# Optional OpenReadout integration

OpenReadout is an optional external CLI route for supported instrument-file families. The repository contains a wrapper, not the OpenReadout executable itself. The user/runtime must make the executable available on PATH or pass its explicit path. No installation or MCP server is started automatically.

## Wrapper

Python API:
- `run_openreadout(path, action="info", strict=False, timeout_seconds=120)`
- `run_openreadout_batch(paths, action="info", strict=False, timeout_seconds=600)`

Actions are restricted to `info`, `check`, `preview`, `trace`, `table`, `scans` and `spectrum`. Strict mode is limited to info/check. The wrapper uses argument arrays with `shell=False`, captures JSON or JSONL, retains stderr and non-zero exit codes, and reports per-file result-count mismatches.

Example:

```python
from data_analysis.openreadout import run_openreadout_batch

result = run_openreadout_batch(
    ["incoming/sample1.0", "incoming/sample2.0"],
    action="info",
)
if not result["ok"]:
    # Preserve failures and partial reports for an explicit next step.
    print(result["returncode"], result["parse_errors"], result["missing_reports"])
```

## Assurance boundary

Wrapper availability and wrapper unit tests are not proof that a specific instrument format/variant is decoded correctly. The exact variant remains candidate until representative files have been compared with trusted vendor exports or official fixtures. Preserve reader warnings, undecoded fields, calibration state and measurement metadata.

Do not route large parsed arrays into an LLM. Save numerical outputs as files and create compact evidence summaries for later scientific interpretation.


## Neware NDAX/NDC

Neware parsing is implemented in src/data_analysis/neware.py using the pinned OpenReadout Python package. See docs/neware_analysis.md for supported NDC versions and companion-file requirements.
