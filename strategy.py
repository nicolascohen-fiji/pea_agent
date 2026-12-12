"""Moteur de décision : profil, exposition cible, ordres chiffrés et risque.

Tout est déterministe et explicable : chaque ordre proposé s'appuie sur
l'allocation cible du profil, les cours de marché et un modèle simple de
probabilité d'exécution. Aucun ordre n'est passé automatiquement.
"""

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd

from analysis import indicators
from recommendations import Recommendation

TRADING_DAYS = 252
REFERENCE_CRASH = 0.30
FILL_TARGET_X = 0.3  # limite placée à 0,3 écart-type sous le cours
ORDER_VALIDITY_SESSIONS = 5
TRANCHE_INTERVAL_DAYS = 7

RISK_TOLERANCE = {
    "Prudent": 0.10,
    "Équilibré": 0.15,
    "Dynamique": 0.25,
    "Offensif": 0.35,
}
HORIZON_FACTOR = {"Moins de 3 ans": 0.7, "3 à 8 ans": 1.0, "Plus de 8 ans": 1.0}
# style -> (part du cœur dans l'exposition actions, poids max d'un satellite)
STYLES = {
    "Cœur + satellites": (0.65, 0.12),
    "Long terme pur": (1.0, 0.0),
    "Actif": (0.45, 0.15),
}
PRIORITY_ORDER = {"haute": 0, "moyenne": 1, "info": 2}
# climat -> (facteur sur l'exposition actions, décalage de la part du cœur, facteur sur le
# poids maximal d'un satellite). Le niveau neutre est la référence de votre profil.
CLIMATE_ADJUSTMENT = {
    "favorable": (1.00, -0.05, 1.00),
    "neutre": (1.00, 0.00, 1.00),
    "prudent": (0.85, 0.10, 0.80),
}
CLIMATE_CONFIRMATION_DAYS = 3


@dataclass(frozen=True)
class Profile:
    risk: str = "Dynamique"
    horizon: str = "3 à 8 ans"
    monthly: float = 300.0
    style: str = "Cœur + satellites"

    @classmethod
    def from_stored(cls, stored):
        default = cls()

        def pick(key, allowed, fallback):
            value = stored.get(key, fallback)
            return value if value in allowed else fallback

        try:
            monthly = float(stored.get("monthly", default.monthly))
        except ValueError:
            monthly = default.monthly

        return cls(
            risk=pick("risk", RISK_TOLERANCE, default.risk),
            horizon=pick("horizon", HORIZON_FACTOR, default.horizon),
            monthly=monthly,
            style=pick("style", STYLES, default.style),
        )


@dataclass
class Action:
    key: str
    priority: str
    verb: str
    title: str
    detail: str
    ticket: dict | None = None
    invalidation: str | None = None
    isin: str | None = None
    order_ref: str | None = None
    next_date: date | None = None
    drivers: list = field(default_factory=list)
    no_order: str | None = None
    ref_price: float | None = None
    existing_order: dict | None = None

    def to_recommendation(self):
        detail = self.detail
        if self.ticket:
            t = self.ticket
            detail = (
                f"{t['side']} {t['qty']:g} × {t['name']} "
                f"limite {t['limit']:,.3f} € (≈ {t['amount']:,.0f} €). {detail}"
            )
        if self.drivers:
            detail += " Motifs : " + " ; ".join(self.drivers) + "."
        return Recommendation(self.key, self.priority, self.verb, self.title, detail,
                              isin=self.isin, ref_price=self.ref_price)


def _base_targets(profile):
    tolerance = RISK_TOLERANCE[profile.risk]
    equity_cap = min(0.95, tolerance / REFERENCE_CRASH) * HORIZON_FACTOR[profile.horizon]
    equity_cap = min(equity_cap, 0.95)
    core_share, max_single = STYLES[profile.style]
    return tolerance, equity_cap, core_share, max_single


def targets(profile, climate_level=None):
    """Poids cibles (en % de la valeur totale) déduits du profil et du climat de marché.

    Le profil fixe la référence ; un climat prudent réduit l'exposition aux actions et
    favorise le cœur, un climat favorable laisse un peu plus de place aux satellites.
    """

    tolerance, base_equity, base_core_share, base_max_single = _base_targets(profile)
    factor, shift, single_factor = CLIMATE_ADJUSTMENT.get(climate_level, (1.0, 0.0, 1.0))

    equity_cap = min(0.95, base_equity * factor)
    core_share = base_core_share
    if 0 < base_core_share < 1:
        core_share = min(0.9, max(0.3, base_core_share + shift))
    max_single = base_max_single * single_factor

    base = {
        "equity": base_equity,
        "core": base_equity * base_core_share,
        "satellite": base_equity * (1 - base_core_share),
        "cash": 1 - base_equity,
    }
    return {
        "tolerance": tolerance,
        "equity": equity_cap,
        "core": equity_cap * core_share,
        "satellite": equity_cap * (1 - core_share),
        "cash": 1 - equity_cap,
        "max_single": max_single,
        "climate_level": climate_level or "neutre",
        "base": base,
    }


def effective_climate(raw_level, recent, stored):
    """Niveau de climat retenu : il ne change qu'après plusieurs jours consécutifs.

    Évite que les cibles et les ordres ne changent chaque jour quand le marché oscille
    autour d'un seuil. `recent` contient les derniers niveaux observés (aujourd'hui inclus).
    """

    last = list(recent[:CLIMATE_CONFIRMATION_DAYS])
    if len(last) >= CLIMATE_CONFIRMATION_DAYS and len(set(last)) == 1:
        return last[0]
    return stored if stored in CLIMATE_ADJUSTMENT else "neutre"


def classify_role(name):
    upper = name.upper()
    if any(word in upper for word in ("OVERNIGHT", "COURT TERME", "SHORT TERM", "MONÉTAIRE")):
        return "reserve"
    if any(word in upper for word in ("WORLD", "MONDE", "ACWI")) and "LUXE" not in upper:
        return "core"
    return "satellite"


def tick_round(price):
    return float(round(price, 3 if price < 10 else 2))


def sessions_until(valid_until, today):
    """Séances de bourse restantes (jours ouvrés, fériés ignorés)."""

    if not valid_until:
        return ORDER_VALIDITY_SESSIONS
    end = date.fromisoformat(valid_until) + timedelta(days=1)
    return max(1, int(np.busday_count(today, end)))


def daily_vol(close):
    if close is None or len(close) < 20:
        return 0.012
    return float(close.pct_change().dropna().tail(60).std())


def fill_probability(limit, price, sigma, sessions):
    """Probabilité qu'un achat limité soit touché (marche aléatoire sans dérive)."""

    if limit >= price:
        return 0.99
    x = math.log(price / limit) / (sigma * math.sqrt(sessions))
    return min(1.0, math.erfc(x / math.sqrt(2)))


def suggest_buy_limit(price, sigma, sessions):
    return tick_round(price * math.exp(-FILL_TARGET_X * sigma * math.sqrt(sessions)))


def market_regime(close):
    """Tendance et régime de volatilité d'une série (typiquement l'ETF cœur)."""

    m = indicators(close)
    if not m:
        return None

    recent = close.pct_change().dropna().tail(20).std() * math.sqrt(TRADING_DAYS)
    vol_ratio = recent / m["volatility"] if m["volatility"] else 1.0

    if not np.isnan(m["sma200"]) and m["price"] < m["sma200"]:
        trend = "baissier"
    elif not np.isnan(m["sma200"]) and m["sma50"] > m["sma200"]:
        trend = "haussier"
    else:
        trend = "neutre"

    return {"trend": trend, "vol_ratio": float(vol_ratio),
            "rsi": m["rsi"], "from_high": m["from_high"]}


def tranche_count(regime, climate_level=None):
    """Nombre de tranches : plus le marché est agité ou baissier, plus on étale."""

    if regime is None:
        count = 3
    elif regime["trend"] == "baissier":
        count = 4
    elif regime["rsi"] > 70 or regime["vol_ratio"] > 1.3:
        count = 3
    else:
        count = 2
    return min(5, count + (1 if climate_level == "prudent" else 0))


def proforma(table, cash, pending, prices):
    """Portefeuille après exécution des achats en attente, valorisé au marché."""

    lines = {}
    for _, p in table.iterrows():
        lines[p["isin"]] = {
            "isin": p["isin"], "name": p["name"], "held": p["quantity"],
            "pending": 0.0, "pru": p["average_cost"],
            "price": prices.get(p["isin"], p["last_price"]),
        }

    reserved = 0.0
    for order in pending:
        if order["side"] != "ACHAT":
            continue
        reserved += order["quantity"] * order["limit_price"]
        line = lines.setdefault(order["isin"], {
            "isin": order["isin"], "name": order["name"], "held": 0.0,
            "pending": 0.0, "pru": order["limit_price"],
            "price": prices.get(order["isin"], order["limit_price"]),
        })
        line["pending"] += order["quantity"]

    df = pd.DataFrame(lines.values())
    if df.empty:
        return df, cash - reserved

    df["role"] = df["name"].map(classify_role)
    df["held_value"] = df["held"] * df["price"]
    df["value"] = (df["held"] + df["pending"]) * df["price"]
    free_cash = cash - reserved
    total = df["value"].sum() + free_cash
    df["weight"] = df["value"] / total if total > 0 else 0.0
    df["held_weight"] = df["held_value"] / total if total > 0 else 0.0
    return df, free_cash


def _aligned_returns(histories, isins, core_isin):
    series = {i: histories[i].pct_change().dropna() for i in isins if i in histories}
    if not series:
        return pd.DataFrame()

    frame = pd.DataFrame(series).sort_index().tail(2 * TRADING_DAYS)
    proxy = frame[core_isin] if core_isin in frame else frame.mean(axis=1)
    for col in frame.columns:
        if frame[col].count() < 120:
            frame[col] = proxy
    return frame.apply(lambda s: s.fillna(proxy))


def portfolio_risk(pf, free_cash, histories):
    """Volatilité, VaR 1 mois et repli historique du portefeuille pro-forma."""

    total = pf["value"].sum() + free_cash
    core = pf[pf["role"] == "core"]
    core_isin = core.sort_values("value", ascending=False)["isin"].iloc[0] if len(core) else None
    returns = _aligned_returns(histories, list(pf["isin"]), core_isin)
    if returns.empty or len(returns) < 60:
        return None

    weights = pf.set_index("isin")["value"] / total
    weights = weights.reindex(returns.columns).fillna(0.0)
    port = returns.fillna(0.0) @ weights

    index = (1 + port).cumprod()
    betas = {}
    if core_isin in returns:
        core_var = returns[core_isin].var()
        for col in returns.columns:
            beta = returns[col].cov(returns[core_isin]) / core_var if core_var else 1.0
            betas[col] = float(min(1.5, max(0.5, beta)))

    return {
        "volatility": float(port.std() * math.sqrt(TRADING_DAYS)),
        "var95_month": float(1.645 * port.std() * math.sqrt(21)),
        "max_drawdown": float((index / index.cummax() - 1).min()),
        "betas": betas,
        "correlations": returns.corr(),
        "returns": port,
    }


def stress_table(pf, free_cash, betas, shocks=(0.10, 0.20, 0.30)):
    total = pf["value"].sum() + free_cash
    rows = []
    for shock in shocks:
        loss = sum(
            0.0 if row["role"] == "reserve"
            else row["value"] * betas.get(row["isin"], 1.0) * shock
            for _, row in pf.iterrows()
        )
        rows.append({"Choc actions": -shock, "Perte (€)": -loss,
                     "Perte (% du PEA)": -loss / total if total else 0.0})
    return pd.DataFrame(rows)


def levels_table(pf, histories):
    """Niveaux techniques et seuils de réévaluation par ligne."""

    rows = []
    for _, line in pf.iterrows():
        close = histories.get(line["isin"])
        if close is None or len(close) < 5:
            continue
        recent = close.tail(63)
        m = indicators(close)
        invalidation = None
        if line["role"] == "satellite":
            floor = line["pru"] * 0.88
            sma200 = m["sma200"]
            invalidation = floor if np.isnan(sma200) else min(floor, sma200)
        rows.append({
            "Instrument": line["name"],
            "Rôle": {"core": "Cœur", "reserve": "Réserve"}.get(line["role"], "Satellite"),
            "Cours": m["price"],
            "Support 3 m": float(recent.min()),
            "Résistance 3 m": float(recent.max()),
            "MM50": m["sma50"],
            "MM200": m["sma200"],
            "Seuil de réévaluation": invalidation,
            "Objectif partiel (+25 %)": line["pru"] * 1.25
            if line["role"] == "satellite" else None,
        })
    return pd.DataFrame(rows)


def last_buy_date(isin, pending, transactions):
    """Date du dernier achat (exécuté ou en attente) d'un ISIN."""

    dates = [
        date.fromisoformat(o["order_date"])
        for o in pending if o["isin"] == isin and o["side"] == "ACHAT"
    ]
    if transactions is not None and not transactions.empty:
        buys = transactions[
            (transactions["type_operation"] == "ACHAT")
            & (transactions["isin"] == isin)
        ]
        dates += [date.fromisoformat(str(d)[:10]) for d in buys["operation_date"]]

    return max(dates) if dates else None


def next_session(day):
    return np.busday_offset(day, 0, roll="forward").item()


def _review_pending(order, close, pf_sat_weight, total, tgt, today):
    price = float(close.iloc[-1]) if close is not None and len(close) else order["limit_price"]
    sigma = daily_vol(close)
    sessions = sessions_until(order["valid_until"], today)
    limit = order["limit_price"]
    prob = fill_probability(limit, price, sigma, sessions)
    label = f"{order['name']} ({order['quantity']:g} à {limit:,.3f} €)"
    role = classify_role(order["name"])

    if order["side"] != "ACHAT":
        return None

    sat_over = role == "satellite" and pf_sat_weight > tgt["satellite"] + 0.03
    fill_facts = (f"Cours actuel {price:,.3f} €, limite de votre ordre {limit:,.3f} € "
                  f"(écart {price / limit - 1:+.1%})")
    if prob < 0.15 and sat_over:
        without = pf_sat_weight - order["quantity"] * price / total
        return Action(
            f"cancel-{order['order_ref']}", "moyenne", "ANNULER",
            f"Annuler l'ordre {order['name']}",
            "Cet ordre a très peu de chances de s'exécuter et vos satellites "
            "dépassent déjà leur cible : le cœur doit passer en premier.",
            drivers=[
                fill_facts,
                f"Chances d'exécution : {prob:.0%} sur {sessions} séance(s) "
                f"(estimation d'après la volatilité récente)",
                f"Les satellites pèseraient {pf_sat_weight:.0%} du PEA une fois les ordres exécutés, "
                f"pour une cible de {tgt['satellite']:.0%} ({without:.0%} sans cet ordre)",
            ],
            no_order="Aucun nouvel ordre : il suffit d'annuler l'ordre existant chez votre courtier.",
            invalidation="Reprenez cet achat quand le cœur atteint sa cible.",
            isin=order["isin"], order_ref=order["order_ref"], ref_price=price,
            existing_order=order,
        )
    if prob < 0.15:
        new_limit = suggest_buy_limit(price, sigma, sessions)
        new_prob = fill_probability(new_limit, price, sigma, sessions)
        return Action(
            f"modify-{order['order_ref']}", "moyenne", "MODIFIER",
            f"Remonter la limite de l'ordre {order['name']}",
            "Votre limite est trop éloignée du cours pour être touchée : "
            "relevez-la légèrement tout en gardant un prix meilleur que le marché.",
            ticket={"side": "ACHAT", "isin": order["isin"], "name": order["name"],
                    "qty": order["quantity"], "limit": new_limit,
                    "amount": order["quantity"] * new_limit},
            drivers=[
                fill_facts,
                f"Chances d'exécution actuelles : {prob:.0%} sur {sessions} séance(s)",
                f"Avec une limite de {new_limit:,.3f} € : environ {new_prob:.0%}, "
                f"soit {new_limit / price - 1:+.1%} par rapport au cours",
            ],
            isin=order["isin"], order_ref=order["order_ref"], ref_price=price,
            existing_order=order,
        )
    return Action(
        f"keep-{order['order_ref']}", "info", "CONSERVER",
        f"Ordre correctement placé : {order['name']}",
        f"{label} : {prob:.0%} de chances d'exécution sur {sessions} séance(s).",
        drivers=[fill_facts, f"Chances d'exécution : {prob:.0%} sur {sessions} séance(s)"],
        no_order="Aucune action : laissez l'ordre en place.",
        isin=order["isin"], order_ref=order["order_ref"], existing_order=order,
    )


def build_plan(table, cash, pending, histories, profile, today=None,
               transactions=None, climate_level=None):
    """Retourne (actions triées, contexte d'analyse pour l'affichage)."""

    today = today or date.today()
    tgt = targets(profile, climate_level)
    prices = {i: float(c.iloc[-1]) for i, c in histories.items() if len(c)}
    pf, free_cash = proforma(table, cash, pending, prices)
    context = {"targets": tgt, "proforma": pf, "free_cash": free_cash,
               "regime": None, "risk": None, "stress": None, "levels": None}
    if pf.empty:
        return [], context

    total = pf["value"].sum() + free_cash
    core_w = pf.loc[pf["role"] == "core", "weight"].sum()
    sat_w = pf.loc[pf["role"] == "satellite", "weight"].sum()
    reserve_value = pf.loc[pf["role"] == "reserve", "value"].sum()
    cash_w = (free_cash + reserve_value) / total
    context.update(core_w=core_w, sat_w=sat_w, cash_w=cash_w, total=total,
                   reserve_value=reserve_value, climate_level=climate_level)

    core_lines = pf[pf["role"] == "core"].sort_values("value", ascending=False)
    core = core_lines.iloc[0] if len(core_lines) else None
    regime = market_regime(histories[core["isin"]]) if core is not None and core["isin"] in histories else None
    context["regime"] = regime

    actions = []

    for order in pending:
        review = _review_pending(
            order, histories.get(order["isin"]), sat_w, total, tgt, today
        )
        if review:
            actions.append(review)

    # Satellites trop lourds
    already_cancelling = any(a.verb == "ANNULER" for a in actions)
    if sat_w > tgt["satellite"] + 0.03 and not already_cancelling:
        actions.append(Action(
            "sat-overweight", "moyenne", "SURVEILLER",
            "Satellites au-dessus de la cible",
            "Vos paris thématiques pèsent plus que ce que votre profil prévoit : "
            "renforcez d'abord le cœur avant d'en ajouter.",
            drivers=[
                f"Satellites : {sat_w:.0%} du PEA après exécution des ordres, "
                f"cible {tgt['satellite']:.0%}",
                f"Cœur : {core_w:.0%} pour une cible de {tgt['core']:.0%}",
            ],
            no_order="Pas d'ordre : évitez simplement d'ajouter de nouveaux satellites.",
        ))
    for _, line in pf[pf["role"] == "satellite"].iterrows():
        if tgt["max_single"] and line["weight"] > tgt["max_single"] * 1.25:
            excess = (line["weight"] - tgt["max_single"]) * total
            qty = math.floor(excess / line["price"])
            if qty >= 1 and line["held"] >= qty:
                limit = tick_round(line["price"] * math.exp(
                    FILL_TARGET_X * daily_vol(histories.get(line["isin"]))
                    * math.sqrt(ORDER_VALIDITY_SESSIONS)))
                actions.append(Action(
                    f"trim-{line['isin']}", "moyenne", "ALLÉGER",
                    f"Alléger {line['name']}",
                    "Cette ligne pèse trop lourd dans votre PEA : en vendre une "
                    "partie réduit le risque concentré sur un seul titre.",
                    ticket={"side": "VENTE", "isin": line["isin"], "name": line["name"],
                            "qty": qty, "limit": limit, "amount": qty * limit},
                    drivers=[
                        f"La ligne pèse {line['weight']:.0%} du PEA, le maximum fixé par votre "
                        f"profil est {tgt['max_single']:.0%} par satellite",
                        f"Excédent à vendre : environ {excess:,.0f} €, soit {qty:g} titre(s)",
                        f"Limite {limit:,.3f} € au-dessus du cours ({line['price']:,.3f} €) "
                        "pour vendre à un meilleur prix",
                    ],
                    isin=line["isin"], ref_price=line["price"],
                ))

    # Construction du cœur
    reserve = tgt["cash"] * total
    investable = free_cash - max(0.0, reserve - reserve_value)
    core_gap = tgt["core"] * total - (core["value"] if core is not None else 0.0)

    if core is None:
        actions.append(Action(
            "core-missing", "haute", "ACHETER",
            "Aucun ETF cœur dans le portefeuille",
            "Le cœur (ETF Monde éligible PEA) devrait représenter "
            f"{tgt['core']:.0%} du PEA. Choisissez un ETF large et peu coûteux.",
            drivers=[f"Cible du cœur selon votre profil : {tgt['core']:.0%} du PEA"],
            no_order="Aucun ordre chiffré tant qu'aucun ETF cœur n'est choisi : "
                     "voir les ETF Monde éligibles dans « Recommandations ».",
        ))
    elif core_gap > 0.02 * total and investable > 0:
        amount = min(core_gap, investable)
        tranches = tranche_count(regime, climate_level)
        price = core["price"]
        sigma = daily_vol(histories.get(core["isin"]))
        limit = suggest_buy_limit(price, sigma, ORDER_VALIDITY_SESSIONS)
        qty = math.floor(amount / tranches / limit)
        last_buy = last_buy_date(core["isin"], pending, transactions)
        wait_until = None
        if last_buy and (today - last_buy).days < TRANCHE_INTERVAL_DAYS:
            wait_until = next_session(last_buy + timedelta(days=TRANCHE_INTERVAL_DAYS))

        core_facts = [
            f"Le cœur pèse {core_w:.0%} du PEA pour une cible de {tgt['core']:.0%} : "
            f"il manque {core_gap:,.0f} €",
            f"Liquidités investissables : {investable:,.0f} € "
            f"(après une réserve de {reserve:,.0f} € à conserver)",
        ]
        if tgt["climate_level"] != "neutre":
            core_facts.append(
                f"Cible ajustée au climat de marché {tgt['climate_level']} "
                f"(référence de votre profil : {tgt['base']['core']:.0%} pour le cœur)")
        if qty >= 1 and wait_until:
            actions.append(Action(
                "core-wait", "info", "ATTENDRE",
                f"Prochaine tranche du cœur le {wait_until:%d/%m/%Y}",
                "Une tranche vient d'être achetée : on espace les achats pour lisser "
                "le prix d'entrée.",
                drivers=[
                    f"Dernier achat de {core['name']} le {last_buy:%d/%m/%Y}",
                    f"Règle appliquée : {TRANCHE_INTERVAL_DAYS} jours minimum entre deux tranches",
                    *core_facts,
                    f"Achat étalé en {tranches} tranches hebdomadaires",
                    f"Prochaine tranche prévue : environ {qty} titres (≈ {qty * limit:,.0f} €)",
                ],
                no_order=f"Aucun ordre avant le {wait_until:%d/%m/%Y}.",
                ticket={"side": "ACHAT", "isin": core["isin"], "name": core["name"],
                        "qty": qty, "limit": limit, "amount": qty * limit,
                        "planned": True, "when": f"le {wait_until:%d/%m/%Y}",
                        "start_date": wait_until},
                isin=core["isin"], next_date=wait_until, ref_price=price,
            ))
        elif qty >= 1:
            remaining = max(0.0, core_gap - qty * limit)
            actions.append(Action(
                "core-build", "haute", "ACHETER",
                f"Renforcer le cœur : {core['name']}",
                f"Première tranche sur {tranches} : le cœur est très en dessous de sa cible.",
                ticket={"side": "ACHAT", "isin": core["isin"], "name": core["name"],
                        "qty": qty, "limit": limit, "amount": qty * limit},
                drivers=[
                    *core_facts,
                    f"Cette tranche : {qty * limit:,.0f} € (1/{tranches} de {amount:,.0f} € "
                    f"à investir maintenant ; reste ≈ {remaining:,.0f} € via vos versements mensuels)",
                    f"Limite {limit:,.3f} € ({limit / price - 1:+.2%} vs cours {price:,.3f} €) : "
                    f"{fill_probability(limit, price, sigma, ORDER_VALIDITY_SESSIONS):.0%} de chances "
                    f"d'exécution sur {ORDER_VALIDITY_SESSIONS} séances",
                ],
                invalidation="Suspendre les tranches suivantes si l'ETF casse sa "
                             "MM200 à la baisse ; reprendre sur retour au-dessus.",
                isin=core["isin"], ref_price=price,
            ))

    # Plan mensuel
    if profile.monthly > 0 and core is not None:
        under_core = core_w < tgt["core"]
        dest = core if under_core else pf[pf["role"] != "reserve"].sort_values("weight").iloc[0]
        qty = math.floor(profile.monthly / dest["price"])
        if qty >= 1:
            monthly_limit = suggest_buy_limit(
                dest["price"], daily_vol(histories.get(dest["isin"])), ORDER_VALIDITY_SESSIONS)
            actions.append(Action(
                "monthly", "info", "ACHETER",
                f"Plan mensuel de {profile.monthly:,.0f} €",
                f"Chaque mois : {qty} × {dest['name']} (≈ {qty * dest['price']:,.0f} €)"
                + (" tant que le cœur est sous sa cible." if under_core
                   else ", ligne la plus sous-pondérée."),
                drivers=[
                    f"Versement mensuel prévu dans votre profil : {profile.monthly:,.0f} €",
                    ("Le cœur est sous sa cible : il reçoit les versements en priorité"
                     if under_core else
                     "Le cœur a atteint sa cible : le versement va à la ligne la plus sous-pondérée"),
                ],
                no_order="Pas d'ordre aujourd'hui : à passer lors de chaque versement.",
                ticket={"side": "ACHAT", "isin": dest["isin"], "name": dest["name"],
                        "qty": qty, "limit": monthly_limit, "amount": qty * monthly_limit,
                        "planned": True, "when": "à chaque versement mensuel"},
                isin=dest["isin"],
            ))

    # Risque et stress
    risk = portfolio_risk(pf, free_cash, histories)
    context["risk"] = risk
    if risk:
        stress = stress_table(pf, free_cash, risk["betas"])
        context["stress"] = stress
        worst = stress.iloc[-1]
        if -worst["Perte (% du PEA)"] > tgt["tolerance"]:
            actions.append(Action(
                "stress", "haute", "ALLÉGER",
                "Risque supérieur à votre tolérance",
                "Une forte baisse des actions dépasserait ce que vous acceptez de perdre : "
                "conservez plus de liquidités.",
                drivers=[
                    f"Un choc de -30 % sur les actions coûterait "
                    f"{-worst['Perte (% du PEA)']:.0%} du PEA",
                    f"Votre tolérance est de {tgt['tolerance']:.0%}",
                ],
                no_order="Pas d'ordre chiffré : évitez d'investir de nouvelles liquidités "
                         "tant que le risque dépasse votre tolérance.",
            ))

        corr = risk["correlations"]
        heavy = pf[pf["weight"] >= 0.05]["isin"].tolist()
        names = pf.set_index("isin")["name"]
        for i, a in enumerate(heavy):
            for b in heavy[i + 1:]:
                if a in corr.index and b in corr.columns and corr.loc[a, b] > 0.92:
                    actions.append(Action(
                        f"overlap-{a}-{b}", "info", "SURVEILLER",
                        "Lignes très corrélées",
                        "Ces deux lignes évoluent presque ensemble : elles diversifient peu.",
                        drivers=[f"{names[a]} et {names[b]} : corrélation de {corr.loc[a, b]:.2f}"],
                        no_order="Pas d'ordre : à garder en tête pour vos prochains choix.",
                    ))

    context["levels"] = levels_table(pf, histories)
    actions.sort(key=lambda a: PRIORITY_ORDER[a.priority])
    return actions, context
