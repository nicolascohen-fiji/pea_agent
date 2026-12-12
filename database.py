
import os
import shutil
import sqlite3
import tempfile
import pandas as pd
from pathlib import Path
from datetime import date

# PEA_DATA_DIR permet de placer la base sur un disque persistant (déploiement)
DATA_DIR = Path(os.environ.get("PEA_DATA_DIR") or Path(__file__).parent / "data")
DB_PATH = DATA_DIR / "pea.db"
REQUIRED_TABLES = {"positions", "transactions", "settings"}


def get_connection():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Initialise et met à jour la structure sans supprimer les données."""

    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                isin TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                quantity REAL NOT NULL,
                average_cost REAL NOT NULL,
                last_price REAL NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value REAL NOT NULL
            )
        """)

        conn.execute("""
            INSERT OR IGNORE INTO settings (key, value)
            VALUES ('cash', 0)
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_date TEXT NOT NULL,
                value_date TEXT,
                operation TEXT NOT NULL,
                value TEXT,
                isin TEXT,
                amount REAL NOT NULL,
                quantity REAL,
                price REAL,
                source_key TEXT UNIQUE,
                type_operation TEXT
            )
        """)

        # Migration des anciennes bases
        columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(transactions)"
            ).fetchall()
        }

        if "type_operation" not in columns:
            conn.execute(
                "ALTER TABLE transactions ADD COLUMN type_operation TEXT"
            )

        if "source_key" not in columns:
            conn.execute(
                "ALTER TABLE transactions ADD COLUMN source_key TEXT"
            )

        conn.execute("""
            CREATE TABLE IF NOT EXISTS portfolio_snapshots (
                snapshot_date TEXT PRIMARY KEY,
                cash REAL NOT NULL,
                positions_value REAL NOT NULL,
                total_value REAL NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS tickers (
                isin TEXT PRIMARY KEY,
                symbol TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS recommendations (
                run_date TEXT NOT NULL,
                rec_key TEXT NOT NULL,
                priority TEXT NOT NULL,
                action TEXT NOT NULL,
                title TEXT NOT NULL,
                detail TEXT NOT NULL,
                PRIMARY KEY (run_date, rec_key)
            )
        """)

        columns = {row["name"] for row in conn.execute("PRAGMA table_info(recommendations)")}
        for column, kind in (("isin", "TEXT"), ("ref_price", "REAL")):
            if column not in columns:
                conn.execute(f"ALTER TABLE recommendations ADD COLUMN {column} {kind}")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS climate_log (
                run_date TEXT PRIMARY KEY,
                level TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS pending_orders (
                order_ref TEXT PRIMARY KEY,
                order_date TEXT NOT NULL,
                side TEXT NOT NULL,
                isin TEXT NOT NULL,
                name TEXT NOT NULL,
                quantity REAL NOT NULL,
                limit_price REAL NOT NULL,
                valid_until TEXT,
                status TEXT NOT NULL DEFAULT 'EN_ATTENTE'
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS set_aside (
                rec_key TEXT PRIMARY KEY,
                set_on TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS profile (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # Complète les types manquants dans l'historique
        conn.execute("""
            UPDATE transactions
            SET type_operation = CASE
                WHEN operation LIKE '%VIR%'
                  OR operation LIKE '%VERSEMENT%' THEN 'VERSEMENT'
                WHEN operation LIKE '%ACHAT%' THEN 'ACHAT'
                WHEN operation LIKE '%VENTE%' THEN 'VENTE'
                WHEN operation LIKE '%DIVIDENDE%' THEN 'DIVIDENDE'
                WHEN operation LIKE '%FRAIS%' THEN 'FRAIS'
                WHEN operation LIKE '%RETRAIT%' THEN 'RETRAIT'
                ELSE 'AUTRE'
            END
            WHERE type_operation IS NULL OR type_operation = ''
        """)


def get_positions():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT isin, name, quantity, average_cost, last_price
            FROM positions
            ORDER BY name
        """).fetchall()

    return [dict(row) for row in rows]


def save_position(isin, name, quantity, average_cost, last_price):
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO positions
                (isin, name, quantity, average_cost, last_price)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(isin) DO UPDATE SET
                name = excluded.name,
                quantity = excluded.quantity,
                average_cost = excluded.average_cost,
                last_price = excluded.last_price
        """, (isin, name, quantity, average_cost, last_price))


def update_last_price(isin, price):
    with get_connection() as conn:
        conn.execute(
            "UPDATE positions SET last_price = ? WHERE isin = ?",
                (round(float(price), 4), isin)
        )


def get_ticker(isin):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT symbol FROM tickers WHERE isin = ?", (isin,)
        ).fetchone()

    return row["symbol"] if row else None


def set_ticker(isin, symbol):
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO tickers (isin, symbol) VALUES (?, ?)
            ON CONFLICT(isin) DO UPDATE SET symbol = excluded.symbol
        """, (isin, symbol.strip().upper()))


def save_recommendations(run_date, recommendations):
    """Enregistre les recommandations d'une journée sans effacer celles déjà émises.

    Plusieurs pages produisent des recommandations le même jour ; la clé
    (date, identifiant) évite les doublons quand elles sont recalculées.
    """

    with get_connection() as conn:
        conn.executemany("""
            INSERT OR REPLACE INTO recommendations
                (run_date, rec_key, priority, action, title, detail, isin, ref_price)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            (run_date, r.key, r.priority, r.action, r.title, r.detail,
             getattr(r, "isin", None), getattr(r, "ref_price", None))
            for r in recommendations
        ])


def get_set_aside():
    """Identifiants des optimisations que l'utilisateur a mises de côté."""

    with get_connection() as conn:
        return {row["rec_key"] for row in conn.execute("SELECT rec_key FROM set_aside")}


def set_aside(rec_key, aside):
    """Met une optimisation de côté (aside=True) ou la reprend (aside=False)."""

    with get_connection() as conn:
        if aside:
            conn.execute("INSERT OR REPLACE INTO set_aside (rec_key, set_on) VALUES (?, ?)",
                         (rec_key, date.today().isoformat()))
        else:
            conn.execute("DELETE FROM set_aside WHERE rec_key = ?", (rec_key,))


def get_recommendation_history():
    with get_connection() as conn:
        return pd.read_sql_query("""
            SELECT run_date, priority, action, title, detail
            FROM recommendations
            ORDER BY run_date DESC, rowid
        """, conn)


def get_recommendation_log():
    """Toutes les recommandations enregistrées, avec ISIN et cours de référence."""

    with get_connection() as conn:
        return pd.read_sql_query("""
            SELECT run_date, rec_key, priority, action, title, isin, ref_price
            FROM recommendations
            ORDER BY run_date, rowid
        """, conn)


def save_climate(run_date, level):
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO climate_log (run_date, level) VALUES (?, ?)
            ON CONFLICT(run_date) DO UPDATE SET level = excluded.level
        """, (run_date, level))


def get_recent_climate(limit=3):
    """Niveaux de climat des derniers jours enregistrés, du plus récent au plus ancien."""

    with get_connection() as conn:
        rows = conn.execute(
            "SELECT level FROM climate_log ORDER BY run_date DESC LIMIT ?", (limit,)
        ).fetchall()

    return [row["level"] for row in rows]


def export_database():
    """Copie cohérente de la base, sous forme d'octets (sauvegarde)."""

    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "backup.db"
        source = sqlite3.connect(DB_PATH)
        destination = sqlite3.connect(target)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        return target.read_bytes()


def restore_database(content):
    """Remplace la base par une sauvegarde après avoir vérifié qu'elle est valide."""

    with tempfile.TemporaryDirectory() as folder:
        candidate = Path(folder) / "restore.db"
        candidate.write_bytes(content)
        try:
            check = sqlite3.connect(candidate)
            try:
                tables = {
                    row[0] for row in check.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'")
                }
            finally:
                check.close()
        except sqlite3.DatabaseError as error:
            raise ValueError("Ce fichier n'est pas une base SQLite valide.") from error

        if not REQUIRED_TABLES <= tables:
            raise ValueError("Cette sauvegarde ne contient pas les tables du PEA.")

        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(candidate, DB_PATH)

    init_db()


def has_recommendations_for(run_date):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM recommendations WHERE run_date = ? LIMIT 1",
            (run_date,)
        ).fetchone()

    return row is not None


def save_pending_order(order_ref, order_date, side, isin, name,
                       quantity, limit_price, valid_until=None):
    """Enregistre un ordre à cours limité non encore exécuté."""

    with get_connection() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO pending_orders (
                order_ref, order_date, side, isin, name,
                quantity, limit_price, valid_until
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (order_ref, order_date, side.upper(), isin, name,
              quantity, limit_price, valid_until))


def get_pending_orders():
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT * FROM pending_orders
            WHERE status = 'EN_ATTENTE'
            ORDER BY order_date, order_ref
        """).fetchall()

    return [dict(row) for row in rows]


def get_reserved_cash():
    """Liquidités immobilisées par les achats en attente (au cours limite)."""

    return sum(
        o["quantity"] * o["limit_price"]
        for o in get_pending_orders() if o["side"] == "ACHAT"
    )


def cancel_pending_order(order_ref):
    with get_connection() as conn:
        conn.execute(
            "UPDATE pending_orders SET status = 'ANNULE' WHERE order_ref = ?",
            (order_ref,)
        )


def fill_pending_order(order_ref, execution_date, settlement_date, price):
    """Transforme un ordre en attente en opération exécutée."""

    with get_connection() as conn:
        order = conn.execute(
            "SELECT * FROM pending_orders "
            "WHERE order_ref = ? AND status = 'EN_ATTENTE'",
            (order_ref,)
        ).fetchone()

    if order is None:
        raise ValueError("Ordre introuvable ou déjà traité.")

    message = execute_trade(
        operation_date=execution_date,
        value_date=settlement_date,
        side=order["side"],
        isin=order["isin"],
        name=order["name"],
        quantity=order["quantity"],
        price=price
    )

    with get_connection() as conn:
        conn.execute(
            "UPDATE pending_orders SET status = 'EXECUTE' WHERE order_ref = ?",
            (order_ref,)
        )

    return message


def get_profile():
    with get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM profile").fetchall()

    return {row["key"]: row["value"] for row in rows}


def save_profile(values):
    with get_connection() as conn:
        conn.executemany("""
            INSERT INTO profile (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, [(key, str(value)) for key, value in values.items()])


def delete_position(isin):
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM positions WHERE isin = ?",
            (isin,)
        )


def get_cash():
    with get_connection() as conn:
        row = conn.execute("""
            SELECT value FROM settings WHERE key = 'cash'
        """).fetchone()

    return float(row["value"]) if row else 0.0


def set_cash(amount):
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO settings (key, value)
            VALUES ('cash', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (float(amount),))


def classify_operation(operation):
    op = operation.upper()

    if "VIR" in op or "VERSEMENT" in op:
        return "VERSEMENT"
    if "ACHAT" in op:
        return "ACHAT"
    if "VENTE" in op:
        return "VENTE"
    if "DIVIDENDE" in op:
        return "DIVIDENDE"
    if "FRAIS" in op:
        return "FRAIS"
    if "RETRAIT" in op:
        return "RETRAIT"

    return "AUTRE"


def save_transaction(
    operation_date,
    value_date,
    operation,
    value,
    isin,
    amount,
    quantity=None,
    price=None
):
    """Enregistre une opération sans dupliquer une opération identique."""

    operation_type = classify_operation(operation)

    source_key = "|".join([
        str(operation_date),
        str(operation),
        str(isin or ""),
        str(amount),
        str(quantity or "")
    ])

    with get_connection() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO transactions (
                operation_date,
                value_date,
                operation,
                value,
                isin,
                amount,
                quantity,
                price,
                source_key,
                type_operation
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            operation_date,
            value_date,
            operation,
            value,
            isin,
            amount,
            quantity,
            price,
            source_key,
            operation_type
        ))


def get_transactions():
    with get_connection() as conn:
        return pd.read_sql_query("""
            SELECT *
            FROM transactions
            ORDER BY operation_date, id
        """, conn)


def save_snapshot(cash, positions_value):
    """Une seule valorisation par jour, actualisable."""

    total_value = float(cash) + float(positions_value)
    snapshot_date = date.today().isoformat()

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO portfolio_snapshots (
                snapshot_date, cash, positions_value, total_value
            )
            VALUES (?, ?, ?, ?)
            ON CONFLICT(snapshot_date) DO UPDATE SET
                cash = excluded.cash,
                positions_value = excluded.positions_value,
                total_value = excluded.total_value
        """, (
            snapshot_date,
            cash,
            positions_value,
            total_value
        ))


def get_snapshots():
    with get_connection() as conn:
        return pd.read_sql_query("""
            SELECT *
            FROM portfolio_snapshots
            ORDER BY snapshot_date
        """, conn)


def execute_trade(operation_date, value_date, side, isin, name,
                  quantity, price):
    """
    Exécute un achat ou une vente en mettant à jour simultanément :
    - l'historique des transactions
    - les positions
    - la trésorerie

    Retourne un message de confirmation.
    """

    side = side.upper()

    if side not in ("ACHAT", "VENTE"):
        raise ValueError("Type d'opération invalide.")

    if quantity <= 0 or price <= 0:
        raise ValueError("La quantité et le prix doivent être positifs.")

    amount = round(quantity * price, 2)

    operation = (
        "ACHAT COMPTANT" if side == "ACHAT"
        else "VENTE COMPTANT"
    )

    type_operation = side
    value = name

    source_key = "|".join([
        str(operation_date),
        str(operation),
        str(isin or ""),
        str(-amount if side == "ACHAT" else amount),
        str(quantity)
    ])

    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")

        # Empêcher le traitement deux fois de la même opération
        existing = conn.execute(
            "SELECT id FROM transactions WHERE source_key = ?",
            (source_key,)
        ).fetchone()

        if existing:
            raise ValueError("Cette opération a déjà été enregistrée.")

        # Récupérer la trésorerie
        row = conn.execute(
            "SELECT value FROM settings WHERE key = 'cash'"
        ).fetchone()

        cash = float(row[0]) if row else 0.0

        # Récupérer la position existante
        position = conn.execute(
            """
            SELECT quantity, average_cost
            FROM positions
            WHERE isin = ?
            """,
            (isin,)
        ).fetchone()

        current_quantity = float(position[0]) if position else 0.0
        current_average_cost = float(position[1]) if position else 0.0

        if side == "ACHAT":

            if cash < amount:
                raise ValueError(
                    f"Trésorerie insuffisante : {cash:.2f} € disponibles."
                )

            new_quantity = current_quantity + quantity

            new_average_cost = (
                (current_quantity * current_average_cost + amount)
                / new_quantity
            )

            conn.execute(
                """
                INSERT INTO positions
                    (isin, name, quantity, average_cost, last_price)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(isin) DO UPDATE SET
                    name = excluded.name,
                    quantity = excluded.quantity,
                    average_cost = excluded.average_cost,
                    last_price = excluded.last_price
                """,
                (
                    isin, name, new_quantity,
                    new_average_cost, price
                )
            )

            new_cash = cash - amount
            transaction_amount = -amount

        else:

            if quantity > current_quantity:
                raise ValueError(
                    f"Vente impossible : {current_quantity} titres disponibles."
                )

            new_quantity = round(current_quantity - quantity, 8)

            if new_quantity <= 0.00000001:
                conn.execute(
                    "DELETE FROM positions WHERE isin = ?",
                    (isin,)
                )
            else:
                conn.execute(
                    """
                    UPDATE positions
                    SET quantity = ?, last_price = ?
                    WHERE isin = ?
                    """,
                    (new_quantity, price, isin)
                )

            new_cash = cash + amount
            transaction_amount = amount

        # Mettre à jour la trésorerie
        conn.execute(
            """
            INSERT INTO settings (key, value)
            VALUES ('cash', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (new_cash,)
        )

        # Enregistrer la transaction
        conn.execute(
            """
            INSERT INTO transactions (
                operation_date, value_date, operation,
                value, isin, amount, quantity, price,
                source_key, type_operation
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                operation_date, value_date, operation,
                value, isin, transaction_amount,
                quantity, price, source_key, type_operation
            )
        )

    return (
        f"{side} enregistré : {quantity} titres de {name} "
        f"à {price:.2f} €. Trésorerie : {new_cash:.2f} €."
    )
