from __future__ import annotations

import pytest

from data_analysis.core.adapters import (
    check_adapter_capability,
    get_adapter,
    list_adapter_descriptors,
)
from data_analysis.adapters.tabular import TabularAdapter
from data_analysis.adapters.xrd import XrdAdapter
from data_analysis.adapters.xas import XasAdapter
from data_analysis.adapters.eis import EisAdapter


def test_builtin_adapter_is_listed_without_automatic_selection():
    descriptors = list_adapter_descriptors()
    assert [item.adapter_id for item in descriptors] == [
        "stdlib.delimited-table", "stdlib.xrd-1d", "stdlib.xdi", "stdlib.eis-table"
    ]


def test_builtin_adapter_is_selected_by_exact_id():
    adapter = get_adapter("stdlib.delimited-table")
    assert isinstance(adapter, TabularAdapter)


def test_unknown_adapter_id_is_not_guessed():
    with pytest.raises(KeyError, match="unknown built-in adapter"):
        get_adapter("csv")


def test_capability_check_is_explicit():
    result = check_adapter_capability("stdlib.delimited-table")
    assert result.available is True


def test_xrd_adapter_is_selected_by_exact_id():
    adapter = get_adapter("stdlib.xrd-1d")
    assert isinstance(adapter, XrdAdapter)


def test_xas_adapter_is_selected_by_exact_id():
    assert isinstance(get_adapter("stdlib.xdi"), XasAdapter)


def test_eis_adapter_is_selected_by_exact_id():
    assert isinstance(get_adapter("stdlib.eis-table"), EisAdapter)
