"""Verification tests for HoldIt financial model consistency and Excel structure."""

from __future__ import annotations

import json
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET
import zipfile

from finance.generate_model import OUT_SUMMARY_JSON, OUT_XLSX, compute_model_data

NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _extract_sheet_cells(sheet_xml: str) -> dict[str, tuple[str | None, str | None]]:
    """Return mapping cell_ref -> (formula_text, cached_value_text) from sheet XML."""
    root = ET.fromstring(sheet_xml)
    cells: dict[str, tuple[str | None, str | None]] = {}
    for cell in root.findall(".//main:c", NS):
        ref = cell.attrib.get("r")
        if not ref:
            continue
        f_el = cell.find("main:f", NS)
        v_el = cell.find("main:v", NS)
        cells[ref] = (
            f_el.text if f_el is not None else None,
            v_el.text if v_el is not None else None,
        )
    return cells


class FinancialModelTestCase(unittest.TestCase):
    def test_xlsx_structure_and_formulas(self) -> None:
        self.assertTrue(OUT_XLSX.exists(), "Excel file must exist")
        summary = json.loads(OUT_SUMMARY_JSON.read_text(encoding="utf-8"))
        totals = summary["totals"]

        with zipfile.ZipFile(OUT_XLSX, "r") as zf:
            names = set(zf.namelist())
            self.assertIn("xl/workbook.xml", names)
            wb_root = ET.fromstring(zf.read("xl/workbook.xml").decode("utf-8"))
            sheet_names = [el.attrib.get("name") for el in wb_root.findall(".//main:sheet", NS)]
            self.assertEqual(
                sheet_names,
                ["Assumptions", "TAM_SAM_SOM", "Competitors", "Monthly_PnL_12M", "Sensitivity"],
            )

            sheets: dict[str, dict[str, tuple[str | None, str | None]]] = {}
            for idx, sheet_name in enumerate(sheet_names, start=1):
                sheet_xml = zf.read(f"xl/worksheets/sheet{idx}.xml").decode("utf-8")
                sheets[sheet_name] = _extract_sheet_cells(sheet_xml)

        assumptions = sheets["Assumptions"]
        self.assertEqual(assumptions["B9"][0], "B7+B8")
        self.assertEqual(assumptions["B15"][0], "B2*(1-B3-B4)-B5")
        self.assertAlmostEqual(float(assumptions["B15"][1]), summary["params"]["unit_margin"], places=2)

        tam_sam_som = sheets["TAM_SAM_SOM"]
        self.assertEqual(tam_sam_som["C2"][0], "B2*Assumptions!B2*12")
        self.assertEqual(tam_sam_som["B3"][0], "B2*0.22")
        self.assertEqual(tam_sam_som["D3"][0], "B3*0.12")
        self.assertEqual(tam_sam_som["C3"][0], "D3*Assumptions!B2*12")
        self.assertEqual(tam_sam_som["B4"][0], "Monthly_PnL_12M!C14")
        self.assertEqual(tam_sam_som["C4"][0], "Monthly_PnL_12M!H14")
        self.assertEqual(tam_sam_som["D4"][0], "Monthly_PnL_12M!D14")
        self.assertEqual(tam_sam_som["B5"][0], "Monthly_PnL_12M!F14")
        self.assertEqual(tam_sam_som["D5"][0], "Monthly_PnL_12M!G14")
        self.assertEqual(int(float(tam_sam_som["B4"][1])), totals["total_signups"])
        self.assertAlmostEqual(float(tam_sam_som["C4"][1]), totals["year1_revenue"], places=2)

        pnl = sheets["Monthly_PnL_12M"]
        expected_pnl_formulas = {
            "C14": ("SUM(C2:C13)", totals["total_signups"]),
            "F14": ("F13", totals["m12_free"]),
            "G14": ("G13", totals["m12_paid"]),
            "H14": ("SUM(H2:H13)", totals["year1_revenue"]),
            "N14": ("SUM(N2:N13)", totals["year1_expenses"]),
            "O14": ("SUM(O2:O13)", totals["year1_op_profit"]),
            "P14": ("P13", totals["year1_op_profit"]),
            "Q14": ("Q13", totals["year1_net_with_c0"]),
        }
        for ref, (expected_formula, expected_val) in expected_pnl_formulas.items():
            self.assertEqual(pnl[ref][0], expected_formula, f"Unexpected formula in Monthly_PnL_12M!{ref}")
            self.assertAlmostEqual(float(pnl[ref][1]), expected_val, places=2)

        sensitivity = sheets["Sensitivity"]
        self.assertEqual(sensitivity["B2"][0], "Assumptions!B9")
        self.assertEqual(sensitivity["B3"][0], "AVERAGE(Monthly_PnL_12M!L2:L13)")
        self.assertEqual(sensitivity["B6"][0], "Assumptions!B15")
        self.assertEqual(sensitivity["B7"][0], "ROUNDUP((B2+B3+B5)/B6,0)")
        self.assertEqual(int(float(sensitivity["B7"][1])), summary["params"]["breakeven_paid"])

    def test_pnl_invariants(self) -> None:
        model = compute_model_data()
        rows = model["pnl_rows"]
        self.assertEqual(len(rows), 12)
        for row in rows:
            self.assertAlmostEqual(
                row["op_profit"],
                round(row["revenue"] - row["total_expenses"], 2),
                places=2,
            )
            self.assertGreaterEqual(row["free_end"], 0)
            self.assertGreaterEqual(row["paid_end"], 0)
        summary = json.loads(OUT_SUMMARY_JSON.read_text(encoding="utf-8"))
        self.assertEqual(summary["totals"], model["totals"])


if __name__ == "__main__":
    unittest.main()
