import os
import shutil

import streamlit as st

import access

# Le bouton « Deploy » de Streamlit appelle git : on le rend visible même si le terminal
# a été ouvert avant l'installation de Git.
if shutil.which("git") is None:
    for folder in (r"C:\Program Files\Git\cmd", r"C:\Program Files (x86)\Git\cmd"):
        if os.path.isdir(folder):
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
            break

st.set_page_config(
    page_title="PEA Assistant",
    page_icon=":material/monitoring:",
    layout="wide",
)

access.require_login()

page = st.navigation(
    [
        st.Page(
            "views/dashboard.py", title="Tableau de bord",
            icon=":material/dashboard:", default=True,
            help="Vos positions, la valeur du PEA et les ordres à passer aujourd'hui.",
        ),
        st.Page(
            "views/recommandations.py", title="Recommandations",
            icon=":material/lightbulb:",
            help="Analyse du marché et de l'actualité à chaque lancement, plan d'emploi "
                 "de vos liquidités et ETF éligibles PEA classés.",
        ),
        st.Page(
            "views/orders.py", title="Ordres",
            icon=":material/receipt_long:",
            help="Ordres en attente chez le courtier, saisie des exécutions et "
                 "historique des opérations.",
        ),
        st.Page(
            "views/analyse.py", title="Analyse",
            icon=":material/query_stats:",
            help="Cours comparés, niveaux de suivi, indicateurs par titre et suivi des "
                 "recommandations passées.",
        ),
        st.Page(
            "views/settings.py", title="Réglages",
            icon=":material/settings:",
            help="Profil d'investisseur, liquidités, import BoursoBank, positions "
                 "et symboles de cours.",
        ),
    ],
    position="top",
)

st.title(page.title, icon=page.icon)
page.run()
