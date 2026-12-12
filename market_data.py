"""Récupération des cours de marché (Yahoo Finance via yfinance)."""

import pandas as pd
import yfinance as yf

import database

# Places européennes de préférence (éligibles PEA), dans l'ordre
PREFERRED_SUFFIXES = (".PA", ".AS", ".MI", ".DE", ".BR", ".MC", ".LS")


def resolve_symbol(isin):
    """Trouve le symbole Yahoo d'un ISIN (mémorisé après la 1re recherche)."""

    known = database.get_ticker(isin)
    if known:
        return known

    try:
        quotes = yf.Search(isin, max_results=10).quotes
    except Exception:
        return None

    symbols = [q["symbol"] for q in quotes if q.get("symbol")]
    if not symbols:
        return None

    for suffix in PREFERRED_SUFFIXES:
        for symbol in symbols:
            if symbol.endswith(suffix):
                database.set_ticker(isin, symbol)
                return symbol

    database.set_ticker(isin, symbols[0])
    return symbols[0]


def get_history(symbol, period="2y"):
    """Cours de clôture quotidiens ajustés (Series indexée par date)."""

    try:
        data = yf.Ticker(symbol).history(period=period, auto_adjust=True)
    except Exception:
        return pd.Series(dtype=float)

    if data.empty:
        return pd.Series(dtype=float)

    close = data["Close"].dropna()
    index = pd.DatetimeIndex(close.index)
    if index.tz is not None:
        index = index.tz_localize(None)
    close.index = index.normalize()
    return close


def get_sector_weights(symbol):
    """Répartition sectorielle d'un ETF d'après Yahoo Finance (None si indisponible)."""

    from exposure import SECTOR_LABELS

    try:
        weights = yf.Ticker(symbol).funds_data.sector_weightings
    except Exception:
        return None

    if not weights:
        return None
    total = sum(v for v in weights.values() if v and v > 0)
    if total <= 0:
        return None
    return {SECTOR_LABELS.get(key, key): value / total
            for key, value in weights.items() if value and value > 0}


def load_histories(positions, period="2y"):
    """
    Retourne ({isin: Series de cours}, [isin sans cours disponible]).
    """

    histories = {}
    missing = []

    for position in positions:
        isin = position["isin"]
        symbol = resolve_symbol(isin)
        close = get_history(symbol, period) if symbol else pd.Series(dtype=float)

        if close.empty:
            missing.append(isin)
        else:
            histories[isin] = close

    return histories, missing
