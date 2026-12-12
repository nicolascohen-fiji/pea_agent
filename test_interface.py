"""Test de bout en bout de l'interface (base temporaire, données de marché synthétiques)."""

import gc
import zlib
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st
from streamlit.testing.v1 import AppTest

import database
import holdings
import market_context
import market_data

test_db = Path("data/test_interface.db")
test_db.unlink(missing_ok=True)
original = (database.DB_PATH, market_data.load_histories, market_data.get_history,
            market_context.fetch_news, market_data.resolve_symbol,
            market_data.get_sector_weights, holdings.load)

dates = pd.bdate_range(end="2026-12-11", periods=400)


def synthetic(key):
    rng = np.random.default_rng(zlib.crc32(key.encode()))
    return pd.Series(10 * np.cumprod(1 + rng.normal(0.0003, 0.01, len(dates))), index=dates)


def fake_histories(lines, period="2y"):
    return {line["isin"]: synthetic(line["isin"]) for line in lines}, []


def fake_news(query, days=5, limit=8):
    return [{"title": "La Bourse rebondit après un accord", "link": "https://example.org",
             "source": "Test", "published": None, "sentiment": 1.0}]


try:
    database.DB_PATH = test_db
    market_data.load_histories = fake_histories
    market_data.get_history = lambda symbol, period="2y": synthetic(symbol)
    market_context.fetch_news = fake_news
    market_data.resolve_symbol = lambda isin: f"SYM-{isin}"
    market_data.get_sector_weights = lambda symbol: None
    holdings.load = lambda isin: {
        "holdings": [{"name": f"Société {i}", "weight": 0.2 - 0.03 * i} for i in range(5)],
        "top_share": 0.5, "count": 40, "as_of": date(2026, 11, 30),
        "source": "https://example.org/fiche.pdf",
    }
    st.cache_data.clear()

    database.init_db()
    database.set_cash(1500)
    database.save_position("FR_WORLD", "ETF MSCI WORLD", 50, 10, 10)
    database.save_transaction(
        operation_date="2026-12-01", value_date="2026-12-01", operation="VIR TEST",
        value="Virement", isin=None, amount=2000.0,
    )

    at = AppTest.from_file("app.py", default_timeout=120).run()
    assert not at.exception, [e.value for e in at.exception]
    metrics = {m.label: m for m in at.metric}
    assert "000,00" in metrics["Versé sur le PEA"].value
    assert "Gain ou perte" in metrics and "Rentabilité annualisée" in metrics
    register = [b for b in at.button if b.label == "J'ai passé cet ordre"]
    assert register, "la recommandation d'achat du cœur doit proposer d'enregistrer l'ordre"
    markdown = " ".join(m.value for m in at.markdown)
    assert "Ce qui motive cette recommandation" in markdown
    assert "L'ordre à passer chez BoursoBank" in markdown
    assert "Meilleur moment" not in markdown

    register[0].click().run()
    assert not at.exception, [e.value for e in at.exception]

    pending = database.get_pending_orders()
    assert len(pending) == 1 and pending[0]["side"] == "ACHAT"
    assert pending[0]["isin"] == "FR_WORLD" and pending[0]["quantity"] >= 1

    # Après l'enregistrement, pas de nouvel ordre immédiat : tranche suivante différée
    assert not [b for b in at.button if b.label == "J'ai passé cet ordre"]
    assert any("Prochaine tranche" in m.value for m in at.markdown)
    assert any("Ordre actuellement en attente chez BoursoBank" in m.value
               for m in at.markdown), "l'ordre en attente doit être détaillé"
    texts = [m.value for m in at.markdown]
    assert any("Ordres à passer plus tard" in t for t in texts)
    assert any("Ordre prévu (indicatif)" in t for t in texts), \
        "la prochaine tranche doit afficher l'ordre prévu"

    at.switch_page("views/recommandations.py").run()
    assert not at.exception, [e.value for e in at.exception]
    logged = database.get_recommendation_log()
    assert logged["isin"].notna().any() and logged["ref_price"].notna().any(), \
        "les recommandations chiffrées doivent être enregistrées avec leur cours de référence"
    labels = [m.label for m in at.metric]
    assert "Réserve à conserver" in labels and "À investir en actions" in labels
    page_text = " ".join(m.value for m in at.markdown)
    assert "Climat de marché" in page_text
    assert "Allocation ajustée au contexte" in page_text
    assert "Pourquoi plusieurs tranches" not in page_text
    assert "Optimisations de votre PEA" in page_text
    assert "Meilleur moment" not in page_text

    # Mettre de côté une optimisation, puis la reprendre
    aside_buttons = [b for b in at.button if b.label == "Mettre de côté"]
    assert aside_buttons, "chaque optimisation doit proposer de la mettre de côté"
    kept_before = len(aside_buttons)
    aside_buttons[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(database.get_set_aside()) == 1
    assert len([b for b in at.button if b.label == "Mettre de côté"]) == kept_before - 1
    resume = [b for b in at.button if b.label == "Reprendre"]
    assert len(resume) == 1
    resume[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert not database.get_set_aside()
    assert len([b for b in at.button if b.label == "Mettre de côté"]) == kept_before

    # Enregistrer un ordre passé depuis une idée d'ETF
    placed = [b for b in at.button if b.label == "Enregistrer l'ordre"]
    assert placed, "chaque idée d'ETF doit proposer d'enregistrer l'ordre passé"
    orders_before = len(database.get_pending_orders())
    placed[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(database.get_pending_orders()) == orders_before + 1
    assert database.get_pending_orders()[-1]["quantity"] >= 1
    for page in ("views/orders.py", "views/analyse.py", "views/settings.py"):
        at.switch_page(page).run()
        assert not at.exception, (page, [e.value for e in at.exception])
        if page == "views/orders.py":
            assert any(e.label == "Détail de l'ordre chez BoursoBank" for e in at.expander)
        if page == "views/analyse.py":
            text = " ".join(m.value for m in at.markdown)
            assert "Suivi des recommandations passées" in text
            assert "Diversification réelle" not in text
            assert "Risque du portefeuille" not in text
        if page == "views/settings.py":
            assert any(t.label == "Sauvegarde et compte" for t in at.tabs)

    # Contrôle d'accès : avec [auth] configuré, rien ne s'affiche sans connexion
    locked = AppTest.from_file("app.py", default_timeout=60)
    locked.secrets["auth"] = {
        "redirect_uri": "http://localhost:8501/oauth2callback",
        "cookie_secret": "secret-de-test",
        "client_id": "id", "client_secret": "secret",
        "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
    }
    locked.run()
    assert not locked.exception, [e.value for e in locked.exception]
    assert [b.label for b in locked.button] == ["Se connecter"]
    assert not locked.metric, "aucune donnée ne doit être visible sans connexion"

    print("TESTS INTERFACE RÉUSSIS")
finally:
    (database.DB_PATH, market_data.load_histories, market_data.get_history,
     market_context.fetch_news, market_data.resolve_symbol,
     market_data.get_sector_weights, holdings.load) = original
    st.cache_data.clear()
    gc.collect()
    test_db.unlink(missing_ok=True)
