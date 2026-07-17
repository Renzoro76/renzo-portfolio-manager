from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from database import append_logs, append_quote_history, append_snapshot, upsert_positions
from excel_reader import read_positions
from quotes import fetch_quote

BASE_DIR = Path(__file__).resolve().parents[1]
CONFIG = BASE_DIR / "config.json"


def main() -> int:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    timeout = int(config.get("timeout_seconds", 20))
    fx = float(config.get("pen_usd", 3.4))
    names = {a["ticker"]: a["name"] for a in config["assets"]}
    sources = {a["ticker"]: a["source"] for a in config["assets"]}
    positions = read_positions(config["excel_path"])
    now = datetime.now().isoformat(timespec="seconds")

    quote_map = {}
    history_rows = []
    log_rows = []
    for asset in config["assets"]:
        ticker = asset["ticker"]
        try:
            quote = fetch_quote(ticker, asset["source"], timeout)
            quote_map[ticker] = quote
            history_rows.append((now, ticker, quote.price, quote.previous_close, quote.daily_change, quote.source))
            log_rows.append((now, ticker, "OK", f"{quote.price:.4f} | {quote.source}"))
        except Exception as exc:
            log_rows.append((now, ticker, "ERROR", str(exc)))

    db_rows = []
    market_value = 0.0
    cost_value = 0.0
    daily_contribution = 0.0
    calc_rows = []
    for p in positions:
        ticker = p["ticker"]
        quote = quote_map.get(ticker)
        current_price = quote.price if quote else p["current_price"]
        db_rows.append((
            ticker, names.get(ticker, ticker), p["market"], p["currency"],
            p["quantity"], p["cost_price"], current_price,
            quote.source if quote else sources.get(ticker, ""), now,
        ))
        divisor = 1.0 if p["currency"] == "USD" else fx
        mv = p["quantity"] * current_price / divisor
        cv = p["quantity"] * p["cost_price"] / divisor
        market_value += mv
        cost_value += cv
        calc_rows.append((mv, quote.daily_change if quote else None))

    if market_value:
        daily_contribution = sum((mv / market_value) * (chg or 0.0) for mv, chg in calc_rows)
    pnl = market_value - cost_value
    ret = pnl / cost_value if cost_value else 0.0

    upsert_positions(db_rows)
    if history_rows:
        append_quote_history(history_rows)
    append_snapshot((now, market_value, cost_value, pnl, ret, daily_contribution))
    append_logs(log_rows)

    ok = sum(1 for row in log_rows if row[2] == "OK")
    errors = len(log_rows) - ok
    print(f"Actualización terminada: {ok} OK, {errors} errores | Portafolio US$ {market_value:,.2f}")
    return 0 if errors == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
