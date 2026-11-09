"""Built-in adapters that expose legacy parsers through shared contracts."""

from .eis import EisAdapter
from .tabular import TabularAdapter
from .xas import XasAdapter
from .xrd import XrdAdapter

__all__ = ["EisAdapter", "TabularAdapter", "XasAdapter", "XrdAdapter"]
