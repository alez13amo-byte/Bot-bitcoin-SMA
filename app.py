import time
from datetime import datetime, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

# ============================================================
# BTC/EUR Paper Trading Dashboard — SMA 8 / SMA 12, velas 1m
# Solo simulación: no envía órdenes ni necesita API keys.
# ============================================================

SYMBOL = "BTCEUR"
INTERVAL = "1m"
INITIAL_EUR = 1000.0
FEE_RATE = 0.001  # 0,1% simulado por compra/venta
FAST = 8
SLOW = 12
EXTRA_SMA = 5
API_URL = "https://api.binance.com/api/v3/klines"

st.set_page_config(
    page_title="BTC/EUR · Bot SMA 8/12",
    page_icon="₿",
    layout="wide",
)

st.markdown(
    """
    <style>
      .block-container {padding-top: 1.4rem; padding-bottom: 2rem;}
      div[data-testid="stMetric"] {
        background: rgba(128,128,128,.08);
        border: 1px solid rgba(128,128,128,.18);
        padding: 14px 16px;
        border-radius: 12px;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("₿ Bot Bitcoin · SMA 8 / SMA 12")
st.caption("BTC/EUR · Velas de 1 minuto · Paper Trading · Capital virtual: 1.000 €")

with st.sidebar:
    st.header("Configuración")
    st.write("**Mercado:** BTC/EUR")
    st.write("**Temporalidad:** 1 minuto")
    st.write("**Indicadores:** SMA 8 y SMA 12")
    st.write("**Comisión simulada:** 0,1% por operación")
    st.divider()
    st.warning(
        "Modo simulación. No se conecta a una cuenta de exchange, "
        "no usa dinero real y no ejecuta órdenes reales."
    )
    if st.button("Reiniciar simulación", type="secondary", use_container_width=True):
        for key in list(st.session_state.keys()):
            del st.session_state[key]
        st.rerun()


def get_klines(limit=200):
    response = requests.get(
        API_URL,
        params={"symbol": SYMBOL, "interval": INTERVAL, "limit": limit},
        timeout=10,
    )
    response.raise_for_status()
    rows = response.json()
    columns = [
        "open_time", "open", "high", "low", "close", "volume",
        "close_time", "quote_volume", "trades", "taker_buy_base",
        "taker_buy_quote", "ignore",
    ]
    df = pd.DataFrame(rows, columns=columns)
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["open_time"] = pd.to_numeric(df["open_time"], errors="coerce").astype("int64")
    df["time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True)
    return df


def init_state(history):
    # La última vela normalmente sigue abierta; se excluye.
    closed = history.iloc[:-1].copy()
    closes = closed["close"].astype(float).tolist()
    if len(closes) < SLOW + 1:
        raise RuntimeError("No hay suficientes velas históricas para iniciar los indicadores.")

    st.session_state.closes = closes[-250:]
    st.session_state.last_candle = int(closed.iloc[-1]["open_time"])
    st.session_state.eur = INITIAL_EUR
    st.session_state.btc = 0.0
    st.session_state.trades = []
    st.session_state.equity = []
    st.session_state.last_signal = "Esperando cruce"
    st.session_state.last_fast = sum(st.session_state.closes[-FAST:]) / FAST
    st.session_state.last_slow = sum(st.session_state.closes[-SLOW:]) / SLOW
    st.session_state.started = True


def portfolio_value(price):
    return st.session_state.eur + st.session_state.btc * price


def record_equity(timestamp, price):
    st.session_state.equity.append(
        {
            "time": timestamp,
            "value": portfolio_value(price),
            "price": price,
        }
    )
    st.session_state.equity = st.session_state.equity[-1500:]


def execute_buy(price, timestamp):
    eur = st.session_state.eur
    if eur <= 0:
        return
    fee = eur * FEE_RATE
    qty = (eur - fee) / price
    st.session_state.btc += qty
    st.session_state.eur = 0.0
    st.session_state.trades.append(
        {
            "Fecha (UTC)": timestamp,
            "Operación": "COMPRA",
            "Precio BTC (€)": price,
            "Cantidad BTC": qty,
            "Comisión (€)": fee,
        }
    )
    st.session_state.last_signal = "COMPRA · SMA 8 por encima de SMA 12"


def execute_sell(price, timestamp):
    btc = st.session_state.btc
    if btc <= 0:
        return
    gross = btc * price
    fee = gross * FEE_RATE
    received = gross - fee
    st.session_state.btc = 0.0
    st.session_state.eur += received
    st.session_state.trades.append(
        {
            "Fecha (UTC)": timestamp,
            "Operación": "VENTA",
            "Precio BTC (€)": price,
            "Cantidad BTC": btc,
            "Comisión (€)": fee,
        }
    )
    st.session_state.last_signal = "VENTA · SMA 8 por debajo de SMA 12"


def update_closed_candles(df):
    # Procesa únicamente velas cerradas y no repite operaciones en la misma vela.
    closed = df.iloc[:-1]
    for _, row in closed.iterrows():
        candle_id = int(row["open_time"])
        if candle_id <= st.session_state.last_candle:
            continue

        price = float(row["close"])
        timestamp = row["time"].strftime("%Y-%m-%d %H:%M")
        st.session_state.closes.append(price)
        st.session_state.closes = st.session_state.closes[-250:]

        fast = sum(st.session_state.closes[-FAST:]) / FAST
        slow = sum(st.session_state.closes[-SLOW:]) / SLOW

        crossed_up = st.session_state.last_fast <= st.session_state.last_slow and fast > slow
        crossed_down = st.session_state.last_fast >= st.session_state.last_slow and fast < slow

        if crossed_up:
            execute_buy(price, timestamp)
        elif crossed_down:
            execute_sell(price, timestamp)

        st.session_state.last_fast = fast
        st.session_state.last_slow = slow
        st.session_state.last_candle = candle_id
        record_equity(timestamp, price)


@st.fragment(run_every="5s")
def live_dashboard():
    try:
        market = get_klines(200)
        current_price = float(market.iloc[-1]["close"])
        current_time = market.iloc[-1]["time"]
        if "started" not in st.session_state:
            init_state(market)
        update_closed_candles(market)

        closes = st.session_state.closes
        fast = sum(closes[-FAST:]) / FAST
        slow = sum(closes[-SLOW:]) / SLOW
        total = portfolio_value(current_price)
        pnl = total - INITIAL_EUR
        pnl_pct = (pnl / INITIAL_EUR) * 100
        invested = st.session_state.btc * current_price
        position = "EN BTC" if st.session_state.btc > 0 else "EN EUROS"

        st.caption(
            f"Última actualización: {datetime.now(timezone.utc).strftime('%H:%M:%S')} UTC"
            f" · Precio consultado: {current_time.strftime('%H:%M:%S')} UTC"
        )

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Valor de cartera", f"{total:,.2f} €", f"{pnl:+,.2f} €")
        c2.metric("Rentabilidad", f"{pnl_pct:+.2f}%", f"Desde 1.000 €")
        c3.metric("Precio BTC/EUR", f"{current_price:,.2f} €")
        c4.metric("Posición", position)

        extra = sum(closes[-EXTRA_SMA:]) / EXTRA_SMA
        c5, c6, c7, c8, c9 = st.columns(5)
        c5.metric("Saldo en euros", f"{st.session_state.eur:,.2f} €")
        c6.metric("Saldo en BTC", f"{st.session_state.btc:.8f} BTC")
        c7.metric("SMA 5", f"{extra:,.2f} €")
        c8.metric("SMA 8", f"{fast:,.2f} €")
        c9.metric("SMA 12", f"{slow:,.2f} €")

        st.divider()
        left, right = st.columns([1.7, 1])

        with left:
            st.subheader("Precio BTC/EUR e indicadores")
            chart_df = market.iloc[:-1].tail(100).copy()
            chart_df["SMA 5"] = chart_df["close"].rolling(EXTRA_SMA).mean()
            chart_df["SMA 8"] = chart_df["close"].rolling(FAST).mean()
            chart_df["SMA 12"] = chart_df["close"].rolling(SLOW).mean()
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=chart_df["time"], y=chart_df["close"],
                                     name="BTC/EUR", line=dict(width=2)))
            fig.add_trace(go.Scatter(x=chart_df["time"], y=chart_df["SMA 5"],
                                     name="SMA 5", line=dict(width=1.5)))
            fig.add_trace(go.Scatter(x=chart_df["time"], y=chart_df["SMA 8"],
                                     name="SMA 8", line=dict(width=1.5)))
            fig.add_trace(go.Scatter(x=chart_df["time"], y=chart_df["SMA 12"],
                                     name="SMA 12", line=dict(width=1.5)))
            fig.update_layout(
                height=430, margin=dict(l=10, r=10, t=25, b=10),
                hovermode="x unified", legend=dict(orientation="h", y=1.12),
                xaxis_title="Hora (UTC)", yaxis_title="Precio (€)",
            )
            st.plotly_chart(fig, use_container_width=True)

        with right:
            st.subheader("Evolución de la cartera")
            if st.session_state.equity:
                equity_df = pd.DataFrame(st.session_state.equity)
                eq_fig = go.Figure()
                eq_fig.add_trace(go.Scatter(
                    x=equity_df["time"], y=equity_df["value"],
                    name="Valor cartera", fill="tozeroy", line=dict(width=2)
                ))
                eq_fig.add_hline(y=INITIAL_EUR, line_dash="dash",
                                 annotation_text="Capital inicial 1.000 €")
                eq_fig.update_layout(
                    height=300, margin=dict(l=10, r=10, t=25, b=10),
                    xaxis_title="Hora (UTC)", yaxis_title="Valor (€)",
                )
                st.plotly_chart(eq_fig, use_container_width=True)
            else:
                st.info("La curva de cartera aparecerá al cerrarse la siguiente vela.")

            st.markdown("**Última señal**")
            if st.session_state.last_signal.startswith("COMPRA"):
                st.success(st.session_state.last_signal)
            elif st.session_state.last_signal.startswith("VENTA"):
                st.error(st.session_state.last_signal)
            else:
                st.info(st.session_state.last_signal)
            st.caption("SMA 5 se muestra como indicador visual. Las compras y ventas siguen dependiendo exclusivamente del cruce SMA 8 / SMA 12, al cierre de cada vela de 1 minuto.")

        st.divider()
        st.subheader(f"Historial de operaciones ({len(st.session_state.trades)})")
        if st.session_state.trades:
            trades_df = pd.DataFrame(st.session_state.trades).iloc[::-1]
            st.dataframe(trades_df, use_container_width=True, hide_index=True)
        else:
            st.info("Todavía no hay operaciones. El bot espera un cruce confirmado de las medias.")

    except requests.RequestException as exc:
        st.error(f"No se pudo obtener el mercado de Binance: {exc}")
    except Exception as exc:
        st.error(f"Error en el bot: {exc}")


live_dashboard()
st.caption(
    "Aviso: simulación educativa. La rentabilidad mostrada es hipotética; "
    "no incluye deslizamiento ni garantiza resultados futuros. Mantén esta pestaña "
    "abierta para que el panel siga actualizándose. El estado se conserva durante la sesión."
)
