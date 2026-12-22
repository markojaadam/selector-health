"""Selector compilation, document parsing and aggregation."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from cssselect import SelectorError
from lxml import etree, html
from lxml.cssselect import CSSSelector

from ._report import SelectorReport, SelectorStats

_UNSUPPORTED = "XPath must yield a list of nodes or strings"
# How libxml2 versions word the limits after which they drop content and carry on.
_LIMIT_MESSAGE = re.compile(r"too long|too big|huge|excessive depth", re.IGNORECASE)


class InvalidSelector(ValueError):
    """A selector cannot be compiled or evaluated, or does not yield a list."""


class LimitExceeded(ValueError):
    """A documented hard limit was exceeded."""


@dataclass(frozen=True)
class Selector:
    """A selector expression and how to turn each matched node into a value.

    ``extract`` is ``"text"``, ``"html"`` or ``"attr:NAME"``.
    """

    expr: str
    kind: Literal["css", "xpath"] = "css"
    extract: str = "text"

    def __post_init__(self) -> None:
        if not isinstance(self.expr, str) or not isinstance(self.extract, str):
            raise TypeError("expr and extract must be str")
        if self.kind not in ("css", "xpath"):
            raise ValueError("kind must be 'css' or 'xpath'")
        if self.extract not in ("text", "html"):
            prefix, sep, name = self.extract.partition(":")
            if (
                prefix != "attr"
                or not sep
                or not name
                or any(c.isspace() or c in "{}\0" or "\ud800" <= c <= "\udfff" for c in name)
            ):
                raise ValueError("extract must be 'text', 'html' or 'attr:NAME'")


@dataclass
class _Tally:
    matched: int = 0
    nodes: int = 0
    empty: int = 0
    all_empty: int = 0
    cardinality: dict[str, int] = field(default_factory=lambda: {"0": 0, "1": 0, "2-5": 0, "6+": 0})
    examples: dict[str, list[str]] = field(
        default_factory=lambda: {"missing": [], "multiple": [], "empty": []}
    )

    def add(self, doc_id: str, count: int, empty: int, max_examples: int) -> None:
        self.nodes += count
        self.empty += empty
        if count:
            self.matched += 1
            if empty == count:
                self.all_empty += 1
        bucket = str(count) if count < 2 else "2-5" if count <= 5 else "6+"
        self.cardinality[bucket] += 1
        for kind, applies in (("missing", not count), ("multiple", count > 1), ("empty", empty)):
            if applies and len(self.examples[kind]) < max_examples:
                self.examples[kind].append(doc_id)

    def stats(self, evaluated: int) -> SelectorStats:
        return SelectorStats(
            matched_documents=self.matched,
            match_rate=self.matched / evaluated if evaluated else None,
            total_nodes=self.nodes,
            cardinality=dict(self.cardinality),
            empty_values=self.empty,
            empty_rate=self.empty / self.nodes if self.nodes else None,
            documents_all_empty=self.all_empty,
            examples={kind: tuple(ids) for kind, ids in self.examples.items()},
        )


def _is_unicode(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _run(name: str, compiled: etree.XPath, root: html.HtmlElement) -> list[Any]:
    # The causes are suppressed because lxml messages can quote the expression.
    try:
        result: Any = compiled(root)
    except etree.XPathError:
        raise InvalidSelector(f"selector {name!r} failed to evaluate") from None
    # Namespace nodes are returned as tuples and are neither elements nor strings.
    if not isinstance(result, list) or any(isinstance(item, tuple) for item in result):
        raise InvalidSelector(f"selector {name!r}: {_UNSUPPORTED}")
    return result


def _compile(name: str, selector: Selector) -> etree.XPath:
    try:
        if selector.kind == "css":
            return CSSSelector(selector.expr, translator="html")
        compiled = etree.XPath(selector.expr, smart_strings=False)
    except (SelectorError, etree.LxmlError, ValueError):
        raise InvalidSelector(f"selector {name!r} does not compile") from None
    # Scalar results, unknown functions and unbound prefixes only show up on evaluation.
    _run(name, compiled, html.Element("html"))
    return compiled


def _parse(data: bytes, encoding: str | None) -> html.HtmlElement | None:
    if not data.strip():
        return None
    parser = html.HTMLParser(no_network=True, encoding=encoding)
    try:
        root = html.document_fromstring(data, parser=parser)
    except etree.LxmlError:
        return None
    if any(_lost_content(entry) for entry in parser.error_log):
        return None
    return root


def _lost_content(entry: Any) -> bool:
    """Whether a parser log entry reports a resource limit.

    libxml2 recovers from these by silently dropping content. Depending on the version they
    are logged as errors or as fatal errors, under various codes.
    """
    if entry.type_name in ("ERR_RESOURCE_LIMIT", "ERR_NO_MEMORY"):
        return True
    # The unsupported-encoding message quotes the document, so it must not be matched.
    return (
        entry.type_name != "ERR_UNSUPPORTED_ENCODING"
        and _LIMIT_MESSAGE.search(entry.message) is not None
    )


def _is_empty(node: Any, extract: str) -> bool:
    if isinstance(node, str):
        return not node.strip()
    if extract == "html":
        return False  # a serialized node always contains its own markup
    if extract != "text":
        return not (node.get(extract.removeprefix("attr:")) or "").strip()
    if not isinstance(node.tag, str):  # comments and the like do not support itertext()
        return not (node.text or "").strip()
    return not any(chunk.strip() for chunk in node.itertext())


def evaluate(
    documents: Mapping[str, str | bytes] | Iterable[tuple[str, str | bytes]],
    selectors: Mapping[str, str | Selector],
    *,
    max_documents: int = 10_000,
    max_document_bytes: int = 5_000_000,
    max_examples: int = 5,
) -> SelectorReport:
    """Run every selector over every document and aggregate match statistics.

    A plain string selector is CSS with text extraction. ``str`` documents are measured
    and parsed as UTF-8; ``bytes`` are decoded as the parser detects.

    Raises:
        InvalidSelector: a selector does not compile, fails, or yields a scalar.
        LimitExceeded: there are more than ``max_documents`` documents.
        ValueError: no selectors, duplicate document id, negative limit, or a name or
            id that is not valid Unicode.
        TypeError: an argument or document has the wrong type.
    """
    for label, limit in (
        ("max_documents", max_documents),
        ("max_document_bytes", max_document_bytes),
        ("max_examples", max_examples),
    ):
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError(f"{label} must be an int")
        if limit < 0:
            raise ValueError(f"{label} must not be negative")
    if not isinstance(selectors, Mapping):
        raise TypeError("selectors must be a mapping")
    if not selectors:
        raise ValueError("selectors must not be empty")

    plan: list[tuple[str, Selector, etree.XPath, _Tally]] = []
    for name, raw in selectors.items():
        if not isinstance(name, str):
            raise TypeError("selector names must be str")
        if not _is_unicode(name):
            raise ValueError("selector names must be valid Unicode")
        selector = Selector(raw) if isinstance(raw, str) else raw
        if not isinstance(selector, Selector):
            raise TypeError("selectors must be str or Selector")
        plan.append((name, selector, _compile(name, selector), _Tally()))

    seen: set[str] = set()
    unparseable: list[str] = []
    oversized: list[str] = []
    evaluated = 0
    items = documents.items() if isinstance(documents, Mapping) else documents
    for item in items:
        if len(seen) >= max_documents:
            raise LimitExceeded(f"more than max_documents={max_documents} documents")
        if not isinstance(item, tuple) or len(item) != 2:
            raise TypeError("documents must be (id, content) tuples")
        doc_id, content = item
        if not isinstance(doc_id, str):
            raise TypeError("document ids must be str")
        if not _is_unicode(doc_id):
            raise ValueError("document ids must be valid Unicode")
        if not isinstance(content, (str, bytes)):
            raise TypeError("document content must be str or bytes")
        if doc_id in seen:
            raise ValueError("duplicate document id")
        seen.add(doc_id)

        # A str has at least one byte per character, so huge ones are never encoded.
        if len(content) > max_document_bytes:
            oversized.append(doc_id)
            continue
        if isinstance(content, str):
            # Lone surrogates are replaced: some libxml2 versions keep invalid UTF-8 in the
            # tree when the encoding is forced, and reading it back then fails.
            data, encoding = content.encode("utf-8", "replace"), "utf-8"
        else:
            data, encoding = content, None
        if len(data) > max_document_bytes:
            oversized.append(doc_id)
            continue
        root = _parse(data, encoding)
        if root is None:
            unparseable.append(doc_id)
            continue
        evaluated += 1
        for name, selector, compiled, tally in plan:
            nodes = _run(name, compiled, root)
            empty = sum(_is_empty(node, selector.extract) for node in nodes)
            tally.add(doc_id, len(nodes), empty, max_examples)
        del root

    return SelectorReport(
        documents=len(seen),
        evaluated=evaluated,
        unparseable=tuple(unparseable),
        oversized=tuple(oversized),
        selectors={name: tally.stats(evaluated) for name, _, _, tally in plan},
    )
