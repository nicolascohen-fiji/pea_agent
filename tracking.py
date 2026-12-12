"""Suivi des recommandations passées : que s'est-il passé depuis leur émission ?

Seules les recommandations chiffrées sur un titre précis (achat, renforcement,
diversification, allègement, annulation) sont suivies, à partir de leur première
apparition et de leur cours de référence du jour.
"""

import numpy as np
import pandas as pd

BUY_ACTIONS = {"ACHETER", "RENFORCER", "DIVERSIFIER"}
SELL_ACTIONS = {"ALLÉGER", "SÉCURISER", "ANNULER"}
HORIZONS = (5, 20)  # en séances de bourse


def first_emissions(log):
    """Première apparition de chaque recommandation chiffrée sur un titre."""

    if log.empty:
        return log
    tracked = log[log["isin"].notna() & log["ref_price"].notna()
                  & log["action"].isin(BUY_ACTIONS | SELL_ACTIONS)
                  & ~log["rec_key"].str.startswith("reserve-")]
    if tracked.empty:
        return tracked
    return (tracked.sort_values("run_date")
            .groupby(["rec_key", "isin"], as_index=False).first()
            .sort_values("run_date").reset_index(drop=True))


def _return_since(series, start, end):
    if series is None or series.empty:
        return np.nan
    first, last = series.asof(start), series.asof(end)
    return float(last / first - 1) if pd.notna(first) and pd.notna(last) and first else np.nan


def evaluate(log, histories, benchmark=None):
    """Résultat de chaque recommandation à 5 et 20 séances (ou « en cours »)."""

    rows = []
    for rec in first_emissions(log).itertuples():
        close = histories.get(rec.isin)
        if close is None or close.empty:
            continue

        start = pd.Timestamp(rec.run_date)
        base = close.index.searchsorted(start, side="right") - 1
        if base < 0:
            continue
        direction = 1 if rec.action in BUY_ACTIONS else -1

        for horizon in HORIZONS:
            row = {
                "Date": rec.run_date, "Action": rec.action, "Recommandation": rec.title,
                "ISIN": rec.isin, "Horizon": horizon, "Cours de référence": rec.ref_price,
                "Rendement du titre": np.nan, "Rendement du marché": np.nan,
                "Écart vs marché": np.nan, "Dans le bon sens": np.nan, "Statut": "En cours",
            }
            if base + horizon < len(close):
                end = close.index[base + horizon]
                titled = float(close.iloc[base + horizon] / rec.ref_price - 1)
                market = _return_since(benchmark, start, end)
                row.update({
                    "Rendement du titre": titled, "Rendement du marché": market,
                    "Écart vs marché": direction * (titled - market) if pd.notna(market) else np.nan,
                    "Dans le bon sens": direction * titled > 0, "Statut": "Évalué",
                })
            rows.append(row)
    return pd.DataFrame(rows)


def summarize(evaluated):
    """Taux de réussite et écart moyen vs marché, par horizon et par type d'action."""

    if evaluated.empty:
        return pd.DataFrame()
    done = evaluated[evaluated["Statut"] == "Évalué"].copy()
    if done.empty:
        return pd.DataFrame()

    done["Type"] = np.where(done["Action"].isin(BUY_ACTIONS),
                            "Achats et renforcements", "Allègements et annulations")
    done["Sens"] = np.where(done["Action"].isin(BUY_ACTIONS), 1, -1)
    done["Rendement dans le sens"] = done["Sens"] * done["Rendement du titre"]
    done["Dans le bon sens"] = done["Dans le bon sens"].astype(float)
    return (done.groupby(["Horizon", "Type"])
            .agg(Recommandations=("Action", "size"),
                 **{"Taux de réussite": ("Dans le bon sens", "mean"),
                    "Rendement moyen dans le sens": ("Rendement dans le sens", "mean"),
                    "Écart moyen vs marché": ("Écart vs marché", "mean")})
            .reset_index())


def first_evaluation_date(log):
    """Date à partir de laquelle la première recommandation peut être évaluée."""

    emissions = first_emissions(log)
    if emissions.empty:
        return None
    first = pd.Timestamp(emissions["run_date"].min())
    return np.busday_offset(first.date(), HORIZONS[0], roll="forward").item()
