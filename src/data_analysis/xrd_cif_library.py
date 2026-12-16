"""Read-only indexing of explicitly supplied local CIF reference files."""

from __future__ import annotations

import hashlib
import importlib
import re
import shlex
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

# Complete IUPAC element-symbol set, used only to validate filter arguments.
_ELEMENTS = frozenset("""
H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn
Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce
Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At
Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn
Nh Fl Mc Lv Ts Og
""".split())
_FORMULA_TOKEN = re.compile(r"([A-Z][a-z]?)")
_CIF_FIELD = re.compile(r"^\s*(_[A-Za-z0-9_.-]+)\s+(.+?)\s*$")


@dataclass(frozen=True, slots=True)
class CifRecord:
    cif_id: str
    path: str
    sha256: str
    formula: str | None
    elements: tuple[str, ...]
    space_group: str | None
    source_tag: str | None

    def to_dict(self) -> dict[str, object]:
        item = asdict(self)
        item["elements"] = list(self.elements)
        return item


@dataclass(frozen=True, slots=True)
class CifLibraryIndex:
    records: tuple[CifRecord, ...]
    metadata_parser: str

    def to_dict(self) -> dict[str, object]:
        return {
            "status": "completed",
            "metadata_parser": self.metadata_parser,
            "cif_count": len(self.records),
            "records": [record.to_dict() for record in self.records],
        }


def _validate_elements(values: Iterable[str] | None, name: str) -> frozenset[str] | None:
    if values is None:
        return None
    if isinstance(values, str):
        raise ValueError(f"{name} must be an iterable of element symbols, not a string")
    result: set[str] = set()
    for value in values:
        if not isinstance(value, str) or value not in _ELEMENTS:
            raise ValueError(f"{name} contains an invalid element symbol: {value!r}")
        result.add(value)
    if not result:
        raise ValueError(f"{name} must not be empty when supplied")
    return frozenset(result)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _clean_value(raw: str) -> str | None:
    raw = raw.strip()
    if not raw or raw in {"?", "."}:
        return None
    try:
        parts = shlex.split(raw, posix=True)
        return parts[0] if parts else None
    except ValueError:
        return raw.strip("'\"") or None


def _formula_elements(formula: str | None) -> tuple[str, ...]:
    if not formula:
        return ()
    return tuple(sorted({symbol for symbol in _FORMULA_TOKEN.findall(formula)
                         if symbol in _ELEMENTS}))


def _loop_atom_elements(lines: Sequence[str]) -> tuple[str, ...]:
    i = 0
    while i < len(lines):
        if lines[i].strip().lower() != "loop_":
            i += 1
            continue
        i += 1
        headers: list[str] = []
        while i < len(lines) and lines[i].lstrip().startswith("_"):
            headers.append(lines[i].strip().split()[0].lower())
            i += 1
        try:
            column = headers.index("_atom_site_type_symbol")
        except ValueError:
            continue
        symbols: set[str] = set()
        while i < len(lines):
            line = lines[i].strip()
            if not line or line.startswith("#"):
                i += 1
                continue
            if line.lower() == "loop_" or line.startswith("_") or line.lower().startswith("data_"):
                break
            try:
                tokens = shlex.split(line, comments=True)
            except ValueError:
                tokens = line.split()
            if len(tokens) > column and tokens[column] in _ELEMENTS:
                symbols.add(tokens[column])
            i += 1
        if symbols:
            return tuple(sorted(symbols))
    return ()


def _text_metadata(text: str) -> tuple[str | None, tuple[str, ...], str | None]:
    formula = None
    space_group = None
    for line in text.splitlines():
        match = _CIF_FIELD.match(line)
        if not match:
            continue
        field, raw = match.groups()
        value = _clean_value(raw)
        if value is None:
            continue
        field = field.lower()
        if field in {"_chemical_formula_sum", "_chemical_formula_structural"} and formula is None:
            formula = value
        elif field in {
            "_space_group_name_h-m_alt", "_space_group_name_h-m_full",
            "_symmetry_space_group_name_h-m",
        } and space_group is None:
            space_group = value
    elements = _formula_elements(formula) or _loop_atom_elements(text.splitlines())
    return formula, elements, space_group


def _pymatgen_metadata(path: Path):
    try:
        structure_cls = importlib.import_module("pymatgen.core").Structure
    except (ImportError, AttributeError):
        return None
    try:
        structure = structure_cls.from_file(str(path))
        formula = structure.composition.reduced_formula
        elements = tuple(sorted({element.symbol for element in structure.composition.elements}))
        try:
            space_group = structure.get_space_group_info()[0]
        except (AttributeError, TypeError, ValueError):
            space_group = None
        return formula, elements, space_group
    except Exception:
        # Invalid/nonstandard CIFs are still indexable as text metadata, never as a
        # fabricated crystal structure.
        return None


def _candidate_paths(
    cif_dir: str | Path | None, cif_files: Sequence[str | Path] | None
) -> tuple[list[Path], Path | None]:
    if (cif_dir is None) == (cif_files is None):
        raise ValueError("supply exactly one of cif_dir or cif_files")
    if cif_dir is not None:
        root = Path(cif_dir).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise ValueError(f"cif_dir is not a directory: {root}")
        found = []
        for item in root.rglob("*"):
            if item.is_file() and item.suffix.lower() == ".cif":
                resolved = item.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    raise ValueError(f"CIF symlink escapes supplied directory: {item}")
                found.append(resolved)
        return sorted(set(found)), root
    assert cif_files is not None
    found = []
    for item in cif_files:
        path = Path(item).expanduser().resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != ".cif":
            raise ValueError(f"explicit CIF input must be an existing .cif file: {path}")
        found.append(path)
    return sorted(set(found)), None


def index_cif_library(
    cif_dir: str | Path | None = None,
    *,
    cif_files: Sequence[str | Path] | None = None,
    include_elements: Iterable[str] | None = None,
    allowed_elements: Iterable[str] | None = None,
    exclude_elements: Iterable[str] | None = None,
    source_tag: str | None = None,
) -> CifLibraryIndex:
    """Index an explicit local CIF source without writing to it.

    include_elements requires all specified symbols to occur. allowed_elements
    strictly restricts the complete element set; unknown compositions are excluded.
    exclude_elements removes any record containing one of the listed symbols.
    """
    include = _validate_elements(include_elements, "include_elements")
    allowed = _validate_elements(allowed_elements, "allowed_elements")
    exclude = _validate_elements(exclude_elements, "exclude_elements")
    if source_tag is not None and (not isinstance(source_tag, str) or not source_tag.strip()):
        raise ValueError("source_tag must be a non-empty string or None")

    paths, _root = _candidate_paths(cif_dir, cif_files)
    records: list[CifRecord] = []
    parsers: set[str] = set()
    for path in paths:
        digest = _sha256(path)
        text = path.read_text(encoding="utf-8", errors="replace")
        text_meta = _text_metadata(text)
        structure_meta = _pymatgen_metadata(path)
        if structure_meta is None:
            formula, elements, space_group = text_meta
            parsers.add("cif_text_header")
        else:
            formula, elements, space_group = structure_meta
            if not space_group:
                space_group = text_meta[2]
            parsers.add("pymatgen")

        element_set = frozenset(elements)
        if include is not None and not include.issubset(element_set):
            continue
        if allowed is not None and (not element_set or not element_set.issubset(allowed)):
            continue
        if exclude is not None and element_set.intersection(exclude):
            continue
        records.append(CifRecord(
            cif_id=f"{path.stem}:{digest[:12]}",
            path=str(path),
            sha256=digest,
            formula=formula,
            elements=tuple(sorted(element_set)),
            space_group=space_group,
            source_tag=source_tag,
        ))
    parser = "+".join(sorted(parsers)) if parsers else "cif_text_header"
    return CifLibraryIndex(records=tuple(records), metadata_parser=parser)


__all__ = ["CifLibraryIndex", "CifRecord", "index_cif_library"]
