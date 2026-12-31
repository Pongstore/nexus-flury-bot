import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).with_name("nexus_flury.db")

DEFAULT_ROBUX_STOCK: list[tuple[str, str, float, int]] = [
    ("ROBLOX_S50RBUX", "Robux 50", 0.38, 50),
    ("ROBLOX_S100RBUX", "Robux 100", 0.77, 50),
    ("ROBLOX_S200RBUX", "Robux 200", 1.55, 50),
    ("ROBLOX_S300RBUX", "Robux 300", 2.27, 50),
    ("ROBLOX_S400RBUX", "Robux 400", 3.07, 50),
    ("ROBLOX_S500RBUX", "Robux 500", 3.82, 50),
    ("ROBLOX_S600RBUX", "Robux 600", 4.50, 50),
    ("ROBLOX_S700RBUX", "Robux 700", 5.26, 50),
    ("ROBLOX_S800RBUX", "Robux 800", 6.38, 50),
    ("ROBLOX_S900RBUX", "Robux 900", 6.76, 50),
    ("ROBLOX_S1000RBUX", "Robux 1000", 7.56, 50),
]


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                balance REAL NOT NULL DEFAULT 0.0,
                is_banned INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                game TEXT NOT NULL,
                product_code TEXT NOT NULL,
                package_name TEXT NOT NULL,
                price REAL NOT NULL,
                player_info TEXT NOT NULL,
                payment_method TEXT NOT NULL DEFAULT 'QR',
                status TEXT NOT NULL DEFAULT 'PENDING_SLIP',
                external_ref TEXT,
                created_at INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.commit()


def upsert_user(user_id: int, username: str | None, full_name: str | None) -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO users (user_id, username, full_name, balance, is_banned)
            VALUES (?, ?, ?, 0.0, 0)
            ON CONFLICT(user_id) DO UPDATE SET
                username = COALESCE(excluded.username, users.username),
                full_name = COALESCE(excluded.full_name, users.full_name)
            """,
            (user_id, username, full_name),
        )
        conn.commit()


def get_user(user_id: int) -> dict | None:
    init_db()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None


def get_all_user_ids(exclude_banned: bool = True) -> list[int]:
    init_db()
    with get_conn() as conn:
        if exclude_banned:
            rows = conn.execute("SELECT user_id FROM users WHERE is_banned = 0").fetchall()
        else:
            rows = conn.execute("SELECT user_id FROM users").fetchall()
        return [int(r["user_id"]) for r in rows]


def add_balance(user_id: int, amount: float) -> bool:
    init_db()
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE users SET balance = ROUND(balance + ?, 2) WHERE user_id = ?",
            (amount, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def deduct_balance(user_id: int, amount: float) -> bool:
    init_db()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE users
            SET balance = ROUND(balance - ?, 2)
            WHERE user_id = ? AND balance >= ? AND is_banned = 0
            """,
            (amount, user_id, amount),
        )
        conn.commit()
        return cur.rowcount > 0


def set_ban_status(user_id: int, banned: bool) -> bool:
    init_db()
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE users SET is_banned = ? WHERE user_id = ?",
            (1 if banned else 0, user_id),
        )
        conn.commit()
        return cur.rowcount > 0


def create_order_record(
    user_id: int,
    game: str,
    product_code: str,
    package_name: str,
    price: float,
    player_info: str,
    payment_method: str = "QR",
    status: str = "PENDING_SLIP",
    external_ref: str | None = None,
    created_at: int = 0,
) -> int:
    init_db()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO orders (
                user_id, game, product_code, package_name, price,
                player_info, payment_method, status, external_ref, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                game,
                product_code,
                package_name,
                price,
                player_info,
                payment_method,
                status,
                external_ref,
                created_at,
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def get_order(order_id: int) -> dict | None:
    init_db()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return dict(row) if row else None


def update_order_status(order_id: int, status: str, external_ref: str | None = None) -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE orders
            SET status = ?, external_ref = COALESCE(?, external_ref)
            WHERE id = ?
            """,
            (status, external_ref, order_id),
        )
        conn.commit()


def get_stats() -> tuple[int, int]:
    init_db()
    with get_conn() as conn:
        total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        return int(total_users), int(total_orders)


def get_user_orders(user_id: int) -> list[dict]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT 10",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def init_bot_settings() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO bot_settings (setting_key, setting_value)
            VALUES ('pause_mlbb', '0'), ('pause_ff', '0'), ('pause_roblox', '0')
            """
        )
        conn.commit()


def _pause_key_for_game(game: str) -> str:
    low = (game or "").strip().lower()
    if "mobile" in low or "mlbb" in low:
        return "pause_mlbb"
    if "free" in low or "ff" in low:
        return "pause_ff"
    if "roblox" in low or "robux" in low:
        return "pause_roblox"
    return "pause_ff"


def is_game_paused(game: str) -> bool:
    init_db()
    init_bot_settings()
    key = _pause_key_for_game(game)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT setting_value FROM bot_settings WHERE setting_key = ?",
            (key,),
        ).fetchone()
        return bool(row and str(row["setting_value"]) == "1")


def set_game_paused(game: str, paused: bool) -> None:
    init_db()
    init_bot_settings()
    key = _pause_key_for_game(game)
    val = "1" if paused else "0"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO bot_settings (setting_key, setting_value)
            VALUES (?, ?)
            ON CONFLICT(setting_key) DO UPDATE SET setting_value = excluded.setting_value
            """,
            (key, val),
        )
        conn.commit()


def get_all_users_for_admin(limit: int = 30) -> list[dict]:
    init_db()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT user_id, username, full_name, balance, is_banned
            FROM users
            ORDER BY balance DESC, user_id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def init_robux_stock() -> None:
    init_db()
    allowed_codes = [code for code, _, _, _ in DEFAULT_ROBUX_STOCK]
    placeholders = ",".join("?" for _ in allowed_codes)
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS robux_stock (
                product_code TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                price REAL NOT NULL,
                stock INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.execute(
            f"DELETE FROM robux_stock WHERE product_code NOT IN ({placeholders})",
            allowed_codes,
        )
        for code, label, price, stock in DEFAULT_ROBUX_STOCK:
            conn.execute(
                """
                INSERT INTO robux_stock (product_code, label, price, stock)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(product_code) DO UPDATE SET
                    label = excluded.label,
                    price = excluded.price
                """,
                (code, label, price, stock),
            )
        conn.commit()


def get_robux_stock() -> dict[str, tuple[str, float, int]]:
    init_robux_stock()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT product_code, label, price, stock FROM robux_stock ORDER BY price ASC"
        ).fetchall()
        return {
            str(r["product_code"]): (str(r["label"]), float(r["price"]), int(r["stock"]))
            for r in rows
        }


def sync_robux_stock_from_kaize(packages: list[tuple[str, str, float, int]]) -> None:
    if not packages:
        return
    init_robux_stock()
    with get_conn() as conn:
        for code, label, price, stock in packages:
            conn.execute(
                """
                INSERT INTO robux_stock (product_code, label, price, stock)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(product_code) DO UPDATE SET
                    label = excluded.label,
                    price = excluded.price,
                    stock = excluded.stock
                """,
                (code, label, price, stock),
            )
        conn.commit()


def deduct_robux_stock(product_code: str, qty: int = 1) -> bool:
    init_robux_stock()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE robux_stock
            SET stock = stock - ?
            WHERE product_code = ? AND stock >= ?
            """,
            (qty, product_code, qty),
        )
        conn.commit()
        return cur.rowcount > 0


def init_deposits_table() -> None:
    init_db()
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS deposits (
                tran_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                currency TEXT NOT NULL DEFAULT 'USD',
                status TEXT NOT NULL DEFAULT 'PENDING',
                created_at INTEGER NOT NULL DEFAULT 0,
                credited_at INTEGER
            )
            """
        )
        conn.commit()


def create_deposit_record(
    tran_id: str,
    user_id: int,
    amount: float,
    currency: str = "USD",
    status: str = "PENDING",
    created_at: int = 0,
) -> None:
    init_deposits_table()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO deposits (
                tran_id, user_id, amount, currency, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (tran_id, user_id, amount, currency, status, created_at),
        )
        conn.commit()


def credit_deposit_once(tran_id: str, credited_at: int = 0) -> tuple[bool, int, float]:
    """បូក Balance ឱ្យ deposit តែម្ដងគត់។ ត្រឡប់ (credited_now, user_id, amount)."""
    init_deposits_table()
    conn = get_conn()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT user_id, amount, status FROM deposits WHERE tran_id = ?",
            (tran_id,),
        ).fetchone()
        if not row:
            conn.rollback()
            return False, 0, 0.0

        user_id = int(row["user_id"])
        amount = float(row["amount"])
        if str(row["status"]) == "CREDITED":
            conn.rollback()
            return False, user_id, amount

        cur = conn.execute(
            """
            UPDATE deposits
            SET status = 'CREDITED', credited_at = ?
            WHERE tran_id = ? AND status != 'CREDITED'
            """,
            (credited_at, tran_id),
        )
        if cur.rowcount == 0:
            conn.rollback()
            return False, user_id, amount

        conn.execute(
            "UPDATE users SET balance = ROUND(balance + ?, 2) WHERE user_id = ?",
            (amount, user_id),
        )
        conn.commit()
        return True, user_id, amount
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_deposit_status(tran_id: str, status: str) -> None:
    init_deposits_table()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE deposits
            SET status = ?
            WHERE tran_id = ? AND status != 'CREDITED'
            """,
            (status, tran_id),
        )
        conn.commit()
