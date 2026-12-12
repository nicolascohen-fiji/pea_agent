"""Exposition réelle du PEA : zones géographiques et secteurs, en transparence des ETF.

Les secteurs viennent de Yahoo Finance quand ils sont disponibles. Les zones
géographiques ne sont pas fournies : elles reposent sur des profils par indice,
en ordres de grandeur indicatifs (à vérifier sur la fiche de chaque ETF).
"""

from collections import defaultdict

import numpy as np
import pandas as pd

US, EUROPE, JAPAN = "États-Unis", "Europe", "Japon"
EMERGING, OTHER = "Marchés émergents", "Autres pays développés"
REGIONS = [US, EUROPE, JAPAN, EMERGING, OTHER]

# Ordres de grandeur indicatifs des grands indices
REGION_PROFILES = {
    "world": {US: 0.72, EUROPE: 0.16, JAPAN: 0.06, OTHER: 0.06},
    "acwi": {US: 0.63, EUROPE: 0.14, JAPAN: 0.05, EMERGING: 0.11, OTHER: 0.07},
    "us": {US: 1.0},
    "europe": {EUROPE: 1.0},
    "japan": {JAPAN: 1.0},
    "emerging": {EMERGING: 1.0},
    "asia_pacific": {EMERGING: 0.80, OTHER: 0.20},
    "luxury": {EUROPE: 0.60, US: 0.25, OTHER: 0.15},
}

SECTOR_LABELS = {
    "technology": "Technologie", "financial_services": "Finance", "healthcare": "Santé",
    "consumer_cyclical": "Consommation cyclique", "industrials": "Industrie",
    "communication_services": "Communication", "consumer_defensive": "Consommation de base",
    "energy": "Énergie", "basic_materials": "Matériaux", "utilities": "Services publics",
    "realestate": "Immobilier",
}
BROAD_SECTORS = {
    "world": {"Technologie": 0.26, "Finance": 0.16, "Industrie": 0.11, "Santé": 0.10,
              "Consommation cyclique": 0.10, "Communication": 0.08,
              "Consommation de base": 0.06, "Énergie": 0.04, "Matériaux": 0.03,
              "Services publics": 0.03, "Immobilier": 0.02},
    "us": {"Technologie": 0.33, "Finance": 0.13, "Consommation cyclique": 0.11,
           "Santé": 0.10, "Communication": 0.10, "Industrie": 0.08,
           "Consommation de base": 0.05, "Énergie": 0.03, "Services publics": 0.02,
           "Immobilier": 0.02, "Matériaux": 0.02},
    "europe": {"Finance": 0.20, "Industrie": 0.19, "Santé": 0.15, "Consommation de base": 0.09,
               "Consommation cyclique": 0.09, "Technologie": 0.08, "Énergie": 0.06,
               "Matériaux": 0.05, "Services publics": 0.05, "Communication": 0.04,
               "Immobilier": 0.01},
    "emerging": {"Technologie": 0.27, "Finance": 0.22, "Consommation cyclique": 0.13,
                 "Communication": 0.10, "Industrie": 0.07, "Matériaux": 0.06,
                 "Énergie": 0.05, "Consommation de base": 0.05, "Santé": 0.03,
                 "Services publics": 0.02},
}
SECTOR_KEYWORDS = [
    (("HEALTH", "SANT"), "Santé"),
    (("BANK", "INSURANCE", "ASSURANCE"), "Finance"),
    (("TECH", "NASDAQ"), "Technologie"),
    (("TELECOM", "COMMUNICATION"), "Communication"),
    (("CONSUMER STAPLES",), "Consommation de base"),
    (("CONSUMER DISCRETIONARY", "LUXE"), "Consommation cyclique"),
    (("UTILIT", "WATER", " EAU"), "Services publics"),
    (("BASIC RESOURCES", "BASIC MATERIALS", "MATERIALS"), "Matériaux"),
    (("ENERGY",), "Énergie"),
    (("IMMOBILIER", "EPRA", "REAL ESTATE"), "Immobilier"),
    (("INDUSTRIAL", "DEFENSE", "DÉFENSE", "AUTONOMY", "GUARD", "INFRASTRUCTURE"), "Industrie"),
]

THRESHOLDS = {"us": 0.65, "sector": 0.30, "emerging_min": 0.03}


def region_profile(category, index, name):
    """Répartition géographique indicative d'un ETF (clé de REGION_PROFILES)."""

    text = f"{category} {index} {name}".upper()
    if "ACWI" in text:
        key = "acwi"
    elif "LUXE" in text:
        key = "luxury"
    elif "WORLD" in text:
        key = "world"
    elif category in ("S&P 500", "Nasdaq-100", "Russell 2000") or "S&P US" in text:
        key = "us"
    elif "JAPON" in text or "TOPIX" in text or "JAPAN" in text:
        key = "japan"
    elif "ASIA PACIFIC" in text or "ASIE PACIFIQUE" in text:
        key = "asia_pacific"
    elif category == "Marchés émergents et Asie":
        key = "emerging"
    elif category in ("Europe", "EURO STOXX 50", "France", "Secteurs européens"):
        key = "europe"
    else:
        return None
    return REGION_PROFILES[key]


def sector_profile(category, index, name):
    """Secteurs indicatifs d'un ETF : un secteur si c'est un ETF sectoriel, sinon l'indice."""

    text = f"{category} {index} {name}".upper()
    for words, sector in SECTOR_KEYWORDS:
        if any(word in text for word in words):
            return {sector: 1.0}
    if "NASDAQ" in text:
        return {"Technologie": 1.0}
    key = "world"
    if category in ("Europe", "EURO STOXX 50", "France"):
        key = "europe"
    elif category in ("S&P 500", "Russell 2000"):
        key = "us"
    elif category == "Marchés émergents et Asie":
        key = "emerging"
    return BROAD_SECTORS[key]


def _add(target, profile, value):
    for label, share in profile.items():
        target[label] += value * share


def portfolio_exposure(pf, free_cash, catalog_df, live_sectors=None):
    """Exposition réelle (en % des actions) d'après le portefeuille après ordres."""

    live_sectors = live_sectors or {}
    catalog_rows = catalog_df.drop_duplicates("isin").set_index("isin")
    equity_lines = pf[pf["role"] != "reserve"]
    reserve_value = float(pf.loc[pf["role"] == "reserve", "value"].sum()) + max(free_cash, 0.0)
    equity_value = float(equity_lines["value"].sum())

    regions, sectors = defaultdict(float), defaultdict(float)
    unclassified = 0.0
    live_used = 0.0
    for _, line in equity_lines.iterrows():
        row = catalog_rows.loc[line["isin"]] if line["isin"] in catalog_rows.index else None
        regional = region_profile(row["category"], row["index"], row["name"]) if row is not None else None
        if regional is None:
            unclassified += line["value"]
            continue
        _add(regions, regional, line["value"])

        live = live_sectors.get(line["isin"])
        if live:
            live_used += line["value"]
            _add(sectors, live, line["value"])
        else:
            _add(sectors, sector_profile(row["category"], row["index"], row["name"]),
                 line["value"])

    classified = equity_value - unclassified
    to_share = (lambda d: pd.Series(d).sort_values(ascending=False) / classified
                if classified > 0 else pd.Series(dtype=float))
    total = equity_value + reserve_value
    return {
        "regions": to_share(regions), "sectors": to_share(sectors),
        "equity_value": equity_value, "classified_value": classified,
        "cash_share": reserve_value / total if total else 0.0,
        "unclassified_share": unclassified / equity_value if equity_value else 0.0,
        "live_sector_share": live_used / classified if classified > 0 else 0.0,
    }


def concentration(shares):
    """Nombre « effectif » de poches (inverse de l'indice de Herfindahl)."""

    if shares is None or len(shares) == 0:
        return 0.0
    values = np.asarray(shares, dtype=float)
    values = values / values.sum()
    return float(1 / np.sum(values ** 2))


def candidate_vector(category, index, name):
    """Vecteur zone + secteur d'un ETF, pour mesurer sa ressemblance au portefeuille."""

    regional = region_profile(category, index, name) or {}
    sectoral = sector_profile(category, index, name)
    return ({f"r:{k}": v for k, v in regional.items()}
            | {f"s:{k}": v for k, v in sectoral.items()})


def portfolio_vector(exposure):
    return ({f"r:{k}": v for k, v in exposure["regions"].items()}
            | {f"s:{k}": v for k, v in exposure["sectors"].items()})


def similarity(first, second):
    """Similarité cosinus entre deux profils (0 = différents, 1 = identiques)."""

    keys = set(first) | set(second)
    a = np.array([first.get(k, 0.0) for k in keys])
    b = np.array([second.get(k, 0.0) for k in keys])
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    return float(a @ b / norm) if norm else 0.0
