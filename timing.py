"""Fiche d'ordre : valeurs à saisir chez le courtier et durée de validité."""

from datetime import date

import numpy as np

import strategy


def next_business_day(day):
    return np.busday_offset(day, 0, roll="forward").item()


def validity_date(today):
    """Dernière séance de validité d'un ordre passé aujourd'hui."""

    start = next_business_day(today)
    return np.busday_offset(start, strategy.ORDER_VALIDITY_SESSIONS - 1).item()


def pending_sheet(order):
    """Détail d'un ordre déjà passé chez le courtier et encore en attente."""

    amount = order["quantity"] * order["limit_price"]
    reference = order["order_ref"]
    validity = (f"jusqu'au {date.fromisoformat(order['valid_until']):%d/%m/%Y}"
                if order.get("valid_until") else "sans échéance")
    rows = [
        ("Compte", "PEA"),
        ("Sens", "Achat" if order["side"] == "ACHAT" else "Vente"),
        ("Valeur", order["name"]),
        ("Code ISIN", order["isin"]),
        ("Place de cotation", "Euronext Paris (en €)"),
        ("Quantité", f"{order['quantity']:g}"),
        ("Type d'ordre", "À cours limité"),
        ("Prix limite", f"{order['limit_price']:,.3f} €".replace(".", ",")),
        ("Validité", validity),
        ("Règlement", "Comptant"),
        ("Montant réservé", f"{amount:,.2f} €".replace(",", "\u202f").replace(".", ",")),
        ("Passé le", f"{date.fromisoformat(order['order_date']):%d/%m/%Y}"),
    ]
    if not reference.startswith("LOCAL-"):
        rows.append(("Référence BoursoBank", reference))
    return rows


def order_sheet(ticket, today):
    """Valeurs à saisir dans l'écran d'ordre du courtier."""

    side = "Achat" if ticket["side"] == "ACHAT" else "Vente"
    start = ticket.get("start_date") or today
    if ticket.get("planned") and not ticket.get("start_date"):
        validity = f"{strategy.ORDER_VALIDITY_SESSIONS} séances de bourse à partir du passage"
    else:
        validity = f"jusqu'au {validity_date(start):%d/%m/%Y}"
    amount = f"{ticket['amount']:,.2f}".replace(",", "\u202f").replace(".", ",")
    return [
        ("Compte", "PEA"),
        ("Sens", side),
        ("Valeur", ticket["name"]),
        ("Code ISIN", ticket["isin"]),
        ("Place de cotation", "Euronext Paris (en €)"),
        ("Quantité", f"{ticket['qty']:g}"),
        ("Type d'ordre", "À cours limité"),
        ("Prix limite", f"{ticket['limit']:,.3f} €".replace(".", ",")),
        ("Validité", validity),
        ("Règlement", "Comptant"),
        ("Montant estimé", f"{amount} € (hors frais)"),
    ]
