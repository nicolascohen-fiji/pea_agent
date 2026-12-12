"""Tests du catalogue, de l'analyse de marché et du classement des ETF (hors réseau)."""

import numpy as np
import pandas as pd
from pathlib import Path

import catalog
import market_context
import opportunities
import strategy
from analysis import portfolio_table

# Actualités : lecture lexicale
assert market_context.headline_sentiment("Wall Street recule sur des craintes de récession") < 0
assert market_context.headline_sentiment("Le CAC 40 bondit, record en vue") > 0
# « baisse des taux » est une bonne nouvelle pour les actions
assert market_context.headline_sentiment("La BCE annonce une baisse des taux") > 0
assert market_context.headline_sentiment("Rien de notable aujourd'hui") == 0

# Catalogue : ETF éligibles, un par indice, détenus conservés, monétaires identifiés
uni = catalog.universe(held_isins=("FR001400U5Q4",))
assert uni["index"].is_unique
assert "FR001400U5Q4" in set(uni["isin"])
assert (uni["role"] == "reserve").any() and (uni["role"] == "core").any()
assert not uni["name"].str.contains("Leveraged|Inverse", case=False).any()

# Climat de marché
rng = np.random.default_rng(3)
dates = pd.bdate_range(end="2026-12-11", periods=300)


def series(drift, vol=0.008):
    return pd.Series(100 * np.cumprod(1 + rng.normal(drift, vol, len(dates))), index=dates)


bull = {name: market_context.summarize_series(series(0.0012))
        for name in market_context.CLIMATE_INDICES}
bull["VIX (volatilité US)"] = market_context.summarize_series(series(0.0) * 0.14)
assert market_context.climate(bull)["level"] in ("favorable", "neutre")

bear = {name: market_context.summarize_series(series(-0.003))
        for name in market_context.CLIMATE_INDICES}
assert market_context.climate(bear)["level"] == "prudent"

# Classement : une ETF en forte tendance et décorrélée passe devant une ETF en baisse
small = uni[uni["ticker"].isin(["PSP5", "BNK", "OVNI", "DCAM"])].reset_index(drop=True)
histories = {}
for _, line in small.iterrows():
    drift = {"PSP5": 0.0015, "BNK": -0.003, "OVNI": 0.00008, "DCAM": 0.0006}[line["ticker"]]
    histories[line["isin"]] = series(drift, 0.0002 if line["ticker"] == "OVNI" else 0.009)

news = {"wall_street": {"sentiment": 0.3}, "banques": {"sentiment": -0.4},
        "global": {"sentiment": 0.0}}
ranked = opportunities.rank_candidates(small, histories, news, held_isins={"FR001400U5Q4"})
equity = ranked[ranked["role"] != "reserve"].set_index("ticker")
assert equity.loc["PSP5", "score"] > equity.loc["BNK", "score"]
assert ranked[ranked["role"] == "reserve"]["score"].isna().all()
assert opportunities.best_reserve(ranked)["ticker"] == "OVNI"
assert ranked.set_index("ticker").loc["DCAM", "held"]

# Plan d'emploi des liquidités : réserve en monétaire, puis tranches du cœur
positions = [{"isin": "FR001400U5Q4", "name": "AMUNDI PEA MONDE MSCI WORLD UCITS ETF ACC",
              "quantity": 5, "average_cost": 100, "last_price": 100}]
table = portfolio_table(positions, 2000)
plan_actions, context = strategy.build_plan(
    table, 2000, [], {"FR001400U5Q4": histories[small.loc[small["ticker"] == "DCAM", "isin"].iloc[0]]},
    strategy.Profile(), climate_level="prudent",
)
liquidity = opportunities.liquidity_plan(context, plan_actions, ranked, strategy.Profile())
assert liquidity["reserve_gap"] > 0
assert any(a.key == "reserve-buy" and a.ticket["side"] == "ACHAT" for a in liquidity["actions"])
steps = liquidity["steps"]
assert steps["Étape"].str.startswith("Cœur").any()
assert steps["Montant"].sum() <= 2000 + 1e-6  # on n'investit jamais plus que les liquidités

# Chaque idée d'ETF affiche un ordre prévu, même sans budget satellites libre
idea_orders = opportunities.idea_actions(liquidity["ideas"], liquidity["satellite_budget"], 0.1)
assert all(a.ticket and a.ticket["qty"] >= 1 and a.ticket["planned"] for a in idea_orders)
assert all((a.no_order is None) == (not a.ticket.get("unfunded")) for a in idea_orders)

# Un climat prudent ajoute une tranche
assert strategy.tranche_count(None, "prudent") == strategy.tranche_count(None) + 1
calm = {"trend": "haussier", "rsi": 50, "vol_ratio": 1.0}
agitated = {"trend": "haussier", "rsi": 50, "vol_ratio": 1.7}
assert strategy.tranche_count(calm) == 2 and strategy.tranche_count(agitated) == 3
assert strategy.tranche_count(agitated, "prudent") == 4

# Ajustement de l'allocation au climat : prudent = moins d'actions, plus de cœur
profile = strategy.Profile()
neutral = strategy.targets(profile, "neutre")
prudent = strategy.targets(profile, "prudent")
favorable = strategy.targets(profile, "favorable")
assert neutral["equity"] == strategy.targets(profile)["equity"]  # neutre = référence du profil
assert prudent["equity"] < neutral["equity"] and prudent["cash"] > neutral["cash"]
assert prudent["core"] / prudent["equity"] > neutral["core"] / neutral["equity"]
assert prudent["max_single"] < neutral["max_single"]
assert favorable["satellite"] / favorable["equity"] > neutral["satellite"] / neutral["equity"]
assert favorable["equity"] <= strategy.targets(profile)["equity"] + 1e-9  # jamais au-dessus du profil
assert abs(prudent["core"] + prudent["satellite"] + prudent["cash"] - 1) < 1e-9
assert prudent["base"]["equity"] == neutral["equity"]

# Climat retenu : il ne change qu'après 3 jours consécutifs identiques
assert strategy.effective_climate("prudent", ["prudent"], "neutre") == "neutre"
assert strategy.effective_climate("prudent", ["prudent", "neutre", "prudent"], "neutre") == "neutre"
assert strategy.effective_climate("prudent", ["prudent"] * 3, "neutre") == "prudent"
assert strategy.effective_climate("neutre", ["neutre", "prudent", "prudent"], "prudent") == "prudent"

# Diversification réelle : un ETF Monde est très américain, un ETF santé est un seul secteur
import exposure

world = exposure.region_profile("MSCI World", "MSCI World", "Amundi PEA Monde")
assert world[exposure.US] > 0.6 and abs(sum(world.values()) - 1) < 1e-9
assert exposure.region_profile("Secteurs européens", "STOXX 600 Healthcare",
                               "Amundi STOXX Europe 600 Healthcare") == {exposure.EUROPE: 1.0}
assert exposure.sector_profile("Secteurs européens", "STOXX 600 Healthcare",
                               "Amundi STOXX Europe 600 Healthcare") == {"Santé": 1.0}

cat = catalog.load_catalog()
cat_rows = cat.set_index("isin")
pf = pd.DataFrame([
    {"isin": "FR001400U5Q4", "role": "core", "value": 800.0},
    {"isin": "LU1834986900", "role": "satellite", "value": 200.0},
])
exp = exposure.portfolio_exposure(pf, 100.0, cat, live_sectors={})
assert abs(exp["regions"].sum() - 1) < 1e-9 and exp["regions"].index[0] == exposure.US
assert exp["classified_value"] == 1000.0 and 0 < exp["cash_share"] < 0.2
assert exposure.concentration(pd.Series([0.5, 0.5])) == 2.0
assert exposure.similarity({"a": 1}, {"a": 1}) > 0.99 and exposure.similarity({"a": 1}, {"b": 1}) == 0

# Alerte de forte exposition américaine, avec pistes hors États-Unis
heavy_us = exposure.portfolio_exposure(
    pd.DataFrame([{"isin": "FR0011871128", "role": "satellite", "value": 1000.0}]), 0.0, cat)
div = opportunities.diversification_actions(heavy_us, ranked)
assert any(a.key == "div-us" for a in div) and any(a.key == "div-emerging" for a in div)
assert all(a.no_order for a in div)

# Suivi des recommandations passées
import tracking

log = pd.DataFrame([
    {"run_date": "2026-11-02", "rec_key": "buy-a", "priority": "haute", "action": "ACHETER",
     "title": "Acheter A", "isin": "AAA", "ref_price": 100.0},
    {"run_date": "2026-11-03", "rec_key": "buy-a", "priority": "haute", "action": "ACHETER",
     "title": "Acheter A", "isin": "AAA", "ref_price": 101.0},  # même reco, jours suivants
    {"run_date": "2026-11-02", "rec_key": "cut-b", "priority": "moyenne", "action": "ALLÉGER",
     "title": "Alléger B", "isin": "BBB", "ref_price": 50.0},
    {"run_date": "2026-11-02", "rec_key": "wait-c", "priority": "info", "action": "ATTENDRE",
     "title": "Attendre", "isin": "CCC", "ref_price": 10.0},
    {"run_date": "2026-12-10", "rec_key": "buy-d", "priority": "info", "action": "ACHETER",
     "title": "Acheter D", "isin": "DDD", "ref_price": 20.0},
])
assert len(tracking.first_emissions(log)) == 3  # une seule ligne par reco, ATTENDRE exclu
days = pd.bdate_range("2026-10-01", "2026-12-11")
rising = pd.Series(np.linspace(100, 130, len(days)), index=days)
falling = pd.Series(np.linspace(50, 40, len(days)), index=days)
market = pd.Series(np.linspace(100, 105, len(days)), index=days)
evaluation = tracking.evaluate(log, {"AAA": rising, "BBB": falling, "DDD": rising / 5}, market)
done = evaluation[evaluation["Statut"] == "Évalué"]
assert done["Dans le bon sens"].all()  # achat avant une hausse, allègement avant une baisse
assert (done["Écart vs marché"] > 0).all()
recent = evaluation[(evaluation["ISIN"] == "DDD") & (evaluation["Horizon"] == 20)]
assert recent.iloc[0]["Statut"] == "En cours"  # recommandation trop récente pour 20 séances
summary = tracking.summarize(evaluation)
assert (summary["Taux de réussite"] == 1.0).all()

# Sauvegarde et restauration de la base
import database

backup_db = Path("data/test_sauvegarde.db")
backup_db.unlink(missing_ok=True)
original_path = database.DB_PATH
try:
    database.DB_PATH = backup_db
    database.init_db()
    database.set_cash(123.45)
    snapshot = database.export_database()
    database.set_cash(0)
    database.restore_database(snapshot)
    assert database.get_cash() == 123.45
    for bad in (b"pas une base", b""):
        try:
            database.restore_database(bad)
            raise AssertionError("une base invalide ne doit pas être acceptée")
        except ValueError:
            pass
finally:
    database.DB_PATH = original_path
    import gc
    gc.collect()
    backup_db.unlink(missing_ok=True)

# Fiche d'ordre
from datetime import date

import timing

assert timing.validity_date(date(2026, 12, 12)) == date(2026, 12, 18)  # samedi -> lundi + 4 séances
ticket = {"side": "ACHAT", "isin": "FR001400U5Q4", "name": "AMUNDI PEA MONDE MSCI WORLD",
          "qty": 44, "limit": 6.098, "amount": 268.31}
sheet = dict(timing.order_sheet(ticket, date(2026, 12, 12)))
assert sheet["Type d'ordre"] == "À cours limité" and sheet["Quantité"] == "44"
assert sheet["Prix limite"] == "6,098 €" and sheet["Validité"].endswith("18/12/2026")
assert not hasattr(timing, "best_moment")  # le conseil de timing a été retiré

# Contenu d'un ETF : lecture d'une fiche mensuelle
import holdings

sample = """Indice
Principales lignes de l'indice (source : Amundi)
  % d'actifs (indice)
NESTLE SA-REG 22,43%
UNILEVER PLC (GBP) 12,69%
BRITISH AMER TOBACCO 11,27%
ANHEUSER-BUSCH INBEV SA/NV BRUXELLES 7,33%
Total 53,72%
Nombre de valeurs : 41
Données de l'indice (Source : Amundi)"""
parsed = holdings.parse_holdings(sample)
assert [h["name"] for h in parsed["holdings"][:2]] == ["Nestle Sa-Reg", "Unilever Plc"]
assert abs(parsed["holdings"][0]["weight"] - 0.2243) < 1e-9
assert parsed["count"] == 41 and abs(parsed["top_share"] - 0.5372) < 1e-9
# Un bloc incohérent (poids total > 100 %) est rejeté
assert holdings.parse_holdings("Principales lignes\nA 60,0%\nB 50,0%\nC 5,0%\nTotal 115,0%") is None
assert holdings.parse_holdings("Aucune composition ici") is None
# Amundi : on essaie d'abord les derniers mois publiés
urls = holdings.candidate_urls(
    "https://www.amundietf.fr/pdfDocuments/monthly-factsheet/LU1834985845/FRA/FRA/INSTITUTIONNEL/ETF/20260930",
    date(2026, 12, 12))
assert urls[0].endswith("/20261130") and urls[-1].endswith("/20260930")

print("TESTS MARCHÉ RÉUSSIS")
