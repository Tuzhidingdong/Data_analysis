"""Explicit built-in adapter registry with lazy construction.

Third-party discovery and automatic adapter selection are intentionally absent.
"""
from __future__ import annotations

from typing import Any

from data_analysis.core.contracts import AdapterDescriptor, CapabilityCheck


_BUILTIN_DESCRIPTORS = {
    "stdlib.delimited-table": (
        "data_analysis.adapters.tabular",
        "TabularAdapter",
    ),
}


def list_adapter_descriptors() -> tuple[AdapterDescriptor, ...]:
    """Return descriptors for known built-ins without constructing adapters."""
    from data_analysis.adapters.tabular import TabularAdapter

    return (TabularAdapter.descriptor,)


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
    raise RuntimeError(f"invalid built-in adapter registration for {adapter_id!r}")


def check_adapter_capability(adapter_id: str) -> CapabilityCheck:
    """Check a selected adapter's declared runtime requirements."""
    adapter = get_adapter(adapter_id)
    return adapter.check_capability()
