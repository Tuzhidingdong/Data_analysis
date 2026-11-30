"""Capture sanitized environment facts and confirm imports come from the exact tree."""
from __future__ import annotations

import json
import platform
import sys
from importlib import metadata
from pathlib import Path

QA = Path(__file__).resolve().parents[0]
TREE = QA / "da"
sys.path.insert(0, str(TREE / "src"))

packages = {}
for name in ("scientific-data-analysis", "pytest", "numpy", "scipy", "matplotlib", "ase",
             "Pillow", "openpyxl", "pandas", "jsonschema", "ruff", "cp2k-output-tools",
             "cp2k-input-tools", "MDAnalysis", "regex", "lmfit", "pybaselines", "ramanspy"):
    try:
        packages[name] = metadata.version(name)
    except metadata.PackageNotFoundError:
        packages[name] = "NOT_INSTALLED"

modules = {}
for name in ("data_analysis", "data_analysis.cp2k_pdos", "data_analysis.cp2k_scf",
             "data_analysis.cp2k_cube", "data_analysis.dft_readers", "data_analysis.inventory",
             "data_analysis.artifact_store"):
    try:
        mod = __import__(name, fromlist=["x"])
        modules[name] = str(Path(mod.__file__).resolve())
    except Exception as exc:
        modules[name] = f"{type(exc).__name__}: {exc}"

import_check = {}
for name in ("cp2k_output_tools", "cp2kinput"):
    try:
        mod = __import__(name)
        import_check[name] = {"ok": True, "file": str(getattr(mod, "__file__", "built-in")),
                              "version": getattr(mod, "__version__", "unknown")}
    except Exception as exc:
        import_check[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

result = {
    "exact_head": "873aa220581bcef9f0cda92fa31c96e02f5e6b6f",
    "tree_root": "<QA_TREE>",
    "os": platform.platform(),
    "os_release": platform.release(),
    "python": sys.version,
    "pytest": metadata.version("pytest"),
    "packages": packages,
    "modules_from_tree": modules,
    "optional_imports": import_check,
    "sys_path_head": [str(Path(p).resolve()) if p else "<cwd>" for p in sys.path[:4]],
}
(QA / "reports" / "env_probe.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=2))
