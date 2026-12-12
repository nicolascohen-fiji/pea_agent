
from pathlib import Path
import database

# Base de données temporaire, indépendante du vrai portefeuille
test_db = Path("data/test_pea.db")
test_db.parent.mkdir(parents=True, exist_ok=True)

if test_db.exists():
    test_db.unlink()

original_db_path = database.DB_PATH

try:
    database.DB_PATH = test_db

    database.init_db()
    database.set_cash(200.00)

    # Test 1 : achat de 10 titres à 10 €
    database.execute_trade(
        operation_date="2026-12-12",
        value_date="2026-12-12",
        side="ACHAT",
        isin="TEST00000001",
        name="ETF TEST",
        quantity=10,
        price=10
    )

    # Test 2 : vente de 5 titres à 12 €
    database.execute_trade(
        operation_date="2026-12-12",
        value_date="2026-12-12",
        side="VENTE",
        isin="TEST00000001",
        name="ETF TEST",
        quantity=5,
        price=12
    )

    positions = database.get_positions()
    cash = database.get_cash()
    transactions = database.get_transactions()

    position = next(
        p for p in positions if p["isin"] == "TEST00000001"
    )

    print("Trésorerie :", cash)
    print("Quantité restante :", position["quantity"])
    print("PRU :", position["average_cost"])
    print("Nombre de transactions :", len(transactions))

    assert abs(cash - 160) < 0.01
    assert abs(position["quantity"] - 5) < 0.000001
    assert abs(position["average_cost"] - 10) < 0.01
    assert len(transactions) == 2

    print("\nTEST RÉUSSI")

finally:
    database.DB_PATH = original_db_path

    import gc
    gc.collect()

    try:
        if test_db.exists():
            test_db.unlink()
    except PermissionError:
        print("Fichier de test conservé temporairement.")
