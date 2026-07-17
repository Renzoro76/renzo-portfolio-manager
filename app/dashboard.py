from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from database import connect
from analytics_engine import answer_question, executive_summary, generate_insights, portfolio_metrics, scenario

BASE_DIR = Path(__file__).resolve().parents[1]
DB = BASE_DIR / "data" / "portfolio.db"
CONFIG = BASE_DIR / "config.json"
STYLE_FILE = BASE_DIR / "assets" / "style.css"

st.set_page_config(page_title="Renzo Portfolio Manager", page_icon="📈", layout="wide", initial_sidebar_state="expanded",)
def load_css() -> None:
    if STYLE_FILE.exists():
        st.markdown(
            f"<style>{STYLE_FILE.read_text(encoding='utf-8')}</style>",
            unsafe_allow_html=True,
        )
load_css()

def run_update() -> tuple[int, str]:
    result = subprocess.run(
        [sys.executable, str(BASE_DIR / "app" / "update_data.py")],
        cwd=str(BASE_DIR / "app"), capture_output=True, text=True,
    )
    return result.returncode, (result.stdout + "\n" + result.stderr).strip()


def load_table(query: str, params: tuple = ()) -> pd.DataFrame:
    if not DB.exists():
        return pd.DataFrame()
    with sqlite3.connect(DB) as conn:
        return pd.read_sql_query(query, conn, params=params)


def execute(query: str, params: tuple = ()) -> None:
    DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB) as conn:
        conn.execute(query, params)
        conn.commit()


def load_config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def enrich_positions(positions: pd.DataFrame, config: dict) -> pd.DataFrame:
    fx = float(config.get("pen_usd", 3.4))
    metadata = pd.DataFrame(config.get("assets", []))
    keep = [c for c in ["ticker", "sector", "country"] if c in metadata.columns]
    if keep:
        positions = positions.merge(metadata[keep], on="ticker", how="left")
    for col, default in [("sector", "Sin clasificar"), ("country", "Sin clasificar")]:
        if col not in positions.columns:
            positions[col] = default
        positions[col] = positions[col].fillna(default)
    positions["cost_value_origin"] = positions["quantity"] * positions["cost_price"]
    positions["market_value_origin"] = positions["quantity"] * positions["current_price"]
    positions["cost_usd"] = positions.apply(
        lambda r: r["cost_value_origin"] if r["currency"] == "USD" else r["cost_value_origin"] / fx, axis=1
    )
    positions["market_value_usd"] = positions.apply(
        lambda r: r["market_value_origin"] if r["currency"] == "USD" else r["market_value_origin"] / fx, axis=1
    )
    positions["pnl_usd"] = positions["market_value_usd"] - positions["cost_usd"]
    positions["return"] = positions["pnl_usd"] / positions["cost_usd"].replace(0, pd.NA)
    positions["weight"] = positions["market_value_usd"] / positions["market_value_usd"].sum()
    history = load_table("SELECT * FROM quote_history ORDER BY updated_at")
    if not history.empty:
        latest = history.groupby("ticker", as_index=False).tail(1)[["ticker", "daily_change"]]
        positions = positions.merge(latest, on="ticker", how="left")
    else:
        positions["daily_change"] = pd.NA
    positions["daily_contribution"] = positions["weight"] * positions["daily_change"].fillna(0)
    return positions


def pct(v: float | None) -> str:
    return "—" if pd.isna(v) else f"{v:.2%}"

def metric_card(
    label: str,
    value_text: str,
    delta_text: str = "",
    delta_value: float | None = None,
    accent: str = "#3b82f6",
) -> str:
    if delta_value is None:
        delta_class = "neutral"
        arrow = ""
    elif delta_value > 0:
        delta_class = "positive"
        arrow = "▲"
    elif delta_value < 0:
        delta_class = "negative"
        arrow = "▼"
    else:
        delta_class = "neutral"
        arrow = "•"

    delta_html = ""

    if delta_text:
        delta_html = (
            f'<div class="rpm-kpi-delta {delta_class}">'
            f"{arrow} {delta_text}"
            "</div>"
        )

    return (
        f'<div class="rpm-kpi-card" style="--rpm-accent: {accent};">'
        f'<div class="rpm-kpi-label">{label}</div>'
        f'<div class="rpm-kpi-value">{value_text}</div>'
        f"{delta_html}"
        "</div>"
    )

config = load_config()
# Aplica migraciones del esquema antes de consultar tablas nuevas.
with connect():
    pass

with st.sidebar:
    st.title("📈 RPM")
    page = st.radio(
        "Navegación",
        ["Dashboard", "Portafolio", "Históricos", "Dividendos", "Alertas", "Análisis IA", "Simulador", "Configuración"],
        label_visibility="collapsed",
    )
    st.divider()
    if st.button("🔄 Actualizar datos", use_container_width=True, type="primary"):
        with st.spinner("Consultando Yahoo Finance y BVL..."):
            code, output = run_update()
        if code == 0:
            st.success("Actualización completada")
        else:
            st.warning("Actualización parcial; revisa el log")
        st.code(output or "Sin salida", language="text")
        st.rerun()
    latest_log = load_table("SELECT MAX(updated_at) AS last_update FROM update_log")
    if not latest_log.empty and latest_log.iloc[0]["last_update"]:
        st.caption(f"Última actualización\n{latest_log.iloc[0]['last_update']}")

positions_raw = load_table("SELECT * FROM positions ORDER BY ticker")
if positions_raw.empty:
    st.title("📈 Renzo Portfolio Manager")
    st.info("Primera ejecución pendiente. Presiona **Actualizar datos** en el panel izquierdo.")
    st.stop()
positions = enrich_positions(positions_raw, config)

value = positions["market_value_usd"].sum()
cost = positions["cost_usd"].sum()
pnl = value - cost
ret = pnl / cost if cost else 0
daily = positions["daily_contribution"].sum()
dividends = load_table("SELECT * FROM dividends ORDER BY payment_date DESC")
dividends_total = dividends["net_usd"].sum() if not dividends.empty else 0.0

if page == "Dashboard":
    current_hour = datetime.now().hour

    if current_hour < 12:
        greeting = "Buenos días"
    elif current_hour < 19:
        greeting = "Buenas tardes"
    else:
        greeting = "Buenas noches"

    st.title(f"{greeting}, Renzo")
    st.caption(
        "Vista ejecutiva de tu portafolio en Estados Unidos, "
        "Bolsa de Valores de Lima y criptoactivos."
    )

    kpi_cards = [
        metric_card(
            label="Patrimonio total",
            value_text=f"US$ {value:,.2f}",
            delta_text=f"{daily:.2%} hoy",
            delta_value=daily,
            accent="#3b82f6",
        ),
        metric_card(
            label="Capital invertido",
            value_text=f"US$ {cost:,.2f}",
            delta_text="Costo acumulado",
            accent="#8b5cf6",
        ),
        metric_card(
            label="Ganancia / pérdida",
            value_text=f"US$ {pnl:,.2f}",
            delta_text=f"{ret:.2%}",
            delta_value=ret,
            accent="#22c55e" if pnl >= 0 else "#ef4444",
        ),
        metric_card(
            label="Dividendos netos",
            value_text=f"US$ {dividends_total:,.2f}",
            delta_text="Ingresos registrados",
            accent="#f59e0b",
        ),
        metric_card(
            label="Activos",
            value_text=f"{len(positions)}",
            delta_text="Posiciones vigentes",
            accent="#06b6d4",
        ),
    ]

    st.markdown(
    '<div class="rpm-kpi-grid">'
    + "".join(kpi_cards)
    + "</div>",
    unsafe_allow_html=True,
    )

    metrics = portfolio_metrics(positions)

    r1, r2, r3 = st.columns(3)
    r1.metric("Mayor posición", f"{metrics['top1']:.1%}")
    r2.metric("Top 3 posiciones", f"{metrics['top3']:.1%}")
    r3.metric("Posiciones efectivas", f"{metrics['effective_positions']:.1f}")

    snapshots = load_table(
        "SELECT * FROM portfolio_snapshots ORDER BY updated_at"
    )

    st.subheader("Evolución del patrimonio")

    if len(snapshots) >= 2:
        snapshots["updated_at"] = pd.to_datetime(
            snapshots["updated_at"]
        )

        fig = px.line(
            snapshots,
            x="updated_at",
            y="market_value_usd",
            markers=True,
            labels={
                "updated_at": "Fecha",
                "market_value_usd": "Valor (USD)",
            },
        )

        fig.update_traces(line_width=3)

        fig.update_layout(
            height=380,
            margin=dict(l=10, r=10, t=10, b=10),
        )

        st.plotly_chart(fig, use_container_width=True)

    else:
        st.info(
            "El gráfico aparecerá después de registrar "
            "al menos dos actualizaciones."
        )

    left, mid, right = st.columns(3)

    with left:
        market = positions.groupby(
            "market",
            as_index=False,
        )["market_value_usd"].sum()

        fig = px.pie(
            market,
            names="market",
            values="market_value_usd",
            hole=0.55,
            title="Por mercado",
        )

        fig.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=50, b=10),
            legend_orientation="h",
        )

        st.plotly_chart(fig, use_container_width=True)

    with mid:
        sector = positions.groupby(
            "sector",
            as_index=False,
        )["market_value_usd"].sum()

        fig = px.pie(
            sector,
            names="sector",
            values="market_value_usd",
            hole=0.55,
            title="Por sector",
        )

        fig.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=50, b=10),
            showlegend=False,
        )

        st.plotly_chart(fig, use_container_width=True)

    with right:
        currency = positions.groupby(
            "currency",
            as_index=False,
        )["market_value_usd"].sum()

        fig = px.pie(
            currency,
            names="currency",
            values="market_value_usd",
            hole=0.55,
            title="Por moneda",
        )

        fig.update_layout(
            height=360,
            margin=dict(l=10, r=10, t=50, b=10),
            legend_orientation="h",
        )

        st.plotly_chart(fig, use_container_width=True)

    winners = positions.sort_values(
        "return",
        ascending=False,
    ).head(5)

    losers = positions.sort_values(
        "return",
        ascending=True,
    ).head(5)

    a, b = st.columns(2)

    with a:
        st.subheader("🏆 Mejores posiciones")

        for _, row in winners.iterrows():
            st.write(
                f"**{row['ticker']}** · "
                f"{pct(row['return'])} · "
                f"US$ {row['pnl_usd']:,.2f}"
            )

    with b:
        st.subheader("📉 Posiciones con menor rendimiento")

        for _, row in losers.iterrows():
            st.write(
                f"**{row['ticker']}** · "
                f"{pct(row['return'])} · "
                f"US$ {row['pnl_usd']:,.2f}"
            )

elif page == "Portafolio":
    st.title("Portafolio")
    display = positions[["ticker", "name", "market", "sector", "country", "currency", "quantity",
                         "cost_price", "current_price", "market_value_usd", "pnl_usd", "return",
                         "weight", "daily_change", "updated_at"]].copy()
    display["return"] *= 100
    display["weight"] *= 100
    display["daily_change"] *= 100
    display.columns = ["Ticker", "Activo", "Mercado", "Sector", "País", "Moneda", "Cantidad",
                       "Precio compra", "Precio actual", "Valor USD", "P&L USD", "Rentabilidad %",
                       "Peso %", "Var. diaria %", "Actualizado"]
    st.dataframe(display, use_container_width=True, hide_index=True,
        column_config={
            "Cantidad": st.column_config.NumberColumn(format="%.4f"),
            "Precio compra": st.column_config.NumberColumn(format="%.4f"),
            "Precio actual": st.column_config.NumberColumn(format="%.4f"),
            "Valor USD": st.column_config.NumberColumn(format="US$ %.2f"),
            "P&L USD": st.column_config.NumberColumn(format="US$ %.2f"),
            "Rentabilidad %": st.column_config.NumberColumn(format="%.2f%%"),
            "Peso %": st.column_config.NumberColumn(format="%.2f%%"),
            "Var. diaria %": st.column_config.NumberColumn(format="%.2f%%"),
        })
    st.subheader("Valor por posición")
    fig = px.bar(positions.sort_values("market_value_usd"), x="market_value_usd", y="ticker", orientation="h",
                 color="return", color_continuous_scale="RdYlGn",
                 labels={"market_value_usd": "Valor (USD)", "ticker": "", "return": "Rentabilidad"})
    fig.update_layout(height=500)
    st.plotly_chart(fig, use_container_width=True)

elif page == "Históricos":
    st.title("Históricos")
    snapshots = load_table("SELECT * FROM portfolio_snapshots ORDER BY updated_at")
    if snapshots.empty:
        st.info("Aún no hay snapshots. Ejecuta una actualización.")
    else:
        snapshots["updated_at"] = pd.to_datetime(snapshots["updated_at"])
        range_opt = st.segmented_control("Periodo", ["1S", "1M", "3M", "1A", "Todo"], default="Todo")
        cutoff = None
        now = pd.Timestamp.now()
        if range_opt == "1S": cutoff = now - pd.Timedelta(days=7)
        elif range_opt == "1M": cutoff = now - pd.DateOffset(months=1)
        elif range_opt == "3M": cutoff = now - pd.DateOffset(months=3)
        elif range_opt == "1A": cutoff = now - pd.DateOffset(years=1)
        view = snapshots[snapshots["updated_at"] >= cutoff] if cutoff is not None else snapshots
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=view["updated_at"], y=view["market_value_usd"], mode="lines+markers", name="Valor"))
        fig.add_trace(go.Scatter(x=view["updated_at"], y=view["cost_usd"], mode="lines", name="Costo"))
        fig.update_layout(height=450, yaxis_title="USD", xaxis_title="")
        st.plotly_chart(fig, use_container_width=True)
        st.subheader("Evolución por activo")
        quote_history = load_table("SELECT updated_at,ticker,price FROM quote_history ORDER BY updated_at")
        if not quote_history.empty:
            quote_history["updated_at"] = pd.to_datetime(quote_history["updated_at"])
            selected = st.multiselect("Activos", sorted(quote_history["ticker"].unique()), default=[])
            if selected:
                q = quote_history[quote_history["ticker"].isin(selected)]
                fig2 = px.line(q, x="updated_at", y="price", color="ticker", markers=True)
                fig2.update_layout(height=450, xaxis_title="", yaxis_title="Precio")
                st.plotly_chart(fig2, use_container_width=True)
            else:
                st.caption("Selecciona uno o más activos para comparar su evolución.")

elif page == "Dividendos":
    st.title("Dividendos")
    with st.expander("➕ Registrar dividendo", expanded=dividends.empty):
        with st.form("dividend_form", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            payment_date = c1.date_input("Fecha de pago", value=date.today())
            ticker = c2.selectbox("Ticker", positions["ticker"].tolist())
            currency = c3.selectbox("Moneda", ["USD", "PEN"])
            c4, c5, c6 = st.columns(3)
            gross = c4.number_input("Importe bruto", min_value=0.0, step=0.01, format="%.2f")
            taxes = c5.number_input("Retenciones / impuestos", min_value=0.0, step=0.01, format="%.2f")
            fees = c6.number_input("Comisiones", min_value=0.0, step=0.01, format="%.2f")
            fx = st.number_input("Tipo de cambio PEN/USD", min_value=0.01, value=float(config.get("pen_usd", 3.4)), step=0.01)
            notes = st.text_input("Notas")
            submitted = st.form_submit_button("Guardar dividendo", type="primary")
            if submitted:
                net_origin = gross - taxes - fees
                net_usd = net_origin if currency == "USD" else net_origin / fx
                execute("""INSERT INTO dividends(payment_date,ticker,currency,gross_amount,taxes,fees,fx_pen_usd,net_usd,notes,created_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (payment_date.isoformat(), ticker, currency, gross, taxes, fees, fx, net_usd, notes,
                         datetime.now().isoformat(timespec="seconds")))
                st.success("Dividendo registrado")
                st.rerun()
    dividends = load_table("SELECT * FROM dividends ORDER BY payment_date DESC")
    if dividends.empty:
        st.info("Aún no hay dividendos registrados.")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric("Dividendos netos", f"US$ {dividends['net_usd'].sum():,.2f}")
        current_year = dividends[pd.to_datetime(dividends["payment_date"]).dt.year == date.today().year]
        c2.metric(f"Dividendos {date.today().year}", f"US$ {current_year['net_usd'].sum():,.2f}")
        c3.metric("Activos que pagaron", f"{dividends['ticker'].nunique()}")
        by_ticker = dividends.groupby("ticker", as_index=False)["net_usd"].sum().sort_values("net_usd")
        fig = px.bar(by_ticker, x="net_usd", y="ticker", orientation="h", labels={"net_usd":"Dividendos netos USD","ticker":""})
        st.plotly_chart(fig, use_container_width=True)
        st.dataframe(dividends, use_container_width=True, hide_index=True)

elif page == "Alertas":
    st.title("Alertas")
    max_weight = float(config.get("alerts", {}).get("max_weight", 0.25))
    daily_threshold = float(config.get("alerts", {}).get("daily_change", 0.05))
    alerts = []
    for _, r in positions.iterrows():
        if r["weight"] > max_weight:
            alerts.append({"Nivel": "Advertencia", "Ticker": r["ticker"], "Mensaje": f"Concentración de {r['weight']:.1%}; supera el límite de {max_weight:.0%}."})
        if pd.notna(r["daily_change"]) and abs(r["daily_change"]) >= daily_threshold:
            alerts.append({"Nivel": "Movimiento", "Ticker": r["ticker"], "Mensaje": f"Variación diaria de {r['daily_change']:.1%}."})
    if alerts:
        st.dataframe(pd.DataFrame(alerts), use_container_width=True, hide_index=True)
    else:
        st.success("No hay alertas activas con los umbrales configurados.")
    st.subheader("Concentración")
    concentration = positions[["ticker", "weight"]].sort_values("weight", ascending=False).copy()
    concentration["weight"] *= 100
    fig = px.bar(concentration, x="ticker", y="weight", labels={"weight":"Peso %","ticker":""})
    fig.add_hline(y=max_weight * 100, line_dash="dash", annotation_text="Límite")
    st.plotly_chart(fig, use_container_width=True)


elif page == "Análisis IA":
    st.title("Análisis inteligente")
    st.caption("Interpretación cuantitativa local basada exclusivamente en tus datos. No utiliza servicios externos ni genera costos.")

    st.subheader("Resumen ejecutivo")
    st.info(executive_summary(positions, dividends_total))

    st.subheader("Hallazgos automáticos")
    max_weight = float(config.get("alerts", {}).get("max_weight", 0.25))
    insights = generate_insights(positions, max_weight)
    for item in insights:
        if item.level == "warning":
            st.warning(f"**{item.title}** — {item.detail}")
        elif item.level == "success":
            st.success(f"**{item.title}** — {item.detail}")
        else:
            st.info(f"**{item.title}** — {item.detail}")

    st.subheader("Pregúntale a tu portafolio")
    examples = [
        "¿Qué pasó hoy?",
        "¿Tengo demasiado riesgo?",
        "¿Cuál es mi mejor posición?",
        "¿Qué peso tiene el sector Comunicación?",
        "¿Cómo va GOOGL?",
        "¿Cuánto he recibido en dividendos?",
    ]
    selected_example = st.selectbox("Pregunta de ejemplo", [""] + examples)
    question = st.text_input("Pregunta", value=selected_example, placeholder="Ejemplo: ¿qué posición aporta más riesgo?")
    if st.button("Analizar", type="primary"):
        st.session_state["portfolio_answer"] = answer_question(question, positions, dividends_total)
    if st.session_state.get("portfolio_answer"):
        st.markdown("#### Respuesta")
        st.write(st.session_state["portfolio_answer"])

    with st.expander("Cómo interpreta los datos"):
        st.write(
            "El análisis calcula pesos, rentabilidad, contribución diaria, concentración HHI, "
            "número efectivo de posiciones y exposición por sector, país y moneda. "
            "No constituye asesoría financiera ni predice precios futuros."
        )

elif page == "Simulador":
    st.title("Simulador de escenarios")
    st.caption("Prueba una compra o venta hipotética sin modificar tu Excel ni la base de datos.")

    c1, c2, c3 = st.columns(3)
    sim_ticker = c1.selectbox("Activo", positions["ticker"].tolist())
    sim_action = c2.selectbox("Operación", ["Comprar", "Vender"])
    max_sale = float(positions.loc[positions["ticker"] == sim_ticker, "market_value_usd"].iloc[0])
    default_amount = min(1000.0, max_sale) if sim_action == "Vender" else 1000.0
    sim_amount = c3.number_input("Importe (USD)", min_value=1.0, value=float(default_amount), step=100.0)

    result = scenario(positions, sim_ticker, sim_action.lower(), sim_amount)
    if result and "error" not in result:
        delta = result["new_weight"] - result["old_weight"]
        concentration_text = "aumentaría" if result["concentration_change"] > 0 else "disminuiría"
        a, b, c, d = st.columns(4)
        a.metric("Peso actual", f"{result['old_weight']:.2%}")
        b.metric("Peso simulado", f"{result['new_weight']:.2%}", f"{delta:+.2%}")
        c.metric("Nuevo valor total", f"US$ {result['new_total']:,.2f}")
        d.metric("Concentración HHI", f"{result['hhi_after']:.3f}", f"{result['concentration_change']:+.3f}")
        st.info(
            f"Con esta operación, el peso de **{sim_ticker}** pasaría de "
            f"**{result['old_weight']:.2%}** a **{result['new_weight']:.2%}** y la concentración total "
            f"{concentration_text}."
        )

        sim_positions = positions[["ticker", "market_value_usd"]].copy()
        idx = sim_positions["ticker"] == sim_ticker
        adjustment = sim_amount if sim_action == "Comprar" else -min(sim_amount, max_sale)
        sim_positions.loc[idx, "market_value_usd"] += adjustment
        sim_positions["weight"] = sim_positions["market_value_usd"] / sim_positions["market_value_usd"].sum()
        fig = px.bar(
            sim_positions.sort_values("weight", ascending=False),
            x="ticker", y="weight",
            labels={"ticker": "", "weight": "Peso simulado"},
        )
        fig.update_yaxes(tickformat=".0%")
        st.plotly_chart(fig, use_container_width=True)
    elif result:
        st.error(result["error"])


elif page == "Configuración":
    st.title("Configuración")
    st.write("Estos parámetros se leen desde `config.json`.")
    st.json({
        "Archivo Excel": config.get("excel_path"),
        "Tipo de cambio PEN/USD": config.get("pen_usd"),
        "Umbral de concentración": config.get("alerts", {}).get("max_weight", 0.25),
        "Umbral de variación diaria": config.get("alerts", {}).get("daily_change", 0.05),
    })
    meta = pd.DataFrame(config.get("assets", []))
    st.dataframe(meta, use_container_width=True, hide_index=True)
    logs = load_table("SELECT updated_at,ticker,status,detail FROM update_log ORDER BY id DESC LIMIT 50")
    with st.expander("Último log de actualización"):
        st.dataframe(logs, use_container_width=True, hide_index=True)
