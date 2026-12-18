# Changelog

## 0.2.1 — 2026-12-18

- **`--with-downstream`:** with `--product`, the spreadsheet also includes the lots made from the matching lots, and where they were shipped. A search for romaine can now return the salad kits made with it, which an outbreak request would cover. Without the option, `--product` still matches descriptions only; the README example now uses it.
- **Encoding:** a CSV that is not UTF-8, as Excel on Windows often saves it, is read as Windows-1252 with a warning, instead of stopping with a decoding error. A file that is neither gives a clear message.
- **New check, Duplicate row (warning):** an identical row repeated, which would count its quantity twice. 14 checks in all.
- README: how to record a lot received from a supplier the rule doesn't cover (21 CFR 1.1345(b)); `pip install ".[xlsx]"` quoted so it works in every shell.
- **Speed:** the checks no longer slow down with the square of the data size, and the Excel output no longer slows with every row (a slowdown introduced in 0.2.0). A full build of 100,000 rows, Excel included, takes about 20 seconds instead of tens of minutes; a test guards this.
- Mapping files: spaces around header names are ignored, as they already were in the export's own headers.
- README: open the `.xlsx`, not the CSV, in Excel when values may begin with `=`.
- The repository is renamed FSMA204-Sortable-Spreadsheet (was FDA-Sortable-Spreadsheet), so the name doesn't suggest an FDA product. The tool is still called `fda-sheet`.
- Requires Python 3.10 or later (3.9 reached end of life in October 2025). The automated tests now run on Python 3.10 to 3.14.
- 47 automated tests (39 before).

## 0.2.0 — 2026-12-18

Brings the checks in line with the rule text.

- **Location description:** a location must also have a city and, for a U.S. location (country blank, `US`, `USA` or `United States`), a State and ZIP code, as 21 CFR 1.1310 defines it. Missing parts are errors.
- **Reference document:** a missing reference document type or number on a receiving, shipping or transformation-output row is now an **error**, not a warning, because the rule requires both (21 CFR 1.1340(a)(8), 1.1345(a)(8), 1.1350(a)(2)(vi)). The type is now checked as well as the number.
- **Excel output:** text from the records that starts with `=` is stored as text, never as a formula.
- **`build --lot`:** a lot that does not appear in the records is now reported, on screen and on the About sheet, instead of producing an empty spreadsheet without comment.
- README: input columns marked required where the rule requires them; a note that quantities use a dot for decimals; cites the published method guide (DOI 10.5281/zenodo.25363946).
- Added `.zenodo.json` and the author's ORCID iD for archiving on Zenodo.
- 39 automated tests (33 before).

## 0.1.0 — 2026-12-13

First release.

- Reads receiving, transformation and shipping exports plus a locations list, with optional mapping of ERP column headers.
- Links lots through transformation events; `trace` shows what went into a lot, what was made from it, and where it was shipped.
- Thirteen data-quality checks, reported as errors or warnings.
- Writes the sortable spreadsheet as CSV and Excel (with Validation and About sheets), filtered by product, date range or lot.
- Synthetic examples, including one with deliberate errors; blank templates; 33 automated tests.
