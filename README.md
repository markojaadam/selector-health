# selector-health

Measure CSS and XPath selector behavior on an offline HTML corpus.

Scraper selectors can stop matching, or start matching empty nodes, without raising any error.
`selector-health` runs a set of CSS and XPath selectors over many saved HTML documents and reports
how often each one matches, how many nodes it matches per document and how often the values are
empty. It works offline on content you pass in. Python 3.11 or newer; depends on `lxml` and
`cssselect`.

## Install

    pip install selector-health

## Quickstart

```python
from selector_health import Selector, evaluate

documents = {"a": "<h1>A</h1>", "b": "<h1> </h1><h1>B</h1>", "c": "<p>x</p>"}
report = evaluate(
    documents,
    {"title": "h1", "link": Selector("//a", kind="xpath", extract="attr:href")},
)

title = report.selectors["title"]
print(title.match_rate, title.empty_rate)
print(title.examples["missing"])
report.to_json()  # deterministic JSON, without any extracted text
```

## API

`evaluate(documents, selectors, *, max_documents=10_000, max_document_bytes=5_000_000,
max_examples=5) -> SelectorReport`

- `documents`: a mapping of id to `str` or `bytes`, or an iterable of `(id, content)` tuples,
  consumed once. Ids are unique `str` values.
- `selectors`: a non-empty mapping of name to selector. A plain string is CSS with text extraction.
- `Selector(expr, kind="css", extract="text")`: `kind` is `"css"` or `"xpath"`; `extract` is
  `"text"`, `"html"` or `"attr:NAME"`.

The XPath context node is the root `<html>` element. An XPath must yield a list of nodes or strings.

Values per matched node: `text` is the stripped text of the node and its descendants (for a comment
or processing instruction, its own content); `html` is the serialized node, which is never empty;
`attr:NAME` is the attribute, or `""` when absent. Strings returned by XPath (such as `//a/@href`)
are used as they are under every extract mode. A value is empty if stripping it leaves `""`.

Errors: `InvalidSelector` (a `ValueError` naming the selector) for a selector that does not compile,
fails to evaluate or yields a number, boolean, single string or namespace node; `LimitExceeded`
(a `ValueError`) for more than `max_documents` documents; `ValueError` for empty selectors, a
duplicate id, a negative limit, an invalid `Selector` field, or a name or id that is not valid
Unicode; `TypeError` for wrong types. Selectors are compiled before any document is read. An XPath
error that depends on document content is raised when such a document is reached.

## Report fields

`to_dict()` / `to_json()` also carry `schema_version` (1) and `tool`.

| Field | Meaning |
| --- | --- |
| `documents` | Documents supplied |
| `evaluated` | Documents parsed and searched |
| `unparseable` | Ids of documents that are blank or cannot be parsed in full |
| `oversized` | Ids of documents over `max_document_bytes` |
| `selectors[name]` | Statistics below |

| Selector field | Meaning |
| --- | --- |
| `matched_documents` | Evaluated documents with at least one node |
| `match_rate` | `matched_documents / evaluated`; `None` if nothing was evaluated |
| `total_nodes` | Matched nodes over all evaluated documents |
| `cardinality` | Evaluated documents by node count: `"0"`, `"1"`, `"2-5"`, `"6+"` |
| `empty_values` | Matched nodes with an empty value |
| `empty_rate` | `empty_values / total_nodes`; `None` if there are no nodes |
| `documents_all_empty` | Number of matched documents whose values are all empty |
| `examples["missing"]` | Ids with no node |
| `examples["multiple"]` | Ids with two or more nodes |
| `examples["empty"]` | Ids with at least one empty value |

Example lists keep the first `max_examples` ids in input order. `unparseable` and `oversized` are
complete. Unparseable and oversized documents are in no denominator. Extracted text is never put in
the report; ids and selector names are.

## Limitations

- No fetching, anti-bot features, JavaScript rendering or selector repair.
- lxml repairs most broken input, so `unparseable` does not mean "all malformed documents". It
  covers blank input, input with no element (for example only a comment or doctype), `bytes` that
  cannot be decoded in their charset (libxml2 would drop the rest of the document) and parser
  failure.
- The parser's resource limits apply. A document that hits one (for example elements nested about
  255 levels deep, or a text node of about 10 MB) is reported as `unparseable` instead of being
  searched in truncated form. Exact thresholds depend on the libxml2 version bundled with lxml,
  which can differ between platforms, so one document may be classified differently on two
  machines. libxml2 before 2.13 (for example in lxml's Windows wheels) stops logging after 100
  errors; there, a document with that many is also `unparseable` if it is nested about 253 levels
  deep or is over 10,000,000 bytes.
- libxml2 also differs between versions in how it repairs markup (for example, stray text may or
  may not be wrapped in a `<p>`), which can change match counts. Extremely long tag or attribute
  names (tens of thousands of characters) may be dropped or altered without notice.
- `str` input is measured and parsed as UTF-8, whatever charset it declares. `bytes` are decoded as
  libxml2 detects; without a BOM or declared charset, non-ASCII text may be decoded wrongly. Decode
  such documents yourself and pass `str`. Invalid sequences in UTF-8 `bytes` that have a BOM or
  declare the charset become U+FFFD. Other charsets are checked with Python's codec of the same
  name, which may differ from libxml2 in rare characters.
- The HTML parser lowercases element and attribute names, so write `attr:NAME` in lowercase.
- CSS pseudo-elements such as `::text` and `::attr()` are not supported; use `extract`.

## Alternatives

- Parsel: a library for extracting data from HTML and XML with CSS and XPath.
- Scrapy shell: interactive testing of selectors within Scrapy.
- Scrapling: evaluation, scraping and adaptive selection.
- Browser selector testers: try a selector against one page.

This package is for batch diagnostics over many saved documents, with cardinality and emptiness
metrics.

## Complexity and limits

Documents are parsed and searched one at a time, so one tree is in memory at once. For typical
selectors the time is about O(documents × selectors × tree size). Some expressions cost more, for
example XPath with nested `//` predicates or `preceding::`, and text extraction of many nested
matches can revisit the same subtree. Selectors are not time-limited; run only selectors you trust.
Besides the current tree, memory grows with the number of document ids.

| Limit | Default | When exceeded |
| --- | --- | --- |
| `max_documents` | 10,000 | `LimitExceeded` |
| `max_document_bytes` | 5,000,000 | document listed in `oversized` |
| `max_examples` | 5 | example list stops growing |
