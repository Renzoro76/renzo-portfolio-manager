from __future__ import annotations

from pathlib import Path
from typing import Any

import win32com.client


def read_positions(excel_path: str) -> list[dict[str, Any]]:
    path = Path(excel_path)
    if not path.exists():
        raise FileNotFoundError(f"No existe el Excel configurado: {path}")

    excel = win32com.client.DispatchEx("Excel.Application")
    excel.Visible = False
    excel.DisplayAlerts = False
    workbook = None
    try:
        workbook = excel.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=True)
        sheet = workbook.Worksheets("Cotización")
        # Compra: C4:G13. Actual: C19:G28. La moneda se infiere de columnas F/G.
        rows = []
        for idx in range(10):
            buy_row = 4 + idx
            current_row = 19 + idx
            ticker = str(sheet.Cells(buy_row, 3).Value or "").strip()
            if ticker == "XLM":
                ticker = "XLM-USD"
            quantity = float(sheet.Cells(buy_row, 4).Value or 0)
            cost_price = float(sheet.Cells(buy_row, 5).Value or 0)
            current_price = float(sheet.Cells(current_row, 5).Value or 0)
            soles = sheet.Cells(buy_row, 6).Value
            dollars = sheet.Cells(buy_row, 7).Value
            currency = "PEN" if soles not in (None, "", 0) else "USD"
            market = "BVL" if ticker in {"MINSURI1", "PML"} else ("Cripto" if ticker == "XLM-USD" else "EE. UU.")
            rows.append({
                "ticker": ticker,
                "quantity": quantity,
                "cost_price": cost_price,
                "current_price": current_price,
                "currency": currency,
                "market": market,
            })
        return rows
    finally:
        if workbook is not None:
            workbook.Close(SaveChanges=False)
        excel.Quit()
