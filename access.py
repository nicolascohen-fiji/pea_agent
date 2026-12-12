"""Contrôle d'accès : connexion native Streamlit (OIDC), active seulement si configurée.

En local, sans section [auth] dans les secrets, l'application s'ouvre directement.
Une fois déployée, configurez [auth] (voir .streamlit/secrets.toml.example) pour que
seules les adresses de `allowed_emails` puissent voir vos données.
"""

import streamlit as st


def auth_enabled():
    try:
        return "auth" in st.secrets
    except Exception:
        return False


def is_logged_in():
    return bool(getattr(st.user, "is_logged_in", False))


def user_email():
    if not auth_enabled():
        return ""
    return (getattr(st.user, "email", None) or "").strip().lower()


def _allowed_emails():
    try:
        return [email.strip().lower() for email in st.secrets.get("allowed_emails", [])]
    except Exception:
        return []


def require_login():
    """Arrête l'application tant que l'utilisateur n'est pas connecté et autorisé."""

    if not auth_enabled():
        return

    if not is_logged_in():
        st.title("PEA Assistant", anchor=False)
        st.write("Cette application contient des données financières personnelles : "
                 "connectez-vous pour y accéder.")
        if st.button("Se connecter", type="primary", icon=":material/login:"):
            st.login()
        st.stop()

    allowed = _allowed_emails()
    if allowed and user_email() not in allowed:
        st.error("Ce compte n'est pas autorisé à accéder à cette application.",
                 icon=":material/block:")
        st.button("Se déconnecter", on_click=st.logout)
        st.stop()
