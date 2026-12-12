"""Composants d'interface réutilisables : texte, cartes, graphiques."""

import re
from datetime import date

import pandas as pd
import streamlit as st

import database
import services
import timing

PRIORITY_STYLE = {
    "haute": ("Prioritaire", "red"),
    "moyenne": ("Recommandé", "orange"),
    "info": ("À savoir", "blue"),
}
VERB_ICON = {
    "ACHETER": ":material/add_shopping_cart:",
    "RENFORCER": ":material/trending_up:",
    "ALLÉGER": ":material/trending_down:",
    "SÉCURISER": ":material/savings:",
    "ATTENDRE": ":material/hourglass_top:",
    "CONSERVER": ":material/check_circle:",
    "DIVERSIFIER": ":material/pie_chart:",
    "SURVEILLER": ":material/visibility:",
    "MODIFIER": ":material/edit:",
    "ANNULER": ":material/cancel:",
}

GOOD, WARN, BAD = "#22C55E", "#FBBF24", "#EF4444"
ACCENT = "59,130,246"

_THOUSANDS = re.compile(r"(\d),(\d{3})(?!\d)")
_DECIMALS = re.compile(r"(\d)\.(\d)")
_ETF_SUFFIX = re.compile(r"\s*(UCITS ETF|ETF|UCITS).*$", re.IGNORECASE)


# --- Texte -------------------------------------------------------------------------

def fr(text):
    """Convertit les nombres d'un texte en format français (1 051 ; 5,85)."""

    for _ in range(2):
        text = _THOUSANDS.sub("\\1\u202f\\2", text)
    return _DECIMALS.sub("\\1,\\2", text)


def eur(amount, decimals=2, signed=False):
    """Montant à la française : 2 495,90 €."""

    text = f"{abs(amount):,.{decimals}f}".replace(",", "\u202f").replace(".", ",")
    sign = "-" if amount < 0 else ("+" if signed else "")
    return f"{sign}{text}\u202f€"


def pct(value, decimals=1, signed=False):
    text = f"{abs(value) * 100:.{decimals}f}".replace(".", ",")
    sign = "-" if value < 0 else ("+" if signed else "")
    return f"{sign}{text}\u202f%"


def short_name(name):
    """Nom d'ETF raccourci pour les cartes (« AMUNDI PEA MONDE MSCI WORLD »)."""

    return _ETF_SUFFIX.sub("", name).strip() or name


def section(title, icon, color="blue", caption=None):
    """Titre de section avec une icône colorée : chaque partie a son identité."""

    st.markdown(f"### :{color}[:material/{icon}:] {title}")
    if caption:
        st.caption(caption)


def trend_badge(value, label=None):
    """Pastille verte ou rouge selon le signe d'une variation."""

    text = label or pct(value, signed=True)
    color = "green" if value > 0 else "red" if value < 0 else "gray"
    icon = ":material/arrow_upward:" if value > 0 else (
        ":material/arrow_downward:" if value < 0 else ":material/remove:")
    st.badge(text, icon=icon, color=color)


# --- Couleurs des tableaux --------------------------------------------------------

_GREEN, _RED = "34,197,94", "239,68,68"
_ADVICE_COLORS = {
    "Renforcer": "59,130,246", "Renforcer bientôt": "59,130,246",
    "Alléger": "249,115,22", "Annuler l'ordre": _RED, "Modifier l'ordre": "234,179,8",
    "Ordre en cours": "148,163,184",
}


def performance_style(value, saturation=0.10):
    """Fond vert (gain) ou rouge (perte), d'autant plus intense que l'écart est grand."""

    if value is None or pd.isna(value) or value == 0:
        return ""
    rgb = _GREEN if value > 0 else _RED
    alpha = 0.14 + 0.36 * min(abs(value) / saturation, 1)
    return f"background-color: rgba({rgb},{alpha:.2f}); font-weight: 600"


def advice_style(value):
    rgb = _ADVICE_COLORS.get(value)
    return f"background-color: rgba({rgb},0.22); font-weight: 600" if rgb else ""


# --- Cartes de recommandation -------------------------------------------------------

def order_table(ticket):
    rows = timing.order_sheet(ticket, date.today())
    st.table(pd.DataFrame(rows, columns=["Champ", "À saisir"]).set_index("Champ"))


def pending_order_table(order):
    """Les valeurs de l'ordre déjà passé chez le courtier."""

    rows = timing.pending_sheet(order)
    st.table(pd.DataFrame(rows, columns=["Champ", "Ordre en place"]).set_index("Champ"))


def _order_block(action):
    ticket = action.ticket
    if action.existing_order:
        st.markdown("**Ordre actuellement en attente chez BoursoBank**")
        pending_order_table(action.existing_order)
    if ticket:
        planned = ticket.get("planned")
        st.markdown("**Ordre prévu (indicatif)**" if planned
                    else "**Nouvel ordre à saisir à la place**" if action.existing_order
                    else "**L'ordre à passer chez BoursoBank**")
        order_table(ticket)
        if planned:
            st.caption(f"À passer {ticket['when']}. Recalculez la quantité et la "
                       "limite avec les cours du jour.")
    elif action.no_order:
        st.markdown(f":material/block: **Aucun ordre à passer maintenant.** {fr(action.no_order)}")


def etf_contents(isin, expanded=False):
    """Les actions que contient un ETF (principales lignes publiées par l'émetteur)."""

    data = services.load_holdings(isin)
    with st.expander("Les actions que contient cet ETF", icon=":material/account_tree:",
                     expanded=expanded):
        if not data:
            st.caption(
                "La composition n'est pas disponible automatiquement pour cet ETF. "
                f"Consultez sa fiche : [justETF](https://www.justetf.com/fr/etf-profile.html?isin={isin})."
            )
            return

        facts = [f"{data['count']:,} valeurs".replace(",", "\u202f")] if data["count"] else []
        facts.append(f"10 premières lignes : {pct(data['top_share'], 0)}")
        if data["as_of"]:
            facts.append(f"données au {data['as_of']:%d/%m/%Y}")
        st.caption(" · ".join(facts))

        chart = pd.DataFrame({
            "Ligne": [h["name"] for h in data["holdings"]],
            "Poids": [round(h["weight"] * 100, 2) for h in data["holdings"]],
        })
        ranked_bars(chart, "Ligne", "Poids",
                    "Principales lignes de l'ETF avec leur poids en pourcentage",
                    vmin=0, vmax=float(chart["Poids"].max()), fmt="%.1f %%",
                    colors=("#93C5FD", "#2563EB"), row_height=20, font_size=11)
        st.caption(f"Indice suivi, d'après la [fiche mensuelle de l'émetteur]({data['source']}). "
                   "Information, pas un conseil d'achat de ces titres.")


def action_card(action, interactive=True, with_contents=True):
    """Carte d'une recommandation : motifs, ordre à saisir, contenu de l'ETF, boutons."""

    label, color = PRIORITY_STYLE[action.priority]
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"{VERB_ICON.get(action.verb, '')} **{fr(action.title)}**")
            st.badge(label, color=color)

        st.write(fr(action.detail))

        if action.drivers:
            st.markdown("**Ce qui motive cette recommandation**")
            st.markdown("\n".join(f"- {fr(driver)}" for driver in action.drivers))

        _order_block(action)

        if with_contents and action.isin and action.ticket and action.ticket["side"] == "ACHAT":
            etf_contents(action.isin)

        if action.invalidation:
            with st.expander("Et si le marché tourne mal ?"):
                st.write(fr(action.invalidation))

        if not interactive:
            return

        if action.verb == "ANNULER" and action.order_ref:
            st.caption("Annulez l'ordre chez votre courtier, puis retirez-le ici.")
            st.button("Retirer l'ordre", icon=":material/cancel:",
                      key=f"cancel-{action.key}", on_click=services.cancel_order,
                      args=(action.order_ref,))
        elif action.verb == "MODIFIER" and action.order_ref and action.ticket:
            st.caption("Remplacez l'ordre chez votre courtier, puis enregistrez-le ici.")
            st.button("J'ai remplacé l'ordre", icon=":material/edit:", type="primary",
                      key=f"replace-{action.key}", on_click=services.replace_order,
                      args=(action.order_ref, action))
        elif action.ticket and not action.order_ref and not action.ticket.get("planned"):
            st.caption("Étape 1 : passez l'ordre chez votre courtier · "
                       "Étape 2 : enregistrez-le ici pour suivre son exécution.")
            st.button("J'ai passé cet ordre", icon=":material/check:", type="primary",
                      key=f"register-{action.key}", on_click=services.register_order,
                      args=(action,))


def _reason_chips(idea):
    """Raisons d'une idée sous forme de pastilles colorées (plus lisibles qu'une liste)."""

    chips = []
    trend = idea["trend_score"]
    if trend == 1.0:
        chips.append(("Tendance haussière", "green"))
    elif trend == 0.0:
        chips.append(("Tendance baissière", "red"))
    if pd.notna(idea["ret_3m"]):
        chips.append((f"{pct(idea['ret_3m'], signed=True)} sur 3 mois",
                      "green" if idea["ret_3m"] > 0 else "red"))
    if idea["sentiment"] > 0.15:
        chips.append(("Actualité positive", "green"))
    elif idea["sentiment"] < -0.15:
        chips.append(("Actualité négative", "red"))
    if pd.notna(idea["corr"]):
        if idea["corr"] < 0.6:
            chips.append(("Diversifie bien", "blue"))
        elif idea["corr"] > 0.85:
            chips.append(("Peu diversifiant", "orange"))
    if pd.notna(idea.get("similarity")) and idea["similarity"] < 0.5:
        chips.append(("Nouvelles zones ou secteurs", "blue"))
    if idea["rsi"] > 70:
        chips.append((f"Suracheté (RSI {idea['rsi']:.0f})", "orange"))
    if idea["fee"] <= 0.25:
        chips.append((f"Frais bas ({idea['fee']:.2f} %)".replace(".", ","), "green"))
    return chips


def aside_button(action, aside=True):
    """Bouton pour garder une optimisation ou la mettre de côté (et inversement)."""

    if aside:
        label, icon, help_text = ("Mettre de côté", ":material/bookmark_remove:",
                                  "Masque cette piste ; vous pourrez la reprendre plus bas.")
    else:
        label, icon, help_text = ("Reprendre", ":material/undo:",
                                  "Remet cette piste dans les optimisations proposées.")
    st.button(label, icon=icon, help=help_text, key=f"aside-{action.key}",
              on_click=database.set_aside, args=(action.key, aside))


def set_aside_row(action):
    """Ligne d'une optimisation mise de côté, avec le bouton pour la reprendre."""

    with st.container(border=True, horizontal=True, vertical_alignment="center"):
        with st.container(width="stretch"):
            st.markdown(f"**{fr(action.title)}**")
            st.caption(fr(action.detail))
        aside_button(action, aside=False)


def placed_order_button(action):
    """Bouton « J'ai passé cet ordre » : valeurs réellement saisies, puis enregistrement."""

    ticket = action.ticket
    with st.popover("J'ai passé cet ordre", icon=":material/check:",
                    help="Enregistre l'ordre dans « Ordres en attente »."):
        st.caption("Indiquez les valeurs saisies chez BoursoBank.")
        qty = st.number_input("Quantité", min_value=1, value=int(ticket["qty"]), step=1,
                              key=f"placed-qty-{action.key}")
        limit = st.number_input("Prix limite (€)", min_value=0.0001,
                                value=float(ticket["limit"]), step=0.01, format="%.3f",
                                key=f"placed-limit-{action.key}")
        st.button("Enregistrer l'ordre", type="primary", key=f"placed-{action.key}",
                  on_click=services.register_order, args=(action, qty, limit))


def idea_card(idea, action):
    """Carte d'une idée d'ETF : chiffres clés, pourquoi, contenu et ordre prévu."""

    score = idea["score"]
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{short_name(idea['name'])}**")
            st.badge(f"Score {score:.0f}/100", icon=":material/star:",
                     color="green" if score >= 75 else "orange" if score >= 60 else "gray")
            st.badge(idea["category"], color="gray")

        with st.container(horizontal=True):
            st.metric("Cours", f"{idea['price']:,.2f}\u202f€".replace(",", "\u202f")
                      .replace(".", ","))
            st.metric("3 mois", pct(idea["ret_3m"], signed=True),
                      chart_data=idea["spark"], chart_type="line")
            st.metric("Frais par an", f"{idea['fee']:.2f}\u202f%".replace(".", ","))
            st.metric("Corrélation avec votre PEA",
                      f"{idea['corr']:.2f}".replace(".", ",") if pd.notna(idea["corr"]) else "n.c.",
                      help="Plus elle est basse, plus l'ETF diversifie votre portefeuille.")

        chips = _reason_chips(idea)
        if chips:
            st.markdown("**Pourquoi cette idée**  \n"
                        + " ".join(f":{color}-badge[{text}]" for text, color in chips))

        etf_contents(idea["isin"], expanded=True)

        if action.ticket:
            with st.expander("Ordre prévu (indicatif)", icon=":material/receipt_long:",
                             expanded=True):
                order_table(action.ticket)
                st.caption(f"À passer {action.ticket['when']}. Recalculez la quantité et "
                           "la limite avec les cours du jour.")
        if action.no_order:
            st.caption(f":material/block: {fr(action.no_order)}")
        with st.container(horizontal=True):
            if action.ticket:
                placed_order_button(action)
            aside_button(action)


def compact_card(action, icon, color):
    """Carte légère pour une alerte ou une économie : titre, résumé, détails repliés."""

    with st.container(border=True):
        st.markdown(f":{color}[{icon}] **{fr(action.title)}**")
        st.write(fr(action.detail))
        with st.expander("Détails et chiffres"):
            if action.drivers:
                st.markdown("\n".join(f"- {fr(driver)}" for driver in action.drivers))
            if action.no_order:
                st.markdown(f":material/block: {fr(action.no_order)}")
        aside_button(action)


def target_row(label, actual, target, reference=None):
    """Ligne « réel vs cible » : une barre de progression vers la cible."""

    name, bar, note = st.columns([1.3, 3, 1.5], vertical_alignment="center")
    name.markdown(f"**{label}**")
    ratio = min(actual / target, 1.0) if target else 0.0
    bar.progress(ratio, text=f"{pct(actual, 0)} aujourd'hui, cible {pct(target, 0)}")
    if reference is not None and abs(reference - target) > 0.005:
        note.caption(f"référence du profil : {pct(reference, 0)}")


# --- Graphiques (ECharts, couleurs du thème) ---------------------------------------

def donut(df, name, value, alt, center_title=None, center_caption=None):
    """Anneau de répartition, avec un total au centre."""

    data = df[[name, value]].copy()
    data[name] = data[name].map(lambda n: short_name(n)[:30])
    option = {
        "tooltip": {"trigger": "item", "valueFormatter": "%,.0f €"},
        "legend": {"type": "scroll", "bottom": 0, "icon": "circle"},
        "dataset": {"source": data},
        "series": [{
            "type": "pie",
            "radius": ["54%", "76%"],
            "center": ["50%", "42%"],
            "padAngle": 3,
            "itemStyle": {"borderRadius": 8},
            "label": {"show": False},
            "emphasis": {"label": {"show": True, "fontWeight": "bold", "formatter": "{d}%"}},
            "encode": {"itemName": name, "value": value},
        }],
    }
    if center_title:
        option["title"] = {
            "text": center_title, "subtext": center_caption or "",
            "left": "50%", "top": "33%", "textAlign": "center",
            "textStyle": {"fontSize": 20, "fontWeight": 700},
        }
    st.echarts_chart(option, height=300, alt=alt)


def area_line(df, x, y, alt, height=260):
    """Courbe lissée avec aire en dégradé (évolution d'une valeur)."""

    data = df.copy()
    data[x] = pd.to_datetime(data[x]).dt.strftime("%Y-%m-%d")
    fade = {"type": "linear", "x": 0, "y": 0, "x2": 0, "y2": 1, "colorStops": [
        {"offset": 0, "color": f"rgba({ACCENT},0.38)"},
        {"offset": 1, "color": f"rgba({ACCENT},0.02)"},
    ]}
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis", "valueFormatter": "%,.2f €"},
            "grid": {"left": 8, "right": 12, "top": 12, "bottom": 6, "containLabel": True},
            "dataset": {"source": data},
            "xAxis": {"type": "time", "boundaryGap": False},
            "yAxis": {"scale": True, "splitNumber": 3},
            "series": [{
                "type": "line", "smooth": True, "showSymbol": False,
                "lineStyle": {"width": 3}, "areaStyle": {"color": fade},
                "encode": {"x": x, "y": y},
            }],
        },
        height=height, alt=alt,
    )


def ranked_bars(df, label, value, alt, vmin, vmax, fmt="%.0f",
                colors=(BAD, WARN, GOOD), row_height=30, font_size=None):
    """Barres horizontales colorées selon la valeur (rouge, jaune, vert)."""

    ordered = df.iloc[::-1].reset_index(drop=True)
    text = {"fontSize": font_size} if font_size else {}
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"},
                        "valueFormatter": fmt},
            "grid": {"left": 4, "right": 44, "top": 2, "bottom": 2, "containLabel": True},
            "dataset": {"source": ordered},
            "xAxis": {"type": "value", "show": False, "min": min(vmin, 0)},
            "yAxis": {"type": "category", "axisTick": {"show": False},
                      "axisLabel": text},
            "visualMap": {"show": False, "dimension": list(ordered.columns).index(value),
                          "min": vmin, "max": vmax, "inRange": {"color": list(colors)}},
            "series": [{
                "type": "bar", "barWidth": "62%",
                "label": {"show": True, "position": "right", "formatter": fmt, **text},
                "encode": {"x": value, "y": label},
            }],
        },
        height=int(24 + row_height * len(df)), alt=alt,
    )


def gauge(score, caption, alt):
    """Jauge de 0 à 100 : rouge (prudent), jaune (neutre), vert (favorable)."""

    st.echarts_chart(
        {
            "series": [{
                "type": "gauge", "min": 0, "max": 100,
                "startAngle": 200, "endAngle": -20, "radius": "92%",
                "axisLine": {"lineStyle": {"width": 18,
                                           "color": [[0.4, BAD], [0.65, WARN], [1, GOOD]]}},
                "pointer": {"width": 6, "length": "58%"},
                "anchor": {"show": True, "size": 10},
                "axisTick": {"show": False}, "splitLine": {"show": False},
                "axisLabel": {"show": False},
                "title": {"offsetCenter": [0, "74%"], "fontSize": 14},
                "detail": {"offsetCenter": [0, "46%"], "fontSize": 28,
                           "fontWeight": 700, "formatter": "{value}"},
                "data": [{"value": round(float(score)), "name": caption}],
            }],
        },
        height=250, alt=alt,
    )


def lines(df, date_column, alt):
    """Courbes comparées lissées (colonne de dates + une colonne par titre)."""

    df = df.copy()
    df[date_column] = pd.to_datetime(df[date_column]).dt.strftime("%Y-%m-%d")
    columns = [c for c in df.columns if c != date_column]
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis", "valueFormatter": "%.1f"},
            "legend": {"top": 0, "icon": "roundRect"},
            "grid": {"top": 70, "bottom": 70, "left": 8, "right": 16, "containLabel": True},
            "dataset": {"source": df},
            "xAxis": {"type": "time", "boundaryGap": False},
            "yAxis": {"scale": True, "name": "Base 100"},
            "dataZoom": [{"type": "inside"}, {"type": "slider", "bottom": 10}],
            "series": [
                {"type": "line", "smooth": True, "showSymbol": False, "name": column,
                 "lineStyle": {"width": 2.5}, "emphasis": {"focus": "series"},
                 "encode": {"x": date_column, "y": column}}
                for column in columns
            ],
        },
        height=420, alt=alt,
    )
