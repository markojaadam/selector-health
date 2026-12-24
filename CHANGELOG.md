# Changelog

This project follows [Semantic Versioning](https://semver.org). Before 1.0, minor releases may break the API.

## 0.1.2 - 2026-12-24

- Package metadata: added links to the repository, issues and changelog. No code changes.

## 0.1.1 - 2026-12-22

### Fixed

- `bytes` with characters invalid in their charset (for example `shift_jis`, `windows-1252` or
  `us-ascii`) were cut off at that point and still evaluated; they are now `unparseable`.
- With libxml2 before 2.13, including lxml's Windows wheels, a document with 100 or more parser
  errors could be cut off at a resource limit without being reported.
- Invalid UTF-8 `bytes` could raise `UnicodeDecodeError` with older libxml2.
- Tag names such as `huge` or `too-big` in parser messages no longer make a document
  `unparseable`.
- Very complex CSS selectors raise `InvalidSelector` instead of `RecursionError`.
- `attr:NAME` with control characters is rejected by `Selector` instead of failing during
  evaluation.

## 0.1.0 - 2026-12-22

- Initial release: `evaluate` with CSS and XPath selectors and corpus-level match statistics.
