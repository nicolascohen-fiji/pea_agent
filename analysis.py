"""Indicateurs de marché et vue d'ensemble du portefeuille."""

import numpy as np
import pandas as pd

TRADING_DAYS = 252
FUND_KEYWORDS = (
    "ETF", "UCITS", "MSCI", "S&P", "STOXX", "CAC", "NASDAQ", "FTSE",
    "AMUND", "LYXOR", "ISHARES", "XTRACKERS", "BNP", "PEA ", "INDEX",
)


def is_fund(name):
    """Heuristique : le nom évoque un ETF/fonds diversifié plutôt qu'une action."""

    upper = name.upper()
    return any(keyword in upper for keyword in FUND_KEYWORDS)


def _period_return(close, days):
    if len(close) <= days:
        return np.nan
    return close.iloc[-1] / close.iloc[-1 - days] - 1


def rsi(close, window=14):
    delta = close.diff().dropna()
    if len(delta) < window:
        return np.nan

    gains = delta.clip(lower=0).ewm(alpha=1 / window, adjust=False).mean()
    losses = (-delta.clip(upper=0)).ewm(alpha=1 / window, adjust=False).mean()

    if losses.iloc[-1] == 0:
        return 100.0
    return float(100 - 100 / (1 + gains.iloc[-1] / losses.iloc[-1]))


def indicators(close):
    """Métriques techniques et de risque à partir d'une série de clôtures."""

    close = close.dropna()
    if len(close) < 2:
        return {}

    daily = close.pct_change().dropna()
    running_max = close.cummax()
    drawdown = close / running_max - 1

    sma50 = close.rolling(50).mean().iloc[-1] if len(close) >= 50 else np.nan
    sma200 = close.rolling(200).mean().iloc[-1] if len(close) >= 200 else np.nan
    last = float(close.iloc[-1])

    return {
        "price": last,
        "ret_1m": _period_return(close, 21),
        "ret_3m": _period_return(close, 63),
        "ret_1y": _period_return(close, TRADING_DAYS),
        "volatility": float(daily.std() * np.sqrt(TRADING_DAYS)),
        "max_drawdown": float(drawdown.min()),
        "from_high": float(drawdown.iloc[-1]),
        "rsi": rsi(close),
        "sma50": sma50,
        "sma200": sma200,
        "vs_sma200": last / sma200 - 1 if not np.isnan(sma200) else np.nan,
    }


def portfolio_table(positions, cash):
    """Positions valorisées avec poids, gain et part de la valeur totale."""

    df = pd.DataFrame(positions)
    if df.empty:
        return df

    df["invested"] = df["quantity"] * df["average_cost"]
    df["value"] = df["quantity"] * df["last_price"]
    df["gain"] = df["value"] - df["invested"]
    df["gain_pct"] = df["gain"] / df["invested"] * 100

    total = df["value"].sum() + cash
    df["weight"] = df["value"] / total if total > 0 else 0.0
    df["is_fund"] = df["name"].map(is_fund)
    return df
