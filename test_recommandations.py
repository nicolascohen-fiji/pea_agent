from datetime import date

import pandas as pd

from analysis import portfolio_table
from recommendations import generate

TODAY = date(2026, 12, 12)
NO_TRANSACTIONS = pd.DataFrame(columns=["type_operation", "operation_date", "amount"])


def position(isin, name, qty, cost, price):
    return {"isin": isin, "name": name, "quantity": qty,
            "average_cost": cost, "last_price": price}


def metrics(**overrides):
    base = {"price": 10, "ret_1m": 0.0, "ret_3m": 0.0, "ret_1y": 0.0,
            "volatility": 0.2, "max_drawdown": -0.1, "from_high": -0.02,
            "rsi": 50.0, "sma50": 10, "sma200": 10, "vs_sma200": 0.0}
    return {**base, **overrides}


def run(positions, cash, ind):
    table = portfolio_table(positions, cash)
    return {r.key: r for r in generate(table, cash, ind, NO_TRANSACTIONS, TODAY)}


# Trop de liquidités -> recommandation d'achat prioritaire
recs = run([position("FR1", "ETF MSCI WORLD", 10, 10, 10)], 900, {"FR1": metrics()})
assert recs["cash-drag"].action == "ACHETER" and recs["cash-drag"].priority == "haute"

# Action en tendance baissière -> alléger
recs = run([position("FR2", "SOCIETE X", 100, 10, 7),
            position("FR1", "ETF MSCI WORLD", 100, 10, 10)], 0,
           {"FR2": metrics(vs_sma200=-0.2, ret_3m=-0.25), "FR1": metrics()})
assert recs["weak-FR2"].action == "ALLÉGER"

# ETF en repli et survendu -> renforcer
recs = run([position("FR1", "ETF MSCI WORLD", 100, 10, 9)], 0,
           {"FR1": metrics(from_high=-0.15, rsi=30)})
assert recs["dip-FR1"].action == "RENFORCER"

# Action surpondérée -> concentration
recs = run([position("FR2", "SOCIETE X", 100, 10, 10),
            position("FR1", "ETF MSCI WORLD", 100, 10, 10)], 0,
           {"FR2": metrics(), "FR1": metrics()})
assert "conc-FR2" in recs

# Rien à signaler -> conserver
recs = run([position("FR1", "ETF MSCI WORLD", 100, 10, 10)], 0, {"FR1": metrics()})
assert recs["hold"].action == "CONSERVER"

print("TESTS RÉUSSIS")

# Moteur de décision
import numpy as np
import strategy

dynamique = strategy.targets(strategy.Profile())
assert abs(dynamique["equity"] - 25 / 30) < 1e-9
assert abs(dynamique["core"] + dynamique["satellite"] + dynamique["cash"] - 1) < 1e-9
assert strategy.targets(strategy.Profile(risk="Prudent"))["cash"] > dynamique["cash"]

# Probabilité d'exécution : limite au marché ou au-dessus ~ certaine, très basse ~ nulle
assert strategy.fill_probability(10.1, 10, 0.01, 1) > 0.9
assert strategy.fill_probability(9.0, 10, 0.01, 1) < 0.01
assert strategy.fill_probability(9.99, 10, 0.01, 5) > strategy.fill_probability(9.9, 10, 0.01, 5)

rng = np.random.default_rng(0)
dates = pd.bdate_range(end="2026-12-11", periods=400)


def history(drift=0.0003):
    return pd.Series(10 * np.cumprod(1 + rng.normal(drift, 0.01, len(dates))), index=dates)


positions = [position("FR_WORLD", "ETF MSCI WORLD", 50, 10, 10)]
pending = [{"order_ref": "S1", "order_date": "2026-12-11", "side": "ACHAT",
            "isin": "FR_SAT", "name": "ETF SECTEUR", "quantity": 80, "limit_price": 9.0,
            "valid_until": "2026-12-14", "status": "EN_ATTENTE"}]
histories = {"FR_WORLD": history(), "FR_SAT": history()}
histories["FR_SAT"].iloc[-1] = 12.0  # limite très loin du cours -> improbable

table = portfolio_table(positions, 1500)
actions, ctx = strategy.build_plan(table, 1500, pending, histories,
                                   strategy.Profile(), date(2026, 12, 12))
verbs = {a.key: a for a in actions}

core_build = verbs["core-build"]
assert core_build.ticket["side"] == "ACHAT" and core_build.ticket["isin"] == "FR_WORLD"
assert core_build.ticket["qty"] >= 1
assert core_build.ticket["limit"] <= histories["FR_WORLD"].iloc[-1]
assert "cancel-S1" in verbs  # satellite improbable et trop lourd
# le plan ne dépense jamais plus que la trésorerie libre moins la réserve de cash
assert core_build.ticket["amount"] <= ctx["free_cash"]
assert ctx["stress"] is not None and ctx["levels"] is not None

print("TESTS MOTEUR RÉUSSIS")

# Une tranche vient d'être achetée : la suivante est différée d'une semaine
recent_buy = pd.DataFrame([{"type_operation": "ACHAT", "isin": "FR_WORLD",
                            "operation_date": "2026-12-10", "amount": -100}])
actions, _ = strategy.build_plan(table, 1500, pending, histories,
                                 strategy.Profile(), date(2026, 12, 12),
                                 transactions=recent_buy)
keys = {a.key: a for a in actions}
assert "core-build" not in keys
assert keys["core-wait"].next_date == date(2026, 12, 17)
print("TESTS TRANCHES RÉUSSIS")

# Ordres en attente : réservation, exécution, annulation
import database
from pathlib import Path

test_db = Path("data/test_ordres.db")
test_db.unlink(missing_ok=True)
original = database.DB_PATH
try:
    database.DB_PATH = test_db
    database.init_db()
    database.set_cash(1000)
    database.save_pending_order("A", "2026-12-12", "ACHAT", "TEST1", "ETF", 10, 20)
    database.save_pending_order("B", "2026-12-12", "ACHAT", "TEST2", "ETF 2", 5, 10)
    assert database.get_reserved_cash() == 250

    database.fill_pending_order("A", "2026-12-14", "2026-12-16", 19.5)
    assert abs(database.get_cash() - 805) < 0.01
    assert database.get_positions()[0]["quantity"] == 10
    assert database.get_reserved_cash() == 50

    database.cancel_pending_order("B")
    assert database.get_reserved_cash() == 0
    assert database.get_pending_orders() == []

    try:
        database.fill_pending_order("A", "2026-12-14", "2026-12-16", 19.5)
        raise AssertionError("un ordre exécuté ne doit pas être rejoué")
    except ValueError:
        pass
finally:
    database.DB_PATH = original
    import gc
    gc.collect()
    test_db.unlink(missing_ok=True)

print("TESTS ORDRES RÉUSSIS")
