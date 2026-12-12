from datetime import date

import streamlit as st

import database
import services
import strategy
import ui

snap = services.load_snapshot()

ui.section("Ordres en attente chez le courtier", "pending_actions", "orange",
           "Quand BoursoBank exécute un ordre, indiquez-le ici : la position, le prix "
           "de revient et vos liquidités sont mis à jour.")

if not snap.pending:
    st.info("Aucun ordre en attente. Les ordres recommandés se trouvent dans "
            "« Tableau de bord ».", icon=":material/inbox:")


def fill_order(reference, execution_date, price):
    try:
        message = database.fill_pending_order(
            reference, execution_date.isoformat(), execution_date.isoformat(), price
        )
        st.toast(message, icon=":material/check_circle:")
    except ValueError as error:
        st.toast(str(error), icon=":material/error:")


for order in snap.pending:
    ref = order["order_ref"]
    close = snap.histories.get(order["isin"])
    market = float(close.iloc[-1]) if close is not None and len(close) else None
    sessions = strategy.sessions_until(order["valid_until"], date.today())
    probability = (
        strategy.fill_probability(order["limit_price"], market,
                                  strategy.daily_vol(close), sessions)
        if market and order["side"] == "ACHAT" else None
    )

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.badge("Achat" if order["side"] == "ACHAT" else "Vente",
                     icon=":material/arrow_downward:" if order["side"] == "ACHAT"
                     else ":material/arrow_upward:",
                     color="green" if order["side"] == "ACHAT" else "red")
            st.markdown(f"**{order['name']}**")
            st.badge(f"valable jusqu'au "
                     f"{date.fromisoformat(order['valid_until']):%d/%m/%Y}"
                     if order["valid_until"] else "sans échéance",
                     icon=":material/schedule:", color="gray")

        with st.container(horizontal=True):
            st.metric("Quantité", f"{order['quantity']:g}", border=True)
            st.metric("Prix limite", f"{order['limit_price']:,.3f}\u202f€"
                      .replace(".", ","), border=True)
            if market:
                gap = market / order["limit_price"] - 1
                st.metric("Dernier cours", f"{market:,.3f}\u202f€".replace(".", ","),
                          f"{ui.pct(gap, signed=True)} vs limite",
                          delta_color="off", border=True)
            st.metric("Montant réservé",
                      ui.eur(order["quantity"] * order["limit_price"]), border=True)

        if probability is not None:
            st.progress(
                min(max(probability, 0.0), 1.0),
                text=f"Chances d'exécution : {ui.pct(probability, 0)} sur {sessions} séance(s) "
                     "(estimation d'après la volatilité récente)",
            )

        with st.expander("Détail de l'ordre chez BoursoBank", icon=":material/receipt_long:",
                         expanded=True):
            ui.pending_order_table(order)

        with st.container(horizontal=True):
            with st.popover("Marquer comme exécuté", icon=":material/check:"):
                price = st.number_input(
                    "Prix d'exécution (€)", min_value=0.0001,
                    value=float(order["limit_price"]), step=0.01, format="%.4f",
                    key=f"price-{ref}",
                )
                execution_date = st.date_input("Date d'exécution", key=f"date-{ref}")
                st.button("Confirmer l'exécution", type="primary",
                          key=f"confirm-{ref}", on_click=fill_order,
                          args=(ref, execution_date, price))
            st.button("Annuler l'ordre", icon=":material/cancel:",
                      key=f"cancel-{ref}", on_click=services.cancel_order, args=(ref,))

ui.section("Enregistrer une opération déjà exécutée", "edit_note", "blue")
with st.expander("Saisir un achat ou une vente", icon=":material/edit_note:"):
    with st.form("trade_form"):
        col1, col2 = st.columns(2)
        with col1:
            side = st.segmented_control("Sens", ["ACHAT", "VENTE"], default="ACHAT",
                                        format_func=str.capitalize)
            isin = st.text_input("Code ISIN")
            name = st.text_input("Nom de l'instrument")
        with col2:
            quantity = st.number_input("Quantité", min_value=0.000001, value=1.0, step=1.0)
            price = st.number_input("Prix unitaire (€)", min_value=0.000001,
                                    value=1.0, step=0.01)
        operation_date = st.date_input("Date de l'opération")

        if st.form_submit_button("Enregistrer l'opération", type="primary"):
            try:
                message = database.execute_trade(
                    operation_date=operation_date.isoformat(),
                    value_date=operation_date.isoformat(),
                    side=side or "ACHAT", isin=isin.strip().upper(),
                    name=name.strip(), quantity=quantity, price=price,
                )
                st.success(message)
            except ValueError as error:
                st.error(str(error))

ui.section("Historique des opérations", "history", "gray")
transactions = snap.transactions
if transactions.empty:
    st.info("Aucune opération enregistrée.")
else:
    history = transactions[[
        "operation_date", "type_operation", "value", "isin", "quantity",
        "price", "amount",
    ]].sort_values("operation_date", ascending=False)
    st.dataframe(
        history.rename(columns={
            "operation_date": "Date", "type_operation": "Opération",
            "value": "Libellé", "isin": "ISIN", "quantity": "Quantité",
            "price": "Prix", "amount": "Montant",
        }),
        hide_index=True,
        column_config={
            "Prix": st.column_config.NumberColumn(format="%.3f €"),
            "Montant": st.column_config.NumberColumn(format="%+.2f €"),
            "Quantité": st.column_config.NumberColumn(format="%g"),
        },
        alt="Historique de vos versements, achats et ventes",
    )
