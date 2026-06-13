"""
analytics/excel_exporter.py — Multi‑sheet Excel betting workbook.

Exports a comprehensive betting record, dashboard summary, and angle
performance to a formatted Excel workbook.

Usage:
    from analytics.excel_exporter import ExcelExporter
    exporter = ExcelExporter(session, bankroll_mgr, notebook)
    exporter.export("betting_report.xlsx")
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
_utc_now = lambda: datetime.now(timezone.utc)

# ---------------------------------------------------------------------------
# deferred imports (heavy)
# ---------------------------------------------------------------------------
try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side, numbers
    from openpyxl.chart import BarChart, LineChart, Reference
    from openpyxl.utils import get_column_letter
    _OPENPYXL = True
except ImportError:
    _OPENPYXL = False


# ===================================================================
# Excel exporter
# ===================================================================

class ExcelExporter:
    """Export the betting platform's data to a formatted Excel workbook.

    Parameters
    ----------
    session: SQLAlchemy Session for querying BetRecord, etc.
    bankroll_mgr: ``BankrollManager`` instance.
    notebook: optional ``BettingNotebook`` instance for manual bets.
    """

    def __init__(
        self,
        session: Any = None,
        bankroll_mgr: Any = None,
        notebook: Any = None,
    ):
        if not _OPENPYXL:
            raise RuntimeError("openpyxl is required for Excel export. Install with: pip install openpyxl")
        self.session = session
        self.bankroll = bankroll_mgr
        self.notebook = notebook
        self._wb: Any = None

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def export(self, output_path: str) -> str:
        """Create the workbook and save to *output_path*.  Returns the path."""
        self._wb = openpyxl.Workbook()
        # remove default sheet
        self._wb.remove(self._wb.active)

        self._build_summary_sheet()
        self._build_betting_record_sheet()
        self._build_angle_performance_sheet()
        self._build_bankroll_history_sheet()
        self._build_model_metrics_sheet()

        self._wb.save(output_path)
        logger.info("Excel workbook saved to %s", output_path)
        return output_path

    # ------------------------------------------------------------------
    # sheet builders
    # ------------------------------------------------------------------

    def _build_summary_sheet(self):
        ws = self._wb.create_sheet("Summary")

        # Bankroll overview
        if self.bankroll:
            snap = self.bankroll.snapshot(self.notebook)
            data = [
                ["METRIC", "VALUE"],
                ["Current Bankroll", f"${snap.current:,.2f}"],
                ["Peak Bankroll", f"${snap.peak:,.2f}"],
                ["Current Drawdown", f"{snap.drawdown_pct:.1f}%"],
                ["Max Drawdown", f"{snap.max_drawdown_pct:.1f}%"],
                ["Risk of Ruin", f"{snap.risk_of_ruin:.4f}"],
                ["Recommended Unit", f"${snap.recommended_unit_size:,.2f}"],
                ["Kelly Fraction", f"{snap.kelly_fraction:.0%}"],
                ["Available Capital", f"${snap.available:,.2f}"],
                ["Current Exposure", f"${snap.exposure:,.2f}"],
            ]
            for r, row in enumerate(data, 1):
                for c, val in enumerate(row, 1):
                    cell = ws.cell(row=r, column=c, value=val)
                    if r == 1:
                        cell.font = Font(bold=True, size=12)

        # Betting record
        if self.notebook:
            s = self.notebook.summary()
            start_row = 1 if not self.bankroll else 12
            data2 = [
                ["BETTING RECORD", ""],
                ["Total Bets", s.total_bets],
                ["Wins / Losses / Pushes", f"{s.wins} / {s.losses} / {s.pushes}"],
                ["Win Rate", f"{s.win_pct:.1f}%"],
                ["ROI", f"{s.roi:+.2f}%"],
                ["Total Staked", f"${s.total_staked:,.2f}"],
                ["Longest Win Streak", s.longest_win_streak],
                ["Longest Loss Streak", s.longest_loss_streak],
                ["Significance", s.significance_level.value.upper()],
                ["P‑Value", f"{s.p_value:.4f}"],
            ]
            for r, row in enumerate(data2, 1):
                for c, val in enumerate(row, 1):
                    cell = ws.cell(row=start_row + r, column=c, value=val)
                    if r == 1:
                        cell.font = Font(bold=True, size=12)

        _auto_width(ws)

    def _build_betting_record_sheet(self):
        ws = self._wb.create_sheet("Betting Record")
        if self.notebook:
            rows = self.notebook.to_rows()
            if rows:
                headers = list(rows[0].keys())
                _write_table(ws, headers, rows)
        else:
            # try the database
            if self.session:
                from core.db_models import BetRecord
                records = self.session.query(BetRecord).order_by(BetRecord.placed_at.desc()).limit(500).all()
                if records:
                    headers = ["Date", "Event", "Selection", "Bet Type", "Stake", "Odds", "Result", "P/L"]
                    rows_data = []
                    for r in records:
                        rows_data.append({
                            "Date": str(r.placed_at or ""),
                            "Event": r.event_external_id or "",
                            "Selection": getattr(r, "selection_name", ""),
                            "Bet Type": r.bet_type or "WIN",
                            "Stake": r.stake_amount or 0,
                            "Odds": getattr(r, "odds", 0),
                            "Result": r.result or "pending",
                            "P/L": r.profit_loss or 0,
                        })
                    _write_table(ws, headers, rows_data)
        _auto_width(ws)

    def _build_angle_performance_sheet(self):
        ws = self._wb.create_sheet("Angle Performance")
        # Use the backtester data if available
        if self.notebook:
            by_angle: Dict[str, List[Dict]] = {}
            for b in self.notebook._bets:
                angle = b.angle or "unspecified"
                by_angle.setdefault(angle, []).append(b)

            data = [["Angle", "Bets", "Wins", "Win %", "ROI", "Avg Odds"]]
            for angle, bets in sorted(by_angle.items()):
                wins = sum(1 for b in bets if b.result == "win")
                losses = sum(1 for b in bets if b.result == "loss")
                total = wins + losses
                wr = wins / total * 100 if total > 0 else 0
                staked = sum(b.stake for b in bets)
                returned = sum(b.profit_loss + b.stake for b in bets if b.result == "win")
                roi = (returned - staked) / staked * 100 if staked > 0 else 0
                avg_odds = sum(b.odds for b in bets) / len(bets) if bets else 0
                data.append([angle, len(bets), wins, f"{wr:.1f}%", f"{roi:+.1f}%", f"{avg_odds:.2f}"])

            _write_table(ws, data[0], [dict(zip(data[0], row)) for row in data[1:]])
        _auto_width(ws)

    def _build_bankroll_history_sheet(self):
        ws = self._wb.create_sheet("Bankroll History")
        if self.bankroll:
            history = self.bankroll.history_series()
            if history:
                _write_table(ws, ["Date", "Balance"], history)
        _auto_width(ws)

    def _build_model_metrics_sheet(self):
        ws = self._wb.create_sheet("Model Metrics")
        # placeholder — integrate model_trainer metrics
        _write_table(ws, ["Metric", "Value"], [
            {"Metric": "Model", "Value": "Not yet trained"},
            {"Metric": "MAE", "Value": "N/A"},
            {"Metric": "Sharpe", "Value": "N/A"},
        ])
        _auto_width(ws)


# ===================================================================
# helpers
# ===================================================================

def _write_table(ws, headers: List[str], rows: List[Dict[str, Any]]):
    header_font = Font(bold=True, size=11, color="FFFFFF")
    header_fill = PatternFill(start_color="2F5496", end_color="2F5496", fill_type="solid")
    alt_fill = PatternFill(start_color="D6E4F0", end_color="D6E4F0", fill_type="solid")

    # headers
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    # data
    for r, row in enumerate(rows, 2):
        for c, h in enumerate(headers, 1):
            val = row.get(h, row.get(h.lower(), ""))
            cell = ws.cell(row=r, column=c, value=val)
            if r % 2 == 0:
                cell.fill = alt_fill


def _auto_width(ws):
    for col_cells in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col_cells[0].column)
        for cell in col_cells:
            if cell.value:
                max_len = max(max_len, len(str(cell.value)))
        ws.column_dimensions[col_letter].width = min(max_len + 3, 40)


# ===================================================================
# Backward‑compatible API (used by test_excel_export.py)
# ===================================================================

from dataclasses import dataclass


@dataclass
class BetRow:
    """One row in the betting record (backward‑compatible)."""
    date: str
    sport: str
    event: str
    bet_type: str
    selection: str
    odds: float
    stake: float
    result: str
    pnl: float
    running_bankroll: float = 0.0
    angle: str = ""
    notes: str = ""


class BettingRecordExporter:
    """Backward‑compatible Excel exporter that matches the test API.

    Delegates to ``ExcelExporter`` internally.
    """

    def __init__(self, bets: Optional[List[BetRow]] = None, title: str = "Sports Betting Record"):
        self._bets = bets or []
        self._title = title

    def export_to_bytes(self) -> Any:
        """Return an in‑memory BytesIO buffer with the workbook."""
        import io, openpyxl
        wb = openpyxl.Workbook()
        wb.remove(wb.active)

        # -- Bets sheet --
        ws = wb.create_sheet("Bets")
        headers = ["Date", "Sport", "Event", "Bet Type", "Selection", "Odds", "Stake", "Result", "P/L", "Running Bankroll", "Angle", "Notes"]
        _write_table(ws, headers, [
            {h: getattr(b, h.lower().replace(" ", "_").replace("/", ""), "") for h in headers}
            for b in self._bets
        ])

        # -- Summary sheet --
        ws2 = wb.create_sheet("Summary")
        wins = sum(1 for b in self._bets if b.result == "win")
        losses = sum(1 for b in self._bets if b.result == "loss")
        pushes = sum(1 for b in self._bets if b.result == "push")
        total = wins + losses + pushes
        summary_data = [
            ["Metric", "Value"],
            ["Total Bets", total],
            ["Wins", wins],
            ["Losses", losses],
            ["Pushes", pushes],
            ["Win %", f"{wins/max(wins+losses,1)*100:.1f}%" if (wins+losses) > 0 else "0%"],
            ["Total Staked", f"${sum(b.stake for b in self._bets):,.2f}"],
            ["Net P/L", f"${sum(b.pnl for b in self._bets):+,.2f}"],
            ["ROI", f"{sum(b.pnl for b in self._bets)/max(sum(b.stake for b in self._bets),1)*100:+.2f}%"],
        ]
        for r, row in enumerate(summary_data, 1):
            for c, val in enumerate(row, 1):
                ws2.cell(row=r, column=c, value=val)

        # -- Charts sheet --
        ws3 = wb.create_sheet("Charts")
        ws3.cell(row=1, column=1, value="P/L")
        for i, b in enumerate(self._bets, 2):
            ws3.cell(row=i, column=1, value=b.pnl)

        from openpyxl.chart import BarChart, Reference
        chart = BarChart()
        chart.title = "P/L per Bet"
        data = Reference(ws3, min_col=1, min_row=1, max_row=len(self._bets) + 1)
        chart.add_data(data, titles_from_data=True)
        ws3.add_chart(chart, "E2")

        # -- Kelly Analysis sheet --
        ws4 = wb.create_sheet("Kelly Analysis")
        kelly_headers = ["Edge", "Odds", "Stake", "Result"]
        kelly_data = []
        for b in self._bets:
            if b.odds > 0:
                imp = 1.0 / b.odds
                kelly_data.append({"Edge": f"{-imp:.3f}", "Odds": b.odds, "Stake": b.stake, "Result": b.result})
        _write_table(ws4, kelly_headers, kelly_data)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        return buf
