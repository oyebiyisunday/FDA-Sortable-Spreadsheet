"""Data-quality checks run before the spreadsheet is produced.

Each finding has a severity:

* ``ERROR``   a required element is missing or unusable; fix before relying on the output
* ``WARNING`` something that is often a data problem and should be reviewed
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List, Optional, Set

from .lots import Genealogy
from .model import Dataset, Event

ERROR = "ERROR"
WARNING = "WARNING"


@dataclass
class Finding:
    severity: str
    check: str
    where: str
    tlc: str
    message: str


_DOMESTIC = {"", "US", "USA", "U.S.", "U.S.A.", "UNITED STATES",
             "UNITED STATES OF AMERICA"}


def is_domestic(country: str) -> bool:
    """True for a U.S. location, or one whose country is left blank."""
    return (country or "").strip().upper() in _DOMESTIC


def resolve_tlc_source(ev: Event, ds: Dataset) -> str:
    """The traceability lot code source for an event: as recorded on the row,
    or, for a shipped lot, carried forward from where the lot was received or
    produced. Returns a location id or a free-text reference, or ''."""
    if ev.tlc_source_location_id or ev.tlc_source_reference:
        return ev.tlc_source_location_id or ev.tlc_source_reference
    if ev.cte == "Shipping":
        for other in ds.events:
            if other.tlc != ev.tlc:
                continue
            if other.cte == "Transformation output" and other.location_id:
                return other.location_id
            if other.cte == "Receiving" and (other.tlc_source_location_id
                                             or other.tlc_source_reference):
                return other.tlc_source_location_id or other.tlc_source_reference
    return ""


def run_checks(ds: Dataset, quantity_tolerance: Decimal = Decimal("0")) -> List[Finding]:
    findings: List[Finding] = []

    def add(sev: str, check: str, where: str, tlc: str, msg: str) -> None:
        findings.append(Finding(sev, check, where, tlc, msg))

    for where, msg in ds.load_problems:
        add(ERROR, "Input format", where, "", msg)
    for where, msg in ds.load_warnings:
        add(WARNING, "Input format", where, "", msg)

    # --- Exact duplicate rows (often the same export appended twice) --------
    first_seen: Dict[tuple, Event] = {}
    for ev in ds.events:
        key = (ev.cte, ev.event_id, ev.tlc, ev.product_description, ev.quantity_raw,
               ev.unit, ev.date_raw, ev.location_id, ev.other_location_id,
               ev.tlc_source_location_id, ev.tlc_source_reference,
               ev.reference_doc_type, ev.reference_doc_number)
        if key in first_seen:
            add(WARNING, "Duplicate row", ev.where(), ev.tlc,
                f"Same as {first_seen[key].where()}; if it is a repeat, its "
                "quantity is counted twice")
        else:
            first_seen[key] = ev

    # --- Row-level completeness -------------------------------------------
    for ev in ds.events:
        if not ev.tlc:
            add(ERROR, "Missing TLC", ev.where(), "",
                f"{ev.cte} record has no traceability lot code")
        if not ev.product_description:
            add(ERROR, "Missing product description", ev.where(), ev.tlc,
                "Product description is blank")
        if ev.quantity is None:
            add(ERROR, "Invalid quantity", ev.where(), ev.tlc,
                f"Quantity '{ev.quantity_raw}' is blank or not a number")
        elif ev.quantity < 0:
            add(ERROR, "Invalid quantity", ev.where(), ev.tlc, "Quantity is negative")
        if not ev.unit:
            add(ERROR, "Missing unit of measure", ev.where(), ev.tlc,
                "Unit of measure is blank")
        if ev.date is None:
            add(ERROR, "Invalid date", ev.where(), ev.tlc,
                f"Date '{ev.date_raw}' is blank or not in YYYY-MM-DD form")
        if ev.cte in ("Receiving", "Shipping") and not resolve_tlc_source(ev, ds):
            add(ERROR, "Missing TLC source", ev.where(), ev.tlc,
                "No traceability lot code source or source reference, and none "
                "could be carried forward from receiving or transformation")
        # Reference document type and number are required data elements for
        # receiving, shipping and transformation (21 CFR 1.1345(a)(8),
        # 1.1340(a)(8), 1.1350(a)(2)(vi)).
        if ev.cte in ("Receiving", "Shipping", "Transformation output"):
            missing_ref = [label for label, value in
                           [("type", ev.reference_doc_type),
                            ("number", ev.reference_doc_number)] if not value]
            if missing_ref:
                add(ERROR, "Missing reference document", ev.where(), ev.tlc,
                    "No reference document " + " or ".join(missing_ref) +
                    " (for example a bill of lading, purchase order, delivery or "
                    "production order)")
        if ev.cte.startswith("Transformation") and not ev.event_id:
            add(ERROR, "Missing transformation event id", ev.where(), ev.tlc,
                "event_id is blank, so this lot cannot be linked")

    # --- Location completeness ---------------------------------------------
    used: Dict[str, str] = {}
    for ev in ds.events:
        for loc_id in (ev.location_id, ev.other_location_id, ev.tlc_source_location_id):
            if loc_id:
                used.setdefault(loc_id, ev.where())
        if not ev.location_id:
            add(ERROR, "Missing location", ev.where(), ev.tlc,
                "location_id is blank")
        if ev.cte in ("Receiving", "Shipping") and not ev.other_location_id:
            who = "previous source" if ev.cte == "Receiving" else "recipient"
            add(ERROR, "Missing location", ev.where(), ev.tlc,
                f"The {who} location is blank")
    for loc_id, first_use in sorted(used.items()):
        loc = ds.locations.get(loc_id)
        if loc is None:
            add(ERROR, "Unknown location", first_use, "",
                f"Location '{loc_id}' is used but not listed in locations.csv")
            continue
        # 21 CFR 1.1310: business name, phone, physical address, and city, State
        # and ZIP code for domestic locations; comparable information, including
        # country, for foreign ones. A blank country is treated as domestic.
        parts = [("business name", loc.business_name), ("telephone", loc.phone),
                 ("address", loc.address), ("city", loc.city)]
        if is_domestic(loc.country):
            parts += [("state", loc.state), ("ZIP code", loc.postal_code)]
        missing = [label for label, value in parts if not value]
        if missing:
            add(ERROR, "Incomplete location description", f"locations.csv '{loc_id}'", "",
                "Missing " + ", ".join(missing))

    # --- Lot linking -------------------------------------------------------
    received: Set[str] = {e.tlc for e in ds.by_cte("Receiving") if e.tlc}
    produced: Set[str] = {e.tlc for e in ds.by_cte("Transformation output") if e.tlc}
    for ev in ds.by_cte("Transformation input"):
        if ev.tlc and ev.tlc not in received and ev.tlc not in produced:
            add(WARNING, "Orphan input lot", ev.where(), ev.tlc,
                "Lot was used in transformation but has no receiving record and "
                "was not produced here")
    for ev in ds.by_cte("Shipping"):
        if ev.tlc and ev.tlc not in received and ev.tlc not in produced:
            add(ERROR, "Orphan shipped lot", ev.where(), ev.tlc,
                "Lot was shipped but has no receiving or transformation record")
    gen = Genealogy(ds)
    event_ids = defaultdict(lambda: {"input": 0, "output": 0})
    for ev in ds.events:
        if ev.cte == "Transformation input" and ev.event_id:
            event_ids[ev.event_id]["input"] += 1
        elif ev.cte == "Transformation output" and ev.event_id:
            event_ids[ev.event_id]["output"] += 1
    for event_id, counts in sorted(event_ids.items()):
        if not counts["input"] or not counts["output"]:
            missing = "inputs" if not counts["input"] else "outputs"
            add(ERROR, "Incomplete transformation", f"transformation.csv event '{event_id}'",
                "", f"Transformation event has no {missing}")

    # --- Duplicate TLC assignment -----------------------------------------
    out_events: Dict[str, Set[str]] = defaultdict(set)
    for ev in ds.by_cte("Transformation output"):
        if ev.tlc:
            out_events[ev.tlc].add(ev.event_id)
    for tlc, ids in sorted(out_events.items()):
        if len(ids) > 1:
            add(ERROR, "Duplicate TLC", "transformation.csv", tlc,
                f"Lot code assigned by more than one transformation event: "
                f"{', '.join(sorted(ids))}")
        if tlc in received:
            add(WARNING, "Duplicate TLC", "transformation.csv", tlc,
                "Lot code you assigned is also a lot code you received")

    # --- Units and quantity balance ----------------------------------------
    units: Dict[str, Set[str]] = defaultdict(set)
    for ev in ds.events:
        if ev.tlc and ev.unit:
            units[ev.tlc].add(ev.unit.strip().lower())
    for tlc, us in sorted(units.items()):
        if len(us) > 1:
            add(WARNING, "Unit of measure", "all files", tlc,
                f"Lot is recorded in more than one unit ({', '.join(sorted(us))}); "
                "quantities cannot be balanced")

    def total(cte: str, tlc: str) -> Optional[Decimal]:
        qs = [e.quantity for e in ds.by_cte(cte) if e.tlc == tlc]
        if any(q is None for q in qs):
            return None
        return sum(qs, Decimal("0"))

    for tlc in sorted(t for t in units if len(units[t]) == 1):
        came_in = [total("Receiving", tlc), total("Transformation output", tlc)]
        went_out = [total("Transformation input", tlc), total("Shipping", tlc)]
        if None in came_in or None in went_out:
            continue
        inflow, outflow = sum(came_in), sum(went_out)
        if inflow and outflow > inflow + quantity_tolerance:
            add(WARNING, "Quantity balance", "all files", tlc,
                f"More used and shipped ({outflow}) than received and produced "
                f"({inflow})")

    # --- Date order ---------------------------------------------------------
    first_in: Dict[str, Event] = {}
    for ev in ds.by_cte("Receiving") + ds.by_cte("Transformation output"):
        if ev.tlc and ev.date and (ev.tlc not in first_in or ev.date < first_in[ev.tlc].date):
            first_in[ev.tlc] = ev
    for ev in ds.by_cte("Transformation input") + ds.by_cte("Shipping"):
        start = first_in.get(ev.tlc)
        if ev.date and start and ev.date < start.date:
            add(WARNING, "Date order", ev.where(), ev.tlc,
                f"{ev.cte} on {ev.date} is before the lot was "
                f"{'received' if start.cte == 'Receiving' else 'produced'} "
                f"on {start.date} ({start.where()})")
    for out_tlc, ins in gen.backward.items():
        out_dates = [e.date for e in ds.by_cte("Transformation output")
                     if e.tlc == out_tlc and e.date]
        for in_tlc in ins:
            in_dates = [e.date for e in ds.by_cte("Transformation input")
                        if e.tlc == in_tlc and e.date]
            if out_dates and in_dates and min(out_dates) < min(in_dates):
                add(WARNING, "Date order", "transformation.csv", out_tlc,
                    f"Output lot dated before its input lot {in_tlc} was used")

    order = {ERROR: 0, WARNING: 1}
    findings.sort(key=lambda f: (order[f.severity], f.check, f.tlc, f.where))
    return findings
