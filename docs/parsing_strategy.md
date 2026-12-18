# Scientific Data Parsing Strategy

## 1. Coverage map

The catalog is intentionally wider than the currently executable adapters. Status is explicit: implemented means code exists in this repository; candidate means a plausible registered reader exists but sample validation is still required; planned means no reliable adapter is yet selected; vendor_export_required means the preferred route is an export from the originating application or a vendor-neutral format.

| Family | Formats / common examples | Parsing focus | Typical reader routes |
|---|---|---|---|
| Generic numeric tables | CSV, TSV, TXT, DAT, XY, XYE | Delimiter, decimal convention, header, units, comments, missing values | Python csv; optional pandas |
| Spreadsheets | XLSX, XLSM, XLS | Sheets, cell types, formulas, hidden rows, merged cells, units | openpyxl; legacy XLS through the optional xlrd converter (`da-xls`) |
| Scientific containers | HDF5, H5, HDF5-based NeXus, NetCDF | Hierarchy, dimensions, attributes, units, links and compression | h5py, pynxtools, xarray, netCDF4 |
| Origin projects | OPJ, OPJU | Workbooks, columns, designations, units, graph fidelity | Quantized candidate; otherwise CSV/TSV export |
| Powder XRD | Bruker RAW/BRML, PANalytical XRDML, Rigaku RAS/RASX, XY/ XYE | 2theta axis, intensity/counts, wavelength, geometry, scan parameters, background | OpenReadout candidate, vendor export, pyFAI for suitable image data |
| Single-crystal / reciprocal space | CIF, HKL, MTZ, CBF, TIFF and beamline containers | Reflection indices, detector geometry, reciprocal coordinates, symmetry | gemmi, fabio, dxtbx or beamline readers; planned |
| FTIR / IR | OPUS, OMNIC SPA/SPG, JCAMP-DX | Wavenumber, absorbance/transmittance, resolution, background and acquisition metadata | OpenReadout candidate, vendor export |
| Raman | WDF, WITec WIP/WID, SPC, JCAMP-DX | Raman shift, counts, calibration, laser, map dimensions and cosmic-ray handling | OpenReadout candidate, RamanSPy, vendor export |
| UV-Vis / fluorescence | CSV, TXT, instrument exports, JCAMP | Wavelength, absorbance/transmittance/intensity, blank/reference and scan settings | Generic table, OpenReadout candidate |
| XPS / AES | VAMAS VMS, CasaXPS exports, vendor projects | Binding energy, counts, region, pass energy, charge correction, background and fit components | VAMAS readers / vendor export; planned |
| XAS / XANES / EXAFS | XDI, Athena PRJ, HDF5, NeXus, beamline text | Energy, I0/It/If, mu(E), normalization, k/R space, scan merge and calibration | xraylarch, h5py, pynxtools; candidate |
| NMR | Bruker fid/ser + acqus/procs, JCAMP, vendor exports | Frequency, ppm, phase/baseline, solvent/reference, pulse and processing parameters | nmrglue candidate; vendor export |
| Mass spectrometry | mzML, mzXML, mzData, MGF, vendor RAW/D, CSV | m/z, retention time, intensity, polarity, charge, fragmentation and calibration | pyteomics, pymzML, OpenMS; candidate |
| EPR / ESR | Bruker BES3T and vendor exports, JCAMP | Field, g-factor, intensity, microwave settings and modulation | OpenReadout candidate / vendor export |
| Electrochemistry | BioLogic MPT, Gamry DTA, Autolab exports, CHI exports, CSV | Potential/current/time/frequency, sign convention, area/mass normalization, cycle and segment IDs | OpenReadout candidate, vendor tools, generic table |
| Battery cycling | Neware, LAND, Arbin, MACCOR and CSV exports | Capacity, energy, voltage, current, cycle, step, coulombic efficiency and retention | Vendor CSV export / generic table; adapters planned |
| Thermal analysis | TGA/DTG/DSC/STA exports, vendor CSV and proprietary files | Temperature, mass, heat flow, derivative, atmosphere, heating rate and calibration | Vendor export / OpenReadout candidate |
| Microscopy images | TIFF, OME-TIFF, DM3/DM4, CZI, LIF, ND2, MRC, OIB/OIF | Image axes, voxel/pixel size, channels, Z/time, bit depth and acquisition metadata | tifffile, aicsimageio, HyperSpy, Bio-Formats; candidate |
| SEM/TEM/AFM and mapping | Images, EDS/EDX, EBSD, AFM grids and spectra | Scale bars, calibration, map grids, units, detector, segmentation and uncertainty | HyperSpy, RosettaSciIO, vendor export; candidate |
| Image-derived measurements | CSV, masks, ROIs and calibrated image | Pixel-to-length calibration, threshold, segmentation and per-object metrics | scikit-image, OpenCV, tifffile; optional |
| Structures | CIF, PDB, XYZ, POSCAR, CONTCAR, XSF, MOL/SDF | Lattice, coordinate system, species, occupancy, charge, spin and constraints | ASE, pymatgen, gemmi, RDKit; optional |
| DFT outputs | CP2K, VASP, Quantum ESPRESSO, ORCA, Gaussian, xTB | Energies, forces, convergence, orbitals, charges, frequencies, populations and run settings | ASE, pymatgen, cclib, CP2K-specific parsers; candidate |
| Electron-density / grids | Cube, CHGCAR, LOCPOT, volumetric and wavefunction data | Grid dimensions, origin, axes, units, spin channels and atom coordinates | ASE, pymatgen and specialized readers; candidate |
| Molecular dynamics | LAMMPS, GROMACS, CP2K AIMD, XYZ, DCD, XTC, TRR, NetCDF, H5MD | Trajectory topology, timestep, units, periodic box, atom mapping and selections | MDAnalysis, MDTraj, ASE; optional |
| ML / atomistic models | MACE, DeepMD, training logs, metrics CSV/JSON, predictions | Model provenance, train/validation/test split, metrics, force/energy errors and prediction uncertainty | Python, NumPy, pandas; framework-specific adapters |
| Logs and workflow outputs | LOG, OUT, JSON, JSONL, YAML, TOML | Run identity, warnings, convergence, timing, parameters and termination state | Standard library plus narrow parsers |
| Documents and supplementary material | PDF, DOCX, HTML, ZIP | Text/tables and source location; visual pages only when required | Existing document extractors; optional visual inspection |

This is a coverage plan, not a compatibility guarantee. The registry status is authoritative for the implementation state of each adapter.

## 2. Format identification

1. Read a bounded content prefix and calculate a source hash.
2. Check exact signatures and structural indicators.
3. Use extension only as a candidate hint.
4. Use directory context and sidecars as additional evidence, not proof.
5. Compare the candidate against the registry's supported variants.
6. When multiple candidates remain, record AMBIGUOUS_FORMAT and request context or a neutral export.
7. Verify the decoded structure: dimensions, axes, units, records, checksums where available, and expected metadata.

Examples of ambiguous suffixes: RAW can mean many instrument formats; SPC may represent different spectroscopy/EPR families; DAT and PRJ are generic; OPUS data may use numeric suffixes. Do not map these by extension alone.

## 3. Reader preference

Order of preference:
1. Already-installed and sample-validated reader.
2. Registered command-line reader with machine-readable output and explicit exit status.
3. Established Python package for the exact format variant.
4. Vendor-neutral export supplied by the researcher.
5. A new adapter only after a reference fixture and expected output are available.

Avoid implementing vendor binary decoders when a mature reader exists. Do not require proprietary GUI software for routine parsing.

## 4. Parsing assurance

- unverified: reader ran, but output structure has not been checked.
- structurally_validated: dimensions, required fields and basic invariants passed.
- compared_with_reference: representative output agrees with a trusted export or known fixture.
- vendor_verified: confirmed using vendor documentation or reference implementation.

Parsing assurance says nothing by itself about scientific quality or validity.

## 5. Required output metadata

For every parsed artifact, record:
- source artifact ID, SHA-256 and original path;
- format ID, exact variant and detection evidence;
- reader/adapter name, version and relevant dependency versions;
- configuration and schema versions;
- parse status, assurance, exit code and warnings;
- fields decoded, fields not decoded and assumptions;
- axis names, units, dimensions, coordinate systems and calibration metadata;
- sidecar and parent/child relationships;
- output paths and hashes.

## 6. Parser validation

Before an adapter is promoted to validated:
- provide at least one representative fixture for each supported variant;
- compare values, metadata and dimensions against a trusted export or official example;
- test malformed, truncated and unsupported inputs;
- test multi-file/sidecar grouping;
- test unit and axis conventions;
- preserve warnings and non-zero process exit codes;
- add regression tests and document known limitations.

Never claim all variants of a vendor format are supported because one variant parsed successfully.
