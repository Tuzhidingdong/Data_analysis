# Neware NDAX / NDC reader

## Reader selection

Use the upstream OpenReadout reader pinned to openreadout==0.4.0. This repository does not implement a proprietary NDC decoder. OpenReadout reads .ndax ZIP archives containing data.ndc and companion files; supported NDC versions are 5, 11, 14, 16 and 17. Its page parser validates CRC-32, page kind, record count and split-file structure.

An .ndc file is a member, not necessarily a complete dataset. Versions 11/14/16/17 require data.ndc, data_step.ndc and data_runInfo.ndc. An extracted file family must also contain TestInfo.xml or VersionInfo.xml.

## Install (Windows PowerShell)

```powershell
.\scripts\install_neware_reader.ps1 -PythonPath "D:\Software\Anacoda\python.exe"
```

Or in the active environment: `python -m pip install -e ".[neware]"`.

## Parse

```powershell
da-neware-ndax --input "E:\project\data\original_received\cell.ndax" --output-dir "E:\project\data\derived\cell_neware"
da-neware-ndax --input "E:\project\data\original_received\Neware_export\data.ndc" --output-dir "E:\project\data\derived\Neware_export"
```

The second form accepts an extracted folder or member path. Recognized companion files are repacked into a temporary ZIP outside the source folder and removed after reading. Originals are not modified.

## Outputs and caveats

- records_trace_00.csv: all decoded measurement channels with reader-provided units.
- table_00.csv and later tables: executed-step and other structured tables exposed by the reader.
- neware_parse_report.json: NDC version, reader version, source hashes, integrity result, reader metadata, parse/QC states and output inventory.

For NDC 11/14/16/17, capacity and energy may exist only on logged records. Blank values are not interpolated and current is not integrated to invent capacity. Reconstructed step times remain explicit reader assumptions. A parse success does not imply acceptable quality or scientific inclusion.

## Exact local-version acceptance

For the 2026-11-13 local batch (`E:\Data_analysis\ZWF\Zn_battery\20260424`, BTS Server 8.0.4.546, NDC 17), 20/20 `.ndax` files were parsed with `openreadout==0.4.0` and passed OpenReadout integrity checks (20/20); representative trace/table/provenance outputs were generated. This validation is scoped to that NDC 17 batch and software environment.

**BTSDA independent numeric comparison remains pending.** For full acceptance of a new/local batch or version, parse representative files and compare record count, voltage/current/time/cycle/step fields and the executed-step table against a trusted BTSDA export from the same channel. Record SHA-256 and NDC version. Public fixtures and other-version upstream validation are not substitutes for local instrument files and independent comparison.
