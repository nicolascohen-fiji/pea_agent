"""Données partagées par les pages et actions déclenchées par l'utilisateur."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime

import pandas as pd
import streamlit as st

import catalog
import database
import exposure
import holdings
import market_context
import market_data
import strategy
import timing
from analysis import indicators, portfolio_table
from recommendations import generate

SPARKLINE_DAYS = 90


@st.cache_data(ttl=3600, show_spinner="Récupération des cours de marché…")
def load_histories(lines):
    return market_data.load_histories(lines)


@st.cache_data(ttl=3600, show_spinner="Analyse du marché et des actualités…")
def load_market_analysis():
    try:
        return market_context.analyze()
    except Exception:
        return {"generated_at": datetime.now(), "market": {}, "news": {},
                "climate": {"level": "neutre", "implication": "", "score": 50.0,
                            "reasons": ["Analyse de marché indisponible."]}}


@st.cache_data(ttl=3600)
def last_market_price(isin):
    symbol = market_data.resolve_symbol(isin)
    close = market_data.get_history(symbol, "5d") if symbol else None
    return float(close.iloc[-1]) if close is not None and not close.empty else None


@dataclass
class Snapshot:
    positions: list
    cash: float
    reserved: float
    pending: list
    transactions: pd.DataFrame
    profile: strategy.Profile
    table: pd.DataFrame
    histories: dict
    missing: list
    metrics: dict
    plan: list
    context: dict
    alerts: list
    total_value: float
    gain: float
    net_contributions: float
    market: dict

    @property
    def empty(self):
        return not self.positions and not self.pending

    @property
    def performance(self):
        return self.total_value - self.net_contributions

    @property
    def performance_pct(self):
        return (
            self.performance / self.net_contributions
            if self.net_contributions > 0 else 0.0
        )


def load_snapshot():
    database.init_db()

    positions = database.get_positions()
    cash = database.get_cash()
    pending = database.get_pending_orders()
    transactions = database.get_transactions()
    profile = strategy.Profile.from_stored(database.get_profile())

    isins = sorted({p["isin"] for p in positions} | {o["isin"] for o in pending})
    histories, missing = ({}, [])
    if isins:
        histories, missing = load_histories([{"isin": isin} for isin in isins])

    for position in positions:
        close = histories.get(position["isin"])
        if close is not None and abs(close.iloc[-1] - position["last_price"]) > 1e-9:
            database.update_last_price(position["isin"], close.iloc[-1])
    positions = database.get_positions()

    table = portfolio_table(positions, cash)
    reserved = database.get_reserved_cash()
    metrics = {isin: indicators(close) for isin, close in histories.items()}
    market_value = float(table["value"].sum()) if not table.empty else 0.0
    gain = float(table["gain"].sum()) if not table.empty else 0.0

    alerts = [
        r for r in generate(table, cash, metrics, transactions, reserved=reserved)
        if r.key not in ("cash-drag", "hold")
    ] if not table.empty else []
    market = load_market_analysis()
    raw_climate = market["climate"]["level"]
    database.save_climate(date.today().isoformat(), raw_climate)
    stored_climate = database.get_profile().get("climate_effective", "neutre")
    climate_level = strategy.effective_climate(
        raw_climate, database.get_recent_climate(strategy.CLIMATE_CONFIRMATION_DAYS),
        stored_climate)
    if climate_level != stored_climate:
        database.save_profile({"climate_effective": climate_level})

    plan, context = strategy.build_plan(
        table, cash, pending, histories, profile, transactions=transactions,
        climate_level=climate_level,
    )
    context["climate_raw"] = raw_climate

    if positions:
        database.save_recommendations(
            date.today().isoformat(),
            [a.to_recommendation() for a in plan] + alerts,
        )
        database.save_snapshot(cash=cash, positions_value=market_value)

    contributions = transactions.loc[
        transactions["type_operation"].isin(["VERSEMENT", "RETRAIT"]), "amount"
    ].sum() if not transactions.empty else 0.0

    return Snapshot(
        positions=positions, cash=cash, reserved=reserved, pending=pending,
        transactions=transactions, profile=profile, table=table,
        histories=histories, missing=missing, metrics=metrics, plan=plan,
        context=context, alerts=alerts, total_value=market_value + cash,
        gain=gain, net_contributions=float(contributions), market=market,
    )


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def load_holdings(isin):
    """Principales lignes d'un ETF d'après la fiche mensuelle de l'émetteur."""

    return holdings.load(isin)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def load_sector_weights(isins):
    """Secteurs de chaque ETF (Yahoo Finance), pour la diversification réelle."""

    def one(isin):
        symbol = database.get_ticker(isin) or market_data.resolve_symbol(isin)
        return isin, market_data.get_sector_weights(symbol) if symbol else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        return {isin: weights for isin, weights in pool.map(one, isins) if weights}


def exposure_of(snap):
    """Exposition réelle (zones, secteurs) du portefeuille après exécution des ordres."""

    pf = snap.context.get("proforma")
    if pf is None or pf.empty:
        return None
    live = load_sector_weights(tuple(sorted(pf["isin"])))
    return exposure.portfolio_exposure(pf, snap.context["free_cash"],
                                       catalog.load_catalog(), live)


def todo_actions(plan):
    """Actions qui demandent quelque chose à l'utilisateur."""

    return [
        a for a in plan
        if not a.key.startswith("keep-")
        and (a.priority != "info" or _order_due(a) or a.verb in ("ANNULER", "MODIFIER"))
    ]


def _order_due(action):
    """Vrai si un ordre est à passer maintenant (et non prévu pour plus tard)."""

    return bool(action.ticket) and not action.ticket.get("planned")


def upcoming_actions(plan):
    """Ordres chiffrés mais à passer plus tard (prochaine tranche, plan mensuel)."""

    return [a for a in plan if a.ticket and a.ticket.get("planned")]


def info_actions(plan):
    shown = {a.key for a in todo_actions(plan)} | {a.key for a in upcoming_actions(plan)}
    return [a for a in plan if a.key not in shown]


def plan_summary(plan):
    todo = todo_actions(plan)
    to_place = [a for a in todo if _order_due(a) and not a.order_ref]
    to_fix = [a for a in todo if a.order_ref]
    waiting = [a for a in plan if a.key == "core-wait"]

    parts = []
    if to_place:
        parts.append(f"{len(to_place)} ordre(s) à passer")
    if to_fix:
        parts.append(f"{len(to_fix)} ordre(s) en attente à ajuster")
    if parts:
        return " · ".join(parts)
    if waiting:
        return f"Rien à passer aujourd'hui : prochaine tranche le {waiting[0].next_date:%d/%m/%Y}"
    return "Rien à faire aujourd'hui"


def line_advice(plan):
    """Avis et ordre associé pour chaque ISIN, d'après le plan."""

    advice = {}
    for a in plan:
        if not a.isin:
            continue
        ticket = a.ticket
        if a.key == "core-build":
            entry = ("Renforcer", f"Acheter {ticket['qty']:g} à {ticket['limit']:,.3f} €")
        elif a.key == "core-wait":
            entry = ("Renforcer bientôt", f"Prochaine tranche le {a.next_date:%d/%m}")
        elif a.verb == "ANNULER":
            entry = ("Annuler l'ordre", "Ordre improbable")
        elif a.verb == "MODIFIER":
            entry = ("Modifier l'ordre", f"Nouvelle limite {ticket['limit']:,.3f} €")
        elif a.key.startswith("trim-"):
            entry = ("Alléger", f"Vendre {ticket['qty']:g} à {ticket['limit']:,.3f} €")
        elif a.key.startswith("keep-"):
            entry = ("Ordre en cours", "")
        else:
            continue
        advice.setdefault(a.isin, entry)
    return advice


def positions_view(snap):
    """Une ligne par titre détenu ou en attente, avec avis et ordre associé."""

    pf = snap.context.get("proforma")
    if pf is None or pf.empty:
        return pd.DataFrame()

    advice = line_advice(snap.plan)
    total_now = snap.total_value
    rows = []
    for _, line in pf.sort_values("value", ascending=False).iterrows():
        held = line["held"]
        close = snap.histories.get(line["isin"])
        trend = None
        if close is not None and len(close) > 5:
            recent = close.tail(SPARKLINE_DAYS)
            trend = (recent / recent.iloc[0] * 100).round(2).tolist()

        status, order = advice.get(line["isin"], ("Conserver", ""))
        rows.append({
            "Instrument": line["name"],
            "Rôle": {"core": "Cœur", "reserve": "Réserve"}.get(line["role"], "Satellite"),
            "Quantité": held,
            "En attente": line["pending"],
            "PRU": line["pru"],
            "Cours": line["price"],
            "Valeur": held * line["price"] if held else None,
            "Gain (€)": held * (line["price"] - line["pru"]) if held else None,
            "Gain (%)": line["price"] / line["pru"] - 1 if held else None,
            "3 mois": snap.metrics.get(line["isin"], {}).get("ret_3m"),
            "Poids": held * line["price"] / total_now if held and total_now else None,
            "Tendance 3 mois": trend,
            "Avis": status,
            "Ordre associé": order,
        })
    return pd.DataFrame(rows)


def register_order(action, qty=None, limit=None):
    """Enregistre l'ordre passé ; quantité et limite peuvent différer de la proposition."""

    ticket = action.ticket
    qty = ticket["qty"] if qty is None else qty
    limit = ticket["limit"] if limit is None else limit
    reference = f"LOCAL-{datetime.now():%Y%m%d%H%M%S}-{ticket['isin'][-4:]}"
    valid_until = timing.validity_date(date.today())
    database.save_pending_order(
        reference, date.today().isoformat(), ticket["side"], ticket["isin"],
        ticket["name"], qty, limit, str(valid_until),
    )
    st.toast("Ordre enregistré. Il apparaît dans « Ordres en attente ».",
             icon=":material/check_circle:")


def cancel_order(reference):
    database.cancel_pending_order(reference)
    st.toast("Ordre retiré de l'application. Pensez à l'annuler aussi chez "
             "votre courtier.", icon=":material/cancel:")


def replace_order(old_reference, action):
    database.cancel_pending_order(old_reference)
    register_order(action)
