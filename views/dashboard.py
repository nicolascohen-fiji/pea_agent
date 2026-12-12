from datetime import date

import pandas as pd
import streamlit as st

import database
import services
import ui

snap = services.load_snapshot()

if snap.empty:
    st.info(
        "Bienvenue ! Commencez par importer vos positions BoursoBank ou "
        "saisir votre solde espèces.",
        icon=":material/waving_hand:",
    )
    st.page_link("views/settings.py", label="Aller aux réglages",
                 icon=":material/settings:")
    st.stop()

context = snap.context
targets = context["targets"]
free_cash = snap.cash - snap.reserved
market_value = snap.total_value - snap.cash

with st.container(horizontal=True, vertical_alignment="center",
                  horizontal_alignment="distribute"):
    st.caption(
        f"Cours du {date.today():%d/%m/%Y} · source Yahoo Finance "
        "(léger différé possible)"
    )
    st.button("Actualiser les cours", icon=":material/refresh:",
              on_click=st.cache_data.clear)

if snap.missing:
    st.warning(f"Cours indisponibles pour : {', '.join(snap.missing)}. "
               "Corrigez le symbole dans Réglages.")

# Positions détaillées (utilisées par plusieurs sections)
view = services.positions_view(snap)
cash_rows = [{"Instrument": "Liquidités disponibles", "Rôle": "Cash",
              "Valeur": free_cash, "Poids": free_cash / snap.total_value}]
if snap.reserved:
    cash_rows.append({"Instrument": "Réservé (ordres en attente)", "Rôle": "Cash",
                      "Valeur": snap.reserved, "Poids": snap.reserved / snap.total_value})
full_view = pd.concat([view, pd.DataFrame(cash_rows)], ignore_index=True)
full_view[["Avis", "Ordre associé", "Rôle"]] = full_view[["Avis", "Ordre associé", "Rôle"]].fillna("")

# Bandeau principal : la valeur du PEA et son évolution
history = database.get_snapshots()
has_history = len(history) >= 3
donut_data = full_view[full_view["Valeur"] > 0].copy()
donut_data["Valeur"] = donut_data["Valeur"].round(2)

with st.container(border=True):
    left, right = st.columns([1.1, 1.7], vertical_alignment="center")
    with left:
        st.caption("VALEUR DU PEA")
        st.markdown(f"# {ui.eur(snap.total_value)}")
        ui.trend_badge(
            snap.performance,
            f"{ui.eur(snap.performance, signed=True)} · "
            f"{ui.pct(snap.performance_pct, signed=True)} depuis le début",
        )
        st.caption(f"Titres {ui.eur(market_value)} · Liquidités {ui.eur(snap.cash)}")
    with right:
        if has_history:
            ui.area_line(history, "snapshot_date", "total_value",
                         "Évolution de la valeur totale du PEA au fil des jours")
        else:
            ui.donut(donut_data, "Instrument", "Valeur",
                     "Répartition de la valeur du PEA entre vos titres et vos liquidités",
                     center_title=ui.eur(snap.total_value, 0), center_caption="PEA")

invested_cost = snap.table["invested"].sum() if not snap.table.empty else 0
invested_now = snap.total_value - snap.cash
with st.container(horizontal=True):
    st.metric(
        "Plus-value latente", ui.eur(snap.gain, signed=True),
        ui.pct(snap.gain / invested_cost, signed=True) if invested_cost else None,
        border=True, help="Gain sur les titres détenus, par rapport à leur prix de revient.",
    )
    st.metric(
        "Liquidités disponibles", ui.eur(free_cash),
        f"{ui.eur(snap.reserved)} réservés par vos ordres" if snap.reserved else None,
        delta_color="off", border=True,
    )
    adjusted = targets["climate_level"] != "neutre"
    st.metric(
        "Investi en actions", ui.pct(invested_now / snap.total_value, 0),
        f"cible {ui.pct(targets['equity'], 0)}"
        + (f" (climat {targets['climate_level']})" if adjusted else " selon votre profil"),
        delta_color="off", border=True,
    )

# Argent investi et rentabilité
ui.section("Argent investi et rentabilité", "savings", "green",
           "Ce que vous avez versé sur le PEA, ce qu'il vaut aujourd'hui et ce qu'il a rapporté.")
deposits = snap.transactions[snap.transactions["type_operation"] == "VERSEMENT"] \
    if not snap.transactions.empty else snap.transactions
first_deposit = (date.fromisoformat(str(deposits["operation_date"].min())[:10])
                 if not deposits.empty else None)
held_days = (date.today() - first_deposit).days if first_deposit else 0
paid_in = snap.net_contributions
with st.container(horizontal=True):
    st.metric("Versé sur le PEA", ui.eur(paid_in),
              f"depuis le {first_deposit:%d/%m/%Y}" if first_deposit else None,
              delta_color="off", border=True,
              help="Versements moins retraits enregistrés dans l'application.")
    st.metric("Valeur actuelle", ui.eur(snap.total_value),
              f"titres {ui.eur(market_value, 0)} · liquidités {ui.eur(snap.cash, 0)}",
              delta_color="off", border=True)
    st.metric("Gain ou perte", ui.eur(snap.performance, signed=True),
              ui.pct(snap.performance_pct, signed=True) if paid_in > 0 else None,
              border=True, help="Valeur actuelle moins le total versé.")
    if paid_in > 0 and held_days >= 90:
        annual = (snap.total_value / paid_in) ** (365 / held_days) - 1
        st.metric("Rentabilité annualisée", ui.pct(annual, signed=True),
                  f"sur {held_days} jours", delta_color="off", border=True,
                  help="Estimation simple qui suppose que tout a été versé au premier jour.")
    else:
        st.metric("Rentabilité annualisée", "n.c.", "disponible après 3 mois",
                  delta_color="off", border=True,
                  help="Sur une période courte, une rentabilité annualisée serait trompeuse.")
if paid_in > 0:
    st.caption(
        f"Sur {ui.eur(paid_in)} versés : {ui.eur(invested_cost)} sont investis en titres "
        f"(prix de revient, valeur actuelle {ui.eur(market_value)}) et "
        f"{ui.eur(snap.cash)} restent en liquidités"
        + (f", dont {ui.eur(snap.reserved)} réservés par vos ordres en attente."
           if snap.reserved else ".")
    )

# Actions à mener
ui.section("À faire", "checklist", "orange")
st.markdown(f"**{services.plan_summary(snap.plan)}**")
st.page_link("views/recommandations.py", icon=":material/lightbulb:",
             label="Voir l'analyse du marché et comment investir mes liquidités")

todo = services.todo_actions(snap.plan)
if not todo:
    st.success("Aucun ordre à passer aujourd'hui.", icon=":material/check_circle:")
for action in todo:
    ui.action_card(action)

notes = services.info_actions(snap.plan)
upcoming = services.upcoming_actions(snap.plan)
if upcoming:
    st.markdown("**Ordres à passer plus tard**")
    for action in upcoming:
        ui.action_card(action, interactive=False, with_contents=False)

if notes or snap.alerts:
    with st.expander(f"À savoir ({len(notes) + len(snap.alerts)})",
                     icon=":material/info:"):
        for item in notes:
            if item.existing_order:
                ui.action_card(item, interactive=False)
            else:
                st.markdown(f"**{ui.fr(item.title)}**  \n{ui.fr(item.detail)}")
        for item in snap.alerts:
            st.markdown(f"**{ui.fr(item.title)}**  \n{ui.fr(item.detail)}")

# Positions
ui.section("Mes positions", "account_balance_wallet", "blue",
           "Vert : plus-value ou progression. Rouge : moins-value ou recul. L'intensité "
           "de la couleur augmente avec l'écart.")

held_lines = view[view["Quantité"] > 0]
if not held_lines.empty:
    with st.container(horizontal=True):
        for _, line in held_lines.iterrows():
            st.metric(
                ui.short_name(line["Instrument"]), ui.eur(line["Valeur"]),
                f"{ui.eur(line['Gain (€)'], signed=True)} · "
                f"{ui.pct(line['Gain (%)'], signed=True)}",
                border=True,
                help=f"{line['Quantité']:g} titres, prix de revient {line['PRU']:.3f} €, "
                     f"cours {line['Cours']:.3f} €.",
            )


def text_of(series, formatter):
    return series.map(lambda v: "" if pd.isna(v) else formatter(v))


# Texte formaté à la française + couleurs calculées sur les valeurs numériques
text_view = full_view.copy()
for column, formatter in {
    "Valeur": ui.eur, "Gain (€)": lambda v: ui.eur(v, signed=True),
    "Gain (%)": lambda v: ui.pct(v, signed=True), "3 mois": lambda v: ui.pct(v, signed=True),
    "Poids": lambda v: ui.pct(v, 0), "Quantité": lambda v: f"{v:g}",
    "En attente": lambda v: f"{v:g}" if v else "",
    "PRU": lambda v: f"{v:,.3f}\u202f€".replace(".", ","),
    "Cours": lambda v: f"{v:,.3f}\u202f€".replace(".", ","),
}.items():
    text_view[column] = text_of(full_view[column], formatter)

colors = pd.DataFrame("", index=full_view.index, columns=full_view.columns)
colors["Gain (%)"] = full_view["Gain (%)"].map(ui.performance_style)
colors["Gain (€)"] = colors["Gain (%)"]
colors["3 mois"] = full_view["3 mois"].map(ui.performance_style)
colors["Avis"] = full_view["Avis"].map(ui.advice_style)
styled = text_view.style.apply(lambda _: colors, axis=None)

st.dataframe(
    styled,
    hide_index=True,
    column_order=["Instrument", "Rôle", "Valeur", "Poids", "Gain (€)", "Gain (%)",
                  "3 mois", "Avis", "Ordre associé", "Quantité", "En attente", "PRU",
                  "Cours", "Tendance 3 mois"],
    column_config={
        "Instrument": st.column_config.TextColumn(width="large", pinned=True),
        "Rôle": st.column_config.TextColumn(width="small"),
        "Avis": st.column_config.TextColumn(width="medium"),
        "Ordre associé": st.column_config.TextColumn(width="medium"),
        "En attente": st.column_config.Column(
            width="small", help="Quantité des ordres d'achat pas encore exécutés."),
        "PRU": st.column_config.Column(width="small", help="Prix de revient unitaire."),
        "3 mois": st.column_config.Column(
            width="small", help="Évolution du cours sur les 3 derniers mois."),
        "Tendance 3 mois": st.column_config.LineChartColumn(width="small"),
    },
    alt="Vos positions avec valeur, gain coloré en vert ou rouge, avis de l'outil "
        "et ordre associé",
)

# Allocation
ui.section("Allocation", "donut_large", "violet",
           "Votre portefeuille une fois les ordres en attente exécutés, face à la cible "
           "de votre profil.")
if has_history:
    pie, targets_col = st.columns([1, 1.2], vertical_alignment="center")
    with pie:
        ui.donut(donut_data, "Instrument", "Valeur",
                 "Répartition de la valeur du PEA entre vos titres et vos liquidités",
                 center_title=ui.eur(snap.total_value, 0), center_caption="PEA")
else:
    targets_col = st.container()

with targets_col:
    base = targets["base"]
    ui.target_row("Cœur", context["core_w"], targets["core"], base["core"])
    ui.target_row("Satellites", context["sat_w"], targets["satellite"], base["satellite"])
    ui.target_row("Liquidités", context["cash_w"], targets["cash"], base["cash"])
    st.caption("La barre se remplit jusqu'à la cible : pleine = objectif atteint.")

st.caption(
    "Les recommandations reposent sur des règles chiffrées et ne constituent pas "
    "un conseil en investissement. Aucun rendement n'est garanti : vous passez "
    "vos ordres vous-même chez votre courtier."
)
