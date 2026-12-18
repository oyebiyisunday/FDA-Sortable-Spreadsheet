# FSMA204-Sortable-Spreadsheet (`fda-sheet`)

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25366591.svg)](https://doi.org/10.5281/zenodo.25366591)

A small, free, open-source tool that helps food companies prepare the **electronic sortable spreadsheet** that FDA can request under the Food Traceability Rule (FSMA Section 204; 21 CFR Part 1, Subpart S).

You export your receiving, production and shipping records from **any ERP** as CSV files. The tool:

1. **links the lots:** which received lots went into which produced lots, and where those were shipped;
2. **runs data-quality checks:** missing lot codes, missing lot-code sources, incomplete location descriptions, orphan lots, quantity and unit problems, dates out of order, duplicate lot codes;
3. **produces the spreadsheet**, one row per tracking event per lot, filtered to the products, dates or lots FDA asks about, plus a **validation report**.

It runs entirely on your own computer. **No data is uploaded anywhere.**

> **Notice.** This tool helps organize records a firm already holds. It is **not legal advice**, is **not endorsed by FDA**, and does **not** certify compliance. The output is only as complete and accurate as the records you supply. Read the rule and FDA's guidance, and confirm your own obligations, exemptions and the current compliance date.

---

## Quick start

Requires Python 3.10 or later. Excel output also needs `openpyxl`.

```bash
git clone https://github.com/oyebiyisunday/FSMA204-Sortable-Spreadsheet.git
cd FSMA204-Sortable-Spreadsheet
pip install ".[xlsx]"        # or: pip install .   (CSV output only)

fda-sheet build -i examples/salad -o output
```

You can also run it without installing: `python -m fda_sheet build -i examples/salad -o output`.

`output/` will contain:

| File | What it is |
|---|---|
| `fda_sortable_spreadsheet.csv` | The records, one row per event per lot, sorted by lot and date |
| `fda_sortable_spreadsheet.xlsx` | The same, as an Excel workbook with filters on, plus **Validation** and **About** sheets |
| `validation_report.csv` | Every problem found, with severity, the check, the file and row, and the lot |

The CSV holds your records exactly as exported. If a value begins with `=`, Excel may treat it as a formula when you open the CSV directly; the `.xlsx` file always stores such values as text, so open that one in Excel.

## Commands

```bash
# One product, plus anything made from it, over a date range (a typical FDA request)
fda-sheet build -i exports/ -o output --product romaine --with-downstream --from 2027-04-10 --to 2027-04-20

# One lot and every lot linked to it, backward and forward
fda-sheet build -i exports/ -o output --lot GPA-ROM-0412

# Check the data only
fda-sheet validate -i exports/

# Show what went into a lot, what was made from it, and where it was shipped
fda-sheet trace -i exports/ --lot GPA-ROM-0412
```

| Option | Meaning |
|---|---|
| `-i, --input-dir` | Folder with the four CSV files below |
| `-m, --mapping` | JSON file mapping your ERP's column headers to the tool's column names |
| `-o, --out` | Output folder (default `output`) |
| `--from`, `--to` | Date range, `YYYY-MM-DD`, inclusive |
| `--product` | Only products whose description contains this text (case-insensitive) |
| `--with-downstream` | With `--product`, also include the lots made from those lots (for example a salad kit made with romaine) and where they were shipped. A food that contains a listed food can itself be covered, so use this for outbreak requests |
| `--lot` | Only this lot and the lots linked to it; repeat for several lots |
| `--no-xlsx` | CSV output only |
| `--strict` | Exit with status 1 if any validation error is found (useful in scheduled jobs) |
| `--tolerance` | Allowed quantity imbalance per lot before a warning (default 0) |

## Input files

Put four CSV files in one folder. Blank copies with the right headers are in [`templates/`](templates). Dates are `YYYY-MM-DD`. Quantities use a dot for decimals; commas are read as thousands separators, so `1,5` is read as 15. Save files as UTF-8 (in Excel, "CSV UTF-8"); a file in another encoding is read as Windows-1252, with a warning to check accented characters. Each row describes **one lot**.

### `locations.csv`: every place used in the other files
| Column | Required | Notes |
|---|---|---|
| `location_id` | yes | Your own short code, used in the other files |
| `business_name` | yes | |
| `phone` | yes | |
| `address` | yes | Street address |
| `city` | yes | |
| `state`, `postal_code` | yes, for U.S. locations | |
| `country` | for locations outside the U.S. | Blank, `US`, `USA` or `United States` means a U.S. location; elsewhere `state` and `postal_code` may be blank |

### `receiving.csv`
| Column | Required | Notes |
|---|---|---|
| `tlc` | yes | The **supplier's** traceability lot code, not only your internal batch number |
| `product_description`, `quantity`, `unit`, `date` | yes | `date` = date received |
| `location_id` | yes | Where you received it |
| `previous_source_location_id` | yes | Who shipped it to you |
| `tlc_source_location_id` or `tlc_source_reference` | one of them | Where the lot code was assigned, or a reference to it |
| `reference_doc_type`, `reference_doc_number` | yes | For example "Bill of lading", "77810" |

### `transformation.csv`: one row per input lot used and per output lot produced
| Column | Required | Notes |
|---|---|---|
| `event_id` | yes | Groups inputs and outputs of one transformation, for example the production order |
| `role` | yes | `input` or `output` |
| `tlc` | yes | Input lot used, or the new lot code you assigned |
| `product_description`, `quantity`, `unit`, `date`, `location_id` | yes | For outputs, `location_id` is the lot-code source |
| `reference_doc_type`, `reference_doc_number` | yes, on output rows | For example "Production order", "1000456" |

### `shipping.csv`
| Column | Required | Notes |
|---|---|---|
| `tlc`, `product_description`, `quantity`, `unit`, `date` | yes | `date` = date shipped |
| `location_id` | yes | Where it was shipped from |
| `recipient_location_id` | yes | Who it was shipped to |
| `tlc_source_location_id` or `tlc_source_reference` | no | If blank, carried forward from the receiving or transformation record |
| `reference_doc_type`, `reference_doc_number` | yes | For example "Delivery", "80012345" |

## Using your ERP's own column names

You don't need to rename columns. Write a small JSON mapping file: the tool's column name on the left, your export's header on the right. Columns you leave out are expected under the tool's own names.

```json
{
  "receiving": { "tlc": "Vendor Batch", "date": "Posting Date", "location_id": "Plant" },
  "shipping":  { "tlc": "Batch", "date": "Actual GI Date", "recipient_location_id": "Ship-To Party" }
}
```

[`examples/sap_export/`](examples/sap_export) holds the example data with SAP-style headers, and [`examples/mapping_sap_example.json`](examples/mapping_sap_example.json) maps them. The headers are illustrative labels, not a definitive SAP layout. Map them to whatever your own export produces.

## The checks

| Check | Severity | What it catches |
|---|---|---|
| Missing TLC | Error | A record without a traceability lot code |
| Missing TLC source | Error | A received or shipped lot with no lot-code source or reference, even after carrying it forward |
| Missing location / Unknown location | Error | A blank location, or one not listed in `locations.csv` |
| Incomplete location description | Error | A location without business name, telephone, address or city, or a U.S. location without State or ZIP code (21 CFR 1.1310) |
| Orphan shipped lot | Error | A shipped lot that was never received or produced |
| Incomplete transformation | Error | A transformation with no inputs or no outputs |
| Duplicate TLC | Error / Warning | A lot code assigned twice, or one you assigned that matches one you received |
| Invalid quantity / date, missing unit or description | Error | Values that are blank or can't be read |
| Missing reference document | Error | No reference document type or number, such as a bill of lading, order or delivery (21 CFR 1.1340(a)(8), 1.1345(a)(8), 1.1350(a)(2)(vi)) |
| Duplicate row | Warning | The same row twice, often one export appended twice, which counts its quantity twice |
| Orphan input lot | Warning | A lot used in production with no receiving record |
| Quantity balance | Warning | More used and shipped than received and produced |
| Unit of measure | Warning | One lot recorded in different units |
| Date order | Warning | A lot used or shipped before it was received or produced |

Fix problems **at the source** (in the ERP) rather than in the exported files, so the next export is right too.

## Example

`examples/salad/` is a fully fictional case. Example Salads Co. receives a romaine lot (`GPA-ROM-0412`) from a grower-packer, makes a Caesar salad kit (`ESC-KIT-27105-A`), and ships it to two distribution centers. `examples/with_errors/` is the same data with three deliberate problems:

```text
$ fda-sheet validate -i examples/with_errors
Validation: 3 error(s), 0 warning(s)
  ERROR   Incomplete location description: Missing telephone (locations.csv 'DCC')
  ERROR   Missing TLC source [GPA-ROM-0412]: No traceability lot code source ... (receiving.csv row 1)
  ERROR   Orphan shipped lot [GPA-ROM-0999]: Lot was shipped but has no receiving or transformation record (shipping.csv row 3)
```

## Scope and limitations

- Covers **receiving, transformation and shipping**, the events most manufacturers and distributors perform. Harvesting, cooling, initial packing and first land-based receiving have additional data elements that aren't modelled yet.
- You choose which records to export. The tool doesn't decide which foods are on the Food Traceability List.
- If you receive a food from a supplier the rule doesn't cover, you assign the traceability lot code yourself (21 CFR 1.1345(b)). Record your own lot code in `tlc` and your own receiving location as `tlc_source_location_id`.
- Lot linking follows **transformation events** in your data. Lots mixed in bulk storage, backflushed without batch numbers, or reworked must be recorded as transformations to be linked.
- FDA publishes an optional template for the sortable spreadsheet. The column set here follows the rule's data elements and can be rearranged to match it.

## Method

The approach (mapping each required element to ERP fields, closing the common gaps, validating, and producing the spreadsheet) is described in the companion guide: Oyebiyi, S. M. (2026). *Mapping ERP Data to FSMA 204 Traceability Events: A Vendor-Neutral Method with Illustrative SAP Field Mappings* (Version 1.1). Zenodo. https://doi.org/10.5281/zenodo.25363946

## How to cite

Oyebiyi, S. M. (2026). *fda-sheet: FDA FSMA 204 sortable spreadsheet builder* (Version 0.2.1) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.25366591

Version 0.2.1 is archived on Zenodo under DOI [10.5281/zenodo.25366591](https://doi.org/10.5281/zenodo.25366591). To cite all versions, use [10.5281/zenodo.25366590](https://doi.org/10.5281/zenodo.25366590), which always resolves to the latest. See also [`CITATION.cff`](CITATION.cff).

## Development

```bash
python -m unittest discover -s tests
```

Issues and pull requests are welcome, especially mappings for other ERPs and real-world edge cases (with any confidential data removed).

## License

MIT. See [LICENSE](LICENSE). SAP is a trademark of SAP SE; this project is not affiliated with or endorsed by SAP SE or FDA.
