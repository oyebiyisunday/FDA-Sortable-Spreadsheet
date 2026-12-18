import csv
import io
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import date

from fda_sheet.checks import ERROR, WARNING, run_checks
from fda_sheet.cli import main
from fda_sheet.lots import Genealogy
from fda_sheet.model import InputError, load
from fda_sheet.output import COLUMNS, Request, build_rows, downstream_lots, write_outputs

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(HERE, "..", "examples")
SALAD = os.path.join(EXAMPLES, "salad")
SAP = os.path.join(EXAMPLES, "sap_export")
SAP_MAP = os.path.join(EXAMPLES, "mapping_sap_example.json")
WITH_ERRORS = os.path.join(EXAMPLES, "with_errors")


def checks_named(findings, name):
    return [f for f in findings if f.check == name]


class CopyMixin:
    """Gives each test a private copy of the salad example to modify."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for name in os.listdir(SALAD):
            shutil.copy(os.path.join(SALAD, name), self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def edit(self, fname, old, new):
        path = os.path.join(self.dir, fname)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn(old, text)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, new))

    def append(self, fname, line):
        with open(os.path.join(self.dir, fname), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


class LoadTests(unittest.TestCase):
    def test_loads_all_events(self):
        ds = load(SALAD)
        self.assertEqual(len(ds.locations), 5)
        self.assertEqual(len(ds.by_cte("Receiving")), 2)
        self.assertEqual(len(ds.by_cte("Transformation input")), 2)
        self.assertEqual(len(ds.by_cte("Transformation output")), 1)
        self.assertEqual(len(ds.by_cte("Shipping")), 2)

    def test_mapping_gives_same_result_as_canonical_headers(self):
        a = build_rows(load(SALAD), Request())
        b = build_rows(load(SAP, SAP_MAP), Request())
        self.assertEqual(a, b)

    def test_mapping_ignores_spaces_around_headers(self):
        import json
        with open(SAP_MAP, encoding="utf-8") as fh:
            mapping = json.load(fh)
        mapping["receiving"]["tlc"] = " Vendor Batch "
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "map.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(mapping, fh)
            self.assertEqual(build_rows(load(SAP, path), Request()),
                             build_rows(load(SALAD), Request()))
        finally:
            shutil.rmtree(d)

    def test_missing_required_column_is_reported(self):
        with self.assertRaises(InputError) as ctx:
            load(SAP)  # SAP-style headers without the mapping file
        self.assertIn("missing required columns", str(ctx.exception))

    def test_missing_file_is_reported(self):
        empty = tempfile.mkdtemp()
        try:
            with self.assertRaises(InputError):
                load(empty)
        finally:
            shutil.rmtree(empty)


class GenealogyTests(unittest.TestCase):
    def setUp(self):
        self.gen = Genealogy(load(SALAD))

    def test_trace_forward(self):
        self.assertEqual(self.gen.trace_forward("GPA-ROM-0412"), [(1, "ESC-KIT-27105-A")])

    def test_trace_back(self):
        self.assertEqual(sorted(lot for _, lot in self.gen.trace_back("ESC-KIT-27105-A")),
                         ["DRS-CAE-1180", "GPA-ROM-0412"])

    def test_related_follows_the_chain_not_co_ingredients(self):
        # The dressing went into the same kit, but it is not part of the
        # romaine lot's chain, so it is not pulled in.
        self.assertEqual(self.gen.related("GPA-ROM-0412"),
                         {"GPA-ROM-0412", "ESC-KIT-27105-A"})
        self.assertEqual(self.gen.related("ESC-KIT-27105-A"),
                         {"ESC-KIT-27105-A", "GPA-ROM-0412", "DRS-CAE-1180"})


class CleanDataTests(unittest.TestCase):
    def test_clean_example_has_no_findings(self):
        self.assertEqual(run_checks(load(SALAD)), [])


class CheckTests(CopyMixin, unittest.TestCase):
    def findings(self):
        return run_checks(load(self.dir))

    def test_missing_tlc(self):
        self.edit("receiving.csv", "GPA-ROM-0412,", ",")
        self.assertTrue(checks_named(self.findings(), "Missing TLC"))

    def test_missing_tlc_source_on_receiving(self):
        self.edit("receiving.csv", "GPA-SHED,GPA-SHED,,", "GPA-SHED,,,")
        f = checks_named(self.findings(), "Missing TLC source")
        self.assertEqual([x.tlc for x in f], ["GPA-ROM-0412"])
        self.assertEqual(f[0].severity, ERROR)

    def test_tlc_source_carried_forward_to_shipping(self):
        # Shipping rows leave the source blank; it comes from the transformation.
        rows = build_rows(load(self.dir), Request(lots={"ESC-KIT-27105-A"}))
        shipped = [r for r in rows if r[0] == "Shipping"]
        self.assertTrue(all(r[8].startswith("Example Salads Co.") for r in shipped))

    def test_unknown_location(self):
        self.edit("shipping.csv", ",DCB,", ",DCX,")
        f = checks_named(self.findings(), "Unknown location")
        self.assertTrue(any("DCX" in x.message for x in f))

    def test_incomplete_location(self):
        self.edit("locations.csv", "(fictional),555-0122,", "(fictional),,")
        f = checks_named(self.findings(), "Incomplete location description")
        self.assertEqual(len(f), 1)
        self.assertIn("telephone", f[0].message)

    def test_orphan_shipped_lot(self):
        self.append("shipping.csv",
                    'ZZZ-1,"Thing",1,cases,2027-04-18,ESC-ANY,DCB,ESC-ANY,,Delivery,1')
        f = checks_named(self.findings(), "Orphan shipped lot")
        self.assertEqual([x.tlc for x in f], ["ZZZ-1"])

    def test_orphan_input_lot_is_warning(self):
        self.append("transformation.csv",
                    'PO-1000456,input,ZZZ-2,"Croutons",5,cases,2027-04-15,ESC-ANY,'
                    'Production order,1000456')
        f = checks_named(self.findings(), "Orphan input lot")
        self.assertEqual([(x.tlc, x.severity) for x in f], [("ZZZ-2", WARNING)])

    def test_quantity_balance(self):
        self.edit("transformation.csv", "GPA-ROM-0412,\"Romaine hearts, 3-pack\",380",
                  "GPA-ROM-0412,\"Romaine hearts, 3-pack\",450")
        f = checks_named(self.findings(), "Quantity balance")
        self.assertEqual([x.tlc for x in f], ["GPA-ROM-0412"])

    def test_quantity_tolerance(self):
        self.edit("transformation.csv", "GPA-ROM-0412,\"Romaine hearts, 3-pack\",380",
                  "GPA-ROM-0412,\"Romaine hearts, 3-pack\",402")
        from decimal import Decimal
        self.assertFalse(checks_named(run_checks(load(self.dir), Decimal("5")),
                                      "Quantity balance"))

    def test_mixed_units(self):
        self.edit("shipping.csv", "1200,cases,2027-04-17", "1200,pallets,2027-04-17")
        self.assertTrue(checks_named(self.findings(), "Unit of measure"))

    def test_date_order(self):
        self.edit("shipping.csv", "2027-04-16", "2027-04-10")
        f = checks_named(self.findings(), "Date order")
        self.assertTrue(any(x.tlc == "ESC-KIT-27105-A" for x in f))

    def test_invalid_date_and_quantity(self):
        self.edit("receiving.csv", "400,cases,2027-04-14", "four hundred,cases,14/04/2027")
        names = {x.check for x in self.findings()}
        self.assertIn("Invalid date", names)
        self.assertIn("Invalid quantity", names)

    def test_duplicate_tlc_assignment(self):
        self.append("transformation.csv",
                    'PO-2,input,GPA-ROM-0412,"Romaine hearts, 3-pack",10,cases,2027-04-16,'
                    'ESC-ANY,Production order,2')
        self.append("transformation.csv",
                    'PO-2,output,ESC-KIT-27105-A,"Caesar salad kit, 300 g",60,cases,'
                    '2027-04-16,ESC-ANY,Production order,2')
        self.assertTrue(any(x.severity == ERROR for x in
                            checks_named(self.findings(), "Duplicate TLC")))

    def test_bad_role(self):
        self.edit("transformation.csv", "PO-1000456,output,", "PO-1000456,made,")
        names = {x.check for x in self.findings()}
        self.assertIn("Input format", names)
        self.assertIn("Incomplete transformation", names)

    def test_missing_reference_document_is_error(self):
        self.edit("receiving.csv", "Bill of lading,77810", ",")
        f = checks_named(self.findings(), "Missing reference document")
        self.assertEqual([x.severity for x in f], [ERROR])
        self.assertIn("type or number", f[0].message)

    def test_missing_reference_document_type(self):
        self.edit("receiving.csv", "Bill of lading,77810", ",77810")
        f = checks_named(self.findings(), "Missing reference document")
        self.assertEqual([(x.tlc, x.severity) for x in f], [("GPA-ROM-0412", ERROR)])
        self.assertIn("type", f[0].message)
        self.assertNotIn("number", f[0].message.split("(")[0])

    def test_domestic_location_needs_city_state_zip(self):
        self.edit("locations.csv", "Hubville,NV,89000,USA", ",NV,,USA")
        f = checks_named(self.findings(), "Incomplete location description")
        self.assertEqual(len(f), 1)
        self.assertIn("city", f[0].message)
        self.assertIn("ZIP code", f[0].message)
        self.assertNotIn("state", f[0].message)

    def test_blank_country_is_treated_as_domestic(self):
        self.edit("locations.csv", "Hubville,NV,89000,USA", "Hubville,,89000,")
        f = checks_named(self.findings(), "Incomplete location description")
        self.assertEqual([x.message for x in f], ["Missing state"])

    def test_exact_duplicate_row_is_warning(self):
        with open(os.path.join(self.dir, "receiving.csv"), encoding="utf-8") as fh:
            first_data_row = fh.read().splitlines()[1]
        self.append("receiving.csv", first_data_row)
        f = checks_named(self.findings(), "Duplicate row")
        self.assertEqual([(x.tlc, x.severity) for x in f], [("GPA-ROM-0412", WARNING)])
        self.assertIn("receiving.csv row 1", f[0].message)

    def test_windows_1252_file_is_read_with_a_warning(self):
        path = os.path.join(self.dir, "receiving.csv")
        with open(path, encoding="utf-8") as fh:
            text = fh.read().replace("Caesar dressing", "Caf\u00e9 dressing")
        with open(path, "w", encoding="cp1252") as fh:
            fh.write(text)
        ds = load(self.dir)
        self.assertTrue(any(e.product_description.startswith("Caf\u00e9 dressing")
                            for e in ds.events))
        f = [x for x in run_checks(ds) if x.check == "Input format"]
        self.assertEqual([(x.severity, x.where) for x in f], [(WARNING, "receiving.csv")])

    def test_unreadable_encoding_is_reported(self):
        with open(os.path.join(self.dir, "receiving.csv"), "ab") as fh:
            fh.write(b"\x81\x8d\n")
        with self.assertRaises(InputError) as ctx:
            load(self.dir)
        self.assertIn("CSV UTF-8", str(ctx.exception))

    def test_foreign_location_needs_city_but_not_state_or_zip(self):
        self.edit("locations.csv", "Hubville,NV,89000,USA", "Hubville,,,Mexico")
        self.assertFalse(checks_named(self.findings(), "Incomplete location description"))
        self.edit("locations.csv", "Hubville,,,Mexico", ",,,Mexico")
        f = checks_named(self.findings(), "Incomplete location description")
        self.assertEqual([x.message for x in f], ["Missing city"])


class ScaleTests(unittest.TestCase):
    def test_large_export_checks_quickly(self):
        # 5,000 lots received, transformed and shipped: 20,000 rows. In 0.2.0
        # the checks took about 45 seconds and the Excel output slowed with
        # every row; the whole build, Excel included, now takes a few seconds.
        import time
        d = tempfile.mkdtemp()
        try:
            n = 5000
            def write(name, header, rows):
                with open(os.path.join(d, name), "w", newline="", encoding="utf-8") as fh:
                    w = csv.writer(fh)
                    w.writerow(header.split(","))
                    w.writerows(rows)
            write("locations.csv", "location_id,business_name,phone,address,city,state,postal_code,country",
                  [[x, x, "555-0100", "1 Way", "Town", "CA", "90000", "USA"] for x in ("P", "S", "D")])
            write("receiving.csv", "tlc,product_description,quantity,unit,date,location_id,"
                  "previous_source_location_id,tlc_source_location_id,tlc_source_reference,"
                  "reference_doc_type,reference_doc_number",
                  [[f"R{i}", "Romaine", 100, "cases", "2027-04-01", "P", "S", "S", "", "BOL", i]
                   for i in range(n)])
            write("transformation.csv", "event_id,role,tlc,product_description,quantity,unit,"
                  "date,location_id,reference_doc_type,reference_doc_number",
                  [row for i in range(n) for row in
                   ([f"E{i}", "input", f"R{i}", "Romaine", 100, "cases", "2027-04-02", "P", "PO", i],
                    [f"E{i}", "output", f"K{i}", "Kit", 100, "cases", "2027-04-02", "P", "PO", i])])
            write("shipping.csv", "tlc,product_description,quantity,unit,date,location_id,"
                  "recipient_location_id,tlc_source_location_id,tlc_source_reference,"
                  "reference_doc_type,reference_doc_number",
                  [[f"K{i}", "Kit", 100, "cases", "2027-04-03", "P", "D", "", "", "Delivery", i]
                   for i in range(n)])
            start = time.time()
            ds = load(d)
            findings = run_checks(ds)
            rows = build_rows(ds, Request())
            try:
                import openpyxl  # noqa: F401
                xlsx = True
            except ImportError:
                xlsx = False
            write_outputs(os.path.join(d, "out"), ds, findings, Request(), xlsx=xlsx)
            elapsed = time.time() - start
            self.assertEqual(findings, [])
            self.assertEqual(len(rows), 4 * n)
            self.assertLess(elapsed, 30)
        finally:
            shutil.rmtree(d)


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.ds = load(SALAD)

    def test_rows_and_columns(self):
        rows = build_rows(self.ds, Request())
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(len(r) == len(COLUMNS) for r in rows))

    def test_sorted_by_lot_then_date(self):
        rows = build_rows(self.ds, Request())
        keys = [(r[1], r[5]) for r in rows]
        self.assertEqual(keys, sorted(keys))

    def test_filter_by_product_and_dates(self):
        req = Request(product="romaine", date_from=date(2027, 4, 14),
                      date_to=date(2027, 4, 14))
        rows = build_rows(self.ds, req)
        self.assertEqual([(r[0], r[1]) for r in rows], [("Receiving", "GPA-ROM-0412")])

    def test_product_filter_alone_matches_description_only(self):
        rows = build_rows(self.ds, Request(product="romaine"))
        self.assertEqual({r[1] for r in rows}, {"GPA-ROM-0412"})

    def test_product_filter_with_downstream_includes_kits_and_shipments(self):
        self.assertEqual(downstream_lots(self.ds, "romaine"), {"ESC-KIT-27105-A"})
        req = Request(product="romaine", downstream=downstream_lots(self.ds, "romaine"))
        rows = build_rows(self.ds, req)
        self.assertEqual({r[1] for r in rows}, {"GPA-ROM-0412", "ESC-KIT-27105-A"})
        self.assertEqual(sum(r[0] == "Shipping" for r in rows), 2)
        # The dressing went into the same kit but is not romaine or made from it.
        self.assertNotIn("DRS-CAE-1180", {r[1] for r in rows})

    def test_location_description_has_name_address_phone(self):
        row = build_rows(self.ds, Request(lots={"GPA-ROM-0412"}))[0]
        self.assertIn("Grower-Packer A", row[7])
        self.assertIn("1 Field Road", row[7])
        self.assertIn("Tel. 555-0111", row[7])


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_build_writes_files(self):
        out_dir = tempfile.mkdtemp()
        try:
            code, out, _ = self.run_cli("build", "-i", SALAD, "-o", out_dir)
            self.assertEqual(code, 0)
            names = sorted(os.listdir(out_dir))
            self.assertIn("fda_sortable_spreadsheet.csv", names)
            self.assertIn("validation_report.csv", names)
            with open(os.path.join(out_dir, "fda_sortable_spreadsheet.csv"),
                      encoding="utf-8-sig") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(rows[0], COLUMNS)
            self.assertEqual(len(rows), 8)
            try:
                import openpyxl
            except ImportError:
                return
            self.assertIn("fda_sortable_spreadsheet.xlsx", names)
            wb = openpyxl.load_workbook(os.path.join(out_dir, "fda_sortable_spreadsheet.xlsx"))
            self.assertEqual(wb.sheetnames, ["Records", "Validation", "About"])
            self.assertEqual(wb["Records"].max_row, 8)
        finally:
            shutil.rmtree(out_dir)

    def test_strict_fails_on_errors(self):
        out_dir = tempfile.mkdtemp()
        try:
            code, out, _ = self.run_cli("build", "-i", WITH_ERRORS, "-o", out_dir,
                                        "--no-xlsx", "--strict")
            self.assertEqual(code, 1)
            self.assertIn("3 error(s)", out)
        finally:
            shutil.rmtree(out_dir)

    def test_validate(self):
        self.assertEqual(self.run_cli("validate", "-i", SALAD)[0], 0)
        self.assertEqual(self.run_cli("validate", "-i", WITH_ERRORS)[0], 1)

    def test_trace(self):
        code, out, _ = self.run_cli("trace", "-i", SALAD, "--lot", "GPA-ROM-0412")
        self.assertEqual(code, 0)
        self.assertIn("-> ESC-KIT-27105-A", out)
        self.assertIn("Distribution Center C", out)

    def test_build_notes_unknown_lot(self):
        out_dir = tempfile.mkdtemp()
        try:
            code, out, _ = self.run_cli("build", "-i", SALAD, "-o", out_dir,
                                        "--no-xlsx", "--lot", "NOPE")
            self.assertEqual(code, 0)
            self.assertIn("Lot 'NOPE' does not appear in the records", out)
        finally:
            shutil.rmtree(out_dir)

    def test_xlsx_keeps_formula_like_text_as_text(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        work = tempfile.mkdtemp()
        try:
            for name in os.listdir(SALAD):
                shutil.copy(os.path.join(SALAD, name), work)
            path = os.path.join(work, "receiving.csv")
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.replace('"Romaine hearts, 3-pack"', '"=1+1 romaine"'))
            out_dir = os.path.join(work, "out")
            self.assertEqual(self.run_cli("build", "-i", work, "-o", out_dir)[0], 0)
            ws = openpyxl.load_workbook(
                os.path.join(out_dir, "fda_sortable_spreadsheet.xlsx"))["Records"]
            cells = [c for c in ws["C"] if c.value == "=1+1 romaine"]
            self.assertTrue(cells)
            self.assertTrue(all(c.data_type == "s" for c in cells))
        finally:
            shutil.rmtree(work)

    def test_build_with_downstream(self):
        out_dir = tempfile.mkdtemp()
        try:
            code, out, _ = self.run_cli("build", "-i", SALAD, "-o", out_dir, "--no-xlsx",
                                        "--product", "romaine", "--with-downstream")
            self.assertEqual(code, 0)
            self.assertIn("plus lots made from it: ESC-KIT-27105-A", out)
            with open(os.path.join(out_dir, "fda_sortable_spreadsheet.csv"),
                      encoding="utf-8-sig") as fh:
                rows = list(csv.reader(fh))[1:]
            self.assertEqual(len(rows), 5)
        finally:
            shutil.rmtree(out_dir)

    def test_trace_unknown_lot(self):
        self.assertEqual(self.run_cli("trace", "-i", SALAD, "--lot", "NOPE")[0], 1)

    def test_bad_input_dir(self):
        code, _, err = self.run_cli("validate", "-i", os.path.join(HERE, "nowhere"))
        self.assertEqual(code, 2)
        self.assertIn("Missing input file", err)


if __name__ == "__main__":
    unittest.main()
