from datetime import date

import pandas as pd
import streamlit as st

import access
import database
import strategy

database.init_db()

tab_profile, tab_cash, tab_import, tab_positions, tab_symbols, tab_backup = st.tabs([
    "Mon profil", "Liquidités", "Importer BoursoBank", "Positions", "Symboles de cours",
    "Sauvegarde et compte",
])

with tab_profile:
    stored = strategy.Profile.from_stored(database.get_profile())
    st.caption(
        "Ces choix déterminent l'allocation cible, la taille des ordres proposés "
        "et le niveau de risque accepté."
    )
    with st.form("profile_form"):
        risk = st.selectbox(
            "Baisse maximale que j'accepte de supporter", list(strategy.RISK_TOLERANCE),
            index=list(strategy.RISK_TOLERANCE).index(stored.risk),
            format_func=lambda r: f"{r} (-{strategy.RISK_TOLERANCE[r]:.0%})",
        )
        horizon = st.selectbox(
            "Horizon de placement", list(strategy.HORIZON_FACTOR),
            index=list(strategy.HORIZON_FACTOR).index(stored.horizon),
        )
        style = st.selectbox(
            "Style de gestion", list(strategy.STYLES),
            index=list(strategy.STYLES).index(stored.style),
        )
        monthly = st.number_input("Versement mensuel prévu (€)", min_value=0.0,
                                  step=50.0, value=float(stored.monthly))
        if st.form_submit_button("Enregistrer mon profil", type="primary"):
            database.save_profile({"risk": risk, "horizon": horizon,
                                   "style": style, "monthly": monthly})
            st.toast("Profil enregistré.", icon=":material/check_circle:")

with tab_cash:
    cash = database.get_cash()
    st.metric("Solde espèces enregistré", f"{cash:,.2f} €", border=True)

    with st.form("deposit_form"):
        st.markdown("**Enregistrer un versement**")
        deposit = st.number_input("Montant versé (€)", min_value=0.0, step=50.0)
        deposit_date = st.date_input("Date du versement", value=date.today())
        if st.form_submit_button("Ajouter le versement", type="primary"):
            before = len(database.get_transactions())
            database.save_transaction(
                operation_date=deposit_date.isoformat(),
                value_date=deposit_date.isoformat(),
                operation="VIREMENT VERSEMENT", value="Versement", isin=None,
                amount=float(deposit),
            )
            if deposit > 0 and len(database.get_transactions()) > before:
                database.set_cash(cash + deposit)
                st.toast("Versement enregistré.", icon=":material/check_circle:")
                st.rerun()
            else:
                st.warning("Montant nul ou versement identique déjà enregistré.")

    with st.form("cash_form"):
        st.markdown("**Corriger le solde espèces**")
        new_cash = st.number_input("Solde espèces actuel (€)", min_value=0.0,
                                   value=float(cash), step=10.0)
        if st.form_submit_button("Corriger le solde"):
            database.set_cash(new_cash)
            st.toast("Solde enregistré.", icon=":material/check_circle:")
            st.rerun()

with tab_import:
    st.caption("Export CSV des positions comptables de votre PEA BoursoBank.")
    uploaded = st.file_uploader("Fichier CSV", type=["csv"], key="boursobank_import")

    if uploaded is not None:
        try:
            uploaded.seek(0)
            import_df = pd.read_csv(uploaded, sep=";", decimal=",", encoding="utf-8-sig")
            required = ["name", "isin", "quantity", "buyingPrice", "lastPrice"]
            missing = [c for c in required if c not in import_df.columns]

            if missing:
                st.error(f"Colonnes manquantes dans le fichier : {missing}")
            elif import_df["isin"].duplicated().any():
                st.error("Le fichier contient des ISIN en double.")
            else:
                import_df = import_df[required].copy()
                for col in ["quantity", "buyingPrice", "lastPrice"]:
                    import_df[col] = pd.to_numeric(import_df[col], errors="raise")

                if (import_df[["quantity", "buyingPrice", "lastPrice"]] <= 0).any().any():
                    st.error("Le fichier contient des valeurs invalides.")
                else:
                    st.dataframe(import_df, hide_index=True,
                                 alt="Positions détectées dans le fichier importé")
                    st.info("L'import met à jour les positions existantes. "
                            "Les liquidités ne sont pas modifiées.")
                    if st.button("Importer les positions", type="primary"):
                        for _, row in import_df.iterrows():
                            database.save_position(
                                isin=str(row["isin"]).strip().upper(),
                                name=str(row["name"]).strip(),
                                quantity=float(row["quantity"]),
                                average_cost=float(row["buyingPrice"]),
                                last_price=float(row["lastPrice"]),
                            )
                        st.success(f"{len(import_df)} position(s) importée(s).")
        except Exception as error:
            st.error(f"Impossible de lire le fichier : {error}")

with tab_positions:
    positions = database.get_positions()

    with st.form("position_form"):
        st.markdown("**Ajouter ou modifier une position**")
        isin = st.text_input("ISIN", placeholder="Ex. FR001400U5Q4").strip().upper()
        name = st.text_input("Nom de l'instrument")
        col1, col2 = st.columns(2)
        quantity = col1.number_input("Quantité détenue", min_value=0.0, step=1.0,
                                     format="%.4f")
        average_cost = col1.number_input("Prix moyen d'achat (€)", min_value=0.0, step=0.01)
        last_price = col2.number_input("Dernier cours connu (€)", min_value=0.0, step=0.01)

        if st.form_submit_button("Enregistrer la position", type="primary"):
            if not isin or not name:
                st.error("L'ISIN et le nom sont obligatoires.")
            elif quantity <= 0 or average_cost <= 0 or last_price <= 0:
                st.error("La quantité et les prix doivent être supérieurs à zéro.")
            else:
                database.save_position(isin, name, quantity, average_cost, last_price)
                st.toast("Position enregistrée.", icon=":material/check_circle:")
                st.rerun()

    if positions:
        with st.container(border=True):
            st.markdown("**Supprimer une position**")
            selected = st.selectbox(
                "Position", [p["isin"] for p in positions],
                format_func=lambda i: next(p["name"] for p in positions if p["isin"] == i),
            )
            if st.button("Supprimer cette position"):
                database.delete_position(selected)
                st.toast("Position supprimée.", icon=":material/delete:")
                st.rerun()

with tab_symbols:
    st.caption(
        "Symbole Yahoo Finance utilisé pour récupérer les cours de chaque ISIN. "
        "Corrigez-le si le cours affiché ne correspond pas à votre ligne."
    )
    lines = {p["isin"]: p["name"] for p in database.get_positions()}
    lines.update({o["isin"]: o["name"] for o in database.get_pending_orders()})

    for isin, name in lines.items():
        current = database.get_ticker(isin) or ""
        col_name, col_input = st.columns([2, 1], vertical_alignment="center")
        col_name.write(f"{name} ({isin})")
        new_symbol = col_input.text_input("Symbole", current, key=f"sym-{isin}",
                                          label_visibility="collapsed")
        if new_symbol.strip() and new_symbol.strip().upper() != current:
            database.set_ticker(isin, new_symbol)
            st.cache_data.clear()
            st.rerun()

with tab_backup:
    st.markdown("**Sauvegarde de vos données**")
    st.caption(
        "Vos positions, ordres, opérations, profil et historique de recommandations sont "
        "dans un seul fichier. Sur un hébergement gratuit (Streamlit Community Cloud), les "
        "fichiers sont effacés à chaque redémarrage : téléchargez une sauvegarde de temps en "
        "temps et restaurez-la après un redéploiement."
    )
    st.download_button(
        "Télécharger une sauvegarde", data=database.export_database(),
        file_name=f"pea-sauvegarde-{date.today():%Y-%m-%d}.db",
        mime="application/octet-stream", icon=":material/download:", type="primary",
    )

    with st.container(border=True):
        st.markdown("**Restaurer une sauvegarde**")
        st.caption("Remplace toutes les données actuelles par celles du fichier.")
        backup = st.file_uploader("Fichier de sauvegarde (.db)", type=["db"],
                                  key="restore_upload")
        confirm = st.checkbox("Je comprends que mes données actuelles seront remplacées")
        if st.button("Restaurer", disabled=backup is None or not confirm):
            try:
                database.restore_database(backup.getvalue())
                st.cache_data.clear()
                st.success("Sauvegarde restaurée.")
            except ValueError as error:
                st.error(str(error))

    if access.auth_enabled():
        with st.container(border=True):
            st.markdown("**Compte**")
            st.write(f"Connecté en tant que {access.user_email() or 'utilisateur'}.")
            st.button("Se déconnecter", icon=":material/logout:", on_click=st.logout)
