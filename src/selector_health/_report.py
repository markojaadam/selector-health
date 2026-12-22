"""Result objects."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SelectorStats:
    """Match statistics of one selector over the evaluated documents."""

    matched_documents: int
    match_rate: float | None
    total_nodes: int
    cardinality: dict[str, int]
    empty_values: int
    empty_rate: float | None
    documents_all_empty: int
    examples: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class SelectorReport:
    """Result of :func:`selector_health.evaluate`."""

    documents: int
    evaluated: int
    unparseable: tuple[str, ...]
    oversized: tuple[str, ...]
    selectors: dict[str, SelectorStats]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible copy of the report."""
        return {
            "schema_version": 1,
            "tool": "selector-health",
            "documents": self.documents,
            "evaluated": self.evaluated,
            "unparseable": list(self.unparseable),
            "oversized": list(self.oversized),
            "selectors": {
                name: {
                    "matched_documents": s.matched_documents,
                    "match_rate": s.match_rate,
                    "total_nodes": s.total_nodes,
                    "cardinality": dict(s.cardinality),
                    "empty_values": s.empty_values,
                    "empty_rate": s.empty_rate,
                    "documents_all_empty": s.documents_all_empty,
                    "examples": {kind: list(ids) for kind, ids in s.examples.items()},
                }
                for name, s in self.selectors.items()
            },
        }

    def to_json(self) -> str:
        """Serialize :meth:`to_dict` deterministically."""
        return json.dumps(
            self.to_dict(), sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False
        )
