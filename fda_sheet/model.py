"""Loading ERP exports into a common event model.

Four CSV files are read from an input directory:

* ``locations.csv``       one row per location (your sites, suppliers, customers)
* ``receiving.csv``       one row per lot received
* ``transformation.csv``  one row per input lot used or output lot produced
* ``shipping.csv``        one row per lot shipped

Column names can be mapped from whatever an ERP export uses through an optional
JSON mapping file (see ``examples/mapping_sap_example.json``).
"""
from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional

# Canonical column names for each input file. Required columns must be present
# in the file (after mapping); optional ones may be absent.
SCHEMA: Dict[str, Dict[str, List[str]]] = {
    "locations": {
        "required": ["location_id", "business_name", "phone", "address"],
        "optional": ["city", "state", "postal_code", "country"],
    },
    "receiving": {
        "required": ["tlc", "product_description", "quantity", "unit", "date",
                     "location_id", "previous_source_location_id"],
        "optional": ["tlc_source_location_id", "tlc_source_reference",
                     "reference_doc_type", "reference_doc_number"],
    },
    "transformation": {
        "required": ["event_id", "role", "tlc", "product_description", "quantity",
                     "unit", "date", "location_id"],
        "optional": ["reference_doc_type", "reference_doc_number"],
    },
    "shipping": {
        "required": ["tlc", "product_description", "quantity", "unit", "date",
                     "location_id", "recipient_location_id"],
        "optional": ["tlc_source_location_id", "tlc_source_reference",
                     "reference_doc_type", "reference_doc_number"],
    },
}

FILES = {name: f"{name}.csv" for name in SCHEMA}


class InputError(Exception):
    """Raised when an input file is missing or lacks required columns."""


@dataclass
class Location:
    location_id: str
    business_name: str = ""
    phone: str = ""
    address: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = ""

    def description(self) -> str:
        """One-line location description: name, address, phone."""
        place = ", ".join(p for p in [self.address, self.city, self.state,
                                      self.postal_code, self.country] if p)
        parts = [p for p in [self.business_name, place] if p]
        if self.phone:
            parts.append(f"Tel. {self.phone}")
        return "; ".join(parts)


@dataclass
class Event:
    """One Critical Tracking Event row for one traceability lot."""
    cte: str                      # Receiving | Transformation input | Transformation output | Shipping
    source_file: str
    row: int                      # 1-based data row number in the source file (header is row 0)
    tlc: str
    product_description: str
    quantity_raw: str
    unit: str
    date_raw: str
    location_id: str
    other_location_id: str = ""   # previous source (receiving) or recipient (shipping)
    tlc_source_location_id: str = ""
    tlc_source_reference: str = ""
    reference_doc_type: str = ""
    reference_doc_number: str = ""
    event_id: str = ""            # transformation event identifier
    quantity: Optional[Decimal] = None
    date: Optional[date] = None

    def where(self) -> str:
        return f"{self.source_file} row {self.row}"


@dataclass
class Dataset:
    locations: Dict[str, Location] = field(default_factory=dict)
    events: List[Event] = field(default_factory=list)
    load_problems: List[tuple] = field(default_factory=list)  # (where, message)
    load_warnings: List[tuple] = field(default_factory=list)  # (where, message)

    _index: Optional[tuple] = field(default=None, repr=False, compare=False)

    def by_cte(self, cte: str) -> List[Event]:
        return [e for e in self.events if e.cte == cte]

    def events_for(self, tlc: str, cte: Optional[str] = None) -> List[Event]:
        """Events for one lot, in file order, optionally of one event type.
        Uses an index built once, so checks stay fast on large exports."""
        if self._index is None or self._index[0] != len(self.events):
            by_tlc: Dict[str, List[Event]] = {}
            for e in self.events:
                by_tlc.setdefault(e.tlc, []).append(e)
            self._index = (len(self.events), by_tlc)
        found = self._index[1].get(tlc, [])
        return found if cte is None else [e for e in found if e.cte == cte]


def _parse_decimal(text: str) -> Optional[Decimal]:
    text = (text or "").strip().replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _parse_date(text: str) -> Optional[date]:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def load_mapping(path: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Read a mapping file: {"receiving": {"tlc": "Vendor Batch", ...}, ...}.

    Keys are canonical column names; values are the column headers in the ERP
    export. Unmapped columns are expected under their canonical names.
    """
    if not path:
        return {}
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    mapping: Dict[str, Dict[str, str]] = {}
    for name, cols in raw.items():
        if name.startswith("_"):
            continue  # allow "_comment" keys
        if name not in SCHEMA:
            raise InputError(f"Mapping file names an unknown input '{name}'. "
                             f"Expected one of: {', '.join(SCHEMA)}")
        # Headers are compared without surrounding spaces, as the export's are.
        mapping[name] = {k.strip(): str(v).strip() for k, v in cols.items()
                         if not k.startswith("_")}
    return mapping


def _read_text(path: str, warnings: Optional[List[tuple]] = None) -> str:
    """Read a CSV file as UTF-8, or, failing that, as Windows-1252, the
    encoding Excel on Windows commonly uses for "CSV (Comma delimited)"."""
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        text = data.decode("cp1252")
    except UnicodeDecodeError:
        raise InputError(f"{os.path.basename(path)} is not UTF-8 or Windows-1252 text. "
                         "Save it as \"CSV UTF-8\" and try again.")
    if warnings is not None:
        warnings.append((os.path.basename(path),
                         "File is not UTF-8; it was read as Windows-1252. Check that "
                         "accented characters look right, or save it as \"CSV UTF-8\"."))
    return text


def _read_rows(path: str, name: str, mapping: Dict[str, str],
               warnings: Optional[List[tuple]] = None) -> List[Dict[str, str]]:
    if not os.path.exists(path):
        raise InputError(f"Missing input file: {path}")
    with io.StringIO(_read_text(path, warnings), newline="") as fh:
        reader = csv.DictReader(fh)
        headers = [h.strip() for h in (reader.fieldnames or [])]
        reader.fieldnames = headers
        source_for = {canon: mapping.get(canon, canon) for canon in
                      SCHEMA[name]["required"] + SCHEMA[name]["optional"]}
        missing = [f"{canon} (looked for column '{src}')"
                   for canon, src in source_for.items()
                   if canon in SCHEMA[name]["required"] and src not in headers]
        if missing:
            raise InputError(f"{os.path.basename(path)} is missing required columns: "
                             + "; ".join(missing))
        rows = []
        for raw in reader:
            rows.append({canon: (raw.get(src) or "").strip()
                         for canon, src in source_for.items()})
        return rows


def load(input_dir: str, mapping_path: Optional[str] = None) -> Dataset:
    """Load all four input files from ``input_dir`` into a Dataset."""
    mapping = load_mapping(mapping_path)
    ds = Dataset()
    paths = {name: os.path.join(input_dir, fname) for name, fname in FILES.items()}

    def rows(name: str) -> List[Dict[str, str]]:
        return _read_rows(paths[name], name, mapping.get(name, {}), ds.load_warnings)

    for i, r in enumerate(rows("locations"), start=1):
        loc_id = r["location_id"]
        if not loc_id:
            ds.load_problems.append((f"locations.csv row {i}", "location_id is blank"))
            continue
        if loc_id in ds.locations:
            ds.load_problems.append((f"locations.csv row {i}",
                                     f"location_id '{loc_id}' appears more than once"))
        ds.locations[loc_id] = Location(**{k: r.get(k, "") for k in
                                           Location.__dataclass_fields__})

    def add(cte: str, fname: str, i: int, r: Dict[str, str], **extra) -> None:
        ev = Event(cte=cte, source_file=fname, row=i, tlc=r["tlc"],
                   product_description=r["product_description"],
                   quantity_raw=r["quantity"], unit=r["unit"], date_raw=r["date"],
                   location_id=r["location_id"],
                   reference_doc_type=r.get("reference_doc_type", ""),
                   reference_doc_number=r.get("reference_doc_number", ""), **extra)
        ev.quantity = _parse_decimal(ev.quantity_raw)
        ev.date = _parse_date(ev.date_raw)
        ds.events.append(ev)

    for i, r in enumerate(rows("receiving"), start=1):
        add("Receiving", "receiving.csv", i, r,
            other_location_id=r["previous_source_location_id"],
            tlc_source_location_id=r.get("tlc_source_location_id", ""),
            tlc_source_reference=r.get("tlc_source_reference", ""))

    for i, r in enumerate(rows("transformation"), start=1):
        role = r["role"].strip().lower()
        if role not in ("input", "output"):
            ds.load_problems.append((f"transformation.csv row {i}",
                                     f"role must be 'input' or 'output', not '{r['role']}'"))
            continue
        cte = "Transformation input" if role == "input" else "Transformation output"
        # The place where a lot is transformed is the traceability lot code source
        # for the new lot.
        add(cte, "transformation.csv", i, r, event_id=r["event_id"],
            tlc_source_location_id=r["location_id"] if role == "output" else "")

    for i, r in enumerate(rows("shipping"), start=1):
        add("Shipping", "shipping.csv", i, r,
            other_location_id=r["recipient_location_id"],
            tlc_source_location_id=r.get("tlc_source_location_id", ""),
            tlc_source_reference=r.get("tlc_source_reference", ""))

    return ds
