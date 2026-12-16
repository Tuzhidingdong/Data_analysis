"""Isolated optional adapter for DARA phase search backed by BGMN."""
from __future__ import annotations

import importlib
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence


def _blocked(reason: str) -> dict[str, Any]:
    return {
        "status": "BLOCKED",
        "reason_code": "tool_unavailable",
        "engine": "dara",
        "install_extra": "xrd-dara",
        "dependency_install": "python -m pip install -e '.[xrd-dara]'",
        "reason": reason,
    }


def _resolve_executable(value: str | Path | None) -> Path | None:
    if value is None:
        located = shutil.which("bgmn")
        if located is None:
            return None
        candidate = Path(located)
    else:
        candidate = Path(value).expanduser()
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved.is_file():
        return None
    if os.name != "nt" and not os.access(resolved, os.X_OK):
        return None
    return resolved


def probe_dara(bgmn_executable: str | Path | None = None) -> dict[str, Any]:
    """Probe both optional dependencies without creating files or eager imports."""
    try:
        dara_module = importlib.import_module("dara")
    except ImportError as exc:
        return _blocked(
            "The DARA Python package (distribution dara-xrd) is missing or "
            f"cannot be imported: {exc}"
        )

    executable = _resolve_executable(bgmn_executable)
    if executable is None:
        detail = (
            f"the configured BGMN executable does not exist or is not executable: "
            f"{bgmn_executable}"
            if bgmn_executable is not None
            else "the BGMN binary is missing; no executable named bgmn was found on PATH"
        )
        return _blocked(f"DARA Python package is available, but {detail}.")
    if not callable(getattr(dara_module, "search_phases", None)):
        raise RuntimeError(
            "The installed DARA package does not expose the documented "
            "dara.search_phases API; refusing an implicit fallback."
        )
    return {
        "status": "available",
        "module": dara_module,
        "bgmn_executable": executable,
        "software_version": getattr(dara_module, "__version__", None),
    }


@contextmanager
def _working_directory(path: Path) -> Iterator[None]:
    previous = Path.cwd()
    try:
        os.chdir(path)
        yield
    finally:
        os.chdir(previous)


def _run_explicit_bgmn(
    executable: Path, control_file: Path, *, show_progress: bool = False
) -> None:
    completed = subprocess.run(
        [str(executable), str(control_file.resolve())],
        cwd=str(control_file.parent.resolve()),
        capture_output=not show_progress,
        check=False,
        timeout=1200,
    )
    if completed.returncode:
        raise RuntimeError(
            f"BGMN failed for {control_file} with exit code {completed.returncode}. "
            f"stdout={completed.stdout!r}; stderr={completed.stderr!r}"
        )


def execute_dara_search(
    probe: dict[str, Any],
    *,
    pattern_path: str | Path,
    cif_paths: Sequence[str | Path],
    wavelength_angstrom: float,
    geometry: str,
    work_dir: str | Path,
    max_phases: int,
    instrument_profile_path: str | Path | None = None,
    backend: Any = None,
) -> list[Any]:
    """Execute DARA with generated data and temporary work isolated in work_dir.

    The optional backend seam accepts a callable or an object exposing
    search_phases with the same keyword arguments as the DARA API.
    """
    if probe.get("status") != "available":
        raise ValueError("execute_dara_search requires a successful probe_dara result")

    working = Path(work_dir).expanduser().resolve(strict=True)
    pattern = Path(pattern_path).expanduser().resolve(strict=True)
    phases = [Path(item).expanduser().resolve(strict=True) for item in cif_paths]
    if not pattern.is_file() or not phases or any(not item.is_file() for item in phases):
        raise ValueError("DARA pattern and at least one CIF candidate must be existing files")

    if instrument_profile_path is None:
        # DARA accepts a named installed profile or GEQ file; use geometry as
        # that selector when no explicit GEQ path was supplied.
        profile: str | Path = geometry
    else:
        profile = Path(instrument_profile_path).expanduser().resolve(strict=True)
        if not profile.is_file():
            raise FileNotFoundError(profile)

    # DARA's numeric wavelength API is in nm; the public contract is in angstrom.
    wavelength_nm = float(wavelength_angstrom) / 10.0
    dara_module = probe["module"]
    if backend is not None:
        search_callable: Callable[..., Any] = (
            backend if callable(backend) else getattr(backend, "search_phases", None)
        )
        if not callable(search_callable):
            raise TypeError("backend must be callable or expose search_phases()")
        with _working_directory(working):
            return list(
                search_callable(
                    pattern_path=pattern,
                    phases=phases,
                    wavelength=wavelength_nm,
                    instrument_profile=profile,
                    max_phases=max_phases,
                )
            )

    search_callable = dara_module.search_phases
    # A simple injected module is suitable for offline contract tests.
    if not hasattr(dara_module, "__path__"):
        with _working_directory(working):
            return list(
                search_callable(
                    pattern_path=pattern,
                    phases=phases,
                    wavelength=wavelength_nm,
                    instrument_profile=profile,
                    max_phases=max_phases,
                )
            )

    import ray

    refine_module = importlib.import_module("dara.refine")
    if ray.is_initialized():
        raise RuntimeError(
            "DARA isolation requires an unused Ray runtime; shut down the existing "
            "Ray runtime or run XRD phase search in a separate process."
        )

    previous_worker = refine_module.BGMNWorker
    previous_tempdir = tempfile.tempdir
    previous_eflech = os.environ.get("EFLECH")
    previous_path = os.environ.get("PATH", "")
    temp_root = working / "tmp"
    ray_root = working / "ray"
    temp_root.mkdir(parents=True, exist_ok=True)
    ray_root.mkdir(parents=True, exist_ok=True)

    class ExplicitBGMNWorker:
        """Pin DARA's worker to the BGMN executable verified during preflight."""

        def run_refinement_cmd(self, control_file: Path, show_progress: bool = False) -> None:
            _run_explicit_bgmn(
                probe["bgmn_executable"], control_file, show_progress=show_progress
            )

    ray_started = False
    try:
        refine_module.BGMNWorker = ExplicitBGMNWorker
        tempfile.tempdir = str(temp_root)
        os.environ["EFLECH"] = str(probe["bgmn_executable"].parent)
        os.environ["PATH"] = str(probe["bgmn_executable"].parent) + os.pathsep + previous_path
        with _working_directory(working):
            ray.init(
                local_mode=True,
                num_cpus=1,
                include_dashboard=False,
                _temp_dir=str(ray_root),
            )
            ray_started = True
            return list(
                search_callable(
                    pattern_path=pattern,
                    phases=phases,
                    wavelength=wavelength_nm,
                    instrument_profile=profile,
                    max_phases=max_phases,
                )
            )
    finally:
        if ray_started:
            ray.shutdown()
        tempfile.tempdir = previous_tempdir
        refine_module.BGMNWorker = previous_worker
        if previous_eflech is None:
            os.environ.pop("EFLECH", None)
        else:
            os.environ["EFLECH"] = previous_eflech
        os.environ["PATH"] = previous_path
