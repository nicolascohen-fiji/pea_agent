"""Idées d'investissement éligibles PEA : classement et plan d'emploi des liquidités."""

import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import numpy as np
import pandas as pd

import catalog
import database
import exposure
import market_data
import strategy
from analysis import indicators
from strategy import Action

HISTORY_PERIOD = "1y"
MIN_RESERVE_ORDER = 50.0
MIN_SATELLITE_ORDER = 100.0
MIN_IDEA_SCORE = 55
WEIGHTS = {"momentum": 0.25, "trend": 0.20, "risk_adjusted": 0.15,
           "sentiment": 0.15, "diversification": 0.20, "cost": 0.05}


def fetch_histories(uni):
    """Cours d'un an de chaque ETF du catalogue (en parallèle)."""

    def load(row):
        symbol = database.get_ticker(row["isin"]) or row["symbol"]
        close = market_data.get_history(symbol, HISTORY_PERIOD)
        if close.empty:
            alternative = market_data.resolve_symbol(row["isin"])
            if alternative and alternative != symbol:
                close = market_data.get_history(alternative, HISTORY_PERIOD)
        return row["isin"], close

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(load, [row for _, row in uni.iterrows()]))
    return {isin: close for isin, close in results if not close.empty}


def _metrics(close):
    base = indicators(close)
    if not base:
        return None
    base["ret_6m"] = (close.iloc[-1] / close.iloc[-127] - 1
                      if len(close) > 127 else np.nan)
    recent = close.tail(60)
    base["spark"] = (recent / recent.iloc[0] * 100).round(2).tolist()
    return base


def _correlation(close, portfolio_returns):
    if portfolio_returns is None:
        return np.nan
    joined = pd.concat([close.pct_change(), portfolio_returns], axis=1,
                       join="inner").dropna().tail(252)
    return float(joined.iloc[:, 0].corr(joined.iloc[:, 1])) if len(joined) >= 60 else np.nan


def _trend_score(m):
    if np.isnan(m["sma200"]):
        return 0.5
    if m["price"] > m["sma200"] and m["sma50"] > m["sma200"]:
        return 1.0
    return 0.5 if m["price"] > m["sma200"] else 0.0


def _reasons(row):
    reasons = []
    if row["trend_score"] == 1.0:
        reasons.append("Tendance haussière (au-dessus de ses moyennes 50 et 200 jours)")
    elif row["trend_score"] == 0.0:
        reasons.append("Tendance baissière (sous sa moyenne 200 jours)")
    if not np.isnan(row["ret_3m"]):
        reasons.append(f"{row['ret_3m']:+.1%} sur 3 mois")
    if row["sentiment"] > 0.15:
        reasons.append("Actualité du thème plutôt positive")
    elif row["sentiment"] < -0.15:
        reasons.append("Actualité du thème plutôt négative")
    if not np.isnan(row["corr"]):
        reasons.append(
            f"Corrélation de {row['corr']:.2f} avec votre PEA "
            + ("(diversifie bien)" if row["corr"] < 0.6
               else "(peu de diversification)" if row["corr"] > 0.85 else ""))
    if not np.isnan(row["similarity"]):
        reasons.append(
            f"Contenu à {row['similarity']:.0%} semblable à votre PEA (zones et secteurs)"
            + (" : apporte de nouvelles zones ou secteurs" if row["similarity"] < 0.5 else ""))
    if row["rsi"] > 70:
        reasons.append(f"Déjà suracheté (RSI {row['rsi']:.0f}) : mieux vaut attendre un repli")
    reasons.append(f"Frais courants {row['fee']:.2f} %")
    return [r.strip() for r in reasons]


def rank_candidates(uni, histories, news, portfolio_returns=None, held_isins=(),
                    portfolio_profile=None):
    """Classement transparent des ETF (score 0-100) avec les raisons du score.

    `portfolio_profile` (zones et secteurs réels du PEA) permet de mesurer à quel point
    un ETF diffère de ce que vous détenez déjà.
    """

    topic_sentiment = {key: topic["sentiment"] for key, topic in news.items()}
    global_sentiment = float(np.mean(list(topic_sentiment.values()))) if topic_sentiment else 0.0

    rows = []
    for _, line in uni.iterrows():
        close = histories.get(line["isin"])
        m = _metrics(close) if close is not None else None
        if not m:
            continue
        topic = line["topic"]
        sentiment = (topic_sentiment.get(topic, global_sentiment)
                     if topic and topic != "global" else global_sentiment)
        similarity = (exposure.similarity(
            portfolio_profile,
            exposure.candidate_vector(line["category"], line["index"], line["name"]))
            if portfolio_profile and line["role"] != "reserve" else np.nan)
        rows.append({
            "isin": line["isin"], "ticker": line["ticker"], "name": line["name"],
            "category": line["category"], "role": line["role"], "topic": topic,
            "fee": float(line["fee"]), "index": line["index"],
            "held": line["isin"] in held_isins, "price": m["price"],
            "ret_1m": m["ret_1m"], "ret_3m": m["ret_3m"], "ret_6m": m["ret_6m"],
            "volatility": m["volatility"], "rsi": m["rsi"],
            "trend_score": _trend_score(m), "sentiment": sentiment,
            "corr": _correlation(close, portfolio_returns), "spark": m["spark"],
            "similarity": similarity,
        })

    df = pd.DataFrame(rows)
    if df.empty:
        return df

    equity = df["role"] != "reserve"
    ret_6m = df["ret_6m"].fillna(df["ret_3m"])
    df["momentum"] = 0.5 * df.loc[equity, "ret_3m"].rank(pct=True) \
        + 0.5 * ret_6m[equity].rank(pct=True)
    df["risk_adjusted"] = (ret_6m / df["volatility"])[equity].rank(pct=True)
    corr_term = 1 - df["corr"].clip(lower=0, upper=1).fillna(0.5)
    df["diversification"] = (0.5 * corr_term + 0.5 * (1 - df["similarity"])
                             ).where(df["similarity"].notna(), corr_term)
    df["sentiment_score"] = (df["sentiment"] + 1) / 2
    df["cost_score"] = 1 - (df["fee"] / 0.9).clip(0, 1)

    penalty = np.where(df["rsi"] > 75, 0.30, np.where(df["rsi"] > 70, 0.15, 0.0))
    raw = (WEIGHTS["momentum"] * df["momentum"]
           + WEIGHTS["trend"] * df["trend_score"]
           + WEIGHTS["risk_adjusted"] * df["risk_adjusted"]
           + WEIGHTS["sentiment"] * df["sentiment_score"]
           + WEIGHTS["diversification"] * df["diversification"]
           + WEIGHTS["cost"] * df["cost_score"] - penalty)
    df["score"] = np.where(equity, (raw * 100).clip(0, 100), np.nan)
    df["reasons"] = df.apply(_reasons, axis=1)
    return df.sort_values("score", ascending=False, na_position="last").reset_index(drop=True)


def best_reserve(ranked):
    """ETF monétaire PEA le moins cher (poche de liquidités)."""

    reserve = ranked[ranked["role"] == "reserve"].sort_values(["fee", "ret_3m"],
                                                              ascending=[True, False])
    return reserve.iloc[0] if len(reserve) else None


def annualized_yield(row):
    return (1 + row["ret_3m"]) ** 4 - 1 if not np.isnan(row["ret_3m"]) else np.nan


def _business_day(day):
    return np.busday_offset(day, 0, roll="forward").item()


def liquidity_plan(context, plan, ranked, profile, today=None):
    """Plan d'emploi des liquidités : réserve, tranches du cœur, satellites."""

    today = today or date.today()
    tgt, pf = context["targets"], context["proforma"]
    total, free_cash = context["total"], context["free_cash"]
    reserve_value = context.get("reserve_value", 0.0)
    level = context.get("climate_level")

    reserve_target = tgt["cash"] * total
    reserve_gap = max(0.0, reserve_target - reserve_value)
    investable = max(0.0, free_cash - reserve_gap)

    steps, actions, notes = [], [], []

    reserve_etf = best_reserve(ranked) if len(ranked) else None
    if reserve_etf is not None and reserve_gap >= MIN_RESERVE_ORDER and free_cash > 0:
        amount = min(reserve_gap, free_cash)
        limit = strategy.tick_round(reserve_etf["price"] * 1.0005)
        qty = math.floor(amount / limit)
        if qty >= 1:
            annual = annualized_yield(reserve_etf)
            ticket = {"side": "ACHAT", "isin": reserve_etf["isin"], "name": reserve_etf["name"],
                      "qty": qty, "limit": limit, "amount": qty * limit}
            drivers = [
                f"Réserve cible de votre profil : {reserve_target:,.0f} € "
                f"({tgt['cash']:.0%} du PEA)",
                f"Aujourd'hui : {reserve_value:,.0f} € en réserve et {free_cash:,.0f} € "
                "en espèces, qui ne rapportent rien dans un PEA",
            ]
            if not np.isnan(annual):
                drivers.append(f"{reserve_etf['name']} a rapporté environ {annual:.1%} par an "
                               "sur les 3 derniers mois (mesuré sur son cours), "
                               f"pour {reserve_etf['fee']:.2f} % de frais")
            drivers.append(f"Limite {limit:,.3f} € légèrement au-dessus du cours "
                           f"({reserve_etf['price']:,.3f} €) pour une exécution immédiate : "
                           "ce fonds varie à peine")
            actions.append(Action(
                "reserve-buy", "moyenne", "ACHETER",
                f"Placer votre réserve sur {reserve_etf['name']}",
                "Vos espèces ne rapportent rien : un ETF monétaire éligible PEA les fait "
                "travailler sans risque actions, et reste vendable à tout moment.",
                ticket=ticket, drivers=drivers, isin=reserve_etf["isin"],
                ref_price=reserve_etf["price"],
                invalidation="Revendez cette ligne pour financer vos achats d'actions "
                             "quand vous en avez besoin (règlement sous 2 jours).",
            ))
            steps.append({"Étape": "Réserve de liquidités", "Quand": "Dès maintenant",
                          "Instrument": reserve_etf["name"], "Montant": qty * limit,
                          "Quantité": qty, "Limite": limit,
                          "Pourquoi": "Faire travailler la réserve sans risque actions"})

    core_lines = pf[pf["role"] == "core"].sort_values("value", ascending=False)
    core = core_lines.iloc[0] if len(core_lines) else None
    core_gap = tgt["core"] * total - (core["value"] if core is not None else 0.0)

    start = _business_day(today)
    if core is not None and core_gap > 0.02 * total and investable > 0:
        tranches = strategy.tranche_count(context.get("regime"), level)
        amount = min(core_gap, investable)
        wait = next((a for a in plan if a.key == "core-wait"), None)
        start = wait.next_date if wait else start
        price = core["price"]
        for i in range(tranches):
            when = _business_day(start + timedelta(days=strategy.TRANCHE_INTERVAL_DAYS * i))
            tranche = amount / tranches
            steps.append({
                "Étape": f"Cœur · tranche {i + 1}/{tranches}",
                "Quand": "Dès maintenant" if (i == 0 and not wait) else f"{when:%d/%m/%Y}",
                "Instrument": core["name"], "Montant": tranche,
                "Quantité": math.floor(tranche / price), "Limite": None,
                "Pourquoi": "Lisser le prix d'entrée" if i < tranches - 1
                else "Dernière tranche : le cœur atteint sa cible",
            })
        if level == "prudent":
            notes.append("Marché prudent : une tranche supplémentaire a été ajoutée.")

    sat_value = pf.loc[pf["role"] == "satellite", "value"].sum()
    budget = tgt["satellite"] * total - sat_value
    ideas = []
    if tgt["max_single"] > 0 and len(ranked):
        candidates = ranked[(ranked["role"] == "satellite") & ~ranked["held"]
                            & (ranked["score"] >= MIN_IDEA_SCORE)
                            & (ranked["trend_score"] > 0)].head(3)
        ideas = candidates.to_dict("records")

    if budget >= MIN_SATELLITE_ORDER and ideas:
        count = max(1, min(2, len(ideas), int(budget // MIN_SATELLITE_ORDER)))
        per_idea = min(budget / count, tgt["max_single"] * total)
        when_date = _business_day(start + timedelta(days=2 * strategy.TRANCHE_INTERVAL_DAYS))
        for idea in ideas[:count]:
            sigma = idea["volatility"] / math.sqrt(strategy.TRADING_DAYS)
            limit = strategy.suggest_buy_limit(idea["price"], sigma,
                                               strategy.ORDER_VALIDITY_SESSIONS)
            qty = math.floor(per_idea / limit)
            if qty < 1:
                continue
            idea["ticket"] = {
                "side": "ACHAT", "isin": idea["isin"], "name": idea["name"], "qty": qty,
                "limit": limit, "amount": qty * limit, "planned": True,
                "when_date": when_date,
                "when": f"à partir du {when_date:%d/%m/%Y}, une fois le cœur renforcé",
            }
            steps.append({
                "Étape": "Satellite (une fois le cœur renforcé)",
                "Quand": f"{when_date:%d/%m/%Y} ou plus tard", "Instrument": idea["name"],
                "Montant": qty * limit, "Quantité": qty, "Limite": limit,
                "Pourquoi": f"Diversifier : score {idea['score']:.0f}/100",
            })
    elif budget < MIN_SATELLITE_ORDER:
        notes.append(
            f"Budget satellites {'dépassé de ' + format(-budget, ',.0f') + ' €' if budget < 0 else 'presque atteint'} "
            f"({tgt['satellite']:.0%} cible) : n'ajoutez pas de nouveau satellite avant "
            "d'avoir renforcé le cœur."
        )

    # Idées sans budget libre : on chiffre quand même l'ordre pour le jour où ce sera possible
    slot = max(MIN_SATELLITE_ORDER,
               min(tgt["max_single"] * total, tgt["satellite"] * total / 3))
    for idea in ideas:
        if "ticket" in idea:
            continue
        sigma = idea["volatility"] / math.sqrt(strategy.TRADING_DAYS)
        limit = strategy.suggest_buy_limit(idea["price"], sigma,
                                           strategy.ORDER_VALIDITY_SESSIONS)
        qty = math.floor(slot / limit)
        if qty < 1:
            continue
        idea["ticket"] = {
            "side": "ACHAT", "isin": idea["isin"], "name": idea["name"], "qty": qty,
            "limit": limit, "amount": qty * limit, "planned": True, "unfunded": True,
            "when": "quand le cœur aura atteint sa cible et que le budget satellites "
                    "le permet",
        }

    if profile.monthly > 0:
        notes.append(
            f"Versement mensuel de {profile.monthly:,.0f} € : investissez-le chaque mois "
            "dans le cœur tant qu'il est sous sa cible."
        )

    return {
        "reserve_target": reserve_target, "reserve_gap": reserve_gap,
        "investable": investable, "satellite_budget": budget,
        "steps": pd.DataFrame(steps), "actions": actions, "notes": notes,
        "ideas": ideas,
    }


def fee_optimizations(pf):
    """Même indice, frais nettement plus bas : économie annuelle estimée."""

    cat = catalog.load_catalog().set_index("isin")
    actions = []
    for _, line in pf.iterrows():
        if line["isin"] not in cat.index:
            continue
        row = cat.loc[line["isin"]]
        cheaper = catalog.cheaper_equivalents(line["isin"], row["fee"], row["index"])
        if cheaper.empty:
            continue
        best = cheaper.iloc[0]
        saving = line["value"] * (row["fee"] - best["fee"]) / 100
        actions.append(Action(
            f"fees-{line['isin']}", "info", "SURVEILLER",
            f"Frais plus bas sur le même indice que {line['name']}",
            "Un ETF éligible PEA réplique le même indice pour moins cher : "
            "c'est un gain sûr, car les frais sont prélevés chaque année.",
            drivers=[
                f"Votre ETF : {row['fee']:.2f} % de frais par an",
                f"{best['name']} ({best['isin']}) : {best['fee']:.2f} % de frais, "
                f"même indice ({row['index']})",
                f"Économie estimée sur votre ligne ({line['value']:,.0f} €) : "
                f"environ {saving:,.2f} € par an",
            ],
            no_order="Aucun ordre à passer maintenant : inutile de vendre pour si peu. "
                     "Privilégiez ce fonds pour vos prochains achats sur cet indice.",
            isin=line["isin"],
        ))
    return actions


def idea_actions(ideas, budget, max_single_value):
    actions = []
    for idea in ideas:
        drivers = [f"Score {idea['score']:.0f}/100 (momentum, tendance, rendement ajusté du "
                   "risque, actualité du thème, diversification, frais)",
                   *idea["reasons"]]
        ticket = idea.get("ticket")
        funded = bool(ticket) and not ticket.get("unfunded")
        if funded:
            drivers.append(f"Budget satellites libre : {budget:,.0f} € "
                           f"(maximum {max_single_value:.0%} du PEA par satellite)")
        no_order = None if funded else (
            f"Aucun ordre maintenant : le budget satellites libre est de "
            f"{max(budget, 0):,.0f} € (minimum {MIN_SATELLITE_ORDER:,.0f} € pour un ordre utile). "
            "Cette idée devient actionnable quand le cœur aura atteint sa cible.")
        actions.append(Action(
            f"idea-{idea['isin']}", "info", "DIVERSIFIER",
            f"Idée satellite : {idea['name']}",
            "ETF éligible PEA qui diversifie votre portefeuille et affiche une bonne dynamique.",
            ticket=ticket, drivers=drivers, no_order=no_order, isin=idea["isin"],
            ref_price=idea["price"],
            invalidation="Renoncez si l'ETF repasse sous sa moyenne mobile 200 jours "
                         "avant votre achat.",
        ))
    return actions


def _pct_list(series, limit=4):
    return ", ".join(f"{label} {share:.0%}" for label, share in series.head(limit).items())


def _alternatives(ranked, predicate, limit=2):
    """Meilleurs ETF éligibles (non détenus) répondant à un critère de diversification."""

    names = []
    for row in ranked[(ranked["role"] == "satellite") & ~ranked["held"]].itertuples():
        profile = exposure.region_profile(row.category, row.index, row.name) or {}
        sectors = exposure.sector_profile(row.category, row.index, row.name)
        if predicate(profile, sectors):
            names.append(f"{row.name} (score {row.score:.0f})")
        if len(names) == limit:
            break
    return names


def diversification_actions(exp, ranked):
    """Alertes de diversification d'après le contenu réel des ETF détenus."""

    if not exp or exp["classified_value"] <= 0:
        return []

    regions, sectors = exp["regions"], exp["sectors"]
    thresholds = exposure.THRESHOLDS
    actions = []

    us_share = float(regions.get(exposure.US, 0.0))
    if us_share > thresholds["us"]:
        ideas = _alternatives(ranked, lambda p, s: p.get(exposure.US, 0) < 0.2)
        actions.append(Action(
            "div-us", "moyenne" if us_share > 0.8 else "info", "DIVERSIFIER",
            f"Forte exposition aux États-Unis : {us_share:.0%} de vos actions",
            "Une grande partie de vos actions dépend d'une seule économie : un recul de "
            "Wall Street pèserait lourd sur votre PEA.",
            drivers=[
                f"Répartition par zone : {_pct_list(regions)}",
                f"Seuil d'alerte : {thresholds['us']:.0%} (un ETF MSCI World contient déjà "
                "environ 72 % d'actions américaines, ordre de grandeur)",
                *([f"Pistes éligibles hors États-Unis : {' ; '.join(ideas)}"] if ideas else []),
            ],
            no_order="Aucun ordre maintenant : à privilégier pour vos prochains achats de "
                     "satellites, quand le cœur aura atteint sa cible.",
        ))

    if len(sectors):
        top_sector, top_share = sectors.index[0], float(sectors.iloc[0])
        if top_share > thresholds["sector"]:
            actions.append(Action(
                "div-sector", "info", "DIVERSIFIER",
                f"Un secteur domine : {top_sector} ({top_share:.0%} de vos actions)",
                "Un secteur pèse beaucoup dans votre PEA : un retournement de ce secteur "
                "vous toucherait plus que prévu.",
                drivers=[
                    f"Répartition par secteur : {_pct_list(sectors)}",
                    f"Seuil d'alerte : {thresholds['sector']:.0%} des actions dans un secteur",
                    f"Part issue directement de Yahoo Finance : {exp['live_sector_share']:.0%} "
                    "(le reste est estimé d'après l'indice)",
                ],
                no_order="Aucun ordre maintenant : évitez d'ajouter des ETF du même secteur.",
            ))

    emerging = float(regions.get(exposure.EMERGING, 0.0))
    if emerging < thresholds["emerging_min"]:
        actions.append(Action(
            "div-emerging", "info", "DIVERSIFIER",
            "Marchés émergents quasi absents",
            "Les pays émergents offrent d'autres moteurs de croissance, mais restent plus "
            "risqués : une petite part peut diversifier.",
            drivers=[
                f"Marchés émergents : {emerging:.0%} de vos actions",
                "Ils représentent environ 11 % du MSCI ACWI (ordre de grandeur)",
            ],
            no_order="Aucun ordre maintenant : un ETF émergents peut compléter vos satellites "
                     "si votre budget le permet.",
        ))

    if exp["unclassified_share"] > 0.20:
        actions.append(Action(
            "div-unclassified", "info", "SURVEILLER",
            "Une partie de vos actions n'a pas pu être analysée",
            "L'analyse de diversification ne couvre qu'une partie de votre portefeuille.",
            drivers=[f"{exp['unclassified_share']:.0%} de vos actions sont dans des "
                     "ETF absents de la liste des ETF éligibles PEA du catalogue"],
            no_order="Aucun ordre : vérifiez le contenu de ces lignes sur leur fiche.",
        ))

    return actions


def avoid_list(ranked, limit=3):
    weak = ranked[(ranked["role"] != "reserve") & (ranked["trend_score"] == 0.0)
                  & (ranked["sentiment"] < 0)].sort_values("score").head(limit)
    return weak.to_dict("records")
