"""Built-in adapters that expose legacy parsers through shared contracts."""

from .tabular import TabularAdapter
from .xrd import XrdAdapter

__all__ = ["TabularAdapter", "XrdAdapter"]
