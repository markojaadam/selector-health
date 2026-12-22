"""Measure CSS and XPath selector behavior on an offline HTML corpus."""

from ._evaluate import InvalidSelector, LimitExceeded, Selector, evaluate
from ._report import SelectorReport, SelectorStats

__all__ = [
    "InvalidSelector",
    "LimitExceeded",
    "Selector",
    "SelectorReport",
    "SelectorStats",
    "evaluate",
]
