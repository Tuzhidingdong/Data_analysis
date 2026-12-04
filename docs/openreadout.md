# OpenReadout integrations

The repository supports two distinct OpenReadout routes. Choose the route by the required output and the installed reader API; neither route makes an unvalidated vendor variant scientifically accepted.

## XRD Python API adapter

The XRD adapter uses the official OpenReadout **Python package** directly. It does not require a separate `openreadout.exe` command, vendor GUI, Java runtime, or manually installed Rust toolchain.

Install the optional dependency:

```powershell
python -m pip install -e ".[xrd-vendor]"
```

Direct API example:

```python
import openreadout

metadata = openreadout.info("sample.raw", view="full")
with openreadout.File("sample.raw") as reader:
    print(reader.format)
    for trace_index, trace in enumerate(reader.traces):
        values = reader.read_trace(trace_index)  # channels × samples
        print(trace["name"], values.shape)
```

The XRD adapter consumes `openreadout.info(path, view="full")`, `File.traces`, `File.read_trace()` and trace-axis metadata. It writes normalized per-scan CSV files and `xrd_scans.json`; all returned trace channels are retained, including counting time and attenuation/absorption factors where present. The vendor metadata tree and field-provenance map are retained under `reader_info`.

Current intended one-dimensional XRD families include Bruker RAW1.01/RAW4.00, Bruker BRML, Rigaku RAS/RASX; PANalytical XRDML and generic XY/CSV/TXT continue through native parsers. Two-dimensional area-detector frames are outside this adapter. Bruker RAW version 1/2 signatures (`RAW ` and `RAW2`) are not accepted by the current OpenReadout XRD route. Never infer compatibility from extension alone.

## Optional OpenReadout CLI wrapper

`data_analysis.openreadout` is a separate wrapper around an externally installed OpenReadout CLI executable. The repository contains the wrapper, not the executable. The user/runtime must make the executable available on PATH or pass its explicit path; installation and MCP startup are never automatic.

Public functions:

- `run_openreadout(path, action="info", strict=False, timeout_seconds=120)`
- `run_openreadout_batch(paths, action="info", strict=False, timeout_seconds=600)`

Allowed actions are `info`, `check`, `preview`, `trace`, `table`, `scans` and `spectrum`. Strict mode is limited to info/check. The wrapper uses argument arrays with `shell=False`, captures JSON/JSONL, retains stderr and non-zero exit codes, and reports per-file result-count mismatches.

```python
from data_analysis.openreadout import run_openreadout_batch

result = run_openreadout_batch(
    ["incoming/sample1.0", "incoming/sample2.0"],
    action="info",
)
if not result["ok"]:
    print(result["returncode"], result["parse_errors"], result["missing_reports"])
```

## Neware NDAX/NDC

Neware parsing is implemented in `src/data_analysis/neware.py` using the pinned OpenReadout Python package. Install and run its smoke check with:

```powershell
python -m pip install -e ".[neware,dev]"
python -m pytest -q tests/test_neware.py
da-neware-ndax --input .\incoming\cell.ndax --output-dir .\data\derived\neware_cell
```

Supported NDC versions and required companion files are explicitly checked by the adapter; unsupported/incomplete bundles fail closed. See `docs/neware_analysis.md`.

## Assurance and provenance boundary

Reader availability and unit/mocked tests do not prove that a particular instrument variant is decoded correctly. Exact variants remain candidates until representative real samples have been compared with trusted vendor-neutral exports or official fixtures. Preserve reader warnings, undecoded fields, calibration state, acquisition metadata and all source hashes.

Do not send large parsed arrays to an LLM. Keep numerical outputs as files and package compact source-linked evidence for scientific interpretation. Parse success is not QC acceptance, analysis qualification, or scientific-use approval.
