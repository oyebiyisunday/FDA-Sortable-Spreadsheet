"""Building and writing the sortable spreadsheet and the validation report."""
from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, List, Optional, Set

from .checks import Finding, resolve_tlc_source
from .lots import Genealogy
from .model import Dataset, Event

COLUMNS = [
    "Event type",
    "Traceability lot code",
    "Product description",
    "Quantity",
    "Unit of measure",
    "Event date",
    "Location of this event",
    "Previous source or subsequent recipient",
    "Traceability lot code source or reference",
    "Reference document type",
    "Reference document number",
    "Transformation event",
]

REPORT_COLUMNS = ["Severity", "Check", "Where", "Traceability lot code", "Message"]

_CTE_ORDER = {"Receiving": 0, "Transformation input": 1,
              "Transformation output": 2, "Shipping": 3}


@dataclass
class Request:
    """The scope of an FDA records request: products and dates, or lots."""
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    product: str = ""
    lots: Optional[Set[str]] = None
    notes: List[str] = field(default_factory=list)
    # Lots made from the matching product's lots (see with_downstream). Their
    # records are included even though their description does not match.
    downstream: Set[str] = field(default_factory=set)

    def matches(self, ev: Event) -> bool:
        if self.date_from and (ev.date is None or ev.date < self.date_from):
            return False
        if self.date_to and (ev.date is None or ev.date > self.date_to):
            return False
        if self.product and self.product.lower() not in ev.product_description.lower() \
                and ev.tlc not in self.downstream:
            return False
        if self.lots is not None and ev.tlc not in self.lots:
            return False
        return True

    def describe(self) -> str:
        parts = []
        if self.product:
            parts.append(f"product contains '{self.product}'")
            if self.downstream:
                parts.append("plus lots made from it: "
                             + ", ".join(sorted(self.downstream)))
        if self.date_from or self.date_to:
            parts.append(f"dates {self.date_from or 'any'} to {self.date_to or 'any'}")
        if self.lots is not None:
            parts.append(f"lots {', '.join(sorted(self.lots))}")
        return "; ".join(parts) or "all records"


def downstream_lots(ds: Dataset, product: str) -> Set[str]:
    """Lots made, directly or through several steps, from lots whose
    description contains ``product``, excluding lots that match it themselves."""
    text = product.lower()
    matching = {e.tlc for e in ds.events
                if e.tlc and text in e.product_description.lower()}
    gen = Genealogy(ds)
    made: Set[str] = set()
    for tlc in matching:
        made.update(lot for _, lot in gen.trace_forward(tlc))
    return made - matching


def _location_text(ds: Dataset, loc_id: str) -> str:
    if not loc_id:
        return ""
    loc = ds.locations.get(loc_id)
    return loc.description() if loc else f"[unknown location {loc_id}]"


def build_rows(ds: Dataset, request: Request) -> List[List[str]]:
    events = [e for e in ds.events if request.matches(e)]
    events.sort(key=lambda e: (e.tlc, e.date or date.min, _CTE_ORDER.get(e.cte, 9), e.row))
    rows = []
    for ev in events:
        source = resolve_tlc_source(ev, ds) if ev.cte != "Transformation input" else ""
        source_text = _location_text(ds, source) if source in ds.locations else source
        rows.append([
            ev.cte,
            ev.tlc,
            ev.product_description,
            ev.quantity_raw,
            ev.unit,
            ev.date.isoformat() if ev.date else ev.date_raw,
            _location_text(ds, ev.location_id),
            _location_text(ds, ev.other_location_id),
            source_text,
            ev.reference_doc_type,
            ev.reference_doc_number,
            ev.event_id,
        ])
    return rows


def _report_rows(findings: Iterable[Finding]) -> List[List[str]]:
    return [[f.severity, f.check, f.where, f.tlc, f.message] for f in findings]


def write_csv(path: str, header: List[str], rows: List[List[str]]) -> None:
    # utf-8-sig so that spreadsheet programs open accented text correctly
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)


def write_xlsx(path: str, rows: List[List[str]], findings: List[Finding],
               request: Request, generated: datetime) -> None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise RuntimeError("Excel output needs openpyxl: pip install openpyxl") from exc

    wb = Workbook()

    def sheet(ws, header, body, widths):
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="DCE6F0")
        for row_number, r in enumerate(body, start=2):
            ws.append(r)
            # Text from the records that starts with "=" stays text, never a formula.
            for col_number, value in enumerate(r, start=1):
                if isinstance(value, str) and value.startswith("="):
                    ws.cell(row=row_number, column=col_number).data_type = "s"
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, wdt in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = wdt

    ws = wb.active
    ws.title = "Records"
    sheet(ws, COLUMNS, rows, [22, 22, 30, 10, 12, 12, 45, 45, 40, 18, 20, 16])
    # Quantities as numbers so they sort numerically
    for (cell,) in ws.iter_rows(min_row=2, min_col=4, max_col=4):
        try:
            cell.value = float(str(cell.value).replace(",", ""))
        except (TypeError, ValueError):
            pass

    sheet(wb.create_sheet("Validation"), REPORT_COLUMNS, _report_rows(findings),
          [10, 30, 32, 22, 80])

    info = wb.create_sheet("About")
    errors = sum(f.severity == "ERROR" for f in findings)
    warnings = sum(f.severity == "WARNING" for f in findings)
    for line in [
        ("Generated", generated.strftime("%Y-%m-%d %H:%M")),
        ("Scope", request.describe()),
        ("Records", len(rows)),
        ("Validation errors", errors),
        ("Validation warnings", warnings),
        ("Tool", "fda-sheet (open source); see the project README"),
        ("Notice", "Prepared from the firm's own records. Not legal advice; "
                   "not endorsed by FDA; does not certify compliance."),
    ] + [("Note", n) for n in request.notes]:
        info.append(list(line))
    info.column_dimensions["A"].width = 20
    info.column_dimensions["B"].width = 100
    wb.save(path)


def write_outputs(out_dir: str, ds: Dataset, findings: List[Finding], request: Request,
                  xlsx: bool = True, generated: Optional[datetime] = None) -> List[str]:
    """Write the spreadsheet (CSV, and XLSX if requested) and the validation
    report. Returns the paths written."""
    generated = generated or datetime.now()
    os.makedirs(out_dir, exist_ok=True)
    rows = build_rows(ds, request)
    written = []
    path = os.path.join(out_dir, "fda_sortable_spreadsheet.csv")
    write_csv(path, COLUMNS, rows)
    written.append(path)
    path = os.path.join(out_dir, "validation_report.csv")
    write_csv(path, REPORT_COLUMNS, _report_rows(findings))
    written.append(path)
    if xlsx:
        path = os.path.join(out_dir, "fda_sortable_spreadsheet.xlsx")
        write_xlsx(path, rows, findings, request, generated)
        written.append(path)
    return written
