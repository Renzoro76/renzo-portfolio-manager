from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "portfolio.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions (
    ticker TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    market TEXT,
    currency TEXT,
    quantity REAL NOT NULL,
    cost_price REAL NOT NULL,
    current_price REAL NOT NULL,
    source TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS quote_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    updated_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    price REAL NOT NULL,
    previous_close REAL,
    daily_change REAL,
    source TEXT
);
CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    updated_at TEXT NOT NULL UNIQUE,
    market_value_usd REAL NOT NULL,
    cost_usd REAL NOT NULL,
    pnl_usd REAL NOT NULL,
    return_pct REAL NOT NULL,
    daily_change REAL
);
CREATE TABLE IF NOT EXISTS dividends (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    payment_date TEXT NOT NULL,
    ticker TEXT NOT NULL,
    currency TEXT NOT NULL,
    gross_amount REAL NOT NULL,
    taxes REAL NOT NULL DEFAULT 0,
    fees REAL NOT NULL DEFAULT 0,
    fx_pen_usd REAL,
    net_usd REAL NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS update_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    updated_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def upsert_positions(rows: Iterable[tuple]) -> None:
    with connect() as conn:
        conn.executemany(
            """INSERT INTO positions
            (ticker,name,market,currency,quantity,cost_price,current_price,source,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(ticker) DO UPDATE SET
              name=excluded.name, market=excluded.market, currency=excluded.currency,
              quantity=excluded.quantity, cost_price=excluded.cost_price,
              current_price=excluded.current_price, source=excluded.source,
              updated_at=excluded.updated_at""",
            rows,
        )


def append_quote_history(rows: Iterable[tuple]) -> None:
    with connect() as conn:
        conn.executemany(
            """INSERT INTO quote_history
            (updated_at,ticker,price,previous_close,daily_change,source)
            VALUES (?,?,?,?,?,?)""",
            rows,
        )


def append_snapshot(row: tuple) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO portfolio_snapshots
            (updated_at,market_value_usd,cost_usd,pnl_usd,return_pct,daily_change)
            VALUES (?,?,?,?,?,?)""",
            row,
        )


def append_logs(rows: Iterable[tuple]) -> None:
    with connect() as conn:
        conn.executemany(
            "INSERT INTO update_log(updated_at,ticker,status,detail) VALUES (?,?,?,?)",
            rows,
        )
