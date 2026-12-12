"""Catalogue des ETF éligibles au PEA cotés à Paris.

Source : DCA Tracker (dcatracker.fr/etf-eligibles-pea), licence CC BY 4.0,
relevé du 14/10/2026, éligibilité recoupée avec boursorama.com et justETF.
Vérifiez toujours le DIC du fonds et la fiche BoursoBank avant d'acheter.
"""

from pathlib import Path

import pandas as pd

CSV_PATH = Path(__file__).parent / "data" / "etf-eligibles-pea.csv"
SOURCE_NOTE = (
    "Éligibilité : DCA Tracker (CC BY 4.0), relevé du 14/10/2026, recoupé avec "
    "boursorama.com et justETF."
)

EXCLUDED_CATEGORIES = {
    "À effet de levier ou inverses",
    "Matières premières",
    "Gestion active",
    "Zone euro : autres indices",
    "Allemagne, Italie, Espagne, Grèce",
    "Europe : dividendes, value, qualité, volatilité",
    "États-Unis : autres indices",
}
MONEY_MARKET = "Monétaire : la poche de liquidités du PEA"
CORE_CATEGORIES = {"MSCI World", "MSCI ACWI"}


def load_catalog():
    df = pd.read_csv(CSV_PATH, comment="#", sep=";", decimal=",", encoding="utf-8-sig")
    df = df[df["eligible_pea"] == "oui"].copy()
    for column in ("categorie", "nom", "indice"):
        df[column] = df[column].astype(str).str.replace(r"[\u00a0\u202f]", " ", regex=True)
    return df.rename(columns={
        "isin": "isin", "ticker": "ticker", "nom": "name", "emetteur": "issuer",
        "categorie": "category", "indice": "index", "replication": "replication",
        "frais_courants_pct": "fee", "devise_cotation": "currency",
        "cotee_a_paris_depuis": "listed_since", "preuve_url": "factsheet_url",
    })[["ticker", "isin", "name", "issuer", "category", "index", "replication",
        "fee", "currency", "listed_since", "factsheet_url"]]


def role_of(category, name):
    if category == MONEY_MARKET:
        return "reserve"
    if category in CORE_CATEGORIES:
        return "core"
    return "satellite"


def news_topic(category, name, index):
    """Thème d'actualité associé à un ETF (clé de market_context.TOPICS)."""

    text = f"{name} {index}".upper()
    if category == MONEY_MARKET:
        return None
    if category in CORE_CATEGORIES or "LUXE" in text:
        return "global"
    if any(w in text for w in ("HEALTH", "SANT")):
        return "sante"
    if any(w in text for w in ("TECH", "NASDAQ")):
        return "tech"
    if any(w in text for w in ("BANK", "INSURANCE")):
        return "banques"
    if any(w in text for w in ("DEFENSE", "DÉFENSE", "AUTONOMY", "GUARD")):
        return "defense"
    if any(w in text for w in ("ENERGY", "RESOURCES", "MATERIALS", "WATER", " EAU")):
        return "energie"
    if category in ("S&P 500", "Russell 2000", "Thèmes mondiaux et secteurs américains"):
        return "wall_street"
    if category == "Marchés émergents et Asie" or "JAPON" in category.upper():
        return "emergents"
    return "europe"


def universe(held_isins=()):
    """Un ETF par indice (le moins cher, en euros, capitalisant, non couvert).

    Les lignes déjà détenues sont toujours conservées : elles servent de référence.
    """

    df = load_catalog()
    kept = df[
        (df["currency"] == "EUR")
        & ~df["category"].isin(EXCLUDED_CATEGORIES)
        & ~df["name"].str.contains("Hedged|Dist|Div", case=False, regex=True)
        & ~df["index"].str.contains("couvert", case=False, na=False)
    ].copy()
    held = df[df["isin"].isin(held_isins)]
    df = pd.concat([kept, held]).drop_duplicates("isin")

    df["listed"] = pd.to_datetime(df["listed_since"], errors="coerce")
    df["fee_bucket"] = (df["fee"] / 0.05).round()
    df["not_held"] = ~df["isin"].isin(held_isins)
    df = df.sort_values(["index", "not_held", "fee_bucket", "listed"], na_position="last")
    df = df.drop_duplicates("index", keep="first")

    df["role"] = [role_of(c, n) for c, n in zip(df["category"], df["name"])]
    df["topic"] = [news_topic(c, n, i)
                   for c, n, i in zip(df["category"], df["name"], df["index"])]
    df["symbol"] = df["ticker"] + ".PA"
    return df.drop(columns=["fee_bucket", "listed", "not_held"]).reset_index(drop=True)


def cheaper_equivalents(isin, fee, index, min_saving=0.05):
    """ETF éligibles sur le même indice avec des frais nettement plus bas."""

    df = load_catalog()
    same = df[(df["index"] == index) & (df["currency"] == "EUR")
              & (df["isin"] != isin)
              & ~df["name"].str.contains("Hedged|Dist", case=False, regex=True)]
    return same[same["fee"] <= fee - min_saving].sort_values("fee")
