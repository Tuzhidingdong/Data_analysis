"""Explicit built-in adapter registry with lazy construction.

Third-party discovery and automatic adapter selection are intentionally absent.
"""
from __future__ import annotations

import argparse
import json
from typing import Any

from data_analysis.core.contracts import AdapterDescriptor, CapabilityCheck


_BUILTIN_DESCRIPTORS = {
    "stdlib.delimited-table": (
        "data_analysis.adapters.tabular",
        "TabularAdapter",
    ),
    "stdlib.xrd-1d": (
        "data_analysis.adapters.xrd",
        "XrdAdapter",
    ),
    "stdlib.xdi": (
        "data_analysis.adapters.xas",
        "XasAdapter",
    ),
    "stdlib.eis-table": (
        "data_analysis.adapters.eis",
        "EisAdapter",
    ),
}


def list_adapter_descriptors() -> tuple[AdapterDescriptor, ...]:
    """Return descriptors for known built-ins without constructing adapters."""
    from data_analysis.adapters.eis import EisAdapter
    from data_analysis.adapters.tabular import TabularAdapter
    from data_analysis.adapters.xas import XasAdapter
    from data_analysis.adapters.xrd import XrdAdapter

    return (TabularAdapter.descriptor, XrdAdapter.descriptor, XasAdapter.descriptor, EisAdapter.descriptor)


def get_adapter(adapter_id: str) -> Any:
    """Construct a built-in adapter by exact ID; never guess or auto-select."""
    target = _BUILTIN_DESCRIPTORS.get(adapter_id)
    if target is None:
        known = ", ".join(sorted(_BUILTIN_DESCRIPTORS)) or "(none)"
        raise KeyError(f"unknown built-in adapter {adapter_id!r}; known adapters: {known}")
    module_name, class_name = target
    if module_name == "data_analysis.adapters.tabular" and class_name == "TabularAdapter":
        from data_analysis.adapters.tabular import TabularAdapter

        return TabularAdapter()
    if module_name == "data_analysis.adapters.xrd" and class_name == "XrdAdapter":
        from data_analysis.adapters.xrd import XrdAdapter

        return XrdAdapter()
    if module_name == "data_analysis.adapters.xas" and class_name == "XasAdapter":
        from data_analysis.adapters.xas import XasAdapter

        return XasAdapter()
    if module_name == "data_analysis.adapters.eis" and class_name == "EisAdapter":
        from data_analysis.adapters.eis import EisAdapter

        return EisAdapter()
    raise RuntimeError(f"invalid built-in adapter registration for {adapter_id!r}")


def check_adapter_capability(adapter_id: str) -> CapabilityCheck:
    """Check a selected adapter's declared runtime requirements."""
    adapter = get_adapter(adapter_id)
    return adapter.check_capability()


def main() -> int:
    """Print the explicitly registered built-in adapter descriptors."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    from data_analysis.core.contracts import to_dict

    print(json.dumps([to_dict(item) for item in list_adapter_descriptors()], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
