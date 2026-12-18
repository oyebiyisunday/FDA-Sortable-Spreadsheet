"""Command-line interface: ``fda-sheet build | validate | trace``."""
from __future__ import annotations

import argparse
import sys
from datetime import date
from decimal import Decimal
from typing import List, Optional

from . import __version__
from .checks import ERROR, WARNING, run_checks
from .lots import Genealogy
from .model import InputError, load
from .output import Request, downstream_lots, write_outputs

NOTICE = ("Not legal advice. Not endorsed by FDA. Output is only as complete as "
          "the records you supply.")


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a date in YYYY-MM-DD form")


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--input-dir", "-i", required=True,
                   help="folder holding locations.csv, receiving.csv, "
                        "transformation.csv and shipping.csv")
    p.add_argument("--mapping", "-m",
                   help="JSON file mapping your ERP column headers to the tool's columns")


def _print_findings(findings, limit: int = 25) -> None:
    errors = [f for f in findings if f.severity == ERROR]
    warnings = [f for f in findings if f.severity == WARNING]
    print(f"Validation: {len(errors)} error(s), {len(warnings)} warning(s)")
    for f in findings[:limit]:
        lot = f" [{f.tlc}]" if f.tlc else ""
        print(f"  {f.severity:<7} {f.check}{lot}: {f.message} ({f.where})")
    if len(findings) > limit:
        print(f"  ... {len(findings) - limit} more in the validation report")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fda-sheet",
        description="Build the FDA FSMA 204 electronic sortable spreadsheet from ERP "
                    "exports, with lot linking and data-quality checks. " + NOTICE)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="validate the records and write the spreadsheet")
    _common(b)
    b.add_argument("--out", "-o", default="output", help="output folder (default: output)")
    b.add_argument("--from", dest="date_from", type=_date, help="first date, YYYY-MM-DD")
    b.add_argument("--to", dest="date_to", type=_date, help="last date, YYYY-MM-DD")
    b.add_argument("--product", default="",
                   help="only products whose description contains this text")
    b.add_argument("--with-downstream", action="store_true",
                   help="with --product, also include the lots made from the "
                        "matching lots (for example kits made with the product) "
                        "and where they were shipped")
    b.add_argument("--lot", action="append", default=[],
                   help="only this lot and every lot linked to it (repeatable)")
    b.add_argument("--no-xlsx", action="store_true", help="write CSV only")
    b.add_argument("--strict", action="store_true",
                   help="exit with status 1 if any validation error is found")
    b.add_argument("--tolerance", type=Decimal, default=Decimal("0"),
                   help="allowed quantity imbalance per lot (default 0)")

    v = sub.add_parser("validate", help="run the data-quality checks only")
    _common(v)
    v.add_argument("--tolerance", type=Decimal, default=Decimal("0"))

    t = sub.add_parser("trace", help="show the lots linked to one lot, backward and forward")
    _common(t)
    t.add_argument("--lot", required=True, help="traceability lot code to trace")

    args = parser.parse_args(argv)
    try:
        ds = load(args.input_dir, args.mapping)
    except (InputError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.command == "trace":
        gen = Genealogy(ds)
        known = {e.tlc for e in ds.events}
        if args.lot not in known:
            print(f"Lot '{args.lot}' does not appear in the records.", file=sys.stderr)
            return 1
        print(f"Lot {args.lot}")
        back, fwd = gen.trace_back(args.lot), gen.trace_forward(args.lot)
        print("  Went into it (trace back):" if back else "  Went into it: none recorded")
        for depth, lot in back:
            print(f"    {'  ' * (depth - 1)}<- {lot}")
        print("  Made from it (trace forward):" if fwd else "  Made from it: none recorded")
        for depth, lot in fwd:
            print(f"    {'  ' * (depth - 1)}-> {lot}")
        related = gen.related(args.lot)
        for ev in sorted((e for e in ds.by_cte("Shipping") if e.tlc in related),
                         key=lambda e: (e.date or date.min, e.tlc)):
            loc = ds.locations.get(ev.other_location_id)
            who = loc.business_name if loc else ev.other_location_id
            print(f"  Shipped: {ev.tlc} {ev.quantity_raw} {ev.unit} on {ev.date_raw} to {who}")
        return 0

    findings = run_checks(ds, quantity_tolerance=args.tolerance)
    if args.command == "validate":
        _print_findings(findings)
        return 1 if any(f.severity == ERROR for f in findings) else 0

    lots = None
    notes = []
    if args.lot:
        gen = Genealogy(ds)
        known = {e.tlc for e in ds.events}
        lots = set()
        for lot in args.lot:
            if lot not in known:
                notes.append(f"Lot '{lot}' does not appear in the records.")
                print(f"Note: {notes[-1]}")
            lots |= gen.related(lot)
    downstream = set()
    if args.with_downstream:
        if args.product:
            downstream = downstream_lots(ds, args.product)
        else:
            notes.append("--with-downstream has no effect without --product.")
            print(f"Note: {notes[-1]}")
    request = Request(date_from=args.date_from, date_to=args.date_to,
                      product=args.product, lots=lots, notes=notes,
                      downstream=downstream)
    try:
        written = write_outputs(args.out, ds, findings, request, xlsx=not args.no_xlsx)
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    _print_findings(findings)
    print(f"Scope: {request.describe()}")
    for path in written:
        print(f"Wrote {path}")
    print(NOTICE)
    if args.strict and any(f.severity == ERROR for f in findings):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
