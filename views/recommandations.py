from datetime import date

import pandas as pd
import streamlit as st

import catalog
import database
import exposure
import opportunities
import services
import strategy
import ui

snap = services.load_snapshot()
if snap.empty:
    st.info("Importez vos positions pour obtenir des recommandations.",
            icon=":material/info:")
    st.stop()

market = snap.market
context = snap.context
climate = market["climate"]
held = tuple(sorted({p["isin"] for p in snap.positions}
                    | {o["isin"] for o in snap.pending}))


@st.cache_data(ttl=3600, show_spinner="Analyse des ETF éligibles au PEA…")
def load_candidates(held_isins):
    universe = catalog.universe(held_isins)
    return universe, opportunities.fetch_histories(universe)


universe, candidate_histories = load_candidates(held)
risk = context.get("risk")
exposure_view = services.exposure_of(snap)
ranked = opportunities.rank_candidates(
    universe, candidate_histories, market["news"],
    portfolio_returns=risk["returns"] if risk else None, held_isins=set(held),
    portfolio_profile=exposure.portfolio_vector(exposure_view) if exposure_view else None,
)
plan = opportunities.liquidity_plan(context, snap.plan, ranked, snap.profile)
pf = context["proforma"]
div_actions = opportunities.diversification_actions(exposure_view, ranked)
idea_acts = opportunities.idea_actions(plan["ideas"], plan["satellite_budget"],
                                       context["targets"]["max_single"])
fee_actions = opportunities.fee_optimizations(pf)
optimizations = div_actions + idea_acts + fee_actions
database.save_recommendations(
    date.today().isoformat(),
    [a.to_recommendation() for a in plan["actions"] + optimizations],
)

LEVELS = {"favorable": ("Favorable", "green", ":material/trending_up:"),
          "neutre": ("Neutre", "orange", ":material/trending_flat:"),
          "prudent": ("Prudent", "red", ":material/shield:")}
targets = context["targets"]
base = targets["base"]
due = plan["actions"] + [a for a in snap.plan
                         if a.key in ("core-build", "core-wait", "monthly")]

with st.container(horizontal=True, vertical_alignment="center",
                  horizontal_alignment="distribute"):
    st.caption(
        f"Analyse du {market['generated_at']:%d/%m/%Y à %H:%M} · cours Yahoo Finance · "
        "actualités Google Actualités · actualisée à chaque lancement de l'application"
    )
    st.button("Relancer l'analyse", icon=":material/refresh:",
              on_click=st.cache_data.clear)

tab_climate, tab_cash, tab_ideas, tab_etf, tab_market = st.tabs([
    ":material/thermostat: Climat et allocation",
    ":material/savings: Mes liquidités",
    ":material/tune: Optimisations",
    ":material/leaderboard: ETF éligibles",
    ":material/newspaper: Marchés et actualités",
])

# --- Climat et allocation ---------------------------------------------------------
with tab_climate:
    label, color, icon = LEVELS[climate["level"]]
    ui.section("Climat de marché", "thermostat", "orange")
    with st.container(border=True):
        gauge_col, text_col = st.columns([1, 1.5], vertical_alignment="center")
        with gauge_col:
            ui.gauge(climate.get("score", 50), label,
                     f"Jauge du climat de marché : {label.lower()}")
        with text_col:
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown(f"{icon} **Les marchés actions sont jugés**")
                st.badge(label, color=color)
            for reason in climate["reasons"]:
                st.markdown(f"- {ui.fr(reason)}")
            if climate.get("implication"):
                st.info(ui.fr(climate["implication"]), icon=":material/lightbulb:")

    retained = targets["climate_level"]
    retained_label, retained_color, _ = LEVELS[retained]
    ui.section("Allocation ajustée au contexte", "balance", "violet")
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**Niveau de climat retenu pour votre allocation**")
        st.badge(retained_label, color=retained_color)
    if context.get("climate_raw") != retained:
        st.caption(
            f"Le climat du jour est « {LEVELS[context['climate_raw']][0].lower()} », mais "
            f"l'allocation ne change qu'après {strategy.CLIMATE_CONFIRMATION_DAYS} jours "
            "consécutifs au même niveau, pour éviter des ordres contradictoires d'un jour "
            "à l'autre."
        )
    allocation = pd.DataFrame({
        "Poche": ["Cœur (ETF Monde)", "Satellites", "Liquidités et réserve", "Actions au total"],
        "Référence de votre profil": [base["core"], base["satellite"], base["cash"], base["equity"]],
        "Cible ajustée": [targets["core"], targets["satellite"], targets["cash"], targets["equity"]],
    })
    allocation["Écart"] = (allocation["Cible ajustée"]
                           - allocation["Référence de votre profil"]) * 100
    bar = st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent")
    st.dataframe(allocation, hide_index=True, column_config={
        "Poche": st.column_config.TextColumn(width="medium"),
        "Référence de votre profil": bar, "Cible ajustée": bar,
        "Écart": st.column_config.NumberColumn(format="%+.1f %%", help="En points de PEA"),
    }, alt="Allocation cible de référence et ajustée au climat de marché")
    st.caption(
        "Climat prudent : moins d'actions, plus de cœur, satellites plus petits. "
        "Climat favorable : un peu plus de place aux satellites. Climat neutre : la référence "
        "de votre profil. Votre tolérance au risque reste toujours le plafond."
    )

# --- Liquidités ---------------------------------------------------------------------
with tab_cash:
    ui.section("Comment investir mes liquidités", "savings", "green")
    with st.container(horizontal=True):
        st.metric("Liquidités disponibles", ui.eur(snap.cash - snap.reserved), border=True)
        st.metric("Réserve à conserver", ui.eur(plan["reserve_target"]),
                  f"{ui.pct(targets['cash'], 0)} du PEA", delta_color="off",
                  border=True, help="Poche de sécurité définie par votre profil.")
        st.metric("À investir en actions", ui.eur(plan["investable"]), border=True)
        st.metric("Budget satellites", ui.eur(max(plan["satellite_budget"], 0)),
                  "dépassé" if plan["satellite_budget"] < 0 else None,
                  delta_color="inverse", border=True)

    steps = plan["steps"]
    if not steps.empty:
        st.markdown("**Calendrier d'investissement proposé**")
        with st.container(horizontal=True):
            for _, step in steps.iterrows():
                now = step["Quand"] == "Dès maintenant"
                with st.container(border=True, width=230):
                    st.badge(step["Quand"], icon=":material/event:",
                             color="green" if now else "blue")
                    st.markdown(f"**{step['Étape']}**")
                    st.caption(ui.short_name(step["Instrument"]))
                    st.markdown(f"#### {ui.eur(step['Montant'], 0)}")
                    st.caption(f"{step['Quantité']:g} titres · {step['Pourquoi']}")
    for note in plan["notes"]:
        st.caption(f":material/info: {ui.fr(note)}")

    for action in due:
        ui.action_card(action)

# --- Optimisations ------------------------------------------------------------------
with tab_ideas:
    ui.section("Optimisations de votre PEA", "tune", "blue",
               "Trois sortes de pistes : ce qui déséquilibre votre PEA, les ETF à étudier "
               "pour le compléter, et les frais à réduire. Gardez celles qui vous parlent, "
               "mettez les autres de côté : vous pouvez les reprendre à tout moment.")
    aside_keys = database.get_set_aside()
    idea_pairs = list(zip(plan["ideas"], idea_acts))
    kept_ideas = [(i, a) for i, a in idea_pairs if a.key not in aside_keys]
    kept_div = [a for a in div_actions if a.key not in aside_keys]
    kept_fees = [a for a in fee_actions if a.key not in aside_keys]
    set_aside_acts = [a for a in optimizations if a.key in aside_keys]

    with st.container(horizontal=True):
        st.metric("Idées d'ETF", len(kept_ideas), border=True)
        st.metric("Points à surveiller", len(kept_div), border=True)
        st.metric("Frais à réduire", len(kept_fees), border=True)
        st.metric("Mises de côté", len(set_aside_acts), border=True)

    if not optimizations:
        st.info("Aucune optimisation à proposer pour l'instant.",
                icon=":material/check_circle:")
    elif not (kept_ideas or kept_div or kept_fees):
        st.info("Toutes les pistes sont mises de côté. Reprenez-en une plus bas.",
                icon=":material/bookmark:")

    if kept_div:
        st.markdown("#### :orange[:material/warning:] À surveiller")
        for action in kept_div:
            ui.compact_card(action, ":material/warning:", "orange")

    if kept_ideas:
        st.markdown("#### :blue[:material/lightbulb:] Idées d'ETF éligibles")
        st.caption("Classées par score. Ce sont des pistes à étudier, pas des ordres : "
                   "l'ordre prévu est indicatif.")
        for idea, action in kept_ideas:
            ui.idea_card(idea, action)

    if kept_fees:
        st.markdown("#### :green[:material/savings:] Frais à réduire")
        for action in kept_fees:
            ui.compact_card(action, ":material/savings:", "green")

    if set_aside_acts:
        with st.expander(f"Mises de côté ({len(set_aside_acts)})",
                         icon=":material/bookmark:"):
            for action in set_aside_acts:
                ui.set_aside_row(action)

    avoid = opportunities.avoid_list(ranked)
    if avoid:
        with st.expander("À éviter pour l'instant", icon=":material/block:"):
            for item in avoid:
                st.markdown(ui.fr(
                    f"**{item['name']}** : tendance baissière et actualité négative "
                    f"({item['ret_3m']:+.1%} sur 3 mois)."
                ))

# --- ETF éligibles -------------------------------------------------------------------
with tab_etf:
    ui.section("ETF éligibles à votre PEA", "leaderboard", "violet",
               catalog.SOURCE_NOTE + " Vérifiez le DIC et la fiche BoursoBank avant d'acheter.")

    equity_rank = ranked[ranked["role"] != "reserve"].head(10)
    if not equity_rank.empty:
        st.markdown("**Les 10 meilleurs scores du moment**")
        chart = pd.DataFrame({
            "ETF": [f"{r.ticker} · {ui.short_name(r.name)[:34]}" for r in equity_rank.itertuples()],
            "Score": equity_rank["score"].round(0).tolist(),
        })
        ui.ranked_bars(chart, "ETF", "Score",
                       "Les dix ETF éligibles PEA ayant le meilleur score, en rouge à vert",
                       vmin=30, vmax=90, fmt="%.0f")

    view_filter = st.segmented_control("Afficher", ["Tous", "Satellites", "Cœur", "Réserve"],
                                       default="Tous", required=True)
    role = {"Satellites": "satellite", "Cœur": "core", "Réserve": "reserve"}.get(view_filter)
    shown = ranked if role is None else ranked[ranked["role"] == role]

    table = pd.DataFrame({
        "ETF": shown["name"], "Code": shown["ticker"], "Thème": shown["category"],
        "Score": shown["score"], "1 mois": shown["ret_1m"], "3 mois": shown["ret_3m"],
        "6 mois": shown["ret_6m"], "RSI": shown["rsi"],
        "Actualité": shown["sentiment"].map(
            lambda s: "Positive" if s > 0.15 else "Négative" if s < -0.15 else "Neutre"),
        "Corrélation": shown["corr"], "Frais": shown["fee"] / 100,
        "Tendance": shown["spark"], "Détenu": shown["held"],
    })
    pct_col = st.column_config.NumberColumn(format="percent")
    st.dataframe(
        table, hide_index=True,
        column_order=["ETF", "Score", "3 mois", "Actualité", "Corrélation", "Frais",
                      "Tendance", "Détenu", "1 mois", "6 mois", "RSI", "Code", "Thème"],
        column_config={
            "ETF": st.column_config.TextColumn(width="large", pinned=True),
            "Score": st.column_config.ProgressColumn(
                min_value=0, max_value=100, format="%.0f",
                help="Score de 0 à 100 : momentum, tendance, rendement ajusté du risque, "
                     "actualité du thème, diversification et frais."),
            "1 mois": pct_col, "3 mois": pct_col, "6 mois": pct_col, "Frais": pct_col,
            "RSI": st.column_config.NumberColumn(format="%.0f"),
            "Corrélation": st.column_config.NumberColumn(
                format="%.2f", help="Corrélation avec votre PEA : plus elle est basse, "
                                    "plus l'ETF diversifie."),
            "Tendance": st.column_config.LineChartColumn(),
        },
        alt="ETF éligibles au PEA classés par score avec rendement, actualité et frais",
    )

# --- Marchés et actualités ------------------------------------------------------------
with tab_market:
    ui.section("Marchés", "show_chart", "orange")
    periods = {"Jour": "d1", "1 mois": "m1", "3 mois": "m3", "Depuis janvier": "ytd"}
    market_rows = [{
        "Indice": name, "Dernier": m["last"], "Jour": m["d1"], "1 mois": m["m1"],
        "3 mois": m["m3"], "Depuis janvier": m["ytd"], "Tendance": m["trend"],
        "60 jours": m["spark"],
    } for name, m in market["market"].items()]

    if market_rows:
        period = st.segmented_control("Période", list(periods), default="1 mois",
                                      required=True)
        key = periods[period]
        perf = pd.DataFrame({
            "Indice": [n for n, m in market["market"].items() if n in
                       ("CAC 40", "Euro Stoxx 50", "STOXX Europe 600", "DAX", "S&P 500",
                        "Nasdaq", "Nikkei 225", "Hang Seng")],
            "Variation": [round(m[key] * 100, 2) for n, m in market["market"].items() if n in
                          ("CAC 40", "Euro Stoxx 50", "STOXX Europe 600", "DAX", "S&P 500",
                           "Nasdaq", "Nikkei 225", "Hang Seng")],
        }).sort_values("Variation", ascending=False)
        limit = max(5.0, float(perf["Variation"].abs().max()))
        ui.ranked_bars(perf, "Indice", "Variation",
                       f"Variation des grands indices sur la période : {period.lower()}",
                       vmin=-limit, vmax=limit, fmt="%.1f %%")

        pct_col = st.column_config.NumberColumn(format="percent")
        st.dataframe(
            pd.DataFrame(market_rows), hide_index=True,
            column_config={
                "Dernier": st.column_config.NumberColumn(format="%.2f"),
                "Jour": pct_col, "1 mois": pct_col, "3 mois": pct_col,
                "Depuis janvier": pct_col, "60 jours": st.column_config.LineChartColumn(),
            },
            alt="Indices boursiers, volatilité, devises et matières premières",
        )
    else:
        st.warning("Données de marché indisponibles.")

    ui.section("Actualités", "newspaper", "gray",
               "Titres issus de Google Actualités. Le ton (positif / négatif) est une lecture "
               "automatique des mots du titre : un indicateur, pas une analyse.")
    news = {k: v for k, v in market["news"].items() if v["items"]}
    if news:
        tabs = st.tabs([topic["label"] for topic in news.values()])
        for tab, topic in zip(tabs, news.values()):
            with tab:
                tone = topic["sentiment"]
                st.badge("Ton plutôt positif" if tone > 0.15 else
                         "Ton plutôt négatif" if tone < -0.15 else "Ton neutre",
                         color="green" if tone > 0.15 else "red" if tone < -0.15 else "gray")
                for item in topic["items"]:
                    when = f"{item['published']:%d/%m %H:%M}" if item["published"] else ""
                    mood = item["sentiment"]
                    dot = ":green[●]" if mood > 0 else ":red[●]" if mood < 0 else ":gray[●]"
                    st.markdown(f"{dot} [{item['title']}]({item['link']})  \n"
                                f":gray[{item['source']} · {when}]")
    else:
        st.info("Aucune actualité récupérée pour le moment.")

st.caption(
    "Ces recommandations reposent sur des règles chiffrées, des cours passés et une "
    "lecture automatique de l'actualité. Elles ne constituent pas un conseil en "
    "investissement et ne garantissent aucun rendement : vous restez seul décisionnaire."
)
