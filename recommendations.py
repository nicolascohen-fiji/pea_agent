"""Moteur de recommandations (règles transparentes, sans passage d'ordre)."""

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

PEA_CEILING = 150_000
CASH_DRAG_THRESHOLD = 0.15
SINGLE_STOCK_MAX_WEIGHT = 0.15
PRIORITY_ORDER = {"haute": 0, "moyenne": 1, "info": 2}


@dataclass
class Recommendation:
    key: str
    priority: str
    action: str
    title: str
    detail: str
    isin: str | None = None
    ref_price: float | None = None


def _cash_recommendation(df, cash, total, reserved):
    free = cash - reserved
    if total <= 0 or free <= 0 or free / total < CASH_DRAG_THRESHOLD:
        return None

    share = free / total
    tranches = 3 if free >= 300 else 1
    core = None
    if not df.empty and df["is_fund"].any():
        core = df[df["is_fund"]].sort_values("value", ascending=False).iloc[0]

    target = f"« {core['name']} »" if core is not None else "un ETF diversifié éligible PEA"
    pending = (
        f" (après {reserved:,.2f} € réservés par vos ordres en attente)"
        if reserved > 0 else ""
    )
    detail = (
        f"{free:,.2f} € dorment en espèces ({share:.0%} du PEA){pending}, "
        f"sans rendement. Piste : investir sur {target}"
    )
    if tranches > 1:
        detail += (
            f", en {tranches} tranches d'environ {free / tranches:,.0f} € "
            "espacées d'un mois pour lisser le prix d'entrée."
        )
    else:
        detail += "."

    return Recommendation(
        "cash-drag",
        "haute" if share > 0.5 else "moyenne",
        "ACHETER",
        "Investir les liquidités inactives",
        detail,
    )


def _position_recommendations(df, ind):
    recs = []

    for _, p in df.iterrows():
        m = ind.get(p["isin"])
        label = p["name"]

        if not m:
            recs.append(Recommendation(
                f"no-data-{p['isin']}", "info", "SURVEILLER",
                f"Pas de cours en ligne pour {label}",
                "Impossible d'analyser cette ligne : vérifiez le symbole "
                                "associé à l'ISIN dans l'onglet « Symboles » de la page.",
            ))
            continue

        rsi_value = m["rsi"]
        from_high = m["from_high"]

        if p["is_fund"]:
            if from_high <= -0.10 and rsi_value < 40:
                recs.append(Recommendation(
                    f"dip-{p['isin']}", "moyenne", "RENFORCER",
                    f"Repli sur {label}",
                    f"Cours {from_high:.1%} sous son plus haut sur 2 ans, RSI à "
                    f"{rsi_value:.0f} (survente). Sur un ETF diversifié, c'est "
                    "un point d'entrée classique pour un renfort par tranches.",
                ))
            elif rsi_value > 75:
                recs.append(Recommendation(
                    f"hot-{p['isin']}", "info", "ATTENDRE",
                    f"{label} est suracheté",
                    f"RSI à {rsi_value:.0f}. Pas de raison de vendre un ETF "
                    "de long terme, mais mieux vaut différer un gros achat.",
                ))
            continue

        if m["vs_sma200"] < -0.10 and m["ret_3m"] < -0.15:
            recs.append(Recommendation(
                f"weak-{p['isin']}", "haute", "ALLÉGER",
                f"Tendance baissière sur {label}",
                f"Cours {m['vs_sma200']:.1%} sous sa moyenne mobile 200 jours et "
                f"{m['ret_3m']:.1%} sur 3 mois. Fixez un seuil de sortie "
                "(stop mental) ou réduisez la ligne.",
            ))
        elif p["gain_pct"] > 30:
            recs.append(Recommendation(
                f"profit-{p['isin']}", "moyenne", "SÉCURISER",
                f"Plus-value importante sur {label}",
                f"+{p['gain_pct']:.0f}% vs PRU. Vendre une partie (ex. 1/3) "
                "permet de sécuriser le gain et de rééquilibrer.",
            ))
        elif rsi_value > 75:
            recs.append(Recommendation(
                f"hot-{p['isin']}", "info", "ATTENDRE",
                f"{label} est suracheté",
                f"RSI à {rsi_value:.0f} : évitez de renforcer maintenant.",
            ))

    return recs


def _concentration_recommendations(df):
    recs = []
    if df.empty:
        return recs

    for _, p in df[~df["is_fund"]].iterrows():
        if p["weight"] > SINGLE_STOCK_MAX_WEIGHT:
            recs.append(Recommendation(
                f"conc-{p['isin']}", "haute" if p["weight"] > 0.30 else "moyenne",
                "ALLÉGER",
                f"Concentration sur {p['name']}",
                f"{p['weight']:.0%} du PEA sur une seule action. Au-delà de "
                f"{SINGLE_STOCK_MAX_WEIGHT:.0%}, le risque spécifique devient élevé.",
            ))

    if (df["is_fund"].sum() < 3) and (df.loc[df["is_fund"], "weight"].sum() > 0.8):
        recs.append(Recommendation(
            "diversify", "info", "DIVERSIFIER",
            "Portefeuille très concentré sur un seul ETF",
            "Un ETF Monde est déjà largement diversifié. Pour aller plus loin, "
            "vous pouvez ajouter un complément (Europe, petites capitalisations, "
            "émergents) en vérifiant son éligibilité PEA.",
        ))

    return recs


def _account_recommendations(transactions, today):
    recs = []
    if transactions.empty:
        return recs

    deposits = transactions[transactions["type_operation"] == "VERSEMENT"].copy()
    if deposits.empty:
        return recs

    deposits["operation_date"] = pd.to_datetime(deposits["operation_date"])
    total_in = deposits["amount"].sum()

    if total_in >= 0.8 * PEA_CEILING:
        recs.append(Recommendation(
            "ceiling", "haute" if total_in >= 0.95 * PEA_CEILING else "moyenne",
            "SURVEILLER", "Plafond de versements du PEA proche",
            f"{total_in:,.0f} € versés sur {PEA_CEILING:,} € autorisés.",
        ))

    opened = deposits["operation_date"].min().date()
    anniversary = date(opened.year + 5, opened.month, min(opened.day, 28))
    if today < anniversary:
        recs.append(Recommendation(
            "five-years", "info", "CONSERVER",
            "Fiscalité : horizon des 5 ans",
            f"Un retrait avant le {anniversary:%d/%m/%Y} entraîne en principe "
            "la clôture du PEA et l'imposition des gains. Évitez les retraits.",
        ))

    last_deposit = deposits["operation_date"].max().date()
    if today - last_deposit > timedelta(days=35):
        recs.append(Recommendation(
            "dca", "info", "ACHETER",
            "Versement régulier",
            f"Dernier versement le {last_deposit:%d/%m/%Y}. Investir "
            "régulièrement (même petit) lisse le prix d'entrée.",
        ))

    return recs


def generate(df, cash, indicators_by_isin, transactions, today=None, reserved=0.0):
    """Retourne les recommandations triées par priorité."""

    today = today or date.today()
    total = (df["value"].sum() if not df.empty else 0.0) + cash

    recs = []
    cash_rec = _cash_recommendation(df, cash, total, reserved)
    if cash_rec:
        recs.append(cash_rec)

    if not df.empty:
        recs.extend(_position_recommendations(df, indicators_by_isin))
        recs.extend(_concentration_recommendations(df))
    recs.extend(_account_recommendations(transactions, today))

    if not any(r.priority in ("haute", "moyenne") for r in recs):
        recs.append(Recommendation(
            "hold", "info", "CONSERVER",
            "Aucune action nécessaire",
            "Le portefeuille ne présente pas de signal d'alerte. "
            "Poursuivez vos versements réguliers.",
        ))

    return sorted(recs, key=lambda r: PRIORITY_ORDER[r.priority])
