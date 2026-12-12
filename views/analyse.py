import pandas as pd
import streamlit as st

import database
import services
import tracking
import ui

snap = services.load_snapshot()
if snap.empty:
    st.info("Importez vos positions pour lancer l'analyse.", icon=":material/info:")
    st.stop()

context = snap.context

ui.section("Cours comparés", "show_chart", "blue")
if snap.histories:
    names = {p["isin"]: p["name"] for p in snap.positions}
    names.update({o["isin"]: o["name"] for o in snap.pending})
    series = pd.concat(
        {names[isin]: close / close.iloc[0] * 100
         for isin, close in snap.histories.items()},
        axis=1, sort=True,
    )
    ui.lines(series.rename_axis("Date").reset_index(), "Date",
             "Évolution comparée de vos titres, base 100 au début de la période")
else:
    st.info("Aucun historique de cours disponible.")

ui.section("Niveaux de suivi", "flag", "orange")
if context["levels"] is not None and not context["levels"].empty:
    st.dataframe(
        context["levels"], hide_index=True,
        column_config={
            col: st.column_config.NumberColumn(format="%.3f €")
            for col in context["levels"].columns if col not in ("Instrument", "Rôle")
        },
        alt="Supports, résistances, moyennes mobiles et seuils de réévaluation par titre",
    )
    st.caption(
        "Seuil de réévaluation : le plus bas de PRU -12 % et de la moyenne mobile "
        "200 jours (satellites). Objectif partiel : PRU +25 % (vendre un tiers)."
    )

ui.section("Indicateurs par titre", "monitoring", "violet")
rows = []
for _, p in snap.table.iterrows():
    m = snap.metrics.get(p["isin"], {})
    rows.append({
        "Instrument": p["name"], "1 mois": m.get("ret_1m"), "3 mois": m.get("ret_3m"),
        "1 an": m.get("ret_1y"), "Volatilité": m.get("volatility"),
        "Repli max": m.get("max_drawdown"), "Vs plus haut": m.get("from_high"),
        "RSI": m.get("rsi"),
    })
pct_col = st.column_config.NumberColumn(format="percent")
st.dataframe(
    pd.DataFrame(rows), hide_index=True,
    column_config={
        "1 mois": pct_col, "3 mois": pct_col, "1 an": pct_col,
        "Volatilité": pct_col, "Repli max": pct_col, "Vs plus haut": pct_col,
        "RSI": st.column_config.NumberColumn(
            format="%.0f", help="Au-dessus de 70 : suracheté. En dessous de 30 : survendu."),
    },
    alt="Rendements, volatilité et RSI de chaque titre détenu",
)

ui.section(
    "Suivi des recommandations passées", "fact_check", "green",
    "L'outil se juge sur ses résultats : chaque recommandation chiffrée est comparée à ce qui "
    "s'est passé ensuite, 5 et 20 séances plus tard, et au marché (votre ETF cœur). Le "
    "suivi se construit au fil des jours d'utilisation.",
)
log = database.get_recommendation_log()
tracked = tracking.first_emissions(log)

if tracked.empty:
    st.info("Aucune recommandation chiffrée enregistrée pour l'instant. Elles seront suivies "
            "à partir de la prochaine analyse.", icon=":material/hourglass_top:")
else:
    followed_isins = sorted(set(tracked["isin"]))
    followed, _ = services.load_histories([{"isin": isin} for isin in followed_isins])
    core_rows = snap.context["proforma"][snap.context["proforma"]["role"] == "core"]
    benchmark = (snap.histories.get(core_rows.sort_values("value", ascending=False)
                                    .iloc[0]["isin"]) if len(core_rows) else None)

    evaluated = tracking.evaluate(log, followed, benchmark)
    summary = tracking.summarize(evaluated)

    st.markdown(f"**{len(tracked)} recommandation(s) suivie(s)** depuis le "
                f"{pd.Timestamp(tracked['run_date'].min()):%d/%m/%Y}.")
    if summary.empty:
        first_date = tracking.first_evaluation_date(log)
        st.info(f"Première évaluation possible à partir du {first_date:%d/%m/%Y} "
                f"({tracking.HORIZONS[0]} séances après la première recommandation).",
                icon=":material/hourglass_top:")
    else:
        pct_col = st.column_config.NumberColumn(format="percent")
        st.dataframe(
            summary, hide_index=True,
            column_config={
                "Taux de réussite": pct_col, "Rendement moyen dans le sens": pct_col,
                "Écart moyen vs marché": pct_col,
                "Horizon": st.column_config.NumberColumn(format="%d séances"),
            },
            alt="Taux de réussite des recommandations passées par horizon et type d'action",
        )
        st.caption("Réussite : le titre a évolué dans le sens recommandé (hausse après un achat, "
                   "baisse après un allègement). Écart vs marché : positif si la "
                   "recommandation a fait mieux que votre ETF cœur. Un petit nombre de "
                   "recommandations ne prouve rien : jugez sur la durée.")

    if not evaluated.empty:
        pct_col = st.column_config.NumberColumn(format="percent")
        with st.expander("Détail de chaque recommandation suivie", icon=":material/list:"):
            st.dataframe(
                evaluated, hide_index=True,
                column_config={
                    "Rendement du titre": pct_col, "Rendement du marché": pct_col,
                    "Écart vs marché": pct_col,
                    "Cours de référence": st.column_config.NumberColumn(format="%.3f €"),
                    "Horizon": st.column_config.NumberColumn(format="%d séances"),
                },
                alt="Résultat de chaque recommandation chiffrée à 5 et 20 séances",
            )

with st.expander("Historique complet des recommandations", icon=":material/history:"):
    history = database.get_recommendation_history()
    st.dataframe(
        history.rename(columns={"run_date": "Date", "priority": "Priorité",
                                "action": "Action", "title": "Titre", "detail": "Détail"}),
        hide_index=True,
        alt="Recommandations émises les jours précédents",
    )
