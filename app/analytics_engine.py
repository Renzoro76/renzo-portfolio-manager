from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import pandas as pd


@dataclass
class Insight:
    level: str
    title: str
    detail: str


def _pct(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "sin dato"
    return f"{value:.1%}"


def _usd(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "sin dato"
    return f"US$ {value:,.2f}"


def portfolio_metrics(positions: pd.DataFrame) -> dict[str, Any]:
    if positions.empty:
        return {}
    value = float(positions["market_value_usd"].sum())
    cost = float(positions["cost_usd"].sum())
    pnl = value - cost
    ret = pnl / cost if cost else 0.0
    daily = float(positions.get("daily_contribution", pd.Series(dtype=float)).fillna(0).sum())

    ordered = positions.sort_values("weight", ascending=False)
    hhi = float((positions["weight"] ** 2).sum())
    effective_positions = 1 / hhi if hhi else 0
    top1 = float(ordered.iloc[0]["weight"]) if len(ordered) else 0
    top3 = float(ordered.head(3)["weight"].sum())
    return {
        "value": value,
        "cost": cost,
        "pnl": pnl,
        "return": ret,
        "daily": daily,
        "hhi": hhi,
        "effective_positions": effective_positions,
        "top1": top1,
        "top3": top3,
    }


def generate_insights(positions: pd.DataFrame, max_weight: float = 0.25) -> list[Insight]:
    if positions.empty:
        return []
    m = portfolio_metrics(positions)
    insights: list[Insight] = []

    lead = positions.sort_values("weight", ascending=False).iloc[0]
    if lead["weight"] > max_weight:
        insights.append(Insight(
            "warning",
            "Concentración elevada",
            f"{lead['ticker']} representa {_pct(lead['weight'])} del portafolio, por encima del umbral de {_pct(max_weight)}."
        ))

    sectors = positions.groupby("sector", as_index=False)["market_value_usd"].sum()
    sectors["weight"] = sectors["market_value_usd"] / sectors["market_value_usd"].sum()
    top_sector = sectors.sort_values("weight", ascending=False).iloc[0]
    if top_sector["weight"] >= 0.40:
        insights.append(Insight(
            "warning",
            "Exposición sectorial relevante",
            f"El sector {top_sector['sector']} concentra {_pct(top_sector['weight'])} del valor actual."
        ))

    countries = positions.groupby("country", as_index=False)["market_value_usd"].sum()
    countries["weight"] = countries["market_value_usd"] / countries["market_value_usd"].sum()
    top_country = countries.sort_values("weight", ascending=False).iloc[0]
    if top_country["weight"] >= 0.60:
        insights.append(Insight(
            "info",
            "Exposición geográfica",
            f"{top_country['country']} representa {_pct(top_country['weight'])} del portafolio."
        ))

    if m["top3"] >= 0.65:
        insights.append(Insight(
            "warning",
            "Las tres principales posiciones dominan el resultado",
            f"Las tres posiciones de mayor peso suman {_pct(m['top3'])}. El número efectivo de posiciones es {m['effective_positions']:.1f}, aunque tengas {len(positions)} activos."
        ))
    else:
        insights.append(Insight(
            "success",
            "Concentración controlada",
            f"Las tres posiciones principales suman {_pct(m['top3'])}; el número efectivo de posiciones es {m['effective_positions']:.1f}."
        ))

    valid_daily = positions.dropna(subset=["daily_change"]).copy()
    if not valid_daily.empty:
        valid_daily["impact_usd"] = valid_daily["market_value_usd"] * valid_daily["daily_change"]
        best = valid_daily.sort_values("impact_usd", ascending=False).iloc[0]
        worst = valid_daily.sort_values("impact_usd", ascending=True).iloc[0]
        insights.append(Insight(
            "info",
            "Atribución diaria",
            f"El mayor aporte estimado es {best['ticker']} ({_usd(best['impact_usd'])}); el menor es {worst['ticker']} ({_usd(worst['impact_usd'])})."
        ))

    best_total = positions.sort_values("pnl_usd", ascending=False).iloc[0]
    worst_total = positions.sort_values("pnl_usd", ascending=True).iloc[0]
    insights.append(Insight(
        "info",
        "Resultado acumulado",
        f"{best_total['ticker']} aporta la mayor ganancia acumulada ({_usd(best_total['pnl_usd'])}); {worst_total['ticker']} registra el menor resultado ({_usd(worst_total['pnl_usd'])})."
    ))
    return insights


def executive_summary(positions: pd.DataFrame, dividends_total: float = 0.0) -> str:
    if positions.empty:
        return "No hay posiciones disponibles."
    m = portfolio_metrics(positions)
    direction = "subió" if m["daily"] > 0 else "cayó" if m["daily"] < 0 else "se mantuvo prácticamente sin cambios"
    valid = positions.dropna(subset=["daily_change"]).copy()
    daily_text = ""
    if not valid.empty:
        valid["impact"] = valid["weight"] * valid["daily_change"]
        best = valid.sort_values("impact", ascending=False).iloc[0]
        worst = valid.sort_values("impact", ascending=True).iloc[0]
        daily_text = (
            f" El principal aporte fue {best['ticker']} ({_pct(best['impact'])} sobre el portafolio) "
            f"y el impacto más negativo fue {worst['ticker']} ({_pct(worst['impact'])})."
        )
    return (
        f"El portafolio vale {_usd(m['value'])} frente a un costo de {_usd(m['cost'])}. "
        f"El resultado acumulado es {_usd(m['pnl'])}, equivalente a {_pct(m['return'])}. "
        f"En la última sesión {direction} {_pct(abs(m['daily']))}.{daily_text} "
        f"Los dividendos netos registrados suman {_usd(dividends_total)}."
    )


def scenario(positions: pd.DataFrame, ticker: str, action: str, amount_usd: float) -> dict[str, Any]:
    if positions.empty or amount_usd <= 0:
        return {}
    ticker = ticker.upper()
    action = action.lower()
    base = positions.copy()
    total = float(base["market_value_usd"].sum())
    row = base[base["ticker"] == ticker]
    if row.empty:
        return {"error": f"No se encontró {ticker}."}
    current = float(row.iloc[0]["market_value_usd"])
    change = amount_usd if action == "comprar" else -min(amount_usd, current)
    new_current = current + change
    new_total = total + change
    new_weight = new_current / new_total if new_total else 0
    old_weight = current / total if total else 0

    weights = base.set_index("ticker")["market_value_usd"].copy()
    weights.loc[ticker] = new_current
    weights = weights / weights.sum()
    hhi_before = float((base["weight"] ** 2).sum())
    hhi_after = float((weights ** 2).sum())
    return {
        "ticker": ticker,
        "action": action,
        "amount": amount_usd,
        "old_weight": old_weight,
        "new_weight": new_weight,
        "new_total": new_total,
        "hhi_before": hhi_before,
        "hhi_after": hhi_after,
        "concentration_change": hhi_after - hhi_before,
    }


def answer_question(question: str, positions: pd.DataFrame, dividends_total: float = 0.0) -> str:
    q = question.strip().lower()
    if not q:
        return "Escribe una pregunta sobre rendimiento, concentración, sectores, monedas o movimientos del día."
    if positions.empty:
        return "No hay datos del portafolio."

    m = portfolio_metrics(positions)
    if any(x in q for x in ["qué pasó hoy", "que paso hoy", "hoy", "movió", "movio"]):
        return executive_summary(positions, dividends_total)

    if any(x in q for x in ["riesgo", "concentr", "diversific"]):
        ordered = positions.sort_values("weight", ascending=False)
        lead = ordered.iloc[0]
        sector = positions.groupby("sector")["market_value_usd"].sum().sort_values(ascending=False)
        sector_weight = float(sector.iloc[0] / sector.sum())
        return (
            f"La principal concentración individual es {lead['ticker']} con {_pct(lead['weight'])}. "
            f"Las tres posiciones principales suman {_pct(m['top3'])}. "
            f"El sector de mayor peso es {sector.index[0]} con {_pct(sector_weight)}. "
            f"El número efectivo de posiciones es {m['effective_positions']:.1f} frente a {len(positions)} posiciones nominales."
        )

    if any(x in q for x in ["sector", "tecnología", "tecnologia", "materiales", "comunicación", "comunicacion"]):
        group = positions.groupby("sector", as_index=False)["market_value_usd"].sum()
        group["weight"] = group["market_value_usd"] / group["market_value_usd"].sum()
        lines = [f"{r.sector}: {_pct(r.weight)}" for r in group.sort_values("weight", ascending=False).itertuples()]
        return "Distribución por sector: " + "; ".join(lines) + "."

    if any(x in q for x in ["moneda", "dólar", "dolar", "soles", "pen", "usd"]):
        group = positions.groupby("currency", as_index=False)["market_value_usd"].sum()
        group["weight"] = group["market_value_usd"] / group["market_value_usd"].sum()
        lines = [f"{r.currency}: {_pct(r.weight)}" for r in group.sort_values("weight", ascending=False).itertuples()]
        return "Exposición por moneda de cotización: " + "; ".join(lines) + "."

    if any(x in q for x in ["mejor", "ganador", "más gana", "mas gana"]):
        row = positions.sort_values("pnl_usd", ascending=False).iloc[0]
        return f"{row['ticker']} tiene el mayor resultado acumulado: {_usd(row['pnl_usd'])}, equivalente a {_pct(row['return'])}."

    if any(x in q for x in ["peor", "perdedor", "más pierde", "mas pierde"]):
        row = positions.sort_values("pnl_usd", ascending=True).iloc[0]
        return f"{row['ticker']} tiene el menor resultado acumulado: {_usd(row['pnl_usd'])}, equivalente a {_pct(row['return'])}."

    if "dividendo" in q:
        return f"Los dividendos netos registrados suman {_usd(dividends_total)}. Esta cifra depende de que registres todos los pagos en el módulo Dividendos."

    ticker_candidates = [str(t).lower() for t in positions["ticker"].tolist()]
    for ticker_lower in ticker_candidates:
        if ticker_lower in q:
            row = positions[positions["ticker"].str.lower() == ticker_lower].iloc[0]
            return (
                f"{row['ticker']} vale actualmente {_usd(row['market_value_usd'])}, pesa {_pct(row['weight'])}, "
                f"acumula {_usd(row['pnl_usd'])} ({_pct(row['return'])}) y su variación diaria es {_pct(row['daily_change'])}."
            )

    return (
        "Puedo responder preguntas como: “¿qué pasó hoy?”, “¿tengo demasiado riesgo?”, "
        "“¿cuál es mi mejor posición?”, “¿qué peso tiene tecnología?” o consultar un ticker específico."
    )
