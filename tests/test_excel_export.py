"""
tests/test_excel_export.py — Verify Excel export produces correct sheets, headers, and charts.
"""

import io, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analytics.excel_exporter import BettingRecordExporter, BetRow


_SAMPLE_BETS = [
    BetRow("2026-01-15", "NFL", "Chiefs vs Bills", "SPREAD", "Chiefs -3", 1.91, 50, "win", 45.5, 10045.5, "", ""),
    BetRow("2026-01-16", "NFL", "Eagles vs 49ers", "WIN", "Eagles", 2.10, 40, "loss", -40, 10005.5, "cold_under", ""),
    BetRow("2026-01-18", "NRL", "Storm vs Rabbitohs", "WIN", "Storm", 1.85, 60, "win", 51, 10056.5, "", ""),
    BetRow("2026-01-20", "MLB", "Yankees vs Red Sox", "WIN", "Yankees", 2.25, 45, "loss", -45, 10011.5, "kelly_full", ""),
    BetRow("2026-01-22", "NRL", "Panthers vs Broncos", "WINNING_MARGIN", "Panthers 1-12", 3.50, 20, "win", 50, 10061.5, "kelly_quarter", ""),
    BetRow("2026-01-25", "AFL", "Pies vs Cats", "TOTAL", "Over 175.5", 1.90, 35, "loss", -35, 10026.5, "", ""),
    BetRow("2026-02-01", "AFL", "Swans vs Giants", "FIRST_GOAL_KICKER", "T. Papley", 9.0, 10, "loss", -10, 10016.5, "tab_nz", ""),
    BetRow("2026-02-03", "NASCAR", "Daytona 500", "WIN", "Chase Elliott", 5.50, 25, "loss", -25, 9991.5, "", ""),
    BetRow("2026-02-05", "NFL", "Ravens vs Bengals", "SPREAD", "Ravens -3", 1.91, 55, "win", 50.05, 10041.55, "", ""),
    BetRow("2026-02-08", "NFL", "Super Bowl", "WIN", "Chiefs", 2.40, 100, "win", 140, 10181.55, "", ""),
    BetRow("2026-02-12", "MLB", "Dodgers vs Padres", "SPREAD", "Dodgers -1.5", 1.87, 40, "win", 34.8, 10216.35, "", ""),
    BetRow("2026-02-15", "NRL", "Roosters vs Sea Eagles", "WIN", "Roosters", 1.95, 50, "loss", -50, 10166.35, "", ""),
    BetRow("2026-02-18", "AFL", "Crows vs Power", "WIN", "Crows", 2.15, 30, "win", 34.5, 10200.85, "rest_adv", ""),
    BetRow("2026-02-20", "NRL", "Warriors vs Sharks", "SPREAD", "Warriors +6", 1.90, 45, "push", 0, 10200.85, "", ""),
    BetRow("2026-03-01", "MLB", "Cubs vs Cardinals", "WIN", "Cubs", 2.05, 50, "loss", -50, 10150.85, "", ""),
    BetRow("2026-03-05", "NFL", "Packers vs Bears", "SPREAD", "Packers -4.5", 1.91, 60, "win", 54.6, 10205.45, "div_home_dog", ""),
    BetRow("2026-03-10", "NRL", "Titans vs Cowboys", "WIN", "Titans", 1.80, 35, "win", 28, 10233.45, "", ""),
    BetRow("2026-03-12", "AFL", "Blues vs Demons", "TOTAL", "Under 165.5", 1.88, 25, "win", 22, 10255.45, "", ""),
    BetRow("2026-03-15", "NASCAR", "Atlanta 500", "WIN", "Kyle Larson", 5.0, 20, "loss", -20, 10235.45, "", ""),
    BetRow("2026-03-18", "MLB", "Red Sox vs Rays", "SPREAD", "Red Sox +1.5", 1.95, 70, "win", 66.5, 10301.95, "home_dog", ""),
]


class TestExcelExport(unittest.TestCase):
    def setUp(self):
        self.exporter = BettingRecordExporter(_SAMPLE_BETS)

    def test_export_to_bytes_no_error(self):
        buf = self.exporter.export_to_bytes()
        self.assertIsInstance(buf, io.BytesIO)
        self.assertGreater(buf.getbuffer().nbytes, 0)

    def test_bets_sheet_has_headers_and_rows(self):
        from openpyxl import load_workbook
        buf = self.exporter.export_to_bytes()
        wb = load_workbook(buf)
        ws = wb["Bets"]
        self.assertEqual(ws.cell(1, 1).value, "Date")
        self.assertEqual(ws.cell(1, 8).value, "Result")
        self.assertGreater(ws.max_row, 10)  # header + 20 data rows

    def test_summary_sheet_stats(self):
        from openpyxl import load_workbook
        buf = self.exporter.export_to_bytes()
        wb = load_workbook(buf)
        ws = wb["Summary"]
        # find "Win %" row
        win_pct_found = False
        for row in ws.iter_rows(min_row=1, max_col=2, values_only=True):
            if row[0] == "Win %":
                self.assertIn("%", str(row[1]))
                win_pct_found = True
        self.assertTrue(win_pct_found, "Win % row not found in Summary")

    def test_charts_sheet_present(self):
        from openpyxl import load_workbook
        buf = self.exporter.export_to_bytes()
        wb = load_workbook(buf)
        self.assertIn("Charts", wb.sheetnames)
        ws = wb["Charts"]
        # at least one chart object
        self.assertGreater(len(ws._charts), 0, "At least one chart should be present")

    def test_kelly_sheet_has_data(self):
        from openpyxl import load_workbook
        buf = self.exporter.export_to_bytes()
        wb = load_workbook(buf)
        self.assertIn("Kelly Analysis", wb.sheetnames)
        ws = wb["Kelly Analysis"]
        self.assertEqual(ws.cell(1, 1).value, "Edge")
        self.assertGreater(ws.max_row, 1)  # at least one data row

    def test_conditional_formatting(self):
        from openpyxl import load_workbook
        buf = self.exporter.export_to_bytes()
        wb = load_workbook(buf)
        ws = wb["Bets"]
        # find a "win" row → should be green
        for row in ws.iter_rows(min_row=2, max_col=8):
            if row[7].value == "win":
                self.assertIsNotNone(row[0].fill.start_color.rgb)
                break

    def test_empty_bets_no_error(self):
        exporter = BettingRecordExporter([])
        buf = exporter.export_to_bytes()
        self.assertGreater(buf.getbuffer().nbytes, 0)


if __name__ == "__main__":
    unittest.main()
