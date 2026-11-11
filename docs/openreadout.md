# Optional vendor XRD reader (Python API)

The XRD adapter uses the official OpenReadout **Python package** directly. It does not require the separate `openreadout.exe` command, a vendor GUI, Java, or a manually installed Rust toolchain.

## Install

Install the XRD reader in the active Python environment:

```powershell
python -m pip install openreadout
```

Or install the project extra:

```powershell
python -m pip install -e ".[xrd-vendor]"
```

The package provides Windows x64 wheels for CPython 3.10 and newer. The package exposes NumPy arrays through `openreadout.File` and uses the same format readers as the OpenReadout command-line application.

## Direct Python use

```python
import openreadout

metadata = openreadout.info("sample.raw", view="full")

with openreadout.File("sample.raw") as reader:
    print(reader.format)
    print(reader.traces)

    for trace_index, trace in enumerate(reader.traces):
        values = reader.read_trace(trace_index)  # (channels, samples)
        print(trace["name"], values.shape)
```

The XRD adapter consumes `openreadout.info(path, view="full")`, `File.traces`, `File.read_trace()` and the trace axis metadata. It writes normalized per-scan CSV files and `xrd_scans.json` using the project's own output schema. All returned trace channels are retained, including counting time and attenuation/absorption factors where present. The full vendor metadata tree and field-provenance map are kept under `reader_info`.

## Current supported XRD families

- Bruker RAW1.01 and RAW4.00
- Bruker BRML
- Rigaku RAS and RASX
- PANalytical XRDML continues to use the project's native XML parser.
- Generic XY/CSV/TXT exports continue to use the project's native parser.

Two-dimensional area-detector frames are not handled by this one-dimensional scan adapter. Bruker RAW version 1/2 signatures (`RAW ` and `RAW2`) are not accepted by OpenReadout's current XRD reader. Do not infer compatibility from the file extension alone.

## Validation boundary

A mock test verifies the Python binding integration, complete channels and metadata preservation. Each exact instrument variant still requires a representative real sample and comparison against a trusted vendor-neutral export (for example XY/CSV/UXD/PDXL). The reader's assurance metadata and warnings are retained; parsing does not establish scientific validity.

Large arrays stay in Python and are written to derived files; they are not sent into an LLM prompt.
