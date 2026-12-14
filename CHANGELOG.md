# Changelog

## 0.1.0 — 2026-12-13

First release.

- Reads receiving, transformation and shipping exports plus a locations list, with optional mapping of ERP column headers.
- Links lots through transformation events; `trace` shows what went into a lot, what was made from it, and where it was shipped.
- Thirteen data-quality checks, reported as errors or warnings.
- Writes the sortable spreadsheet as CSV and Excel (with Validation and About sheets), filtered by product, date range or lot.
- Synthetic examples, including one with deliberate errors; blank templates; 33 automated tests.
